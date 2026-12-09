"""Account invitations (HR accounts: recruiter or HR manager; employee self-service accounts) and HR team roles.

An administrator invites a work email for an HR account; HR invites an employee from their directory record. The
person signs up with the one-time link. Only a SHA-256 hash of the token is stored, and claiming is atomic, so one
invite creates at most one account. Both kinds live in the ``hr_invites`` collection, told apart by ``role``.

The link is emailed when email is set up; the person who created the invite always gets it back to copy as well.

Only administrators invite HR accounts and switch them between recruiter and HR manager (``change_role``): the
change is audited, the person is told, and their sessions end so the new rights apply at once.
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

from app.core.config import settings
from app.models import AUDIT_LOGS, EMPLOYEES, HR_INVITES, USERS, new_id
from app.security import ROLE_LABELS
from app.services.email_notifications import EmailDeliveryError, EmailNotConfigured, email_enabled, send_email

logger = logging.getLogger(__name__)

INVITED_ROLE = "recruiter"
HR_INVITE_ROLES = ("recruiter", "hr_manager")
EMPLOYEE_ROLE = "employee"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invite_status(invite: dict, now: datetime | None = None) -> str:
    if invite.get("used_at"):
        return "used"
    if invite.get("revoked_at"):
        return "revoked"
    if _aware(invite["expires_at"]) <= (now or _now()):
        return "expired"
    return "pending"


def invite_read(invite: dict) -> dict:
    return {
        "id": invite["_id"],
        "email": invite["email"],
        "role": invite["role"],
        "employee_id": invite.get("employee_id"),
        "status": invite_status(invite),
        "created_at": invite["created_at"],
        "expires_at": invite["expires_at"],
        "used_at": invite.get("used_at"),
    }


def _signup_url(token: str, email: str, role: str) -> str:
    url = f"{settings.frontend_origin.rstrip('/')}/signup?invite={quote(token)}&email={quote(email)}"
    return url + "&type=employee" if role == EMPLOYEE_ROLE else url


def _email_invite(invite: dict, signup_url: str) -> tuple[bool, str | None]:
    """Send the link. Never raises: the creator can always copy the link instead."""
    if not email_enabled():
        return False, "Email isn't set up, so copy the link and send it yourself."
    expires = _aware(invite["expires_at"]).date().isoformat()
    if invite["role"] == EMPLOYEE_ROLE:
        subject = "Set up your employee self-service account"
        what = "HR has invited you to the employee self-service portal, where you can see your profile, attendance, leave and payslips."
    else:
        subject = "You're invited to join the HR team"
        what = f"An administrator has invited you to create an HR account ({ROLE_LABELS.get(invite['role'], 'HR')})."
    body = (
        f"Hello,\n\n{what}\n\nCreate your account with this link (it works once, until {expires}):\n{signup_url}\n\n"
        "If you weren't expecting this, you can ignore this email.\n"
    )
    try:
        send_email(recipient=invite["email"], subject=subject, body=body,
                   message_id=make_msgid(idstring=f"invite-{invite['_id']}", domain="peopleflow.local"))
    except EmailNotConfigured:
        return False, "Email isn't set up, so copy the link and send it yourself."
    except EmailDeliveryError as exc:
        logger.warning("Invitation email for invite %s was not delivered: %s", invite["_id"], exc)
        return False, "The email couldn't be sent. Copy the link and send it yourself."
    return True, None


def _create(db: Database, email: str, user: dict, role: str, employee_id: str | None = None) -> dict:
    now = _now()
    # Only the newest invite for an email works: revoke any earlier one that is still open.
    db[HR_INVITES].update_many(
        {"email": email, "used_at": None, "revoked_at": None},
        {"$set": {"revoked_at": now, "revoked_by": user["_id"]}},
    )
    token = secrets.token_urlsafe(32)
    invite = {
        "_id": new_id(),
        "email": email,
        "role": role,
        "employee_id": employee_id,
        "token_hash": _hash(token),
        "created_by": user["_id"],
        "created_at": now,
        "expires_at": now + timedelta(days=settings.hr_invite_expiry_days),
        "used_at": None,
        "revoked_at": None,
    }
    db[HR_INVITES].insert_one(invite)
    db[AUDIT_LOGS].insert_one({
        "event": "employee_invite_created" if role == EMPLOYEE_ROLE else "hr_invite_created",
        "invite_id": invite["_id"], "email": email, "employee_id": employee_id, "role": role,
        "actor_id": user["_id"], "created_at": now,
    })
    signup_url = _signup_url(token, email, role)
    emailed, email_error = _email_invite(invite, signup_url)
    return {**invite_read(invite), "token": token, "signup_url": signup_url, "emailed": emailed, "email_error": email_error}


def create_invite(db: Database, email: str, user: dict, role: str = INVITED_ROLE) -> dict:
    """An administrator invites someone to create an HR account: recruiter or HR manager."""
    if role not in HR_INVITE_ROLES:
        raise HTTPException(status_code=422, detail="HR invitations are for recruiters or HR managers.")
    email = email.strip().lower()
    if db[USERS].find_one({"email": email}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    return _create(db, email, user, role)


def create_employee_invite(db: Database, employee_id: str, user: dict) -> dict:
    """HR invites a current employee to set up their self-service account."""
    from app.services.employees import CURRENT_STATUSES  # imported here to keep this module's imports light

    employee = db[EMPLOYEES].find_one({"_id": employee_id}, {"email": 1, "status": 1, "user_id": 1})
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    if employee.get("status") not in CURRENT_STATUSES:
        raise HTTPException(status_code=409, detail="This person has left the company, so they can't be invited.")
    if employee.get("user_id"):
        raise HTTPException(status_code=409, detail="This employee already has an account.")
    email = (employee.get("email") or "").strip().lower()
    if not email:
        raise HTTPException(status_code=422, detail="Add a work email to this employee's record before inviting them.")
    if db[USERS].find_one({"email": email}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    return _create(db, email, user, EMPLOYEE_ROLE, employee_id)


def latest_employee_invite(db: Database, employee_id: str) -> dict | None:
    invite = db[HR_INVITES].find_one({"employee_id": employee_id, "role": EMPLOYEE_ROLE}, sort=[("created_at", -1)])
    return invite_read(invite) if invite else None


def list_invites(db: Database, limit: int = 100) -> list[dict]:
    """HR invitations (recruiters and HR managers), newest first. Employee invitations are on each employee's page."""
    return [invite_read(item) for item in db[HR_INVITES].find({"role": {"$in": list(HR_INVITE_ROLES)}}).sort("created_at", -1).limit(limit)]


def _kind(role: str):
    """Query value for one kind of invite: employee, or any HR role."""
    return role if role == EMPLOYEE_ROLE else {"$in": list(HR_INVITE_ROLES)}


def revoke_invite(db: Database, invite_id: str, user: dict, role: str = INVITED_ROLE) -> dict:
    invite = db[HR_INVITES].find_one({"_id": invite_id, "role": _kind(role)})
    if invite is None:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    if invite_status(invite) != "pending":
        raise HTTPException(status_code=409, detail=f"This invitation is already {invite_status(invite)}.")
    now = _now()
    updated = db[HR_INVITES].find_one_and_update(
        {"_id": invite_id, "used_at": None, "revoked_at": None},
        {"$set": {"revoked_at": now, "revoked_by": user["_id"]}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=409, detail="This invitation was used or revoked a moment ago.")
    db[AUDIT_LOGS].insert_one({
        "event": "employee_invite_revoked" if role == EMPLOYEE_ROLE else "hr_invite_revoked",
        "invite_id": invite_id, "email": invite["email"], "actor_id": user["_id"], "created_at": now,
    })
    return invite_read(updated)


def claim_invite(db: Database, token: str | None, email: str, role: str = INVITED_ROLE) -> dict:
    """Mark the invite used for this email. Raises 403 when there is no valid invite of this kind."""
    if role == EMPLOYEE_ROLE:
        refusal = HTTPException(
            status_code=403,
            detail="This invitation link isn't valid for this email. Ask HR for a new one, or sign up without a link to verify your email.",
        )
    else:
        refusal = HTTPException(
            status_code=403,
            detail="HR accounts need an invitation. Ask an administrator to invite your work email, then use the link they send.",
        )
    if not token:
        raise refusal
    now = _now()
    email = email.strip().lower()
    claimed = db[HR_INVITES].find_one_and_update(
        {
            "token_hash": _hash(token),
            "email": email,
            "role": _kind(role),
            "used_at": None,
            "revoked_at": None,
            "expires_at": {"$gt": now},
        },
        {"$set": {"used_at": now}},
        return_document=ReturnDocument.AFTER,
    )
    if claimed is None:
        invite = db[HR_INVITES].find_one({"token_hash": _hash(token)})
        same_kind = invite is not None and (invite["role"] == EMPLOYEE_ROLE) == (role == EMPLOYEE_ROLE)
        if invite is not None and invite["email"] == email and same_kind:
            who = "HR" if role == EMPLOYEE_ROLE else "an administrator"
            raise HTTPException(status_code=403, detail=f"This invitation is {invite_status(invite, now)}. Ask {who} for a new one.")
        raise refusal
    return claimed


def complete_invite(db: Database, invite_id: str, user_id: str) -> None:
    db[HR_INVITES].update_one({"_id": invite_id}, {"$set": {"used_by": user_id}})


def release_invite(db: Database, invite_id: str) -> None:
    """Undo a claim when the account could not be created, so the link still works."""
    db[HR_INVITES].update_one({"_id": invite_id, "used_by": None}, {"$set": {"used_at": None}})


# --- HR team roles (administrators only) ----------------------------------------------------------

def hr_user_read(user: dict) -> dict:
    return {"id": user["_id"], "email": user["email"], "role": user["role"], "role_label": ROLE_LABELS.get(user["role"], user["role"]),
            "disabled": bool(user.get("disabled")), "created_at": user.get("created_at")}


def list_hr_users(db: Database) -> list[dict]:
    """Every HR-side account (administrators, HR managers, recruiters), administrators first."""
    order = {"admin": 0, "hr_manager": 1, "recruiter": 2}
    users = db[USERS].find({"role": {"$in": list(order)}}, {"email": 1, "role": 1, "disabled": 1, "created_at": 1}).limit(500)
    return sorted((hr_user_read(u) for u in users), key=lambda u: (order[u["role"]], u["email"]))


def change_role(db: Database, user_id: str, role: str, actor: dict, reason: str | None = None) -> dict:
    """Assign or revoke the HR manager role: switch an HR account between recruiter and HR manager.
    Administrator accounts are managed through deployment settings, never here."""
    from app.services import notifications  # imported here: notifications is not needed by invitations

    if role not in HR_INVITE_ROLES:
        raise HTTPException(status_code=422, detail="Choose recruiter or HR manager.")
    target = db[USERS].find_one({"_id": user_id})
    if target is None:
        raise HTTPException(status_code=404, detail="Account not found.")
    if target["_id"] == actor["_id"]:
        raise HTTPException(status_code=409, detail="You can't change your own role.")
    if target["role"] not in HR_INVITE_ROLES:
        raise HTTPException(status_code=409, detail="Only recruiter and HR manager accounts can be switched here.")
    if target.get("disabled"):
        raise HTTPException(status_code=409, detail="This account is disabled.")
    if target["role"] == role:
        return hr_user_read(target)
    updated = db[USERS].find_one_and_update(
        {"_id": user_id, "role": target["role"]},
        # New rights apply at once: older tokens stop working (see security.session_is_current).
        {"$set": {"role": role, "role_changed_at": _now(), "role_changed_by": actor["_id"]}, "$inc": {"session_version": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=409, detail="This account changed a moment ago. Refresh and try again.")
    db[AUDIT_LOGS].insert_one({
        "event": "hr_role_changed", "user_id": actor["_id"], "actor_email": actor.get("email"), "target_user_id": user_id,
        "target_email": target["email"], "before": target["role"], "after": role, "reason": (reason or "").strip() or None,
        "created_at": _now(),
    })
    granted = role == "hr_manager"
    notifications.notify(
        db, [user_id], "role_changed", f"You are now {'an' if granted else 'a'} {ROLE_LABELS[role]}",
        "You can now handle leave escalations and overrides." if granted else "You no longer handle leave. Sign in again to continue.",
        "/",
    )
    return hr_user_read(updated)
