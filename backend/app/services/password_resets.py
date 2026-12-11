"""Password resets for employee accounts, started by an administrator from the employee's page.

The administrator never sees or chooses the password: they get a one-time link (emailed to the employee when email
is set up, and always shown once to copy), and the employee chooses a new password with it. Only a SHA-256 hash of
the token is stored, the link expires after ``PASSWORD_RESET_EXPIRY_HOURS``, only the newest link works, and using
it is atomic, so a link changes the password at most once. A completed reset signs the account out everywhere
(``users.session_version`` goes up; older tokens stop working, see ``security.session_is_current``).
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
from app.models import AUDIT_LOGS, EMPLOYEES, PASSWORD_RESETS, USERS, new_id
from app.security import hash_password
from app.services.email_notifications import EmailDeliveryError, EmailNotConfigured, email_enabled, send_email
from app.services.notifications import notify

logger = logging.getLogger(__name__)

INVALID_LINK = "This reset link is invalid, already used or expired. Ask your administrator for a new one."


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def reset_status(reset: dict, now: datetime | None = None) -> str:
    if reset.get("used_at"):
        return "used"
    if reset.get("revoked_at"):
        return "cancelled" if reset.get("revoked_reason") else "replaced"
    if _aware(reset["expires_at"]) <= (now or _now()):
        return "expired"
    return "pending"


def reset_read(reset: dict) -> dict:
    return {"id": reset["_id"], "email": reset["email"], "status": reset_status(reset), "created_at": reset["created_at"],
            "expires_at": reset["expires_at"], "used_at": reset.get("used_at")}


def _email_link(reset: dict, url: str) -> tuple[bool, str | None]:
    """Send the link to the employee. Never raises: the administrator can always copy the link instead."""
    if not email_enabled():
        return False, "Email isn't set up, so copy the link and send it to the employee yourself."
    body = (
        "Hello,\n\nAn administrator started a password reset for your employee self-service account.\n\n"
        f"Choose a new password with this link (it works once, for {settings.password_reset_expiry_hours} hours):\n{url}\n\n"
        "Until you use it your current password keeps working. If you didn't ask for this, tell HR.\n"
    )
    try:
        send_email(recipient=reset["email"], subject="Reset your password", body=body,
                   message_id=make_msgid(idstring=f"reset-{reset['_id']}", domain="peopleflow.local"))
    except EmailNotConfigured:
        return False, "Email isn't set up, so copy the link and send it to the employee yourself."
    except EmailDeliveryError as exc:
        logger.warning("Password reset email %s was not delivered: %s", reset["_id"], exc)
        return False, "The email couldn't be sent. Copy the link and send it to the employee yourself."
    return True, None


def _account_for(db: Database, employee_id: str) -> tuple[dict, dict]:
    employee = db[EMPLOYEES].find_one({"_id": employee_id}, {"user_id": 1, "status": 1})
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    user = db[USERS].find_one({"_id": employee["user_id"]}) if employee.get("user_id") else None
    if user is None:
        raise HTTPException(status_code=409, detail="This employee has no account yet. Invite them to self-service instead.")
    if user.get("disabled") or employee.get("status") == "exited":
        raise HTTPException(status_code=409, detail="This account is deactivated because the person has left, so its password can't be reset.")
    return employee, user


def create_reset(db: Database, employee_id: str, admin: dict) -> dict:
    """A one-time link for the employee to choose a new password. An earlier open link stops working."""
    employee, user = _account_for(db, employee_id)
    now = _now()
    db[PASSWORD_RESETS].update_many({"user_id": user["_id"], "used_at": None, "revoked_at": None},
                                    {"$set": {"revoked_at": now, "revoked_by": admin["_id"]}, "$unset": {"open": ""}})
    token = secrets.token_urlsafe(32)
    reset = {
        "_id": new_id(), "user_id": user["_id"], "employee_id": employee["_id"], "email": user["email"],
        "token_hash": _hash(token), "created_by": admin["_id"], "created_at": now,
        "expires_at": now + timedelta(hours=settings.password_reset_expiry_hours), "used_at": None, "revoked_at": None,
        "open": True,  # removed once used or replaced; at most one open link per account (unique index)
    }
    try:
        db[PASSWORD_RESETS].insert_one(reset)  # one open link per account (partial unique index on user_id)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="A reset link for this account was created a moment ago. Refresh the page.") from None
    db[AUDIT_LOGS].insert_one({"event": "password_reset_link_created", "reset_id": reset["_id"], "employee_id": employee["_id"],
                               "user_id": user["_id"], "actor_id": admin["_id"], "created_at": now})
    url = f"{settings.frontend_origin.rstrip('/')}/reset-password?token={quote(token)}"
    emailed, email_error = _email_link(reset, url)
    return {**reset_read(reset), "reset_url": url, "emailed": emailed, "email_error": email_error}


def latest_reset(db: Database, employee_id: str) -> dict | None:
    reset = db[PASSWORD_RESETS].find_one({"employee_id": employee_id}, sort=[("created_at", -1)])
    return reset_read(reset) if reset else None


def _open_reset(db: Database, token: str) -> dict:
    reset = db[PASSWORD_RESETS].find_one({"token_hash": _hash(token)}) if token else None
    if reset is None or reset_status(reset) != "pending":
        raise HTTPException(status_code=422, detail=INVALID_LINK)
    return reset


def check_reset(db: Database, token: str) -> dict:
    """Which account a link is for, so the page can say so. Doesn't use the link up."""
    reset = _open_reset(db, token)
    return {"email": reset["email"], "expires_at": reset["expires_at"]}


def _tell_employee(db: Database, reset: dict) -> None:
    """After the change is saved: an in-app notice, and an email when email is set up. Never raises."""
    notify(db, [reset["user_id"]], "password_changed", "Your password was changed",
           "Your password was changed with a reset link from an administrator. If you didn't do this, tell HR straight away.")
    if not email_enabled():
        return
    try:
        send_email(recipient=reset["email"], subject="Your password was changed",
                   body="Hello,\n\nThe password for your employee self-service account was just changed with a reset link, "
                        "and you were signed out everywhere.\n\nIf you didn't do this, tell HR straight away.\n",
                   message_id=make_msgid(idstring=f"reset-done-{reset['_id']}", domain="peopleflow.local"))
    except (EmailNotConfigured, EmailDeliveryError) as exc:
        logger.warning("Password change notice %s was not emailed: %s", reset["_id"], exc)


def complete_reset(db: Database, token: str, password: str) -> None:
    """Set the new password from a link (once) and sign the account out everywhere."""
    pending = _open_reset(db, token)  # readable message for a bad link before any write
    deactivated = HTTPException(status_code=409, detail="This account has been deactivated. Contact HR.")
    account = db[USERS].find_one({"_id": pending["user_id"]}, {"disabled": 1})
    if account is None or account.get("disabled"):
        _cancel(db, pending["_id"])
        raise deactivated
    now = _now()
    reset = db[PASSWORD_RESETS].find_one_and_update(
        {"token_hash": _hash(token), "used_at": None, "revoked_at": None, "expires_at": {"$gt": now}},
        {"$set": {"used_at": now}, "$unset": {"open": ""}}, return_document=ReturnDocument.AFTER,
    )
    if reset is None:  # used or replaced a moment ago
        raise HTTPException(status_code=422, detail=INVALID_LINK)
    try:
        changed = db[USERS].find_one_and_update(
            {"_id": reset["user_id"], "disabled": {"$ne": True}},
            {"$set": {"password_hash": hash_password(password), "password_changed_at": now}, "$inc": {"session_version": 1}},
        )
    except PyMongoError:
        # Nothing changed: let the same link work again (unless a newer one replaced it). The original error is
        # the one reported, even if undoing fails too.
        try:
            _reopen(db, reset["_id"])
        except PyMongoError:
            logger.exception("Could not reopen password reset link %s after a failed change", reset["_id"])
        raise
    if changed is None:  # deactivated in the moment between the check and the change
        _cancel(db, reset["_id"])
        raise deactivated
    db[AUDIT_LOGS].insert_one({"event": "password_reset_completed", "reset_id": reset["_id"], "employee_id": reset["employee_id"],
                               "user_id": reset["user_id"], "created_at": now})
    _tell_employee(db, reset)


def _reopen(db: Database, reset_id: str) -> None:
    """Undo marking a link used after the password could not be changed. If an administrator made a newer link in the
    meantime, that one is the open link (one per account), so this one counts as replaced instead."""
    try:
        db[PASSWORD_RESETS].update_one({"_id": reset_id, "revoked_at": None}, {"$set": {"used_at": None, "open": True}})
    except DuplicateKeyError:
        db[PASSWORD_RESETS].update_one({"_id": reset_id}, {"$set": {"used_at": None, "revoked_at": _now()}, "$unset": {"open": ""}})


def _cancel(db: Database, reset_id: str) -> None:
    """The account can't sign in any more, so the link is closed without changing the password (also when it was
    marked used a moment before the change was refused)."""
    db[PASSWORD_RESETS].update_one({"_id": reset_id, "revoked_at": None},
                                   {"$set": {"used_at": None, "revoked_at": _now(), "revoked_reason": "account_deactivated"},
                                    "$unset": {"open": ""}})
