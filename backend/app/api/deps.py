from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from app.core.database import MongoDatabase
from app.models import USERS
from app.security import HR_ROLES, LEAVE_MANAGERS, decode_access_token, session_is_current

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")


def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
    db: MongoDatabase,
) -> dict:
    try:
        payload = decode_access_token(token)
        user_id = payload.get("sub")
    except (jwt.InvalidTokenError, TypeError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired access token")
    user = db[USERS].find_one({"_id": user_id}) if user_id else None
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User session is no longer valid")
    if user.get("disabled"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This account has been deactivated")
    if not session_is_current(payload, user):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your session has ended (your password or access changed). Sign in again.")
    return user


CurrentUser = Annotated[dict, Depends(get_current_user)]


def require_admin(user: CurrentUser) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access required")
    return user


AdminUser = Annotated[dict, Depends(require_admin)]


def require_hr(user: CurrentUser) -> dict:
    if user.get("role") not in HR_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="HR access required")
    return user


HRUser = Annotated[dict, Depends(require_hr)]


def require_leave_manager(user: CurrentUser) -> dict:
    """Everyone's leave: HR managers and administrators only. Recruiters are refused on the server, not just in the UI."""
    if user.get("role") not in LEAVE_MANAGERS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Leave is handled by HR managers and administrators.")
    return user


LeaveManagerUser = Annotated[dict, Depends(require_leave_manager)]


def require_employee(user: CurrentUser) -> dict:
    if user.get("role") != "employee":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Employee self-service access only")
    return user


EmployeeUser = Annotated[dict, Depends(require_employee)]
