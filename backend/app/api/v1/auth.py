from datetime import datetime, timezone
import logging

from fastapi import APIRouter, HTTPException, status
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.api.deps import AdminUser, CurrentUser
from app.core.database import MongoDatabase
from app.models import USERS, new_id
from app.services import employees as employee_service
from app.services import invites as invite_service
from app.schemas import LoginRequest, SignupRequest, TokenRead, UserRead
from app.schemas.invites import InviteCreate, InviteCreated, InviteRead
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
    return TokenRead(access_token=create_access_token(user["_id"], user["role"]), user=user_read(user))


@router.post("/signup", response_model=TokenRead, status_code=status.HTTP_201_CREATED)
def signup(data: SignupRequest, db: MongoDatabase) -> TokenRead:
    email = data.email.lower()
    employee = employee_service.find_signup_employee(db, email) if data.account_type == "employee" else None
    # HR accounts are invite-only: an administrator must have invited this exact email.
    invite = invite_service.claim_invite(db, data.invite_token, email) if employee is None else None
    user = {
        "_id": new_id(),
        "email": email,
        "password_hash": hash_password(data.password),
        "role": "employee" if employee else invite["role"],
        "created_at": datetime.now(timezone.utc),
    }
    if employee:
        user["employee_id"] = employee["_id"]
    try:
        db[USERS].insert_one(user)
    except DuplicateKeyError:
        if invite:
            invite_service.release_invite(db, invite["_id"])
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists")
    except PyMongoError:
        if invite:
            invite_service.release_invite(db, invite["_id"])
        logger.exception("Unable to create %s account", user["role"])
        raise
    if invite:
        invite_service.complete_invite(db, invite["_id"], user["_id"])
    if employee:
        try:
            linked = employee_service.link_employee_account(db, employee["_id"], user["_id"])
        except PyMongoError:
            db[USERS].delete_one({"_id": user["_id"]})  # don't leave a half-linked account that blocks a retry
            logger.exception("Unable to link the new account to employee %s", employee["_id"])
            raise
    if employee and not linked:
        db[USERS].delete_one({"_id": user["_id"]})  # another signup claimed this record a moment earlier
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account already exists for this employee. Please sign in.")
    return TokenRead(access_token=create_access_token(user["_id"], user["role"]), user=user_read(user))


@router.get("/me", response_model=UserRead)
def me(user: CurrentUser) -> UserRead:
    return user_read(user)


# Static routes, admin only. HR (recruiter) accounts can only be created from one of these invitations.
@router.post("/invites", response_model=InviteCreated, status_code=status.HTTP_201_CREATED)
def create_invite(data: InviteCreate, db: MongoDatabase, user: AdminUser) -> dict:
    return invite_service.create_invite(db, data.email, user)


@router.get("/invites", response_model=list[InviteRead])
def list_invites(db: MongoDatabase, user: AdminUser) -> list[dict]:
    return invite_service.list_invites(db)


@router.post("/invites/{invite_id}/revoke", response_model=InviteRead)
def revoke_invite(invite_id: str, db: MongoDatabase, user: AdminUser) -> dict:
    return invite_service.revoke_invite(db, invite_id, user)
