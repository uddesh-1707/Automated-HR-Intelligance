from datetime import datetime, timezone
import logging

from fastapi import APIRouter, HTTPException, status
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.api.deps import AdminUser, CurrentUser
from app.core.database import MongoDatabase
from app.models import AUDIT_LOGS, EMPLOYEES, USERS, new_id
from app.services import employees as employee_service
from app.services import employee_accounts as account_service
from app.services import invites as invite_service
from app.services import password_resets as reset_service
from app.schemas import LoginRequest, MessageRead, PasswordResetCheck, PasswordResetConfirm, PasswordResetToken, SelfSignupConfirm, SelfSignupStart, SignupRequest, TokenRead, UserRead
from app.schemas.invites import HrUserRead, InviteCreate, InviteCreated, InviteRead, RoleChange
from app.security import create_access_token, hash_password, verify_password

router = APIRouter()
logger = logging.getLogger(__name__)


def user_read(user: dict) -> UserRead:
    return UserRead(id=user["_id"], email=user["email"], role=user["role"], employee_id=user.get("employee_id"))


@router.post("/login", response_model=TokenRead)
def login(data: LoginRequest, db: MongoDatabase) -> TokenRead:
    user = db[USERS].find_one({"email": data.email.lower()})
    if user is None or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect email or password")
    if user.get("disabled"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account has been deactivated. Please contact HR.")
    return TokenRead(access_token=create_access_token(user["_id"], user["role"], user.get("session_version", 0)), user=user_read(user))


@router.post("/signup", response_model=TokenRead, status_code=status.HTTP_201_CREATED)
def signup(data: SignupRequest, db: MongoDatabase) -> TokenRead:
    """Create an account from an invitation link. Employees without a link use /signup/verify-email."""
    email = data.email.lower()
    if data.account_type == "employee":
        return _employee_signup_with_invite(db, email, data)
    # HR accounts are invite-only: an administrator must have invited this exact email.
    invite = invite_service.claim_invite(db, data.invite_token, email)
    user = {
        "_id": new_id(),
        "email": email,
        "password_hash": hash_password(data.password),
        "role": invite["role"],
        "created_at": datetime.now(timezone.utc),
    }
    try:
        db[USERS].insert_one(user)
    except DuplicateKeyError:
        invite_service.release_invite(db, invite["_id"])
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists")
    except PyMongoError:
        invite_service.release_invite(db, invite["_id"])
        logger.exception("Unable to create %s account", user["role"])
        raise
    invite_service.complete_invite(db, invite["_id"], user["_id"])
    return TokenRead(access_token=create_access_token(user["_id"], user["role"], user.get("session_version", 0)), user=user_read(user))


def _employee_signup_with_invite(db, email: str, data: SignupRequest) -> TokenRead:
    if not data.invite_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Use the invitation link HR sent you, or verify your work email to sign up.",
        )
    invite = invite_service.claim_invite(db, data.invite_token, email, role=invite_service.EMPLOYEE_ROLE)
    employee = db[EMPLOYEES].find_one({"_id": invite.get("employee_id")}, {"email": 1, "status": 1, "user_id": 1})
    # Re-check: the record may have changed since HR sent the link.
    if (
        employee is None
        or employee.get("status") not in employee_service.CURRENT_STATUSES
        or (employee.get("email") or "").strip().lower() != email
    ):
        invite_service.release_invite(db, invite["_id"])
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Your employee record changed after this invitation was sent. Ask HR for a new one.")
    try:
        user = account_service.create_employee_account(db, employee["_id"], email, hash_password(data.password))
    except (HTTPException, PyMongoError):
        invite_service.release_invite(db, invite["_id"])
        raise
    invite_service.complete_invite(db, invite["_id"], user["_id"])
    db[AUDIT_LOGS].insert_one({
        "event": "employee_account_created", "method": "invitation", "employee_id": employee["_id"],
        "user_id": user["_id"], "invite_id": invite["_id"], "created_at": datetime.now(timezone.utc),
    })
    return TokenRead(access_token=create_access_token(user["_id"], user["role"], user.get("session_version", 0)), user=user_read(user))


@router.post("/signup/verify-email", response_model=MessageRead, status_code=status.HTTP_202_ACCEPTED)
def start_employee_signup(data: SelfSignupStart, db: MongoDatabase) -> MessageRead:
    """Employees without an invitation: email a link to the work address. The reply is the same for every email."""
    return MessageRead(message=account_service.start_self_signup(db, data.email, data.password))


@router.post("/signup/verify-email/confirm", response_model=TokenRead, status_code=status.HTTP_201_CREATED)
def confirm_employee_signup(data: SelfSignupConfirm, db: MongoDatabase) -> TokenRead:
    user = account_service.finish_self_signup(db, data.token)
    return TokenRead(access_token=create_access_token(user["_id"], user["role"], user.get("session_version", 0)), user=user_read(user))


@router.post("/password-reset/check", response_model=PasswordResetCheck)
def check_password_reset(data: PasswordResetToken, db: MongoDatabase) -> dict:
    """Which account a reset link is for. Doesn't use the link up (email scanners may open it). The token is sent in
    the body, not the URL, so it stays out of access logs."""
    return reset_service.check_reset(db, data.token)


@router.post("/password-reset", response_model=MessageRead)
def complete_password_reset(data: PasswordResetConfirm, db: MongoDatabase) -> MessageRead:
    """Set a new password with a one-time link from an administrator. Signs the account out everywhere."""
    reset_service.complete_reset(db, data.token, data.password)
    return MessageRead(message="Your password has been changed. Sign in with the new password.")


@router.get("/me", response_model=UserRead)
def me(user: CurrentUser) -> UserRead:
    return user_read(user)


# Static routes, admin only. HR (recruiter) accounts can only be created from one of these invitations.
@router.post("/invites", response_model=InviteCreated, status_code=status.HTTP_201_CREATED)
def create_invite(data: InviteCreate, db: MongoDatabase, user: AdminUser) -> dict:
    return invite_service.create_invite(db, data.email, user, data.role)


@router.get("/invites", response_model=list[InviteRead])
def list_invites(db: MongoDatabase, user: AdminUser) -> list[dict]:
    return invite_service.list_invites(db)


@router.get("/hr-users", response_model=list[HrUserRead])
def list_hr_users(db: MongoDatabase, user: AdminUser) -> list[dict]:
    return invite_service.list_hr_users(db)


@router.patch("/users/{user_id}/role", response_model=HrUserRead)
def change_role(user_id: str, data: RoleChange, db: MongoDatabase, user: AdminUser) -> dict:
    """Assign or revoke the HR manager role (administrators only)."""
    return invite_service.change_role(db, user_id, data.role, user, data.reason)


@router.post("/invites/{invite_id}/revoke", response_model=InviteRead)
def revoke_invite(invite_id: str, db: MongoDatabase, user: AdminUser) -> dict:
    return invite_service.revoke_invite(db, invite_id, user)
