"""Leave API for HR: requests across the organisation, decisions, cancellations, balances and adjustments, leave types."""

from datetime import date

from fastapi import APIRouter, Query, status

from app.api.deps import AdminUser, HRUser
from app.core.database import MongoDatabase
from app.schemas.leave import (
    LeaveAdjustmentCreate,
    LeaveBalance,
    LeaveCancel,
    LeaveDecision,
    LeaveRequestPage,
    LeaveRequestRead,
    LeaveTypeCreate,
    LeaveTypeRead,
    LeaveTypeUpdate,
)
from app.services import leave as service
from app.services.attendance import today_ist

router = APIRouter()
STATUS_PATTERN = "^(pending|approved|rejected|cancelled)$"


def _this_year() -> int:
    return today_ist().year


@router.get("/types", response_model=list[LeaveTypeRead])
def list_types(db: MongoDatabase, user: HRUser, include_inactive: bool = False) -> list[LeaveTypeRead]:
    return service.list_types(db, include_inactive)


@router.post("/types", response_model=LeaveTypeRead, status_code=status.HTTP_201_CREATED)
def create_type(data: LeaveTypeCreate, db: MongoDatabase, user: AdminUser) -> LeaveTypeRead:
    return service.create_type(db, data, user)


@router.patch("/types/{type_id}", response_model=LeaveTypeRead)
def update_type(type_id: str, data: LeaveTypeUpdate, db: MongoDatabase, user: AdminUser) -> LeaveTypeRead:
    return service.update_type(db, type_id, data, user)


@router.get("/requests", response_model=LeaveRequestPage)
def list_requests(
    db: MongoDatabase,
    user: HRUser,
    status_filter: str | None = Query(default=None, alias="status", pattern=STATUS_PATTERN),
    employee_id: str | None = None,
    department_id: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=25, ge=1, le=100),
) -> LeaveRequestPage:
    return service.list_requests(
        db, user, status_filter=status_filter, employee_id=employee_id, department_id=department_id,
        q=q, start=start, end=end, page=page, page_size=page_size,
    )


@router.post("/requests/{request_id}/decision", response_model=LeaveRequestRead)
def decide(request_id: str, data: LeaveDecision, db: MongoDatabase, user: HRUser) -> LeaveRequestRead:
    return service.decide(db, request_id, data, user)


@router.post("/requests/{request_id}/cancel", response_model=LeaveRequestRead)
def cancel(request_id: str, data: LeaveCancel, db: MongoDatabase, user: HRUser) -> LeaveRequestRead:
    return service.cancel(db, request_id, data, user)


@router.get("/employees/{employee_id}/balances", response_model=list[LeaveBalance])
def employee_balances(
    employee_id: str, db: MongoDatabase, user: HRUser, year: int = Query(default_factory=_this_year, ge=2000, le=2100)
) -> list[LeaveBalance]:
    return service.employee_balances(db, employee_id, year)


@router.post("/employees/{employee_id}/adjustments", response_model=list[LeaveBalance], status_code=status.HTTP_201_CREATED)
def add_adjustment(employee_id: str, data: LeaveAdjustmentCreate, db: MongoDatabase, user: AdminUser) -> list[LeaveBalance]:
    return service.add_adjustment(db, employee_id, data, user)
