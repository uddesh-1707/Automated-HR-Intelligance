"""Leave API for HR managers and administrators: requests across the organisation, decisions and overrides, cancellations,
balances and adjustments, leave types and their approval chains, escalation settings, delegations. Recruiters have no
access (least privilege: leave data is not recruitment data)."""

from datetime import date

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import AdminUser, LeaveManagerUser
from app.core.database import MongoDatabase
from app.schemas.leave import (
    LeaveAdjustmentCreate,
    LeaveBalance,
    LeaveCancel,
    LeaveDecision,
    LeaveDelegationCreate,
    LeaveDelegationRead,
    LeaveRequestPage,
    LeaveRequestRead,
    LeaveSettings,
    LeaveTypeCreate,
    LeaveTypeRead,
    LeaveTypeUpdate,
)
from app.services import leave as service
from app.services import leave_approvals
from app.services.attendance import today_ist

router = APIRouter()
STATUS_PATTERN = "^(pending|approved|rejected|cancelled)$"


def _this_year() -> int:
    return today_ist().year


@router.get("/types", response_model=list[LeaveTypeRead])
def list_types(db: MongoDatabase, user: LeaveManagerUser, include_inactive: bool = False) -> list[LeaveTypeRead]:
    return service.list_types(db, include_inactive)


@router.post("/types", response_model=LeaveTypeRead, status_code=status.HTTP_201_CREATED)
def create_type(data: LeaveTypeCreate, db: MongoDatabase, user: AdminUser) -> LeaveTypeRead:
    return service.create_type(db, data, user)


@router.patch("/types/{type_id}", response_model=LeaveTypeRead)
def update_type(type_id: str, data: LeaveTypeUpdate, db: MongoDatabase, user: AdminUser) -> LeaveTypeRead:
    return service.update_type(db, type_id, data, user)


@router.get("/settings", response_model=LeaveSettings)
def get_settings(db: MongoDatabase, user: LeaveManagerUser) -> LeaveSettings:
    return LeaveSettings(**leave_approvals.get_settings(db))


@router.patch("/settings", response_model=LeaveSettings)
def update_settings(data: LeaveSettings, db: MongoDatabase, user: AdminUser) -> LeaveSettings:
    return LeaveSettings(**leave_approvals.update_settings(db, data.escalation_days, user))


@router.get("/delegations", response_model=list[LeaveDelegationRead])
def list_delegations(db: MongoDatabase, user: LeaveManagerUser) -> list[dict]:
    return leave_approvals.list_delegations(db, today_ist().isoformat())


@router.post("/delegations", response_model=LeaveDelegationRead, status_code=status.HTTP_201_CREATED)
def create_delegation(data: LeaveDelegationCreate, db: MongoDatabase, user: LeaveManagerUser) -> dict:
    if not data.delegator_employee_id:
        raise HTTPException(status_code=422, detail="Choose whose approvals are handed over.")
    return leave_approvals.create_delegation(db, user, data.delegator_employee_id, data.delegate_employee_id,
                                             data.start_date, data.end_date, data.note, today_ist())


@router.post("/delegations/{delegation_id}/revoke", response_model=LeaveDelegationRead)
def revoke_delegation(delegation_id: str, db: MongoDatabase, user: LeaveManagerUser) -> dict:
    return leave_approvals.revoke_delegation(db, user, delegation_id, today_ist().isoformat())


@router.get("/requests", response_model=LeaveRequestPage)
def list_requests(
    db: MongoDatabase,
    user: LeaveManagerUser,
    status_filter: str | None = Query(default=None, alias="status", pattern=STATUS_PATTERN),
    employee_id: str | None = None,
    department_id: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=25, ge=1, le=100),
    waiting_for_hr: bool = False,
) -> LeaveRequestPage:
    return service.list_requests(
        db, user, status_filter=status_filter, employee_id=employee_id, department_id=department_id,
        q=q, start=start, end=end, page=page, page_size=page_size, waiting_for_hr=waiting_for_hr,
    )


@router.post("/requests/{request_id}/decision", response_model=LeaveRequestRead)
def decide(request_id: str, data: LeaveDecision, db: MongoDatabase, user: LeaveManagerUser) -> LeaveRequestRead:
    return service.decide(db, request_id, data, user)


@router.post("/requests/{request_id}/cancel", response_model=LeaveRequestRead)
def cancel(request_id: str, data: LeaveCancel, db: MongoDatabase, user: LeaveManagerUser) -> LeaveRequestRead:
    return service.cancel(db, request_id, data, user)


@router.get("/employees/{employee_id}/balances", response_model=list[LeaveBalance])
def employee_balances(
    employee_id: str, db: MongoDatabase, user: LeaveManagerUser, year: int = Query(default_factory=_this_year, ge=2000, le=2100)
) -> list[LeaveBalance]:
    return service.employee_balances(db, employee_id, year)


@router.post("/employees/{employee_id}/adjustments", response_model=list[LeaveBalance], status_code=status.HTTP_201_CREATED)
def add_adjustment(employee_id: str, data: LeaveAdjustmentCreate, db: MongoDatabase, user: AdminUser) -> list[LeaveBalance]:
    return service.add_adjustment(db, employee_id, data, user)
