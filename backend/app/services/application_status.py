"""The candidate's own status page (stage 4 of the recruitment pipeline, docs/MULTI_AGENT_HRMS_PLAN.md section 0.1).

No candidate login: a one-time token link, like the offer page. Only a hash of the token is stored on the application
(``status_token_hash``); each new link replaces the old one, and a link works for ``LINK_DAYS`` days.

The page tells the candidate where they are in plain words, the interviews booked for them and whether an offer is
waiting for their answer. It never shows scores, recommendations, notes, interviewers or pay. A rejection is shown only
after HR's rejection email was sent: HR decides how and when a candidate hears it, so the page never breaks the news.
Until then the page keeps showing the step the candidate had reached.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pymongo.database import Database

from app.core.config import settings
from app.schemas.payroll import PayrollSettings
from app.models import APPLICATIONS, AUDIT_LOGS, CANDIDATES, EMAIL_LOGS, INTERVIEWS, JOBS, OFFERS, new_id
from app.services import payroll
from app.services.attendance import IST
from app.services.interview_notifications import contact_line, deliver_email

LINK_DAYS = 180
NOT_VALID = "This status link isn't valid. It may have expired or been replaced by a newer one; ask the hiring team for a new link."
STEPS = (("applied", "Applied"), ("review", "Review"), ("interviews", "Interviews"), ("offer", "Offer"), ("decision", "Decision"))
STEP_OF_STAGE = {"needs_review": "review", "screening": "review", "interview": "interviews", "offer": "offer",
                 "hired": "decision", "rejected": "decision"}
STAGE_ORDER = ("needs_review", "screening", "interview", "offer", "hired")
OFFER_VISIBLE = ("sent", "accepted", "declined", "expired")  # what the candidate was actually sent
UNSET_COMPANY = PayrollSettings.model_fields["company_name"].default
LINK_NOT_STORED = "[The status link was in the email sent to the candidate. It is not stored.]"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def status_url(token: str) -> str:
    return f"{settings.frontend_origin.rstrip('/')}/application-status?token={token}"


def issue_link(db: Database, application_id: str) -> str:
    """A new link for the application (the previous one stops working). Returns the token; only its hash is kept."""
    token = secrets.token_urlsafe(32)
    now = _now()
    db[APPLICATIONS].update_one({"_id": application_id}, {"$set": {
        "status_token_hash": _hash(token), "status_token_expires_at": now + timedelta(days=LINK_DAYS),
        "status_link_issued_at": now}})
    return token


def link_lines(token: str) -> str:
    return f"Follow your application at any time: {status_url(token)}\n(The link is personal; please don't share it.)"


def _message(candidate: dict, job: dict, link: str) -> tuple[str, str]:
    subject = f"Your application status: {job.get('title', 'your application')}"
    body = (f"Hello {candidate.get('name', '')},\n\n"
            f"Here is your personal link to follow your application for {job.get('title', 'the position')}:\n{link}\n\n"
            "It shows where your application stands and any interviews booked for you. The link is personal; please "
            "don't share it. It replaces any earlier status link.\n\n" + contact_line() + "\n\nThe hiring team")
    return subject, body


def send_link(db: Database, application_id: str, user: dict) -> dict:
    """HR sends the candidate a new status link (HR's click is the approval). The link is shown once to copy."""
    application = db[APPLICATIONS].find_one({"_id": application_id}, {"candidate_id": 1, "job_id": 1})
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    candidate = db[CANDIDATES].find_one({"_id": application["candidate_id"]}, {"name": 1, "email": 1}) or {}
    job = db[JOBS].find_one({"_id": application["job_id"]}, {"title": 1}) or {}
    token = issue_link(db, application_id)
    url = status_url(token)
    email_status = "not_sent"
    if candidate.get("email"):
        subject, body = _message(candidate, job, url)
        _, stored = _message(candidate, job, LINK_NOT_STORED)
        now = _now()
        log = {
            "_id": new_id(), "application_id": application_id, "candidate_id": application["candidate_id"],
            "job_id": application["job_id"], "email_type": "status_link", "recipient": candidate["email"],
            "subject": subject, "body": stored, "approval_status": "approved", "approved_by": user["_id"],
            "delivery_status": "not_sent", "provider_message_id": None,
            "idempotency_key": hashlib.sha256(f"status_link:{application_id}:{_hash(token)}".encode()).hexdigest(),
            "created_by": user["_id"], "created_at": now, "updated_at": now, "source": "status_link",
        }
        db[EMAIL_LOGS].insert_one(log)
        email_status = deliver_email(db, log, body=body)
    db[AUDIT_LOGS].insert_one({"event": "application_status_link_sent", "application_id": application_id,
                               "user_id": user["_id"], "email_status": email_status, "created_at": _now()})
    return {"status_url": url, "emailed": email_status == "sent", "email_status": email_status,
            "expires_in_days": LINK_DAYS}


# --- The candidate's view -----------------------------------------------------------------------------------------

def _by_token(db: Database, token: str) -> dict:
    application = db[APPLICATIONS].find_one({"status_token_hash": _hash(token)}) if token and len(token) <= 128 else None
    if application is None or (_aware(application.get("status_token_expires_at")) or _now()) <= _now():
        raise HTTPException(status_code=404, detail=NOT_VALID)
    return application


def _rejection_sent(db: Database, application_id: str) -> bool:
    return db[EMAIL_LOGS].find_one({"application_id": application_id, "email_type": "rejection",
                                    "delivery_status": "sent"}, {"_id": 1}) is not None


def _stage_before_rejection(db: Database, application: dict, interviews: list[dict]) -> str:
    """The step a rejected candidate had reached, shown until HR's rejection email is sent."""
    rejection = db[AUDIT_LOGS].find_one({"application_id": application["_id"], "new_stage": "rejected"},
                                        {"previous_stage": 1}, sort=[("created_at", -1)])
    previous = (rejection or {}).get("previous_stage")
    if previous in STAGE_ORDER[:-1]:
        return previous
    return "interview" if interviews else "needs_review"


def _when(interview: dict) -> dict:
    """Date and time in the interview's own time zone, as in the invitation email."""
    try:
        zone = ZoneInfo(interview.get("timezone") or "Asia/Kolkata")
    except (ZoneInfoNotFoundError, ValueError):
        zone = IST
    local = _aware(interview["starts_at"]).astimezone(zone)
    return {"date": local.date().isoformat(), "time": local.strftime("%H:%M"), "timezone": str(zone)}


def _interviews(db: Database, application_id: str) -> list[dict]:
    return list(db[INTERVIEWS].find({"application_id": application_id, "status": {"$ne": "cancelled"}},
                                    {"round_name": 1, "starts_at": 1, "interview_type": 1, "status": 1,
                                     "duration_minutes": 1, "timezone": 1}).sort("starts_at", 1))


def _offer_part(offer: dict | None) -> dict | None:
    if offer is None or offer.get("status") not in OFFER_VISIBLE and not offer.get("employee_id"):
        return None
    status = "accepted" if offer.get("employee_id") else offer["status"]
    part = {"status": status}
    if status == "sent" and offer.get("expires_at"):
        part["answer_by"] = _aware(offer["expires_at"]).astimezone(IST).date().isoformat()
    if status == "accepted":
        part["joining_date"] = offer.get("joining_date")
    return part


TEXT = {
    "needs_review": ("Under review", "We received your application and the hiring team is reviewing it."),
    "screening": ("Under review", "Your application is with the hiring team for a closer look."),
    "interview": ("Interviews", "You're in the interview stage. Interviews booked for you are listed below; the "
                                "invitation email has the joining details."),
    "offer_waiting": ("Final review", "The hiring team is in the final stage of its decision. We'll email you soon."),
    "offer_sent": ("Offer sent", "We've sent you an offer. Use the link in the offer email to read it and answer."),
    "offer_accepted": ("Offer accepted", "Thank you for accepting. The HR team will be in touch about your first day."),
    "offer_declined": ("Offer declined", "You declined the offer. Thank you for your time with us."),
    "offer_expired": ("Offer expired", "The offer's deadline passed. Contact the hiring team if you still want to talk."),
    "hired": ("Hired", "Welcome aboard! Watch your email for the link to set up your employee account."),
    "rejected": ("Not moving forward", "Thank you for applying. The hiring team has decided not to move forward this time; "
                                       "please see their email for details."),
}


def public_view(db: Database, token: str) -> dict:
    application = _by_token(db, token)
    candidate = db[CANDIDATES].find_one({"_id": application["candidate_id"]}, {"name": 1}) or {}
    job = db[JOBS].find_one({"_id": application["job_id"]}, {"title": 1, "location": 1}) or {}
    interviews = _interviews(db, application["_id"])
    stage = application.get("stage") or "needs_review"
    if stage == "rejected" and not _rejection_sent(db, application["_id"]):
        stage = _stage_before_rejection(db, application, interviews)
    offer = _offer_part(db[OFFERS].find_one({"application_id": application["_id"]}, sort=[("created_at", -1)]))

    key = stage
    if stage == "offer":
        key = f"offer_{offer['status']}" if offer else "offer_waiting"
    title, message = TEXT.get(key, TEXT["needs_review"])

    current = STEP_OF_STAGE.get(stage, "review")
    order = [name for name, _ in STEPS]
    steps = [{"key": name, "label": label,
              "state": "done" if order.index(name) < order.index(current) else "current" if name == current else "upcoming"}
             for name, label in STEPS]
    if stage in ("hired", "rejected"):
        steps[-1]["state"] = "done"
        steps[-1]["label"] = "Hired" if stage == "hired" else "Closed"

    now = _now()
    upcoming = [{"round": item.get("round_name") or "Interview", "type": item.get("interview_type"),
                 "duration_minutes": item.get("duration_minutes"), **_when(item)}
                for item in interviews
                if item.get("status") == "scheduled" and _aware(item["starts_at"]) >= now and stage == "interview"]
    completed = sum(1 for item in interviews if item.get("status") == "completed" or _aware(item["starts_at"]) < now)
    company = payroll.get_settings(db).company_name
    first_name = (candidate.get("name") or "").split(" ")[0] or None
    return {
        "candidate_first_name": first_name, "job_title": job.get("title"), "location": job.get("location"),
        "company_name": None if company == UNSET_COMPANY else company,
        "applied_on": _aware(application["applied_at"]).astimezone(IST).date().isoformat() if application.get("applied_at") else None,
        "status": key, "title": title, "message": message, "steps": steps,
        "upcoming_interviews": upcoming, "interviews_completed": completed if stage != "needs_review" else 0,
        "offer": offer if stage in ("offer", "hired") else None,
        "contact_email": settings.hr_contact_email or settings.smtp_from_email or None,
        "updated_at": (_aware(application.get("updated_at")) or now).astimezone(IST).date().isoformat(),
    }
