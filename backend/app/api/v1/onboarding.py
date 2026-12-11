"""Onboarding checklists: HR (``/onboarding``) and the new joiner and their manager (``/me/onboarding``)."""

from typing import Literal

from fastapi import APIRouter, Query, Response

from app.api.deps import AdminUser, EmployeeUser, HRUser
from app.core.database import MongoDatabase
from app.schemas.onboarding import OnboardingStart, TaskNote, TaskSkip, TemplateWrite
from app.services import onboarding

router = APIRouter()
me_router = APIRouter()


# --- HR ----------------------------------------------------------------------------------------------------------

@router.get("")
def list_onboardings(db: MongoDatabase, user: HRUser, status: Literal["in_progress", "completed"] | None = None,
                     page: int = Query(default=1, ge=1), page_size: int = Query(default=25, ge=1, le=100)) -> dict:
    return onboarding.list_onboardings(db, status, page, page_size)


@router.post("", status_code=201)
def start_onboarding(data: OnboardingStart, db: MongoDatabase, user: HRUser) -> dict:
    started = onboarding.start(db, data.employee_id, user, template_id=data.template_id, joining_date=data.joining_date)
    return onboarding.view(db, started, user)


@router.get("/templates")
def list_templates(db: MongoDatabase, user: HRUser) -> list[dict]:
    return onboarding.list_templates(db)


@router.post("/templates", status_code=201)
def create_template(data: TemplateWrite, db: MongoDatabase, user: AdminUser) -> dict:
    return onboarding.save_template(db, None, data, user)


@router.put("/templates/{template_id}")
def update_template(template_id: str, data: TemplateWrite, db: MongoDatabase, user: AdminUser) -> dict:
    return onboarding.save_template(db, template_id, data, user)


@router.delete("/templates/{template_id}", status_code=204)
def delete_template(template_id: str, db: MongoDatabase, user: AdminUser) -> Response:
    onboarding.delete_template(db, template_id, user)
    return Response(status_code=204)


@router.get("/employee/{employee_id}")
def onboarding_for_employee(employee_id: str, db: MongoDatabase, user: HRUser) -> dict:
    return {"onboarding": onboarding.for_employee(db, employee_id, user)}


@router.get("/{onboarding_id}")
def get_onboarding(onboarding_id: str, db: MongoDatabase, user: HRUser) -> dict:
    return onboarding.get(db, onboarding_id, user)


@router.post("/{onboarding_id}/tasks/{task_id}/complete")
def complete_task(onboarding_id: str, task_id: str, data: TaskNote, db: MongoDatabase, user: HRUser) -> dict:
    return onboarding.complete_task(db, onboarding_id, task_id, user, data.note)


@router.post("/{onboarding_id}/tasks/{task_id}/skip")
def skip_task(onboarding_id: str, task_id: str, data: TaskSkip, db: MongoDatabase, user: HRUser) -> dict:
    return onboarding.skip_task(db, onboarding_id, task_id, data.reason, user)


@router.post("/{onboarding_id}/tasks/{task_id}/reopen")
def reopen_task(onboarding_id: str, task_id: str, db: MongoDatabase, user: HRUser) -> dict:
    return onboarding.reopen_task(db, onboarding_id, task_id, user)


# --- The new joiner and their manager ------------------------------------------------------------------------------

@me_router.get("")
def my_onboarding(db: MongoDatabase, user: EmployeeUser) -> dict:
    return {"onboarding": onboarding.mine(db, user), "team": onboarding.team(db, user)}


@me_router.post("/{onboarding_id}/tasks/{task_id}/complete")
def complete_my_task(onboarding_id: str, task_id: str, data: TaskNote, db: MongoDatabase, user: EmployeeUser) -> dict:
    """Own new-joiner tasks, or a manager's tasks for a direct report; anyone else gets 404 (checked in the service)."""
    return onboarding.complete_task(db, onboarding_id, task_id, user, data.note)
