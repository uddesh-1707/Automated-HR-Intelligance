"""Request and response schemas for employee management (proposal feature 1)."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

EmploymentType = Literal["full_time", "part_time", "contract", "intern"]
EmployeeStatus = Literal["active", "on_notice", "exited"]


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


class DepartmentWrite(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 2:
            raise ValueError("Department name must have at least 2 characters.")
        return value

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        return _clean_optional(value)


class DepartmentRead(BaseModel):
    id: str
    name: str
    description: str | None = None
    active_employee_count: int = 0


class Compensation(BaseModel):
    annual_ctc: float = Field(ge=0, le=1_000_000_000)
    currency: str = Field(default="INR", min_length=3, max_length=3, pattern="^[A-Z]{3}$")


class EmployeeBase(BaseModel):
    full_name: str = Field(min_length=1, max_length=180)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=40)
    department_id: str | None = None
    designation: str | None = Field(default=None, max_length=120)
    manager_id: str | None = None
    employment_type: EmploymentType = "full_time"
    work_location: str | None = Field(default=None, max_length=180)
    date_of_joining: date
    compensation: Compensation | None = None

    @field_validator("full_name")
    @classmethod
    def clean_full_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Full name is required.")
        return value

    @field_validator("phone", "designation", "work_location", "department_id", "manager_id")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        return _clean_optional(value)


class EmployeeCreate(EmployeeBase):
    pass


class EmployeeUpdate(BaseModel):
    """Partial update: only fields that are sent are changed (avoids wiping data a client did not send)."""

    full_name: str | None = Field(default=None, min_length=1, max_length=180)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    department_id: str | None = None
    designation: str | None = Field(default=None, max_length=120)
    manager_id: str | None = None
    employment_type: EmploymentType | None = None
    work_location: str | None = Field(default=None, max_length=180)
    date_of_joining: date | None = None
    status: Literal["active", "on_notice"] | None = None
    compensation: Compensation | None = None

    @field_validator("phone", "designation", "work_location", "department_id", "manager_id")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        return _clean_optional(value)

    @field_validator("full_name")
    @classmethod
    def clean_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        if not value:
            raise ValueError("Full name cannot be empty.")
        return value


class EmployeeExit(BaseModel):
    date_of_exit: date
    reason: str = Field(min_length=3, max_length=1000)


class EmployeeRead(BaseModel):
    id: str
    employee_code: str
    full_name: str
    email: EmailStr
    phone: str | None = None
    department_id: str | None = None
    department_name: str | None = None
    designation: str | None = None
    manager_id: str | None = None
    manager_name: str | None = None
    employment_type: EmploymentType
    work_location: str | None = None
    date_of_joining: date
    status: EmployeeStatus
    date_of_exit: date | None = None
    exit_reason: str | None = None
    compensation: Compensation | None = None
    compensation_visible: bool = False
    direct_report_count: int = 0
    has_account: bool = False  # whether the employee has signed up for self-service
    created_at: datetime
    updated_at: datetime


class EmployeePage(BaseModel):
    items: list[EmployeeRead]
    total: int
    page: int
    page_size: int


class EmployeeHistoryEntry(BaseModel):
    id: str
    field: str
    previous_value: str | None = None
    new_value: str | None = None
    changed_by: str | None = None
    created_at: datetime


class EmployeeSummary(BaseModel):
    total: int
    by_status: dict[str, int]
    by_department: list[dict]
    by_employment_type: dict[str, int]

    @model_validator(mode="after")
    def ensure_statuses(self) -> "EmployeeSummary":
        for key in ("active", "on_notice", "exited"):
            self.by_status.setdefault(key, 0)
        return self


class OwnProfileUpdate(BaseModel):
    """Fields an employee may change on their own record. Everything else is maintained by HR."""

    phone: str | None = Field(default=None, max_length=40)
