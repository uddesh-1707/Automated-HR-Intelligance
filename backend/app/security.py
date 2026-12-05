from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash

from app.core.config import settings

password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    return password_hash.verify(password, encoded)


def create_access_token(user_id: str, role: str) -> str:
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expiration_minutes)
    return jwt.encode({"sub": user_id, "role": role, "exp": expires}, settings.jwt_secret_key, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, settings.jwt_secret_key, algorithms=["HS256"])


def can_view_sensitive_documents(user: dict) -> bool:
    """Identity and bank documents (Aadhaar, PAN, passport, cheque) are admin-only on the HR side, like salary."""
    return user.get("role") == "admin"


def can_view_compensation(user: dict) -> bool:
    """Salary data is restricted to administrators."""
    return user.get("role") == "admin"
