"""Job offers: the offer stage of the recruitment pipeline (section 0.1 of docs/MULTI_AGENT_HRMS_PLAN.md).

Automatic, with people deciding:
- HR (or the pipeline, when a candidate passes the last round) prepares a draft from the job and the candidate.
- Pay (annual CTC, PF) is admin-only: only an administrator sets it, sees it or the salary breakdown, and approves.
- HR sends the approved offer. The candidate gets a one-time link to read the letter (PDF) and accept or decline.
  Only a hash of the link's token is stored; the stored email keeps the text without the link, so nobody can
  answer for the candidate from the email history. Each send issues a new link and the old one stops working.
- Any change after approval is a revision: a new version that needs approval again (the old link stops working).
- A sent offer expires after ``valid_days`` (job ``offer_expiry``); HR can withdraw an offer at any time before it
  is accepted (the candidate is told if it had been sent).

One offer per application at a time (``open``); a withdrawn offer frees the application for a new one.
"""

import hashlib
import logging
import secrets
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.core.config import settings
from app.models import APPLICATIONS, AUDIT_LOGS, CANDIDATES, COUNTERS, EMAIL_LOGS, JOBS, OFFERS, USERS, new_id
from app.schemas.offers import PAY_FIELDS, OfferAnswer, OfferCreate, OfferUpdate
from app.schemas.payroll import PayrollSettings
from app.security import can_view_compensation
from app.services import payroll, payroll_rules
from app.services.attendance import IST
from app.services.interview_notifications import deliver_email
from app.services.notifications import hr_user_ids, notify

logger = logging.getLogger(__name__)

REVISABLE = ("approved", "sent", "declined", "expired")
WITHDRAWABLE = ("draft", "pending_approval", "approved", "sent", "declined", "expired")
CANDIDATE_CAN_SEE = ("sent", "accepted", "declined", "expired")
CLOSED_STAGES = ("hired", "rejected")
DEFAULT_VALID_DAYS = 7
JOINING_AFTER_DAYS = 30
SEND_CLAIM = timedelta(minutes=5)
UNSET_COMPANY = PayrollSettings.model_fields["company_name"].default  # the letter would say "Company name not set"
LINK_NOT_STORED = "[The one-time offer link was in the email sent to the candidate. It is not stored.]"
STATUS_TEXT = {
    "draft": "Draft", "pending_approval": "Waiting for an admin's approval", "approved": "Approved, ready to send",
    "sent": "Sent, waiting for the candidate", "accepted": "Accepted", "declined": "Declined", "expired": "Expired",
    "withdrawn": "Withdrawn",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> date:
    return _now().astimezone(IST).date()


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def offer_url(token: str) -> str:
    return f"{settings.frontend_origin.rstrip('/')}/offer?token={token}"


def _next_code(db: Database) -> str:
    counter = db[COUNTERS].find_one_and_update({"_id": "offer_code"}, {"$inc": {"seq": 1}}, upsert=True,
                                               return_document=ReturnDocument.AFTER)
    return f"OFR-{counter['seq']:04d}"


def _event(action: str, user_id: str | None, version: int, **extra) -> dict:
    return {"action": action, "by": user_id, "at": _now(), "version": version,
            **{key: value for key, value in extra.items() if value not in (None, "", [])}}


def _audit(db: Database, event: str, offer: dict, user_id: str | None, **extra) -> None:
    db[AUDIT_LOGS].insert_one({"event": event, "offer_id": offer["_id"], "application_id": offer["application_id"],
                               "user_id": user_id, "version": offer.get("version"), "created_at": _now(), **extra})


def _is_admin(user: dict) -> bool:
    return can_view_compensation(user)


def _check_pay_rights(changes: dict, user: dict) -> None:
    if any(field in changes for field in PAY_FIELDS) and not _is_admin(user):
        raise HTTPException(status_code=403, detail="Only administrators can set or see the pay in an offer.")


def _clean(changes: dict) -> dict:
    cleaned = {}
    for key, value in changes.items():
        if isinstance(value, str):
            value = value.strip() or None
        elif isinstance(value, date):
            value = value.isoformat()
        cleaned[key] = value
    if "position_title" in cleaned and not cleaned["position_title"]:
        raise HTTPException(status_code=422, detail="The offer needs a position title.")
    if "valid_days" in cleaned and cleaned["valid_days"] is None:
        cleaned["valid_days"] = DEFAULT_VALID_DAYS
    if "pf_applicable" in cleaned and cleaned["pf_applicable"] is None:
        cleaned["pf_applicable"] = True
    return cleaned


def _get(db: Database, offer_id: str) -> dict:
    offer = db[OFFERS].find_one({"_id": offer_id})
    if offer is None:
        raise HTTPException(status_code=404, detail="Offer not found.")
    return offer


def _transition(db: Database, offer: dict, from_statuses: tuple[str, ...] | list[str], changes: dict, event: dict,
                unset: list[str] | None = None) -> dict:
    """Apply a state change only if nobody changed the offer meanwhile (status and version as read)."""
    update: dict = {"$set": {**changes, "updated_at": _now()}, "$push": {"history": event}}
    if unset:
        update["$unset"] = {field: "" for field in unset}
    updated = db[OFFERS].find_one_and_update(
        {"_id": offer["_id"], "status": {"$in": list(from_statuses)}, "version": offer["version"]}, update,
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=409, detail="The offer changed while you were working on it. Reload it and try again.")
    return updated


def _wrong_state(offer: dict, action: str) -> HTTPException:
    return HTTPException(status_code=409, detail=f"Can't {action}: the offer is {STATUS_TEXT[offer['status']].lower()}.")


def _ensure_ready(offer: dict, *, need_pay: bool) -> None:
    if not offer.get("position_title"):
        raise HTTPException(status_code=422, detail="The offer needs a position title.")
    if not offer.get("joining_date"):
        raise HTTPException(status_code=422, detail="The offer needs a joining date.")
    if date.fromisoformat(offer["joining_date"]) < _today():
        raise HTTPException(status_code=422, detail="The joining date has passed. Change it first (revise the offer if it was approved).")
    if need_pay and not offer.get("annual_ctc"):
        raise HTTPException(status_code=422, detail="Set the annual CTC before approving the offer.")


def _application(db: Database, application_id: str) -> dict:
    application = db[APPLICATIONS].find_one({"_id": application_id})
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    return application


def _names(db: Database, user_ids: set[str]) -> dict[str, str]:
    users = db[USERS].find({"_id": {"$in": [u for u in user_ids if u]}}, {"full_name": 1, "name": 1, "email": 1})
    return {u["_id"]: u.get("full_name") or u.get("name") or u.get("email") or "Someone" for u in users}


def _structure(db: Database, offer: dict) -> dict | None:
    if not offer.get("annual_ctc"):
        return None
    return payroll_rules.salary_structure(int(offer["annual_ctc"]), payroll.get_settings(db),
                                          offer.get("pf_applicable", True)).model_dump()


# --- Reading -----------------------------------------------------------------------------------------------------

def view(db: Database, offer: dict, user: dict) -> dict:
    """The offer for HR. Pay (CTC, PF, the salary breakdown) only for administrators; others see only whether it is set."""
    result = {key: value for key, value in offer.items()
              if key not in ("_id", "token_hash", "sending_since", "open", "history")}
    result["id"] = offer["_id"]
    result["status_text"] = STATUS_TEXT[offer["status"]]
    result["expires_at"] = _aware(offer.get("expires_at"))
    result["pay_set"] = bool(offer.get("annual_ctc"))
    if _is_admin(user):
        result["salary"] = _structure(db, offer)
    else:
        for field in PAY_FIELDS:
            result.pop(field, None)
    history = offer.get("history", [])
    names = _names(db, {entry.get("by") for entry in history})
    result["history"] = [{**entry, "by_name": names.get(entry.get("by")) if entry.get("by") else None} for entry in history]
    return result


def for_application(db: Database, application_id: str, user: dict) -> dict | None:
    _application(db, application_id)
    offer = db[OFFERS].find_one({"application_id": application_id}, sort=[("created_at", -1)])
    return view(db, offer, user) if offer else None


def get(db: Database, offer_id: str, user: dict) -> dict:
    return view(db, _get(db, offer_id), user)


# --- HR and admin actions ----------------------------------------------------------------------------------------

def create(db: Database, data: OfferCreate, user: dict, *, automatic: bool = False) -> dict:
    changes = data.model_dump(exclude_unset=True, exclude={"application_id"})
    _check_pay_rights(changes, user)
    application = _application(db, data.application_id)
    if application.get("stage") in CLOSED_STAGES:
        raise HTTPException(status_code=409, detail="This application is closed (hired or rejected), so no offer can be made.")
    job = db[JOBS].find_one({"_id": application["job_id"]}) or {}
    now = _now()
    offer = {
        "_id": new_id(), "code": _next_code(db), "application_id": application["_id"],
        "candidate_id": application["candidate_id"], "job_id": application["job_id"],
        "status": "draft", "version": 1, "open": True,
        "position_title": job.get("title"), "department": job.get("department"), "location": job.get("location"),
        "employment_type": job.get("employment_type"),
        "joining_date": (_today() + timedelta(days=JOINING_AFTER_DAYS)).isoformat(),
        "valid_days": DEFAULT_VALID_DAYS, "notes": None, "annual_ctc": None, "pf_applicable": True,
        "automatic": automatic, "created_by": user.get("_id"), "created_at": now, "updated_at": now,
    }
    offer.update(_clean(changes))
    offer["history"] = [_event("prepared_automatically" if automatic else "created", user.get("_id"), 1)]
    try:
        db[OFFERS].insert_one(offer)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="This candidate already has an offer. Open it to change, revise or withdraw it.")
    _audit(db, "offer_created", offer, user.get("_id"), fields=sorted(changes), source="pipeline" if automatic else "hr")
    return view(db, offer, user)


def update(db: Database, offer_id: str, data: OfferUpdate, user: dict) -> dict:
    changes = data.model_dump(exclude_unset=True)
    _check_pay_rights(changes, user)
    offer = _get(db, offer_id)
    if not changes:
        return view(db, offer, user)
    allowed = ("draft", "pending_approval") if _is_admin(user) else ("draft",)
    if offer["status"] not in allowed:
        if offer["status"] == "pending_approval":
            raise HTTPException(status_code=409, detail="The offer is waiting for an admin's approval. Ask them to send it back to change it.")
        raise HTTPException(status_code=409, detail="An approved or sent offer can't be edited. Revise it: the new version needs approval again.")
    cleaned = _clean(changes)
    updated = _transition(db, offer, allowed, cleaned, _event("edited", user["_id"], offer["version"], fields=sorted(cleaned)))
    _audit(db, "offer_updated", updated, user["_id"], fields=sorted(cleaned))  # field names only, never the pay
    return view(db, updated, user)


def submit(db: Database, offer_id: str, user: dict) -> dict:
    offer = _get(db, offer_id)
    if offer["status"] != "draft":
        raise _wrong_state(offer, "send it for approval")
    _ensure_ready(offer, need_pay=False)
    updated = _transition(db, offer, ("draft",), {"status": "pending_approval", "submitted_by": user["_id"], "submitted_at": _now()},
                          _event("submitted", user["_id"], offer["version"]))
    _audit(db, "offer_submitted", updated, user["_id"])
    candidate = db[CANDIDATES].find_one({"_id": offer["candidate_id"]}, {"name": 1}) or {}
    admins = [uid for uid in hr_user_ids(db, roles=["admin"]) if uid != user["_id"]]
    notify(db, admins, "offer_approval_needed", f"Offer to approve: {candidate.get('name', 'a candidate')}",
           f"{offer.get('position_title')}. Set the pay and approve it, or send it back.", f"/recruitment/{offer['application_id']}")
    return view(db, updated, user)


def send_back(db: Database, offer_id: str, reason: str, user: dict) -> dict:
    offer = _get(db, offer_id)
    if offer["status"] != "pending_approval":
        raise _wrong_state(offer, "send it back")
    updated = _transition(db, offer, ("pending_approval",), {"status": "draft"},
                          _event("sent_back", user["_id"], offer["version"], note=reason.strip()))
    _audit(db, "offer_sent_back", updated, user["_id"])
    notify(db, [offer.get("submitted_by")], "offer_sent_back", "Offer sent back to you",
           f"{offer.get('position_title')}: {reason.strip()[:300]}", f"/recruitment/{offer['application_id']}")
    return view(db, updated, user)


def approve(db: Database, offer_id: str, user: dict) -> dict:
    offer = _get(db, offer_id)
    if offer["status"] not in ("draft", "pending_approval"):
        raise _wrong_state(offer, "approve it")
    _ensure_ready(offer, need_pay=True)
    updated = _transition(db, offer, ("draft", "pending_approval"),
                          {"status": "approved", "approved_by": user["_id"], "approved_at": _now()},
                          _event("approved", user["_id"], offer["version"]))
    _audit(db, "offer_approved", updated, user["_id"])
    told = {offer.get("submitted_by"), offer.get("created_by")} - {user["_id"], None}
    notify(db, told, "offer_approved", "Offer approved: ready to send",
           f"{offer.get('position_title')} was approved. Send it to the candidate from their page.", f"/recruitment/{offer['application_id']}")
    return view(db, updated, user)


def revise(db: Database, offer_id: str, note: str | None, user: dict) -> dict:
    offer = _get(db, offer_id)
    if offer["status"] not in REVISABLE:
        raise _wrong_state(offer, "revise it")
    version = offer["version"] + 1
    updated = _transition(
        db, offer, REVISABLE, {"status": "draft", "version": version},
        _event("revised", user["_id"], version, note=(note or "").strip(), previous_status=offer["status"]),
        unset=["approved_by", "approved_at", "submitted_by", "submitted_at", "token_hash", "expires_at", "response",
               "responded_at", "first_viewed_at"],
    )
    _audit(db, "offer_revised", updated, user["_id"], previous_status=offer["status"])
    return view(db, updated, user)


def _candidate_and_company(db: Database, offer: dict) -> tuple[dict, object]:
    candidate = db[CANDIDATES].find_one({"_id": offer["candidate_id"]}, {"name": 1, "email": 1}) or {}
    return candidate, payroll.get_settings(db)


def _email_log(offer: dict, candidate: dict, *, kind: str, subject: str, body: str, key: str, user_id: str) -> dict:
    now = _now()
    return {
        "_id": new_id(), "application_id": offer["application_id"], "candidate_id": offer["candidate_id"],
        "job_id": offer["job_id"], "email_type": kind, "communication_context_id": offer["_id"],
        "recipient": candidate["email"], "subject": subject, "body": body, "approval_status": "approved",
        "approved_by": user_id, "delivery_status": "not_sent", "provider_message_id": None, "idempotency_key": key,
        "created_by": user_id, "created_at": now, "updated_at": now, "source": "offer",
    }


def _offer_email(offer: dict, candidate: dict, company, link: str, expires_at: datetime) -> tuple[str, str]:
    expires = expires_at.astimezone(IST).strftime("%d %b %Y")
    subject = f"Your offer from {company.company_name}: {offer['position_title']}"
    body = "\n".join([
        f"Dear {candidate.get('name') or 'candidate'},",
        "",
        f"We are pleased to offer you the position of {offer['position_title']} at {company.company_name}.",
        f"Proposed joining date: {date.fromisoformat(offer['joining_date']).strftime('%d %b %Y')}.",
        "",
        "Open this link to read the offer letter, download it as a PDF, and accept or decline:",
        link,
        "",
        f"The offer is open until {expires} (India time). The link is personal: please don't forward it.",
        "",
        f"Regards,\n{company.company_name}",
    ])
    return subject, body


def send(db: Database, offer_id: str, user: dict) -> dict:
    """Email the approved offer with a new one-time link (also "resend": the previous link stops working)."""
    offer = _get(db, offer_id)
    if offer["status"] not in ("approved", "sent"):
        raise _wrong_state(offer, "send it")
    _ensure_ready(offer, need_pay=True)
    application = _application(db, offer["application_id"])
    if application.get("stage") in CLOSED_STAGES:
        raise HTTPException(status_code=409, detail="The application is closed (hired or rejected), so the offer can't be sent.")
    candidate, company = _candidate_and_company(db, offer)
    if not candidate.get("email"):
        raise HTTPException(status_code=422, detail="The candidate has no email address. Add it on their page first.")
    if company.company_name == UNSET_COMPANY:
        raise HTTPException(status_code=422, detail="The company name isn't set, and it is printed on the offer. An administrator "
                                                    "sets it in Payroll settings.")
    now = _now()
    claimed = db[OFFERS].find_one_and_update(
        {"_id": offer["_id"], "status": offer["status"], "version": offer["version"],
         "$or": [{"sending_since": None}, {"sending_since": {"$lt": now - SEND_CLAIM}}]},
        {"$set": {"sending_since": now}}, return_document=ReturnDocument.AFTER,
    )
    if claimed is None:
        raise HTTPException(status_code=409, detail="The offer is being sent or changed by someone else. Reload it.")
    try:
        token = secrets.token_urlsafe(32)
        token_hash = _hash(token)
        if offer["status"] == "sent" and offer.get("expires_at"):
            expires_at = _aware(offer["expires_at"])  # a resend doesn't extend the deadline
        else:
            last_day = _today() + timedelta(days=offer.get("valid_days") or DEFAULT_VALID_DAYS)
            expires_at = datetime.combine(last_day, time(23, 59, 59), tzinfo=IST).astimezone(timezone.utc)
        subject, body = _offer_email(offer, candidate, company, offer_url(token), expires_at)
        _, stored_body = _offer_email(offer, candidate, company, LINK_NOT_STORED, expires_at)
        key = hashlib.sha256(f"offer:{offer['_id']}:v{offer['version']}:{token_hash}".encode()).hexdigest()
        log = _email_log(offer, candidate, kind="offer_letter", subject=subject, body=stored_body, key=key, user_id=user["_id"])
        db[EMAIL_LOGS].insert_one(log)
        status = deliver_email(db, log, body=body)
    finally:
        db[OFFERS].update_one({"_id": offer["_id"]}, {"$set": {"sending_since": None}})
    if status not in ("sent", "unknown"):
        message = {
            "not_configured": "Email isn't set up, so the offer wasn't sent. Set up email (SMTP) and send it again.",
            "failed": "The email server refused the candidate's address, so the offer wasn't sent. Check the address.",
        }.get(status, "The email server couldn't be reached, so the offer wasn't sent. Try again.")
        raise HTTPException(status_code=503 if status == "not_configured" else 502, detail=message)
    resend = offer["status"] == "sent"
    updated = _transition(
        db, offer, (offer["status"],),
        {"status": "sent", "token_hash": token_hash, "expires_at": expires_at, "sent_by": user["_id"], "sent_at": _now(),
         "email_log_id": log["_id"]},
        _event("resent" if resend else "sent", user["_id"], offer["version"], email_status=status),
    )
    _audit(db, "offer_resent" if resend else "offer_sent", updated, user["_id"], email_status=status)
    if application.get("stage") != "offer":
        db[APPLICATIONS].update_one({"_id": application["_id"]}, {"$set": {"stage": "offer", "updated_at": _now()}})
        db[AUDIT_LOGS].insert_one({"event": "application_review_updated", "application_id": application["_id"],
                                   "user_id": user["_id"], "previous_stage": application.get("stage"), "new_stage": "offer",
                                   "source": "offer_sent", "created_at": _now()})
    result = view(db, updated, user)
    result["email_status"] = status
    if status == "unknown":
        result["email_note"] = "The email server didn't confirm delivery. If the candidate didn't get it, use Resend."
    return result


def withdraw(db: Database, offer_id: str, reason: str, user: dict) -> dict:
    offer = _get(db, offer_id)
    if offer["status"] not in WITHDRAWABLE:
        raise _wrong_state(offer, "withdraw it")
    updated = _transition(db, offer, WITHDRAWABLE, {"status": "withdrawn", "open": False, "withdrawn_at": _now()},
                          _event("withdrawn", user["_id"], offer["version"], note=reason.strip()), unset=["token_hash"])
    _audit(db, "offer_withdrawn", updated, user["_id"], previous_status=offer["status"])
    result = view(db, updated, user)
    if offer["status"] == "sent":
        candidate, company = _candidate_and_company(db, offer)
        if candidate.get("email"):
            subject = f"Update on your offer from {company.company_name}"
            body = (f"Dear {candidate.get('name') or 'candidate'},\n\nThe offer for the position of {offer['position_title']} "
                    f"that we sent you has been withdrawn, and its link no longer works. We're sorry for any inconvenience; "
                    f"if you have questions, please reply to this email.\n\nRegards,\n{company.company_name}")
            log = _email_log(offer, candidate, kind="offer_withdrawn", subject=subject, body=body,
                             key=hashlib.sha256(f"offer-withdrawn:{offer['_id']}".encode()).hexdigest(), user_id=user["_id"])
            try:
                db[EMAIL_LOGS].insert_one(log)
                result["email_status"] = deliver_email(db, log)
            except DuplicateKeyError:
                result["email_status"] = "already_sent"
    return result


def letter(db: Database, offer_id: str, user: dict) -> tuple[bytes, str]:
    """Admin preview or copy of the letter (it shows the pay)."""
    offer = _get(db, offer_id)
    if not offer.get("annual_ctc"):
        raise HTTPException(status_code=422, detail="Set the annual CTC to see the letter.")
    return _render(db, offer), f"offer-{offer['code']}-v{offer['version']}.pdf"


# --- The candidate's link ----------------------------------------------------------------------------------------

def _by_token(db: Database, token: str) -> dict:
    offer = db[OFFERS].find_one({"token_hash": _hash(token)}) if token and len(token) <= 128 else None
    if offer is None:
        raise HTTPException(status_code=404, detail="This offer link isn't valid. It may have been replaced by a newer one.")
    if offer["status"] == "sent" and offer.get("expires_at") and _aware(offer["expires_at"]) <= _now():
        offer = _expire(db, offer) or _get(db, offer["_id"])
    if offer["status"] not in CANDIDATE_CAN_SEE:
        raise HTTPException(status_code=404, detail="This offer link isn't valid. It may have been replaced by a newer one.")
    return offer


def _details(db: Database, offer: dict) -> dict:
    candidate, company = _candidate_and_company(db, offer)
    return {
        "code": offer["code"], "version": offer["version"], "status": offer["status"],
        "candidate_name": candidate.get("name"), "company_name": company.company_name,
        "company_address": company.company_address, "position_title": offer["position_title"],
        "department": offer.get("department"), "location": offer.get("location"),
        "employment_type": offer.get("employment_type"), "joining_date": offer["joining_date"],
        "notes": offer.get("notes"), "annual_ctc": offer.get("annual_ctc"), "salary": _structure(db, offer),
        "expires_at": _aware(offer.get("expires_at")), "sent_at": _aware(offer.get("sent_at")),
        "responded_at": _aware(offer.get("responded_at")), "response": offer.get("response"),
    }


def _render(db: Database, offer: dict) -> bytes:
    from app.services.offer_letter_pdf import render_offer_letter

    return render_offer_letter(_details(db, offer))


def public_view(db: Database, token: str) -> dict:
    offer = _by_token(db, token)
    if not offer.get("first_viewed_at"):
        db[OFFERS].update_one({"_id": offer["_id"], "first_viewed_at": None}, {"$set": {"first_viewed_at": _now()}})
    return _details(db, offer)


def public_letter(db: Database, token: str) -> tuple[bytes, str]:
    offer = _by_token(db, token)
    return _render(db, offer), f"offer-{offer['code']}.pdf"


def _told_about_answer(db: Database, offer: dict) -> list[str]:
    return [uid for uid in {offer.get("sent_by"), *hr_user_ids(db, roles=["admin"])} if uid]


def respond(db: Database, data: OfferAnswer) -> dict:
    offer = _by_token(db, data.token)
    if offer["status"] == "expired":
        raise HTTPException(status_code=410, detail="This offer has expired. Please contact the company if you are still interested.")
    if offer["status"] != "sent":
        raise HTTPException(status_code=409, detail="You have already answered this offer.")
    signed = " ".join((data.signed_name or "").split())
    if data.decision == "accept" and len(signed) < 2:
        raise HTTPException(status_code=422, detail="Type your full name to accept the offer.")
    status = "accepted" if data.decision == "accept" else "declined"
    response = {"decision": data.decision, "signed_name": signed or None, "reason": (data.reason or "").strip() or None}
    updated = db[OFFERS].find_one_and_update(
        {"_id": offer["_id"], "status": "sent", "token_hash": offer["token_hash"]},
        {"$set": {"status": status, "response": response, "responded_at": _now(), "updated_at": _now()},
         "$push": {"history": _event(status, None, offer["version"], by_candidate=True)}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=409, detail="This offer changed meanwhile. Open the link again.")
    _audit(db, f"offer_{status}", updated, None, source="candidate")
    candidate = db[CANDIDATES].find_one({"_id": offer["candidate_id"]}, {"name": 1}) or {}
    name = candidate.get("name") or "The candidate"
    db[APPLICATIONS].update_one({"_id": offer["application_id"]}, {"$set": {
        "pipeline_status": f"Offer {status}", "pipeline_updated_at": _now()}})
    if status == "accepted":
        body = f"{offer['position_title']}, joining {date.fromisoformat(offer['joining_date']).strftime('%d %b %Y')}. Next: confirm the hire."
    else:
        body = f"{offer['position_title']}." + (f" Their reason: {response['reason'][:300]}" if response["reason"] else "")
    notify(db, _told_about_answer(db, offer), f"offer_{status}", f"{name} {status} the offer", body,
           f"/recruitment/{offer['application_id']}")
    return _details(db, updated)


# --- Expiry, the pipeline and "Waiting for you" -------------------------------------------------------------------

def _expire(db: Database, offer: dict) -> dict | None:
    updated = db[OFFERS].find_one_and_update(
        {"_id": offer["_id"], "status": "sent", "version": offer["version"]},
        {"$set": {"status": "expired", "updated_at": _now()}, "$push": {"history": _event("expired", None, offer["version"])}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is not None:
        _audit(db, "offer_expired", updated, None, source="scheduler")
        candidate = db[CANDIDATES].find_one({"_id": offer["candidate_id"]}, {"name": 1}) or {}
        notify(db, _told_about_answer(db, offer), "offer_expired", f"Offer expired: {candidate.get('name', 'a candidate')}",
               f"{offer['position_title']}: the candidate didn't answer in time. Revise and send it again, or withdraw it.",
               f"/recruitment/{offer['application_id']}")
    return updated


def expire_offers(db: Database, now: datetime | None = None, limit: int = 100) -> int:
    """Scheduler job: sent offers past their deadline become expired (HR is told)."""
    now = now or _now()
    expired = 0
    for offer in db[OFFERS].find({"status": "sent", "expires_at": {"$lte": now}}).limit(limit):
        if _expire(db, offer) is not None:
            expired += 1
    return expired


def prepare_automatic(db: Database, application_id: str, user_id: str | None) -> str | None:
    """Pipeline trigger (last round passed): a draft from the job, for HR to complete. Never sets pay or sends."""
    if db[OFFERS].find_one({"application_id": application_id, "open": True}, {"_id": 1}):
        return None
    try:
        offer = create(db, OfferCreate(application_id=application_id), {"_id": user_id, "role": "system"}, automatic=True)
    except HTTPException:
        return None
    return offer["id"]


def waiting(db: Database, limit: int = 50) -> list[dict]:
    """Offers waiting for a person (not the candidate): drafts, approvals, ready to send, declined, expired, or accepted
    and not yet turned into a hire."""
    offers = list(db[OFFERS].find({"$or": [{"status": {"$in": ["draft", "pending_approval", "approved", "declined", "expired"]}},
                                           {"status": "accepted", "employee_id": None}]},
                                  {"application_id": 1, "candidate_id": 1, "job_id": 1, "status": 1, "automatic": 1,
                                   "position_title": 1, "updated_at": 1}).sort("updated_at", -1).limit(limit))
    names = {c["_id"]: c.get("name") for c in db[CANDIDATES].find({"_id": {"$in": [o["candidate_id"] for o in offers]}}, {"name": 1})}
    return [{"offer_id": o["_id"], "application_id": o["application_id"], "candidate_name": names.get(o["candidate_id"]),
             "position_title": o.get("position_title"), "status": o["status"],
             "status_text": "Accepted: confirm the hire" if o["status"] == "accepted" else STATUS_TEXT[o["status"]],
             "automatic": bool(o.get("automatic")), "updated_at": o.get("updated_at")} for o in offers]


def open_offer_application_ids(db: Database) -> set[str]:
    return {o["application_id"] for o in db[OFFERS].find({"open": True}, {"application_id": 1})}
