"""The Onboarding specialist's tools: checklist status, missing documents, and ticking a task (a proposal).

Who sees what is the onboarding service's rule: HR any checklist, the new joiner their own, a manager their direct
reports'. Tool results carry task titles, owners, states and dates, never notes or document contents.
"""

import re

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from pymongo.database import Database

from app.models import EMPLOYEES, ONBOARDINGS
from app.services import onboarding
from app.services.agent.base import EVERYONE, HR, Tool

FINISHED = onboarding.FINISHED


class OnboardingArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee: str | None = Field(default=None, max_length=120, description="Only for HR or a manager: the new joiner's name. "
                                 "Leave it out for the person's own checklist.")


class CompleteTaskArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: str = Field(min_length=2, max_length=160, description="Words from the task's title, as the person said them.")
    employee: str | None = Field(default=None, max_length=120, description="Only for HR or a manager: the new joiner's name.")


def _is_hr(user: dict) -> bool:
    return user.get("role") in HR


def _named(db: Database, user: dict, name: str) -> list[dict]:
    """Onboardings of people with that name that this person may see (HR: anyone; a manager: direct reports)."""
    query: dict = {"full_name": {"$regex": re.escape(" ".join(name.split())), "$options": "i"}}
    if not _is_hr(user):
        query["manager_id"] = user.get("employee_id") or "-"
    people = [e["_id"] for e in db[EMPLOYEES].find(query, {"_id": 1}).limit(20)]
    return list(db[ONBOARDINGS].find({"employee_id": {"$in": people}}))


def _onboarding(db: Database, user: dict, employee: str | None) -> dict:
    if employee:
        stored = db[ONBOARDINGS].find_one({"_id": employee})  # an id stored by a proposal
        if stored:
            return stored
    own = db[ONBOARDINGS].find_one({"employee_id": user.get("employee_id")}) if user.get("employee_id") else None
    if not employee or employee.casefold() in ("me", "my", "mine", "myself"):
        if own is None:
            raise HTTPException(status_code=404, detail="Whose onboarding? Name the new joiner." if _is_hr(user)
                                else "You have no onboarding checklist.")
        return own
    found = _named(db, user, employee)
    if not found:
        raise HTTPException(status_code=404, detail=f"No onboarding checklist for {employee} that you can see.")
    if len(found) > 1:
        names = ", ".join(e["full_name"] for e in db[EMPLOYEES].find({"_id": {"$in": [o["employee_id"] for o in found]}}, {"full_name": 1}))
        raise HTTPException(status_code=409, detail=f"{employee} matches several new joiners ({names}). Use the full name.")
    return found[0]


def _task_line(task: dict) -> dict:
    return {"title": task["title"], "owner": task["owner_label"], "state": task["state"], "due_date": task["due_date"],
            "overdue": task["overdue"], "you_can_tick": task["can_tick"]}


def onboarding_status(db: Database, user: dict, args: OnboardingArgs) -> dict:
    """One checklist (own, a direct report's, or for HR anyone's); HR without a name gets the open checklists."""
    if _is_hr(user) and not args.employee:
        listed = onboarding.list_onboardings(db, "in_progress", 1, 10)
        return {"in_progress": [{"employee_name": row["employee_name"], "joining_date": row["joining_date"],
                                 "progress": f"{row['progress']['done']} of {row['progress']['total']}", "overdue": row["overdue"],
                                 "has_account": row["has_account"]} for row in listed["items"]],
                "total_in_progress": listed["total"]}
    if not _is_hr(user) and not args.employee and onboarding.mine(db, user) is None:
        team = onboarding.team(db, user)
        if team:
            return {"team": [{"employee_name": o["employee_name"], "joining_date": o["joining_date"],
                              "progress": f"{o['progress']['done']} of {o['progress']['total']}",
                              "your_tasks": [_task_line(t) for t in o["tasks"] if t["can_tick"]]} for o in team]}
    view = onboarding.view(db, _onboarding(db, user, args.employee), user)
    return {"employee_name": view["employee_name"], "own": view["relation"] == "self", "joining_date": view["joining_date"],
            "status": view["status"],
            "progress": f"{view['progress']['done']} of {view['progress']['total']}", "overdue": view["overdue"],
            "has_account": view["has_account"],
            "open_tasks": [_task_line(t) for t in view["tasks"] if t["state"] not in FINISHED],
            "done": [t["title"] for t in view["tasks"] if t["state"] in FINISHED]}


DOCUMENT_STATES = {"pending": "not uploaded yet", "submitted": "uploaded, waiting for HR to verify",
                   "rejected": "rejected by HR: upload it again"}


def missing_documents(db: Database, user: dict, args: OnboardingArgs) -> dict:
    """The documents a new joiner still has to submit, or that wait for HR or were rejected."""
    target = _onboarding(db, user, args.employee)
    view = onboarding.view(db, target, user)  # the same visibility rule as the checklist (404 otherwise)
    missing = onboarding.missing_documents(db, target["employee_id"])
    return {"employee_name": view["employee_name"], "own": target["employee_id"] == user.get("employee_id"),
            "documents": [{"document": d["document_name"], "state": DOCUMENT_STATES[d["state"]], "due_date": d["due_date"],
                           "overdue": d["overdue"]} for d in missing]}


STOP_WORDS = ("the", "a", "an", "task", "my", "for", "of", "to", "as", "done", "is", "on")


def _target_task(db: Database, user: dict, args: CompleteTaskArgs) -> tuple[dict, dict]:
    target = _onboarding(db, user, args.employee)
    view = onboarding.view(db, target, user)
    tasks = [t for t in view["tasks"] if t["can_tick"]]
    exact = [t for t in tasks if t["task_id"] == args.task]
    if exact:
        return target, exact[0]
    words = [w for w in re.findall(r"[a-z0-9]+", args.task.casefold()) if w not in STOP_WORDS]
    found = [t for t in tasks if words and all(w in t["title"].casefold() for w in words)]
    if not found:
        found = [t for t in tasks if any(len(w) > 3 and w in t["title"].casefold() for w in words)]
    if len(found) == 1:
        return target, found[0]
    if not tasks:
        raise HTTPException(status_code=404, detail="There are no open tasks you can tick on this checklist.")
    listed = "; ".join(t["title"] for t in (found or tasks)[:8])
    question = "Which one?" if found else "I couldn't tell which task."
    raise HTTPException(status_code=409 if found else 404, detail=f"{question} Tasks you can tick: {listed}.")


def prepare_complete_task(db: Database, user: dict, args: CompleteTaskArgs) -> CompleteTaskArgs:
    target, task = _target_task(db, user, args)
    return args.model_copy(update={"task": task["task_id"], "employee": target["_id"]})


def summarize_complete_task(db: Database, user: dict, args: CompleteTaskArgs) -> str:
    target, task = _target_task(db, user, args)
    if target["employee_id"] == user.get("employee_id"):
        return f"Mark \"{task['title']}\" as done on your onboarding checklist."
    name = db[EMPLOYEES].find_one({"_id": target["employee_id"]}, {"full_name": 1})["full_name"]
    return f"Mark \"{task['title']}\" as done on {name}'s onboarding checklist."


def complete_task(db: Database, user: dict, args: CompleteTaskArgs) -> dict:
    target, task = _target_task(db, user, args)
    result = onboarding.complete_task(db, target["_id"], task["task_id"], user)
    progress = f"{result['progress']['done']} of {result['progress']['total']}"
    finished = " The checklist is complete." if result["status"] == "completed" else ""
    return {"task": task["title"], "status": result["status"], "progress": progress,
            "note": f"Marked \"{task['title']}\" as done ({progress} tasks done).{finished}"}


def guard_complete_task(args: CompleteTaskArgs, message: str) -> str | None:
    if not re.search(r"\b(done|complete[ds]?|finish(?:ed)?|tick(?:ed)?|mark(?:ed)?|read|did)\b", message or "", re.I):
        return "Say which task is done, for example \"mark the handbook task as done\"."
    return None


ONBOARDING_TOOLS = [
    Tool("onboarding_status", "onboarding", "An onboarding checklist: progress, open tasks with owner (HR, IT, Manager, New "
         "joiner), state, due date and whether you can tick it. Without a name: the person's own checklist (a manager also "
         "sees their new joiners'); for HR, every checklist in progress.", EVERYONE, "read", OnboardingArgs, onboarding_status, self_service=True),
    Tool("missing_documents", "onboarding", "The documents a new joiner still has to submit (not uploaded, waiting for HR, or "
         "rejected), with due dates. Use it for \"what do I still need to submit?\".", EVERYONE, "read", OnboardingArgs,
         missing_documents, self_service=True),
    Tool("complete_onboarding_task", "onboarding", "Propose marking one onboarding task as done: the person's own new-joiner "
         "task, a manager's task for their new joiner, or any task for HR. Document and account tasks complete themselves "
         "and can't be ticked. Needs confirmation.", EVERYONE, "write", CompleteTaskArgs, complete_task,
         summarize_complete_task, prepare=prepare_complete_task, guard=guard_complete_task, self_service=True),
]
