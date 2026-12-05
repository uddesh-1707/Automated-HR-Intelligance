"""Attendance API for HR: daily register, monthly loss-of-pay summary, per-employee calendar, corrections, holidays, rules."""

from datetime import date

from fastapi import APIRouter, Query, status

from app.api.deps import AdminUser, HRUser
from app.core.database import MongoDatabase
from app.schemas.attendance import (
    AttendanceCorrection,
    AttendanceSettings,
    AttendanceSettingsUpdate,
    DailyRegister,
    EmployeeMonth,
    HolidayCreate,
    HolidayRead,
    MonthlyPage,
)
from app.services import attendance as service

router = APIRouter()
MONTH = Query(default=None, pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$", description="YYYY-MM; defaults to the current month (IST)")
DAY_STATUSES = "^(present|half_day|absent|checked_in|incomplete|not_checked_in|weekly_off|holiday|on_leave|half_day_leave|late)$"


@router.get("/settings", response_model=AttendanceSettings)
def get_settings(db: MongoDatabase, user: HRUser) -> AttendanceSettings:
    return service.get_settings(db)


@router.patch("/settings", response_model=AttendanceSettings)
def update_settings(data: AttendanceSettingsUpdate, db: MongoDatabase, user: AdminUser) -> AttendanceSettings:
    return service.update_settings(db, data, user)


@router.get("/holidays", response_model=list[HolidayRead])
def list_holidays(db: MongoDatabase, user: HRUser, year: int = Query(default_factory=lambda: service.today_ist().year, ge=2000, le=2100)) -> list[HolidayRead]:
    return service.list_holidays(db, year)


@router.post("/holidays", response_model=HolidayRead, status_code=status.HTTP_201_CREATED)
def create_holiday(data: HolidayCreate, db: MongoDatabase, user: HRUser) -> HolidayRead:
    return service.create_holiday(db, data, user)


@router.delete("/holidays/{holiday_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_holiday(holiday_id: str, db: MongoDatabase, user: HRUser) -> None:
    service.delete_holiday(db, holiday_id, user)


@router.get("/daily", response_model=DailyRegister)
def daily_register(
    db: MongoDatabase,
    user: HRUser,
    day: date | None = Query(default=None, alias="date"),
    department_id: str | None = None,
    status_filter: str | None = Query(default=None, alias="status", pattern=DAY_STATUSES),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=50, ge=1, le=100),
) -> DailyRegister:
    return service.daily_register(db, day=day, department_id=department_id, status_filter=status_filter, page=page, page_size=page_size)


@router.get("/monthly", response_model=MonthlyPage)
def monthly_summary(
    db: MongoDatabase,
    user: HRUser,
    month: str | None = MONTH,
    department_id: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=50, ge=1, le=100),
) -> MonthlyPage:
    return service.monthly_summary(db, month=month, department_id=department_id, q=q, page=page, page_size=page_size)


@router.get("/employees/{employee_id}", response_model=EmployeeMonth)
def employee_month(employee_id: str, db: MongoDatabase, user: HRUser, month: str | None = MONTH) -> EmployeeMonth:
    return service.employee_month_by_id(db, employee_id, month)


@router.put("/employees/{employee_id}/days/{day}", response_model=EmployeeMonth)
def correct_day(employee_id: str, day: date, data: AttendanceCorrection, db: MongoDatabase, user: HRUser) -> EmployeeMonth:
    return service.correct_day(db, employee_id, day, data, user)
