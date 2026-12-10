"""Hiring an accepted candidate and their onboarding checklist (recruitment pipeline milestone 3)."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.employees import EmploymentType

TaskOwner = Literal["hr", "it", "manager", "new_joiner"]


class HireRequest(BaseModel):
    """What HR may adjust when confirming a hire; everything else comes from the candidate and the accepted offer."""
    model_config = ConfigDict(extra="forbid")

    department_id: str | None = Field(default=None, max_length=64)
    manager_id: str | None = Field(default=None, max_length=64)
    designation: str | None = Field(default=None, max_length=120)
    employment_type: EmploymentType | None = None
    work_location: str | None = Field(default=None, max_length=180)
    template_id: str | None = Field(default=None, max_length=64)
    invite: bool = True  # email the new joiner a link to set up their self-service account


class TemplateTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str | None = Field(default=None, max_length=64)  # kept when editing; new tasks get one
    title: str = Field(min_length=2, max_length=160)
    owner: TaskOwner
    due_days: int = Field(default=0, ge=-60, le=180)  # days from the joining date (negative: before joining)
    document_type: str | None = Field(default=None, max_length=40)  # the new joiner uploads it; done when HR verifies
    description: str | None = Field(default=None, max_length=500)
    kind: Literal["task", "account"] = "task"  # "account": done by itself when the new joiner has signed up

    @field_validator("title", "description")
    @classmethod
    def clean(cls, value: str | None) -> str | None:
        return (" ".join(value.split()) or None) if value is not None else None


class TemplateWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=120)
    department_id: str | None = Field(default=None, max_length=64)  # None: the default checklist
    tasks: list[TemplateTask] = Field(min_length=1, max_length=60)


class TaskNote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = Field(default=None, max_length=500)


class TaskSkip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=500)


class OnboardingStart(BaseModel):
    """Start onboarding for someone added to the directory directly (not through an offer)."""
    model_config = ConfigDict(extra="forbid")
    employee_id: str = Field(min_length=1, max_length=64)
    template_id: str | None = Field(default=None, max_length=64)
    joining_date: date | None = None
