"""Attendance request/response models. Times shown to people are India Standard Time (IST, UTC+05:30)."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"  # 24-hour HH:MM

# present / half_day / absent come from worked hours (or an HR correction). The others describe days without a full record:
# checked_in = today, not checked out yet; incomplete = a past day with no check-out (HR should correct it);
# not_checked_in = today, nothing yet; upcoming = a future day; not_employed = before joining or after exit.
DayStatus = Literal[
    "present", "half_day", "absent", "checked_in", "incomplete", "not_checked_in",
    "weekly_off", "holiday", "upcoming", "not_employed", "on_leave", "half_day_leave", "relieved",
]


class AttendanceSettings(BaseModel):
    work_start: str = Field(default="09:30", pattern=TIME_PATTERN)
    grace_minutes: int = Field(default=0, ge=0, le=120)
    full_day_minutes: int = Field(default=480, ge=60, le=1440)
    half_day_minutes: int = Field(default=240, ge=30, le=1440)
    working_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])  # Monday = 0 … Sunday = 6
    timezone_label: str = "IST (UTC+05:30)"

    @field_validator("working_days")
    @classmethod
    def valid_days(cls, value: list[int]) -> list[int]:
        days = sorted(set(value))
        if not days or any(day < 0 or day > 6 for day in days):
            raise ValueError("Choose at least one working day (0 = Monday … 6 = Sunday).")
        return days

    @model_validator(mode="after")
    def half_below_full(self) -> "AttendanceSettings":
        if self.half_day_minutes >= self.full_day_minutes:
            raise ValueError("Half-day hours must be less than full-day hours.")
        return self


class AttendanceSettingsUpdate(BaseModel):
    work_start: str | None = Field(default=None, pattern=TIME_PATTERN)
    grace_minutes: int | None = Field(default=None, ge=0, le=120)
    full_day_minutes: int | None = Field(default=None, ge=60, le=1440)
    half_day_minutes: int | None = Field(default=None, ge=30, le=1440)
    working_days: list[int] | None = None


class HolidayCreate(BaseModel):
    date: date
    name: str = Field(min_length=2, max_length=120)

    @field_validator("name")
    @classmethod
    def tidy(cls, value: str) -> str:
        return " ".join(value.split())


class HolidayRead(BaseModel):
    id: str
    date: str
    name: str


class AttendanceDay(BaseModel):
    date: str
    weekday: int
    status: DayStatus
    is_late: bool = False
    check_in: datetime | None = None
    check_out: datetime | None = None
    check_in_time: str | None = None  # HH:MM in IST
    check_out_time: str | None = None
    work_minutes: int | None = None
    holiday_name: str | None = None
    corrected: bool = False
    correction_reason: str | None = None
    leave_code: str | None = None  # approved leave on this day, e.g. "CL"
    leave_name: str | None = None
    leave_paid: bool | None = None
    leave_portion: float = 0.0  # 1 = full day, 0.5 = half day
    lop: float = 0.0  # loss of pay this day contributes: 0, 0.5 or 1


class MonthSummary(BaseModel):
    month: str
    employed_days: int  # calendar days in the month the person was employed
    working_days: int
    present: int
    half_day: int
    absent: int
    incomplete: int
    late: int
    holidays: int
    weekly_offs: int
    paid_leave_days: float = 0.0
    unpaid_leave_days: float = 0.0
    lop_days: float  # loss of pay: absent + half of each half day + unpaid leave
    paid_days: float  # employed_days - lop_days (future days in the current month count as paid until they happen)


class EmployeeRef(BaseModel):
    id: str
    employee_code: str
    full_name: str
    department_name: str | None = None
    designation: str | None = None


class EmployeeMonth(BaseModel):
    employee: EmployeeRef
    summary: MonthSummary
    days: list[AttendanceDay]


class MonthlyRow(BaseModel):
    employee: EmployeeRef
    summary: MonthSummary


class MonthlyPage(BaseModel):
    month: str
    items: list[MonthlyRow]
    total: int
    page: int
    page_size: int


class DailyRow(BaseModel):
    employee: EmployeeRef
    day: AttendanceDay


class DailyRegister(BaseModel):
    date: str
    is_working_day: bool
    holiday_name: str | None
    counts: dict[str, int]
    items: list[DailyRow]
    total: int
    page: int
    page_size: int


class TodayAttendance(BaseModel):
    date: str
    server_time: str  # HH:MM IST
    is_working_day: bool
    holiday_name: str | None
    work_start: str
    day: AttendanceDay
    can_check_in: bool
    can_check_out: bool


class AttendanceCorrection(BaseModel):
    """HR fix for one day. Give times (IST, HH:MM), or a status, or both. A reason is always required."""

    check_in: str | None = Field(default=None, pattern=TIME_PATTERN)
    check_out: str | None = Field(default=None, pattern=TIME_PATTERN)
    status: Literal["present", "half_day", "absent"] | None = None
    reason: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def consistent(self) -> "AttendanceCorrection":
        if self.check_in is None and self.check_out is None and self.status is None:
            raise ValueError("Enter check-in/check-out times or choose a status.")
        if self.check_out and not self.check_in:
            raise ValueError("A check-out time needs a check-in time.")
        if self.check_in and self.check_out and self.check_out <= self.check_in:
            raise ValueError("Check-out must be later than check-in on the same day.")
        return self
