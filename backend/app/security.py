from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash

from app.core.config import settings

password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    return password_hash.verify(password, encoded)


def create_access_token(user_id: str, role: str, session_version: int = 0) -> str:
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expiration_minutes)
    return jwt.encode({"sub": user_id, "role": role, "sv": session_version, "exp": expires}, settings.jwt_secret_key, algorithm="HS256")


def session_is_current(payload: dict, user: dict) -> bool:
    """False once the password was reset after this token was issued (the account's ``session_version`` went up)."""
    return payload.get("sv", 0) == user.get("session_version", 0)


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, settings.jwt_secret_key, algorithms=["HS256"])


# HR staff. Recruiters (talent acquisition) work on hiring; HR managers also handle employees' leave (the escalation
# and exception level of the approval chain); administrators configure the system and can do everything.
HR_ROLES = frozenset({"admin", "hr_manager", "recruiter"})
LEAVE_MANAGERS = frozenset({"admin", "hr_manager"})
ROLE_LABELS = {"admin": "Administrator", "hr_manager": "HR manager", "recruiter": "Recruiter", "employee": "Employee"}


def can_manage_leave(user: dict) -> bool:
    """HR managers and administrators: see everyone's leave, act on escalations and override decisions.
    Recruiters are HR staff too but get no leave data (least privilege)."""
    return user.get("role") in LEAVE_MANAGERS


def can_view_sensitive_documents(user: dict) -> bool:
    """Identity and bank documents (Aadhaar, PAN, passport, cheque) are admin-only on the HR side, like salary."""
    return user.get("role") == "admin"


def can_view_compensation(user: dict) -> bool:
    """Salary data is restricted to administrators."""
    return user.get("role") == "admin"
