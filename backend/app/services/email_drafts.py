"""Candidate email drafts: written by the system or HR, sent only after HR approves them (recruitment router)."""

import hashlib
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.models import APPLICATIONS, AUDIT_LOGS, CANDIDATES, INTERVIEWS, JOBS, new_id

EMAIL_LOGS = "email_logs"


def _refresh_open_draft(db: Database, existing: dict, subject: str, body: str) -> dict:
    """An unsent draft with the same key is rewritten; one already approved or sent is never touched."""
    if existing["approval_status"] != "draft" or existing["delivery_status"] != "not_sent":
        raise HTTPException(status_code=409, detail="An email send attempt already exists for this application and type.")
    updated = db[EMAIL_LOGS].update_one(
        {"_id": existing["_id"], "approval_status": "draft", "delivery_status": "not_sent"},
        {"$set": {"subject": subject, "body": body, "updated_at": datetime.now(timezone.utc)}},
    )
    if updated.matched_count != 1:
        raise HTTPException(status_code=409, detail="This email draft is already being sent.")
    return db[EMAIL_LOGS].find_one({"_id": existing["_id"]})


def save_draft(
    db: Database, application_id: str, email_type: str, message: str, user_id: str, *, automatic: bool = False,
) -> dict:
    """Save (or refresh) the draft of one email to the candidate. Nothing is sent here.

    ``automatic`` marks drafts the pipeline prepared by itself after an event (for example a rejection), so HR's
    "Waiting for you" list can show them; they still need HR's approval like any other draft.
    """
    application = db[APPLICATIONS].find_one({"_id": application_id})
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    candidate = db[CANDIDATES].find_one({"_id": application["candidate_id"]})
    job = db[JOBS].find_one({"_id": application["job_id"]})
    if candidate is None or job is None:
        raise HTTPException(status_code=404, detail="Candidate or job details are unavailable.")
    if email_type == "rejection" and application.get("stage") != "rejected":
        raise HTTPException(status_code=409, detail="Record the authorized rejection decision before preparing a rejection email.")
    communication_context_id = None
    if email_type == "shortlist":
        subject = f"Next steps for {job['title']}"
        greeting = "We would like to continue the conversation about your application."
    elif email_type == "rejection":
        subject = f"An update on your {job['title']} application"
        greeting = "Thank you for taking the time to apply. We will not be moving forward with your application at this time."
    elif email_type == "follow_up":
        subject = f"Following up on your {job['title']} application"
        greeting = "We are following up regarding your application."
    else:
        interview = db[INTERVIEWS].find_one(
            {"application_id": application_id, "status": "scheduled", "starts_at": {"$gte": datetime.now(timezone.utc)}},
            sort=[("starts_at", 1)],
        )
        if interview is None:
            raise HTTPException(status_code=409, detail="Schedule an interview before preparing an invitation.")
        communication_context_id = interview["_id"]
        local_start = interview["starts_at"].astimezone(ZoneInfo(interview["timezone"]))
        local_end = local_start + timedelta(minutes=interview.get("duration_minutes", 60))
        subject = f"{interview.get('round_name') or 'Interview'} invitation — {job['title']}"
        greeting = (
            f"We would like to invite you to a {interview.get('round_name') or 'scheduled'} interview "
            f"for {job['title']} on {local_start.strftime('%A, %B %d, %Y')} from "
            f"{local_start.strftime('%I:%M %p')} to {local_end.strftime('%I:%M %p')} "
            f"({interview['timezone']})."
        )
        if interview.get("location"):
            greeting += f"\nLocation or meeting link: {interview['location']}"
    body = f"Hello {candidate['name']},\n\n{greeting}\n\n"
    if message.strip():
        body += f"{message.strip()}\n\n"
    body += f"Regards,\n{job.get('department') or 'The hiring team'}"
    key = hashlib.sha256(f"{application_id}:{email_type}:{communication_context_id or ''}".encode()).hexdigest()
    now = datetime.now(timezone.utc)
    draft = {
        "_id": new_id(),
        "application_id": application_id,
        "candidate_id": candidate["_id"],
        "job_id": job["_id"],
        "email_type": email_type,
        "communication_context_id": communication_context_id,
        "recipient": candidate["email"],
        "subject": subject,
        "body": body,
        "approval_status": "draft",
        "delivery_status": "not_sent",
        "provider_message_id": None,
        "idempotency_key": key,
        "automatic": automatic,
        "created_by": user_id,
        "created_at": now,
        "updated_at": now,
    }
    existing = db[EMAIL_LOGS].find_one({"idempotency_key": key})
    if existing:
        draft = _refresh_open_draft(db, existing, subject, body)
    else:
        try:
            db[EMAIL_LOGS].insert_one(draft)
        except DuplicateKeyError:
            existing = db[EMAIL_LOGS].find_one({"idempotency_key": key})
            if not existing:
                raise HTTPException(status_code=409, detail="An email send attempt already exists.")
            draft = _refresh_open_draft(db, existing, subject, body)
    db[AUDIT_LOGS].insert_one({
        "event": "email_draft_saved",
        "application_id": application_id,
        "email_log_id": draft["_id"],
        "user_id": user_id,
        "automatic": automatic,
        "created_at": datetime.now(timezone.utc),
    })
    return {key: value for key, value in draft.items() if key != "created_by"}
