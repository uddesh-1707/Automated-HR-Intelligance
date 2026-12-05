"""HR account invitations.

An administrator invites a work email; the person signs up with the one-time link. Only a SHA-256 hash of the
token is stored. Claiming is atomic, so one invite creates at most one account.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.database import Database

from app.core.config import settings
from app.models import AUDIT_LOGS, HR_INVITES, USERS, new_id

INVITED_ROLE = "recruiter"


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
        "status": invite_status(invite),
        "created_at": invite["created_at"],
        "expires_at": invite["expires_at"],
        "used_at": invite.get("used_at"),
    }


def create_invite(db: Database, email: str, user: dict) -> dict:
    email = email.strip().lower()
    if db[USERS].find_one({"email": email}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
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
        "role": INVITED_ROLE,
        "token_hash": _hash(token),
        "created_by": user["_id"],
        "created_at": now,
        "expires_at": now + timedelta(days=settings.hr_invite_expiry_days),
        "used_at": None,
        "revoked_at": None,
    }
    db[HR_INVITES].insert_one(invite)
    db[AUDIT_LOGS].insert_one({
        "event": "hr_invite_created", "invite_id": invite["_id"], "email": email,
        "actor_id": user["_id"], "created_at": now,
    })
    signup_url = f"{settings.frontend_origin.rstrip('/')}/signup?invite={quote(token)}&email={quote(email)}"
    return {**invite_read(invite), "token": token, "signup_url": signup_url}


def list_invites(db: Database, limit: int = 100) -> list[dict]:
    return [invite_read(item) for item in db[HR_INVITES].find({}).sort("created_at", -1).limit(limit)]


def revoke_invite(db: Database, invite_id: str, user: dict) -> dict:
    invite = db[HR_INVITES].find_one({"_id": invite_id})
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
        "event": "hr_invite_revoked", "invite_id": invite_id, "email": invite["email"],
        "actor_id": user["_id"], "created_at": now,
    })
    return invite_read(updated)


def claim_invite(db: Database, token: str | None, email: str) -> dict:
    """Mark the invite used for this email. Raises 403 when there is no valid invite."""
    refusal = HTTPException(
        status_code=403,
        detail="HR accounts need an invitation. Ask an administrator to invite your work email, then use the link they send.",
    )
    if not token:
        raise refusal
    now = _now()
    claimed = db[HR_INVITES].find_one_and_update(
        {
            "token_hash": _hash(token),
            "email": email.strip().lower(),
            "used_at": None,
            "revoked_at": None,
            "expires_at": {"$gt": now},
        },
        {"$set": {"used_at": now}},
        return_document=ReturnDocument.AFTER,
    )
    if claimed is None:
        invite = db[HR_INVITES].find_one({"token_hash": _hash(token)})
        if invite is not None and invite["email"] == email.strip().lower():
            raise HTTPException(status_code=403, detail=f"This invitation is {invite_status(invite, now)}. Ask an administrator for a new one.")
        raise refusal
    return claimed


def complete_invite(db: Database, invite_id: str, user_id: str) -> None:
    db[HR_INVITES].update_one({"_id": invite_id}, {"$set": {"used_by": user_id}})


def release_invite(db: Database, invite_id: str) -> None:
    """Undo a claim when the account could not be created, so the link still works."""
    db[HR_INVITES].update_one({"_id": invite_id, "used_by": None}, {"$set": {"used_at": None}})
