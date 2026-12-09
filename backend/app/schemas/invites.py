"""Account invitations (HR accounts from an administrator, employee accounts from HR) and HR team roles."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

InviteStatus = Literal["pending", "used", "revoked", "expired"]


HrRole = Literal["recruiter", "hr_manager"]


class InviteCreate(BaseModel):
    email: EmailStr
    role: HrRole = "recruiter"


class RoleChange(BaseModel):
    role: HrRole
    reason: str | None = Field(default=None, max_length=300)


class HrUserRead(BaseModel):
    id: str
    email: str
    role: str
    role_label: str
    disabled: bool = False
    created_at: datetime | None = None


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
