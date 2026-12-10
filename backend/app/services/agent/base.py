"""The tool contract shared by every specialist's tools (``tools.py``, ``recruitment_tools.py``)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel
from pymongo.database import Database

from app.security import HR_ROLES, LEAVE_MANAGERS

EMPLOYEE = frozenset({"employee"})
HR = HR_ROLES
EVERYONE = HR_ROLES | EMPLOYEE
LEAVE_HR = LEAVE_MANAGERS  # everyone's leave: HR managers and administrators, never recruiters (least privilege)
# Who may decide: managers (employees) for their own approval step, HR managers and administrators (escalations,
# overrides). Whether this person may decide this request is checked by the leave service.
LEAVE_DECIDERS = frozenset({"admin", "hr_manager", "employee"})

Domain = Literal["leave", "attendance", "people", "documents", "payroll", "notifications", "recruitment", "onboarding"]


@dataclass(frozen=True)
class Tool:
    name: str
    domain: Domain
    description: str
    roles: frozenset[str]
    kind: Literal["read", "write"]
    args: type[BaseModel]
    handler: Callable[[Database, dict, Any], Any]
    # Write tools: a one-line description of exactly what will happen, shown before the person confirms.
    summarize: Callable[[Database, dict, Any], str] | None = None
    # Write tools: turn hints (a job title) into stable ids before the proposal is stored, so Confirm acts on what was shown.
    prepare: Callable[[Database, dict, Any], Any] | None = None
    # Write tools: a problem when the person's own message doesn't ask for this change (the model's words don't count).
    guard: Callable[[Any, str], str | None] | None = None
    # Read tools that act on the person's own words (interview scheduling): their message replaces the model's text, and
    # the tool runs at most once per reply.
    uses_message: bool = False
    # Write tools whose proposal the person may change before confirming (a job draft): (db, user, before, after) ->
    # the args to store. Only tools with this hook are editable; the guard and prepare do not run again on an edit.
    edit: Callable[[Database, dict, Any, Any], Any] | None = None
    # Write tools that ask other specialists before the proposal is stored (interview rounds: People for interviewers,
    # Time for leave): (turn, args) -> args. Runs after the guard, before ``prepare``; see agent/collaboration.py.
    collaborate: Callable[[Any, Any], Any] | None = None
    # Tools for everyone that act on the person's own employee record when they are an employee (their onboarding):
    # an employee account not linked to a record doesn't get them, like the employee-only tools.
    self_service: bool = False

    @property
    def editable(self) -> bool:
        return self.edit is not None

    def allowed(self, user: dict) -> bool:
        if user.get("role") not in self.roles:
            return False
        # Self-service tools need the account to be linked to an employee record.
        if user.get("role") in EMPLOYEE and self.self_service and not user.get("employee_id"):
            return False
        return not (self.roles <= EMPLOYEE and not user.get("employee_id"))

    def schema(self) -> dict:
        """OpenAI-style function definition (the canonical format of services.llm)."""
        parameters = self.args.model_json_schema()
        parameters.pop("title", None)
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": parameters}}
