"""Onboarding checklists (recruitment pipeline milestone 3; section 0.1 of docs/MULTI_AGENT_HRMS_PLAN.md).

- A checklist is copied from a template (one per department, else the default) when someone is hired: each task has an
  owner (HR, IT, the manager or the new joiner) and a due date counted from the joining date.
- Most tasks are ticked by a person: HR any task (and may skip one with a reason), the manager their own tasks, the new
  joiner theirs. Two kinds tick themselves: a **document** task is done when the new joiner's document of that type is
  verified by HR (submitted while it waits, rejected if HR rejected it), an **account** task when they have signed up.
- The checklist is complete when every task is done or skipped; HR and the manager are told. Overdue tasks get one
  reminder each (job ``onboarding_reminders``).
- IT has no role of its own yet, so HR ticks IT tasks.

State lives in MongoDB (``onboardings``, ``onboarding_templates``), not in a workflow engine (decided 2026-12-10).
"""

import logging
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.models import AUDIT_LOGS, DEPARTMENTS, EMPLOYEE_DOCUMENTS, EMPLOYEES, ONBOARDING_TEMPLATES, ONBOARDINGS, USERS, new_id
from app.schemas.documents import DOCUMENT_TYPES
from app.schemas.onboarding import TemplateWrite
from app.services.attendance import IST
from app.services.notifications import HR_ROLES, hr_user_ids, notify

logger = logging.getLogger(__name__)

DEFAULT_TEMPLATE_ID = "default"
OWNER_LABELS = {"hr": "HR", "it": "IT", "manager": "Manager", "new_joiner": "New joiner"}
FINISHED = ("done", "skipped")
DEFAULT_TASKS = [
    # (title, owner, days from joining, document type, kind)
    ("Set up your self-service account", "new_joiner", -3, None, "account"),
    ("Upload your PAN card", "new_joiner", -3, "PAN", "task"),
    ("Upload identity proof (Aadhaar, passport or voter ID)", "new_joiner", -3, "ID_PROOF", "task"),
    ("Upload bank proof (cancelled cheque or statement)", "new_joiner", -3, "BANK", "task"),
    ("Upload address proof", "new_joiner", 0, "ADDRESS", "task"),
    ("Upload your education certificates", "new_joiner", 7, "EDUCATION", "task"),
    ("Upload your previous employment letter", "new_joiner", 7, "EXPERIENCE", "task"),
    ("Read the employee handbook and acknowledge the company policies", "new_joiner", 3, None, "task"),
    ("Create the work email and prepare the laptop", "it", -2, None, "task"),
    ("Give access to the tools the role needs", "it", 0, None, "task"),
    ("Share the appointment letter and employment contract", "hr", 0, None, "task"),
    ("Add payroll details (PAN, UAN, bank account, tax regime)", "hr", 7, None, "task"),
    ("Run the induction session", "hr", 1, None, "task"),
    ("Plan the first week and introduce the team", "manager", 0, None, "task"),
    ("Hold the 30-day check-in", "manager", 30, None, "task"),
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> date:
    return _now().astimezone(IST).date()


def _audit(db: Database, event: str, onboarding: dict, user_id: str | None, **extra) -> None:
    db[AUDIT_LOGS].insert_one({"event": event, "onboarding_id": onboarding["_id"], "employee_id": onboarding["employee_id"],
                               "user_id": user_id, "created_at": _now(), **extra})


# --- Templates ---------------------------------------------------------------------------------------------------

def _default_template() -> dict:
    return {
        "_id": DEFAULT_TEMPLATE_ID, "name": "Default checklist", "department_id": None,
        "tasks": [{"task_id": f"t{i + 1}", "title": title, "owner": owner, "due_days": days, "document_type": doc,
                   "description": None, "kind": kind} for i, (title, owner, days, doc, kind) in enumerate(DEFAULT_TASKS)],
        "created_at": _now(), "updated_at": _now(), "updated_by": None,
    }


def ensure_default(db: Database) -> None:
    template = _default_template()
    db[ONBOARDING_TEMPLATES].update_one({"_id": DEFAULT_TEMPLATE_ID}, {"$setOnInsert": {k: v for k, v in template.items() if k != "_id"}},
                                        upsert=True)


def list_templates(db: Database) -> list[dict]:
    ensure_default(db)
    templates = list(db[ONBOARDING_TEMPLATES].find().sort([("department_id", 1), ("name", 1)]))
    departments = {d["_id"]: d["name"] for d in db[DEPARTMENTS].find(
        {"_id": {"$in": [t["department_id"] for t in templates if t.get("department_id")]}}, {"name": 1})}
    return [{**{k: v for k, v in t.items() if k != "_id"}, "id": t["_id"], "default": t["_id"] == DEFAULT_TEMPLATE_ID,
             "department_name": departments.get(t.get("department_id"))} for t in templates]


def _check_tasks(data: TemplateWrite) -> list[dict]:
    tasks, seen = [], set()
    for task in data.tasks:
        if task.document_type:
            doc_type = DOCUMENT_TYPES.get(task.document_type)
            if doc_type is None or not doc_type.employee_can_upload:
                raise HTTPException(status_code=422, detail=f"\"{task.title}\": choose a document type the new joiner can upload.")
            if task.owner != "new_joiner":
                raise HTTPException(status_code=422, detail=f"\"{task.title}\": document tasks belong to the new joiner.")
        if task.kind == "account" and (task.owner != "new_joiner" or task.document_type):
            raise HTTPException(status_code=422, detail=f"\"{task.title}\": the account task belongs to the new joiner and has no document.")
        task_id = task.task_id if task.task_id and task.task_id not in seen else new_id()[:8]
        seen.add(task_id)
        tasks.append({**task.model_dump(), "task_id": task_id})
    return tasks


def save_template(db: Database, template_id: str | None, data: TemplateWrite, user: dict) -> dict:
    ensure_default(db)
    if template_id == DEFAULT_TEMPLATE_ID and data.department_id:
        raise HTTPException(status_code=422, detail="The default checklist is for every department; make a new template for one department.")
    if template_id and template_id != DEFAULT_TEMPLATE_ID and not data.department_id:
        raise HTTPException(status_code=422, detail="Choose the department this checklist is for.")
    if data.department_id and db[DEPARTMENTS].find_one({"_id": data.department_id}, {"_id": 1}) is None:
        raise HTTPException(status_code=404, detail="Department not found.")
    if data.department_id and db[ONBOARDING_TEMPLATES].find_one({"department_id": data.department_id, "_id": {"$ne": template_id}}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="That department already has a checklist. Edit it instead.")
    fields = {"name": " ".join(data.name.split()), "department_id": data.department_id, "tasks": _check_tasks(data),
              "updated_at": _now(), "updated_by": user["_id"]}
    if template_id:
        if db[ONBOARDING_TEMPLATES].update_one({"_id": template_id}, {"$set": fields}).matched_count == 0:
            raise HTTPException(status_code=404, detail="Checklist template not found.")
    else:
        if not data.department_id:
            raise HTTPException(status_code=422, detail="Choose the department this checklist is for (the default one already exists).")
        template_id = new_id()
        try:
            db[ONBOARDING_TEMPLATES].insert_one({"_id": template_id, **fields, "created_at": _now()})
        except DuplicateKeyError:
            raise HTTPException(status_code=409, detail="That department already has a checklist. Edit it instead.")
    db[AUDIT_LOGS].insert_one({"event": "onboarding_template_saved", "template_id": template_id, "user_id": user["_id"],
                               "tasks": len(fields["tasks"]), "created_at": _now()})
    return next(t for t in list_templates(db) if t["id"] == template_id)


def delete_template(db: Database, template_id: str, user: dict) -> None:
    if template_id == DEFAULT_TEMPLATE_ID:
        raise HTTPException(status_code=409, detail="The default checklist can't be deleted.")
    if db[ONBOARDING_TEMPLATES].delete_one({"_id": template_id}).deleted_count == 0:
        raise HTTPException(status_code=404, detail="Checklist template not found.")
    db[AUDIT_LOGS].insert_one({"event": "onboarding_template_deleted", "template_id": template_id, "user_id": user["_id"], "created_at": _now()})


def _template_for(db: Database, employee: dict, template_id: str | None) -> dict:
    ensure_default(db)
    if template_id:
        template = db[ONBOARDING_TEMPLATES].find_one({"_id": template_id})
        if template is None:
            raise HTTPException(status_code=404, detail="Checklist template not found.")
        return template
    if employee.get("department_id"):
        template = db[ONBOARDING_TEMPLATES].find_one({"department_id": employee["department_id"]})
        if template:
            return template
    return db[ONBOARDING_TEMPLATES].find_one({"_id": DEFAULT_TEMPLATE_ID})


# --- Starting a checklist ----------------------------------------------------------------------------------------

def _employee(db: Database, employee_id: str) -> dict:
    employee = db[EMPLOYEES].find_one({"_id": employee_id})
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return employee


def _manager_user(db: Database, employee: dict) -> str | None:
    if not employee.get("manager_id"):
        return None
    manager = db[EMPLOYEES].find_one({"_id": employee["manager_id"], "status": {"$in": ["active", "on_notice"]}}, {"user_id": 1})
    return (manager or {}).get("user_id")


def start(db: Database, employee_id: str, user: dict, *, template_id: str | None = None, joining_date: date | None = None,
          application_id: str | None = None, offer_id: str | None = None) -> dict:
    employee = _employee(db, employee_id)
    if employee.get("status") == "exited":
        raise HTTPException(status_code=409, detail="This person has left, so onboarding can't start.")
    template = _template_for(db, employee, template_id)
    joining = joining_date or date.fromisoformat(str(employee["date_of_joining"])[:10])
    tasks = [{"task_id": t["task_id"], "title": t["title"], "owner": t["owner"], "kind": t.get("kind", "task"),
              "document_type": t.get("document_type"), "description": t.get("description"),
              "due_date": (joining + timedelta(days=t.get("due_days", 0))).isoformat(), "status": "pending", "reminded_at": None}
             for t in template["tasks"]]
    onboarding = {
        "_id": new_id(), "employee_id": employee_id, "application_id": application_id, "offer_id": offer_id,
        "joining_date": joining.isoformat(), "template_id": template["_id"], "template_name": template["name"],
        "status": "in_progress", "tasks": tasks, "progress": {"done": 0, "total": len(tasks)}, "overdue": 0,
        "started_by": user.get("_id"), "created_at": _now(), "updated_at": _now(), "completed_at": None,
    }
    try:
        db[ONBOARDINGS].insert_one(onboarding)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="This employee's onboarding has already started.")
    _audit(db, "onboarding_started", onboarding, user.get("_id"), template_id=template["_id"], tasks=len(tasks))
    manager_tasks = sum(1 for t in tasks if t["owner"] == "manager")
    if manager_tasks:
        notify(db, [_manager_user(db, employee)], "onboarding_started", f"{employee['full_name']} joins on {joining.strftime('%d %b %Y')}",
               f"You have {manager_tasks} onboarding task{'s' if manager_tasks != 1 else ''} for them.", "/onboarding")
    return refresh(db, onboarding, employee)


# --- Reading and task states ---------------------------------------------------------------------------------------

DOC_STATE = {"verified": "done", "pending": "submitted", "rejected": "rejected"}
DOC_RANK = {"verified": 3, "pending": 2, "rejected": 1}


def _document_states(db: Database, employee_id: str) -> dict[str, str]:
    best: dict[str, str] = {}
    for doc in db[EMPLOYEE_DOCUMENTS].find({"employee_id": employee_id, "status": {"$in": list(DOC_RANK)}}, {"type": 1, "status": 1}):
        if DOC_RANK[doc["status"]] > DOC_RANK.get(best.get(doc["type"]), 0):
            best[doc["type"]] = doc["status"]
    return {code: DOC_STATE[state] for code, state in best.items()}


def _states(db: Database, onboarding: dict, employee: dict) -> list[dict]:
    documents = _document_states(db, onboarding["employee_id"]) if any(t.get("document_type") for t in onboarding["tasks"]) else {}
    today = _today().isoformat()
    tasks = []
    for task in onboarding["tasks"]:
        state = task["status"]
        if state != "skipped":
            if task.get("document_type"):
                state = documents.get(task["document_type"], "pending")
            elif task.get("kind") == "account":
                state = "done" if employee.get("user_id") else "pending"
        tasks.append({**task, "state": state, "overdue": state not in FINISHED and task["due_date"] < today})
    return tasks


def refresh(db: Database, onboarding: dict, employee: dict | None = None) -> dict:
    """Recompute the automatic tasks, the progress and completion. Returns the stored onboarding with ``_tasks``."""
    employee = employee or _employee(db, onboarding["employee_id"])
    tasks = _states(db, onboarding, employee)
    done = sum(1 for t in tasks if t["state"] in FINISHED)
    overdue = sum(1 for t in tasks if t["overdue"])
    changes: dict = {"progress": {"done": done, "total": len(tasks)}, "overdue": overdue}
    if onboarding["status"] == "in_progress" and done == len(tasks):
        changes.update(status="completed", completed_at=_now())
    if any(onboarding.get(k) != v for k, v in changes.items() if k != "completed_at"):
        updated = db[ONBOARDINGS].find_one_and_update({"_id": onboarding["_id"], "status": onboarding["status"]},
                                                     {"$set": {**changes, "updated_at": _now()}}, return_document=ReturnDocument.AFTER)
        if updated is not None:
            if changes.get("status") == "completed":
                _audit(db, "onboarding_completed", updated, None)
                told = [_manager_user(db, employee), *([onboarding["started_by"]] if onboarding.get("started_by") else hr_user_ids(db))]
                notify(db, told, "onboarding_completed", f"Onboarding complete: {employee['full_name']}",
                       "Every onboarding task is done or skipped.", f"/onboarding?employee={employee['_id']}")
            onboarding = updated
    onboarding["_tasks"] = tasks
    return onboarding


def _viewer_relation(viewer: dict, employee: dict) -> str:
    if viewer.get("role") in HR_ROLES:
        return "hr"
    if viewer.get("employee_id") and viewer["employee_id"] == employee["_id"]:
        return "self"
    if viewer.get("employee_id") and viewer["employee_id"] == employee.get("manager_id"):
        return "manager"
    return "none"


def _can_tick(task: dict, relation: str) -> bool:
    if task.get("document_type") or task.get("kind") == "account":
        return False  # they tick themselves
    return relation == "hr" or (relation == "self" and task["owner"] == "new_joiner") or (relation == "manager" and task["owner"] == "manager")


def _user_names(db: Database, user_ids: set) -> dict[str, str]:
    ids = [u for u in user_ids if u]
    if not ids:
        return {}
    return {u["_id"]: u.get("full_name") or u.get("email") for u in db[USERS].find({"_id": {"$in": ids}}, {"full_name": 1, "email": 1})}


def view(db: Database, onboarding: dict, viewer: dict) -> dict:
    employee = _employee(db, onboarding["employee_id"])
    relation = _viewer_relation(viewer, employee)
    if relation == "none":
        raise HTTPException(status_code=404, detail="Onboarding not found.")
    onboarding = refresh(db, onboarding, employee)
    names = _user_names(db, {t.get("done_by") for t in onboarding["_tasks"]})
    department = db[DEPARTMENTS].find_one({"_id": employee.get("department_id")}, {"name": 1}) if employee.get("department_id") else None
    manager = db[EMPLOYEES].find_one({"_id": employee.get("manager_id")}, {"full_name": 1}) if employee.get("manager_id") else None
    tasks = [{
        "task_id": t["task_id"], "title": t["title"], "owner": t["owner"], "owner_label": OWNER_LABELS[t["owner"]],
        "kind": "document" if t.get("document_type") else t.get("kind", "task"), "document_type": t.get("document_type"),
        "document_name": DOCUMENT_TYPES[t["document_type"]].name if t.get("document_type") in DOCUMENT_TYPES else None,
        "description": t.get("description"), "due_date": t["due_date"], "state": t["state"], "overdue": t["overdue"],
        "done_at": t.get("done_at"), "done_by_name": names.get(t.get("done_by")), "note": t.get("note"),
        "can_tick": t["state"] not in FINISHED and _can_tick(t, relation),
        "can_skip": relation == "hr" and t["state"] not in FINISHED,
        "can_reopen": relation == "hr" and t["status"] in FINISHED,
    } for t in onboarding["_tasks"]]
    return {
        "id": onboarding["_id"], "status": onboarding["status"], "employee_id": employee["_id"],
        "employee_name": employee["full_name"], "employee_code": employee.get("employee_code"),
        "designation": employee.get("designation"), "department_name": (department or {}).get("name"),
        "manager_name": (manager or {}).get("full_name"), "joining_date": onboarding["joining_date"],
        "template_name": onboarding.get("template_name"), "progress": onboarding["progress"], "overdue": onboarding["overdue"],
        "has_account": bool(employee.get("user_id")), "completed_at": onboarding.get("completed_at"), "tasks": tasks,
        "relation": relation,
    }


def _get(db: Database, onboarding_id: str) -> dict:
    onboarding = db[ONBOARDINGS].find_one({"_id": onboarding_id})
    if onboarding is None:
        raise HTTPException(status_code=404, detail="Onboarding not found.")
    return onboarding


def get(db: Database, onboarding_id: str, viewer: dict) -> dict:
    return view(db, _get(db, onboarding_id), viewer)


def for_employee(db: Database, employee_id: str, viewer: dict) -> dict | None:
    onboarding = db[ONBOARDINGS].find_one({"employee_id": employee_id})
    return view(db, onboarding, viewer) if onboarding else None


def mine(db: Database, user: dict) -> dict | None:
    if not user.get("employee_id"):
        return None
    return for_employee(db, user["employee_id"], user)


def team(db: Database, user: dict) -> list[dict]:
    """A manager's direct reports who are being onboarded (their tasks are the manager's)."""
    if not user.get("employee_id"):
        return []
    reports = [e["_id"] for e in db[EMPLOYEES].find({"manager_id": user["employee_id"]}, {"_id": 1})]
    return [view(db, o, user) for o in db[ONBOARDINGS].find({"employee_id": {"$in": reports}, "status": "in_progress"}).limit(50)]


def list_onboardings(db: Database, status: str | None, page: int, page_size: int) -> dict:
    query = {"status": status} if status else {}
    total = db[ONBOARDINGS].count_documents(query)
    rows = list(db[ONBOARDINGS].find(query).sort([("status", -1), ("joining_date", 1)]).skip((page - 1) * page_size).limit(page_size))
    employees = {e["_id"]: e for e in db[EMPLOYEES].find({"_id": {"$in": [r["employee_id"] for r in rows]}},
                                                          {"full_name": 1, "employee_code": 1, "designation": 1, "user_id": 1,
                                                           "department_id": 1, "manager_id": 1, "date_of_joining": 1})}
    items = []
    for row in rows:
        employee = employees.get(row["employee_id"])
        if employee is None:
            continue
        if row["status"] == "in_progress":
            row = refresh(db, row, employee)
        items.append({"id": row["_id"], "employee_id": row["employee_id"], "employee_name": employee["full_name"],
                      "employee_code": employee.get("employee_code"), "designation": employee.get("designation"),
                      "joining_date": row["joining_date"], "status": row["status"], "progress": row["progress"],
                      "overdue": row.get("overdue", 0), "has_account": bool(employee.get("user_id"))})
    return {"items": items, "total": total, "page": page, "page_size": page_size}


# --- Ticking tasks -----------------------------------------------------------------------------------------------

def _task(onboarding: dict, task_id: str) -> dict:
    task = next((t for t in onboarding["tasks"] if t["task_id"] == task_id), None)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    return task


def _index(onboarding: dict, task_id: str) -> int:
    return next(i for i, t in enumerate(onboarding["tasks"]) if t["task_id"] == task_id)


def _set_task(db: Database, onboarding: dict, task_id: str, expected: tuple[str, ...], changes: dict) -> dict:
    # Tasks are addressed by position (a checklist's tasks never move), with the id and status in the filter so a
    # concurrent change is caught.
    i = _index(onboarding, task_id)
    updated = db[ONBOARDINGS].find_one_and_update(
        {"_id": onboarding["_id"], f"tasks.{i}.task_id": task_id, f"tasks.{i}.status": {"$in": list(expected)}},
        {"$set": {**{f"tasks.{i}.{k}": v for k, v in changes.items()}, "updated_at": _now()}},
        return_document=ReturnDocument.AFTER)
    if updated is None:
        raise HTTPException(status_code=409, detail="That task changed meanwhile. Reload the checklist.")
    return updated


def complete_task(db: Database, onboarding_id: str, task_id: str, viewer: dict, note: str | None = None) -> dict:
    onboarding = _get(db, onboarding_id)
    employee = _employee(db, onboarding["employee_id"])
    relation = _viewer_relation(viewer, employee)
    if relation == "none":
        raise HTTPException(status_code=404, detail="Onboarding not found.")
    task = _task(onboarding, task_id)
    if task.get("document_type"):
        raise HTTPException(status_code=409, detail="This task is done when the document is uploaded and verified.")
    if task.get("kind") == "account":
        raise HTTPException(status_code=409, detail="This task is done when the new joiner signs up.")
    if not _can_tick(task, relation):
        raise HTTPException(status_code=403, detail=f"This task belongs to {OWNER_LABELS[task['owner']]}.")
    if task["status"] in FINISHED:
        raise HTTPException(status_code=409, detail="This task is already done.")
    updated = _set_task(db, onboarding, task_id, ("pending",),
                        {"status": "done", "done_by": viewer["_id"], "done_at": _now(), "note": (note or "").strip() or None})
    _audit(db, "onboarding_task_done", updated, viewer["_id"], task_id=task_id)
    return view(db, updated, viewer)


def skip_task(db: Database, onboarding_id: str, task_id: str, reason: str, user: dict) -> dict:
    onboarding = _get(db, onboarding_id)
    task = _task(onboarding, task_id)
    if task["status"] in FINISHED:
        raise HTTPException(status_code=409, detail="This task is already done or skipped.")
    updated = _set_task(db, onboarding, task_id, ("pending",),
                        {"status": "skipped", "done_by": user["_id"], "done_at": _now(), "note": reason.strip()})
    _audit(db, "onboarding_task_skipped", updated, user["_id"], task_id=task_id)
    return view(db, updated, user)


def reopen_task(db: Database, onboarding_id: str, task_id: str, user: dict) -> dict:
    onboarding = _get(db, onboarding_id)
    task = _task(onboarding, task_id)
    if task["status"] not in FINISHED:
        raise HTTPException(status_code=409, detail="This task is still open.")
    updated = _set_task(db, onboarding, task_id, FINISHED,
                        {"status": "pending", "done_by": None, "done_at": None, "note": None, "reminded_at": None})
    if updated["status"] == "completed":
        updated = db[ONBOARDINGS].find_one_and_update({"_id": updated["_id"]}, {"$set": {"status": "in_progress", "completed_at": None}},
                                                      return_document=ReturnDocument.AFTER)
    _audit(db, "onboarding_task_reopened", updated, user["_id"], task_id=task_id)
    return view(db, updated, user)


def refresh_for_employee(db: Database, employee_id: str) -> None:
    """After a document is verified or rejected, or an account is linked (never raises: that change must stand)."""
    try:
        onboarding = db[ONBOARDINGS].find_one({"employee_id": employee_id, "status": "in_progress"})
        if onboarding:
            refresh(db, onboarding)
    except Exception:  # noqa: BLE001 - deliberately broad, see docstring
        logger.exception("Could not refresh onboarding for employee %s", employee_id)


def missing_documents(db: Database, employee_id: str) -> list[dict]:
    """Document tasks still to do for the new joiner: not uploaded, waiting for HR, or rejected."""
    onboarding = db[ONBOARDINGS].find_one({"employee_id": employee_id})
    if onboarding is None:
        return []
    tasks = _states(db, onboarding, _employee(db, employee_id))
    return [{"document_type": t["document_type"], "document_name": DOCUMENT_TYPES[t["document_type"]].name,
             "state": t["state"], "due_date": t["due_date"], "overdue": t["overdue"]}
            for t in tasks if t.get("document_type") in DOCUMENT_TYPES and t["state"] not in FINISHED]


# --- Reminders ---------------------------------------------------------------------------------------------------

def send_reminders(db: Database, limit: int = 200) -> int:
    """Scheduler job: one reminder per overdue task, grouped into one notification per person."""
    by_recipient: dict[str, dict] = {}
    reminded = 0
    for onboarding in db[ONBOARDINGS].find({"status": "in_progress"}).limit(limit):
        employee = db[EMPLOYEES].find_one({"_id": onboarding["employee_id"]})
        if employee is None or employee.get("status") == "exited":
            continue
        onboarding = refresh(db, onboarding, employee)
        if onboarding["status"] != "in_progress":
            continue
        hr = [onboarding["started_by"]] if onboarding.get("started_by") else hr_user_ids(db)
        manager_user = _manager_user(db, employee)
        for task in onboarding["_tasks"]:
            if not task["overdue"] or task.get("reminded_at"):
                continue
            if task["owner"] == "new_joiner" and employee.get("user_id"):
                people, link = [employee["user_id"]], "/onboarding"
            elif task["owner"] == "manager" and manager_user:
                people, link = [manager_user], "/onboarding"
            else:
                people, link = hr, f"/onboarding?employee={employee['_id']}"
            i = _index(onboarding, task["task_id"])
            claimed = db[ONBOARDINGS].update_one(
                {"_id": onboarding["_id"], f"tasks.{i}.task_id": task["task_id"], f"tasks.{i}.reminded_at": None},
                {"$set": {f"tasks.{i}.reminded_at": _now()}})
            if not claimed.modified_count:
                continue
            reminded += 1
            for person in people:
                entry = by_recipient.setdefault(person, {"count": 0, "first": f"{task['title']} ({employee['full_name']})", "link": link})
                entry["count"] += 1
    for person, entry in by_recipient.items():
        more = f" and {entry['count'] - 1} more" if entry["count"] > 1 else ""
        notify(db, [person], "onboarding_overdue", "Onboarding tasks overdue", f"{entry['first']}{more}.", entry["link"])
    return reminded
