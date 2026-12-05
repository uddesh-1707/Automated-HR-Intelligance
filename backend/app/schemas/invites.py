"""Invitations for HR (recruiter) accounts. HR signup is invite-only; employee signup is checked against the directory."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr

InviteStatus = Literal["pending", "used", "revoked", "expired"]


class InviteCreate(BaseModel):
    email: EmailStr


class InviteRead(BaseModel):
    id: str
    email: EmailStr
    role: str
    status: InviteStatus
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None


class InviteCreated(InviteRead):
    # Returned once, when the invite is created. Only a hash of the token is stored.
    token: str
    signup_url: str
