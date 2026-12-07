"""Account invitations: HR (recruiter) accounts from an administrator, employee accounts from HR."""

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
    employee_id: str | None = None  # set on employee invitations
    status: InviteStatus
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None


class InviteCreated(InviteRead):
    # Returned once, when the invite is created. Only a hash of the token is stored.
    token: str
    signup_url: str
    emailed: bool = False  # whether the link was emailed; it is always returned so it can be copied
    email_error: str | None = None
