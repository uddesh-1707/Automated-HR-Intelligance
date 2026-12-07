"""Employee self-service accounts: two ways to prove the work email belongs to the person signing up.

1. **HR invitation**: HR sends a one-time link from the employee's record (``invites.create_employee_invite``).
   Signing up with it creates the account straight away.
2. **Email verification**: the employee starts signup with their work email and a password. Nothing is created
   until they open the link emailed to that address. The reply never says whether the email matched a record, so
   signup can't be used to find out who works here.

Either way the account is linked both ways (``users.employee_id`` and ``employees.user_id``).
"""

import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from email.utils import make_msgid
from urllib.parse import quote

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.core.config import settings
from app.models import AUDIT_LOGS, EMPLOYEES, SIGNUP_VERIFICATIONS, USERS, new_id
from app.security import hash_password
from app.services import employees as employee_service
from app.services.email_notifications import EmailDeliveryError, EmailNotConfigured, email_enabled, send_email

logger = logging.getLogger(__name__)

RESEND_COOLDOWN = timedelta(seconds=60)  # one verification email per address per minute
GENERIC_REPLY = (
    "If this work email belongs to a current employee without an account, we've sent a link to it. "
    "Open it to finish creating your account."
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_employee_account(db: Database, employee_id: str, email: str, password_hash: str) -> dict:
    """Create the login and link it to the employee record. Undoes itself if linking fails."""
    user = {
        "_id": new_id(),
        "email": email,
        "password_hash": password_hash,
        "role": "employee",
        "employee_id": employee_id,
        "created_at": _now(),
    }
    try:
        db[USERS].insert_one(user)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="An account with this email already exists. Please sign in.")
    try:
        linked = employee_service.link_employee_account(db, employee_id, user["_id"])
    except PyMongoError:
        db[USERS].delete_one({"_id": user["_id"]})  # don't leave a half-linked account that blocks a retry
        logger.exception("Unable to link the new account to employee %s", employee_id)
        raise
    if not linked:
        db[USERS].delete_one({"_id": user["_id"]})  # another signup claimed this record a moment earlier
        raise HTTPException(status_code=409, detail="An account already exists for this employee. Please sign in.")
    return user


# --- Self-signup with email verification ----------------------------------------------------------

def start_self_signup(db: Database, email: str, password: str) -> str:
    """Email a verification link when the address belongs to a current employee without an account.

    Returns the same message whatever the outcome, so the reply reveals nothing about the directory.
    """
    if not email_enabled():
        raise HTTPException(
            status_code=503,
            detail="Email verification isn't available here yet. Ask HR to send you an invitation link instead.",
        )
    email = email.strip().lower()
    now = _now()
    employee = db[EMPLOYEES].find_one(
        {"email": email, "status": {"$in": list(employee_service.CURRENT_STATUSES)}, "user_id": None}, {"_id": 1}
    )
    if employee is None or db[USERS].find_one({"email": email}, {"_id": 1}):
        return GENERIC_REPLY
    latest = db[SIGNUP_VERIFICATIONS].find_one({"email": email, "used_at": None}, sort=[("created_at", -1)])
    if latest and _aware(latest["created_at"]) > now - RESEND_COOLDOWN:
        return GENERIC_REPLY  # a link went out moments ago; don't flood the inbox
    token = secrets.token_urlsafe(32)
    record = {
        "_id": new_id(),
        "email": email,
        "employee_id": employee["_id"],
        "password_hash": hash_password(password),
        "token_hash": _hash(token),
        "created_at": now,
        "expires_at": now + timedelta(hours=settings.signup_verification_expiry_hours),
        "used_at": None,
    }
    # Only the newest link works.
    db[SIGNUP_VERIFICATIONS].delete_many({"email": email, "used_at": None})
    db[SIGNUP_VERIFICATIONS].insert_one(record)
    link = f"{settings.frontend_origin.rstrip('/')}/verify-email?token={quote(token)}"
    body = (
        "Hello,\n\nSomeone (hopefully you) started creating an employee self-service account with this work email.\n\n"
        f"Open this link to finish (it works once, for {settings.signup_verification_expiry_hours} hours):\n{link}\n\n"
        "If this wasn't you, ignore this email: no account is created without the link.\n"
    )
    try:
        send_email(recipient=email, subject="Confirm your email to finish signing up", body=body,
                   message_id=make_msgid(idstring=f"verify-{record['_id']}", domain="peopleflow.local"))
    except (EmailNotConfigured, EmailDeliveryError) as exc:
        # Same reply as success, so the outcome doesn't reveal that this email is in the directory.
        db[SIGNUP_VERIFICATIONS].delete_one({"_id": record["_id"]})
        logger.warning("Signup verification email for employee %s was not sent: %s", employee["_id"], exc)
        return GENERIC_REPLY
    db[AUDIT_LOGS].insert_one({
        "event": "employee_signup_verification_sent", "employee_id": employee["_id"], "email": email, "created_at": now,
    })
    return GENERIC_REPLY


def finish_self_signup(db: Database, token: str) -> dict:
    """Create the account from a verification link. Each link works once."""
    invalid = HTTPException(status_code=422, detail="This link is invalid or has expired. Sign up again to get a new one.")
    if not token:
        raise invalid
    now = _now()
    record = db[SIGNUP_VERIFICATIONS].find_one_and_update(
        {"token_hash": _hash(token), "used_at": None, "expires_at": {"$gt": now}},
        {"$set": {"used_at": now}},
        return_document=ReturnDocument.AFTER,
    )
    if record is None:
        raise invalid
    employee = db[EMPLOYEES].find_one({"_id": record["employee_id"]}, {"email": 1, "status": 1, "user_id": 1})
    # Re-check: the record may have changed since the email went out.
    if (
        employee is None
        or employee.get("status") not in employee_service.CURRENT_STATUSES
        or (employee.get("email") or "").strip().lower() != record["email"]
    ):
        db[SIGNUP_VERIFICATIONS].delete_one({"_id": record["_id"]})
        raise HTTPException(status_code=409, detail="Your employee record changed after this link was sent. Contact HR.")
    if employee.get("user_id"):
        db[SIGNUP_VERIFICATIONS].delete_one({"_id": record["_id"]})
        raise HTTPException(status_code=409, detail="An account already exists for this employee. Please sign in.")
    try:
        user = create_employee_account(db, record["employee_id"], record["email"], record["password_hash"])
    except HTTPException:
        db[SIGNUP_VERIFICATIONS].delete_one({"_id": record["_id"]})
        raise
    except PyMongoError:
        # Nothing was created: let the same link work again.
        db[SIGNUP_VERIFICATIONS].update_one({"_id": record["_id"]}, {"$set": {"used_at": None}})
        raise
    # The password hash has done its job: don't keep a second copy.
    db[SIGNUP_VERIFICATIONS].delete_one({"_id": record["_id"]})
    db[AUDIT_LOGS].insert_one({
        "event": "employee_account_created", "method": "email_verification", "employee_id": record["employee_id"],
        "user_id": user["_id"], "created_at": now,
    })
    return user
