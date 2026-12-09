"""Employee management API. HR roles only; salary fields are additionally restricted to administrators."""

from fastapi import APIRouter, Query, status

from app.api.deps import AdminUser, HRUser
from app.core.database import MongoDatabase
from app.schemas.employees import (
    DepartmentRead,
    DepartmentWrite,
    EmployeeCreate,
    EmployeeExit,
    EmployeeHistoryEntry,
    EmployeePage,
    EmployeeRead,
    EmployeeSummary,
    EmployeeUpdate,
)
from app.schemas import PasswordResetCreated, PasswordResetRead
from app.schemas.invites import InviteCreated, InviteRead
from app.services import employees as service
from app.services import invites as invite_service
from app.services import password_resets as reset_service

router = APIRouter()


# Static paths are declared before "/{employee_id}" so they are not captured as an ID.

@router.get("/summary", response_model=EmployeeSummary)
def employee_summary(db: MongoDatabase, user: HRUser) -> EmployeeSummary:
    return service.employee_summary(db)


@router.get("/departments", response_model=list[DepartmentRead])
def list_departments(db: MongoDatabase, user: HRUser) -> list[DepartmentRead]:
    return service.list_departments(db)


@router.post("/departments", response_model=DepartmentRead, status_code=status.HTTP_201_CREATED)
def create_department(data: DepartmentWrite, db: MongoDatabase, user: HRUser) -> DepartmentRead:
    return service.create_department(db, data, user)


@router.patch("/departments/{department_id}", response_model=DepartmentRead)
def update_department(department_id: str, data: DepartmentWrite, db: MongoDatabase, user: HRUser) -> DepartmentRead:
    return service.update_department(db, department_id, data, user)


@router.delete("/departments/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_department(department_id: str, db: MongoDatabase, user: HRUser) -> None:
    service.delete_department(db, department_id, user)


@router.get("", response_model=EmployeePage)
def list_employees(
    db: MongoDatabase,
    user: HRUser,
    q: str | None = Query(default=None, max_length=200),
    department_id: str | None = None,
    status_filter: str = Query(default="current", alias="status", pattern="^(current|all|active|on_notice|exited)$"),
    employment_type: str | None = Query(default=None, pattern="^(full_time|part_time|contract|intern)$"),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=25, ge=1, le=100),
) -> EmployeePage:
    return service.list_employees(
        db, user, q=q, department_id=department_id, status_filter=status_filter,
        employment_type=employment_type, page=page, page_size=page_size,
    )


@router.post("", response_model=EmployeeRead, status_code=status.HTTP_201_CREATED)
def create_employee(data: EmployeeCreate, db: MongoDatabase, user: HRUser) -> EmployeeRead:
    return service.create_employee(db, data, user)


@router.get("/{employee_id}", response_model=EmployeeRead)
def get_employee(employee_id: str, db: MongoDatabase, user: HRUser) -> EmployeeRead:
    return service.get_employee(db, employee_id, user)


@router.patch("/{employee_id}", response_model=EmployeeRead)
def update_employee(employee_id: str, data: EmployeeUpdate, db: MongoDatabase, user: HRUser) -> EmployeeRead:
    return service.update_employee(db, employee_id, data, user)


@router.post("/{employee_id}/exit", response_model=EmployeeRead)
def exit_employee(employee_id: str, data: EmployeeExit, db: MongoDatabase, user: HRUser) -> EmployeeRead:
    return service.exit_employee(db, employee_id, data, user)


@router.get("/{employee_id}/history", response_model=list[EmployeeHistoryEntry])
def employee_history(employee_id: str, db: MongoDatabase, user: HRUser) -> list[EmployeeHistoryEntry]:
    return service.employee_history(db, employee_id, user)


@router.get("/{employee_id}/password-reset", response_model=PasswordResetRead | None)
def latest_password_reset(employee_id: str, db: MongoDatabase, user: AdminUser) -> dict | None:
    """The newest password reset link for this employee's account, if any (never the link itself)."""
    service.get_employee(db, employee_id, user)
    return reset_service.latest_reset(db, employee_id)


@router.post("/{employee_id}/password-reset", response_model=PasswordResetCreated, status_code=status.HTTP_201_CREATED)
def reset_password(employee_id: str, db: MongoDatabase, user: AdminUser) -> dict:
    """A one-time link for the employee to choose a new password (admin only). An earlier open link stops working."""
    return reset_service.create_reset(db, employee_id, user)


@router.get("/{employee_id}/invite", response_model=InviteRead | None)
def latest_invite(employee_id: str, db: MongoDatabase, user: HRUser) -> dict | None:
    """The newest self-service invitation for this employee, if any."""
    service.get_employee(db, employee_id, user)  # 404 when the record doesn't exist
    return invite_service.latest_employee_invite(db, employee_id)


@router.post("/{employee_id}/invite", response_model=InviteCreated, status_code=status.HTTP_201_CREATED)
def invite_employee(employee_id: str, db: MongoDatabase, user: HRUser) -> dict:
    """Send (or re-send) a one-time self-service signup link. An earlier open link stops working."""
    return invite_service.create_employee_invite(db, employee_id, user)
