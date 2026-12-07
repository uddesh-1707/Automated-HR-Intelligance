"""Leave management request/response models. The leave year is the calendar year (January–December)."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

LeaveStatus = Literal["pending", "approved", "rejected", "cancelled"]
HalfDay = Literal["first_half", "second_half"]


def _half_steps(value: float | None) -> float | None:
    if value is not None and round(value * 2) != value * 2:
        raise ValueError("Use whole or half days (for example 1, 1.5 or 2).")
    return value


class LeaveTypeCreate(BaseModel):
    code: str = Field(min_length=2, max_length=6, pattern=r"^[A-Za-z]+$")
    name: str = Field(min_length=2, max_length=80)
    annual_quota: float | None = Field(default=None, ge=0, le=366)  # None = no limit (e.g. leave without pay)
    paid: bool = True
    allow_half_day: bool = True
    counts_all_days: bool = False  # True: weekly offs and holidays inside the range are counted (e.g. maternity)
    active: bool = True

    @field_validator("code")
    @classmethod
    def upper(cls, value: str) -> str:
        return value.upper()

    @field_validator("name")
    @classmethod
    def tidy(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("annual_quota")
    @classmethod
    def quota_steps(cls, value: float | None) -> float | None:
        return _half_steps(value)


class LeaveTypeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)

    @field_validator("name")
    @classmethod
    def tidy(cls, value: str | None) -> str | None:
        return " ".join(value.split()) if value is not None else None

    annual_quota: float | None = Field(default=None, ge=0, le=366)
    paid: bool | None = None
    allow_half_day: bool | None = None
    counts_all_days: bool | None = None
    active: bool | None = None

    @field_validator("annual_quota")
    @classmethod
    def quota_steps(cls, value: float | None) -> float | None:
        return _half_steps(value)


class LeaveTypeRead(BaseModel):
    id: str
    code: str
    name: str
    annual_quota: float | None
    paid: bool
    allow_half_day: bool
    counts_all_days: bool
    active: bool


class LeaveBalance(BaseModel):
    leave_type: LeaveTypeRead
    year: int
    entitled: float | None  # pro-rated yearly quota; None = no limit
    adjustments: float
    used: float  # approved
    pending: float
    available: float | None  # entitled + adjustments - used - pending; None = no limit


class LeaveApply(BaseModel):
    leave_type_id: str
    start_date: date
    end_date: date
    half_day: HalfDay | None = None
    reason: str = Field(min_length=3, max_length=1000)

    @model_validator(mode="after")
    def check_dates(self) -> "LeaveApply":
        if self.end_date < self.start_date:
            raise ValueError("The end date cannot be before the start date.")
        if self.half_day and self.start_date != self.end_date:
            raise ValueError("A half day must start and end on the same date.")
        if self.start_date.year != self.end_date.year:
            raise ValueError("Leave cannot cross into the next year. Apply separately for each year.")
        return self


class LeaveDecision(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def note_for_rejection(self) -> "LeaveDecision":
        if self.decision == "reject" and len((self.note or "").strip()) < 3:
            raise ValueError("Please give a reason when rejecting a leave request.")
        return self


class LeaveCancel(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class LeaveAdjustmentCreate(BaseModel):
    leave_type_id: str
    year: int = Field(ge=2000, le=2100)
    days: float = Field(ge=-366, le=366)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("days")
    @classmethod
    def non_zero_half_steps(cls, value: float) -> float:
        if value == 0:
            raise ValueError("Enter a positive number to add days or a negative number to remove them.")
        return _half_steps(value)


class LeaveEmployeeRef(BaseModel):
    id: str
    employee_code: str
    full_name: str
    department_name: str | None = None
    manager_id: str | None = None


class LeaveRequestRead(BaseModel):
    id: str
    employee: LeaveEmployeeRef
    leave_type: LeaveTypeRead
    start_date: str
    end_date: str
    half_day: HalfDay | None
    days: float
    reason: str
    status: LeaveStatus
    applied_at: datetime
    decided_by: str | None = None  # email
    decided_at: datetime | None = None
    decision_note: str | None = None
    cancelled_by: str | None = None
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None
    can_cancel: bool = False  # for the person viewing it
    can_decide: bool = False  # for the person viewing it: approve or reject


class LeaveRequestPage(BaseModel):
    items: list[LeaveRequestRead]
    total: int
    page: int
    page_size: int
    counts: dict[str, int]


class WorkingDaysQuote(BaseModel):
    days: float
    skipped: list[str]  # human-readable notes about weekly offs and holidays that were not counted
