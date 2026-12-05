"""Employee management business logic (proposal feature 1: one central employee record instead of duplicate sheets).

Rules:
- One record per person: unique email and an auto-generated, never-reused employee code (EMP-0001, ...).
- Nobody is hard-deleted. Leaving the company is an "exit" with a date and reason, so history is kept.
- Every change to a tracked field is written to ``employee_history`` (who, what, before, after, when).
- Salary (``compensation``) is visible and editable only by administrators; its history is hidden from others.
Dates are stored as ISO strings (YYYY-MM-DD) because MongoDB has no date-only type.
"""

import re
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.models import AUDIT_LOGS, COUNTERS, DEPARTMENTS, EMPLOYEE_HISTORY, EMPLOYEES, USERS, new_id
from app.security import can_view_compensation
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

TRACKED_FIELDS = (
    "full_name", "email", "phone", "department_id", "designation", "manager_id",
    "employment_type", "work_location", "date_of_joining", "status", "compensation",
)
CURRENT_STATUSES = ("active", "on_notice")
IST = timezone(timedelta(hours=5, minutes=30))
DATE_FIELDS = ("date_of_joining", "date_of_exit")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _audit(db: Database, event: str, employee_id: str | None, user: dict, **extra) -> None:
    db[AUDIT_LOGS].insert_one({
        "event": event, "employee_id": employee_id, "user_id": user["_id"], "created_at": _now(), **extra,
    })


def next_employee_code(db: Database) -> str:
    """Atomic counter, so two simultaneous creations never get the same code."""
    counter = db[COUNTERS].find_one_and_update(
        {"_id": "employee_code"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return f"EMP-{counter['seq']:04d}"


# ---------------------------------------------------------------- departments

def _department_or_404(db: Database, department_id: str) -> dict:
    department = db[DEPARTMENTS].find_one({"_id": department_id})
    if department is None:
        raise HTTPException(status_code=404, detail="Department not found.")
    return department


def list_departments(db: Database) -> list[DepartmentRead]:
    counts = {
        row["_id"]: row["count"]
        for row in db[EMPLOYEES].aggregate([
            {"$match": {"status": {"$in": list(CURRENT_STATUSES)}, "department_id": {"$ne": None}}},
            {"$group": {"_id": "$department_id", "count": {"$sum": 1}}},
        ])
    }
    return [
        DepartmentRead(
            id=item["_id"], name=item["name"], description=item.get("description"),
            active_employee_count=counts.get(item["_id"], 0),
        )
        for item in db[DEPARTMENTS].find().sort("name_normalized", 1)
    ]


def create_department(db: Database, data: DepartmentWrite, user: dict) -> DepartmentRead:
    department = {
        "_id": new_id(), "name": data.name, "name_normalized": data.name.casefold(),
        "description": data.description, "created_by": user["_id"], "created_at": _now(), "updated_at": _now(),
    }
    try:
        db[DEPARTMENTS].insert_one(department)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="A department with this name already exists.")
    _audit(db, "department_created", None, user, department_id=department["_id"], name=data.name)
    return DepartmentRead(id=department["_id"], name=data.name, description=data.description)


def update_department(db: Database, department_id: str, data: DepartmentWrite, user: dict) -> DepartmentRead:
    previous = _department_or_404(db, department_id)
    try:
        db[DEPARTMENTS].update_one(
            {"_id": department_id},
            {"$set": {"name": data.name, "name_normalized": data.name.casefold(),
                      "description": data.description, "updated_at": _now()}},
        )
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="A department with this name already exists.")
    _audit(db, "department_updated", None, user, department_id=department_id,
           previous_name=previous["name"], new_name=data.name)
    return next(item for item in list_departments(db) if item.id == department_id)


def delete_department(db: Database, department_id: str, user: dict) -> None:
    department = _department_or_404(db, department_id)
    assigned = db[EMPLOYEES].count_documents({"department_id": department_id})
    if assigned:
        raise HTTPException(
            status_code=409,
            detail=f"{assigned} employee record{'s' if assigned != 1 else ''} (including former employees) "
                   "use this department. Rename it instead, or move them first.",
        )
    db[DEPARTMENTS].delete_one({"_id": department_id})
    _audit(db, "department_deleted", None, user, department_id=department_id, name=department["name"])


# ------------------------------------------------------------------ employees

def _employee_or_404(db: Database, employee_id: str) -> dict:
    employee = db[EMPLOYEES].find_one({"_id": employee_id})
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return employee


def _validate_manager(db: Database, manager_id: str | None, employee_id: str | None) -> None:
    """The manager must exist, still work here, and not create a reporting loop."""
    if manager_id is None:
        return
    if manager_id == employee_id:
        raise HTTPException(status_code=422, detail="An employee cannot be their own manager.")
    manager = db[EMPLOYEES].find_one({"_id": manager_id}, {"status": 1, "manager_id": 1})
    if manager is None:
        raise HTTPException(status_code=422, detail="The selected manager does not exist.")
    if manager.get("status") == "exited":
        raise HTTPException(status_code=422, detail="The selected manager has left the company.")
    if employee_id is None:
        return
    seen: set[str] = set()
    current = manager
    while current and current.get("manager_id"):
        if current["manager_id"] == employee_id:
            raise HTTPException(status_code=422, detail="This manager reports to the employee; that would create a reporting loop.")
        if current["manager_id"] in seen:
            break
        seen.add(current["manager_id"])
        current = db[EMPLOYEES].find_one({"_id": current["manager_id"]}, {"manager_id": 1})


def _serialize_many(
    db: Database, employees: list[dict], viewer: dict, *, show_pay: bool | None = None
) -> list[EmployeeRead]:
    """Batch lookups (departments, managers, report counts) instead of one query per row."""
    department_ids = {item["department_id"] for item in employees if item.get("department_id")}
    manager_ids = {item["manager_id"] for item in employees if item.get("manager_id")}
    employee_ids = [item["_id"] for item in employees]
    departments = {
        item["_id"]: item["name"] for item in db[DEPARTMENTS].find({"_id": {"$in": list(department_ids)}}, {"name": 1})
    }
    managers = {
        item["_id"]: item["full_name"] for item in db[EMPLOYEES].find({"_id": {"$in": list(manager_ids)}}, {"full_name": 1})
    }
    report_counts = {
        row["_id"]: row["count"]
        for row in db[EMPLOYEES].aggregate([
            {"$match": {"manager_id": {"$in": employee_ids}, "status": {"$in": list(CURRENT_STATUSES)}}},
            {"$group": {"_id": "$manager_id", "count": {"$sum": 1}}},
        ])
    }
    if show_pay is None:
        show_pay = can_view_compensation(viewer)
    return [
        EmployeeRead(
            id=item["_id"],
            employee_code=item["employee_code"],
            full_name=item["full_name"],
            email=item["email"],
            phone=item.get("phone"),
            department_id=item.get("department_id"),
            department_name=departments.get(item.get("department_id")),
            designation=item.get("designation"),
            manager_id=item.get("manager_id"),
            manager_name=managers.get(item.get("manager_id")),
            employment_type=item["employment_type"],
            work_location=item.get("work_location"),
            date_of_joining=item["date_of_joining"],
            status=item["status"],
            date_of_exit=item.get("date_of_exit"),
            exit_reason=item.get("exit_reason"),
            compensation=item.get("compensation") if show_pay else None,
            compensation_visible=show_pay,
            direct_report_count=report_counts.get(item["_id"], 0),
            created_at=item["created_at"],
            updated_at=item["updated_at"],
        )
        for item in employees
    ]


def _to_storage(fields: dict) -> dict:
    stored = dict(fields)
    for key in DATE_FIELDS:
        if isinstance(stored.get(key), date):
            stored[key] = stored[key].isoformat()
    if "email" in stored and stored["email"]:
        stored["email"] = str(stored["email"]).strip().lower()
    return stored


def list_employees(
    db: Database,
    viewer: dict,
    *,
    q: str | None,
    department_id: str | None,
    status_filter: str,
    employment_type: str | None,
    page: int,
    page_size: int,
) -> EmployeePage:
    query: dict = {}
    if status_filter == "current":
        query["status"] = {"$in": list(CURRENT_STATUSES)}
    elif status_filter != "all":
        query["status"] = status_filter
    if department_id:
        query["department_id"] = department_id
    if employment_type:
        query["employment_type"] = employment_type
    if q and q.strip():
        pattern = {"$regex": re.escape(q.strip()), "$options": "i"}
        query["$or"] = [{"full_name": pattern}, {"email": pattern}, {"employee_code": pattern}, {"designation": pattern}]
    total = db[EMPLOYEES].count_documents(query)
    rows = list(
        db[EMPLOYEES].find(query).sort([("full_name", 1), ("_id", 1)]).skip((page - 1) * page_size).limit(page_size)
    )
    return EmployeePage(items=_serialize_many(db, rows, viewer), total=total, page=page, page_size=page_size)


def get_employee(db: Database, employee_id: str, viewer: dict) -> EmployeeRead:
    return _serialize_many(db, [_employee_or_404(db, employee_id)], viewer)[0]


def create_employee(db: Database, data: EmployeeCreate, user: dict) -> EmployeeRead:
    if data.compensation is not None and not can_view_compensation(user):
        raise HTTPException(status_code=403, detail="Only administrators can set salary details.")
    if data.department_id:
        _department_or_404(db, data.department_id)
    _validate_manager(db, data.manager_id, None)
    fields = _to_storage(data.model_dump(mode="python"))
    if fields.get("compensation") is not None:
        fields["compensation"] = data.compensation.model_dump()
    if db[EMPLOYEES].find_one({"email": fields["email"]}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="An employee with this email already exists.")
    employee = {
        "_id": new_id(),
        "employee_code": next_employee_code(db),
        **fields,
        "status": "active",
        "date_of_exit": None,
        "exit_reason": None,
        "created_by": user["_id"],
        "created_at": _now(),
        "updated_at": _now(),
    }
    try:
        db[EMPLOYEES].insert_one(employee)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="An employee with this email already exists.")
    _audit(db, "employee_created", employee["_id"], user, employee_code=employee["employee_code"])
    return get_employee(db, employee["_id"], user)


def _history_value(field: str, value, db: Database) -> str | None:
    if value is None:
        return None
    if field == "department_id":
        department = db[DEPARTMENTS].find_one({"_id": value}, {"name": 1})
        return department["name"] if department else value
    if field == "manager_id":
        manager = db[EMPLOYEES].find_one({"_id": value}, {"full_name": 1})
        return manager["full_name"] if manager else value
    if field == "compensation":
        return f"{value['currency']} {value['annual_ctc']:,.0f} per year"
    return str(value)


def update_employee(db: Database, employee_id: str, data: EmployeeUpdate, user: dict) -> EmployeeRead:
    existing = _employee_or_404(db, employee_id)
    if existing["status"] == "exited":
        raise HTTPException(status_code=409, detail="This employee has exited. Their record is read-only.")
    changes = data.model_dump(mode="python", exclude_unset=True)
    for required in ("full_name", "email", "employment_type", "date_of_joining", "status"):
        if required in changes and changes[required] is None:
            raise HTTPException(status_code=422, detail=f"{required.replace('_', ' ').capitalize()} cannot be empty.")
    if "compensation" in changes:
        if not can_view_compensation(user):
            raise HTTPException(status_code=403, detail="Only administrators can change salary details.")
        if changes["compensation"] is not None:
            changes["compensation"] = data.compensation.model_dump()
    if changes.get("department_id"):
        _department_or_404(db, changes["department_id"])
    if "manager_id" in changes:
        _validate_manager(db, changes["manager_id"], employee_id)
    changes = _to_storage(changes)
    if changes.get("email") and changes["email"] != existing["email"]:
        if db[EMPLOYEES].find_one({"email": changes["email"], "_id": {"$ne": employee_id}}, {"_id": 1}):
            raise HTTPException(status_code=409, detail="Another employee already uses this email.")
    changed = {key: value for key, value in changes.items() if existing.get(key) != value}
    if not changed:
        return get_employee(db, employee_id, user)
    try:
        db[EMPLOYEES].update_one({"_id": employee_id}, {"$set": {**changed, "updated_at": _now()}})
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="Another employee already uses this email.")
    now = _now()
    db[EMPLOYEE_HISTORY].insert_many([
        {
            "_id": new_id(),
            "employee_id": employee_id,
            "field": field,
            "previous_value": _history_value(field, existing.get(field), db),
            "new_value": _history_value(field, value, db),
            "changed_by": user["_id"],
            "created_at": now,
        }
        for field, value in changed.items()
        if field in TRACKED_FIELDS
    ])
    _audit(db, "employee_updated", employee_id, user, fields=sorted(changed))
    return get_employee(db, employee_id, user)


def exit_employee(db: Database, employee_id: str, data: EmployeeExit, user: dict) -> EmployeeRead:
    existing = _employee_or_404(db, employee_id)
    if existing["status"] == "exited":
        raise HTTPException(status_code=409, detail="This employee has already exited.")
    if data.date_of_exit.isoformat() < existing["date_of_joining"]:
        raise HTTPException(status_code=422, detail="The exit date cannot be before the joining date.")
    reports = db[EMPLOYEES].count_documents({"manager_id": employee_id, "status": {"$in": list(CURRENT_STATUSES)}})
    if reports:
        raise HTTPException(
            status_code=409,
            detail=f"{reports} current employee{'s' if reports != 1 else ''} report to this person. Assign a new manager first.",
        )
    reason = data.reason.strip()
    # Disable the login first: if the next write fails, the worst case is a blocked login for someone still listed as
    # current (HR retries the exit), never an exited person who can still sign in.
    db[USERS].update_many({"employee_id": employee_id}, {"$set": {"disabled": True}})
    db[EMPLOYEES].update_one(
        {"_id": employee_id},
        {"$set": {"status": "exited", "date_of_exit": data.date_of_exit.isoformat(), "exit_reason": reason, "updated_at": _now(),
                  # Login stops today; days from here to a later exit date are paid notice, never absence (attendance).
                  "exit_recorded_on": _now().astimezone(IST).date().isoformat()}},
    )
    db[EMPLOYEE_HISTORY].insert_one({
        "_id": new_id(), "employee_id": employee_id, "field": "status",
        "previous_value": existing["status"], "new_value": f"exited on {data.date_of_exit.isoformat()}",
        "changed_by": user["_id"], "created_at": _now(),
    })
    _audit(db, "employee_exited", employee_id, user, date_of_exit=data.date_of_exit.isoformat())
    return get_employee(db, employee_id, user)


def employee_history(db: Database, employee_id: str, viewer: dict) -> list[EmployeeHistoryEntry]:
    _employee_or_404(db, employee_id)
    query: dict = {"employee_id": employee_id}
    if not can_view_compensation(viewer):
        query["field"] = {"$nin": ["compensation", "payroll"]}  # salary and payroll details are admin-only
    rows = list(db[EMPLOYEE_HISTORY].find(query).sort("created_at", -1).limit(200))
    users = {item["_id"]: item["email"] for item in db[USERS].find({"_id": {"$in": [row.get("changed_by") for row in rows]}}, {"email": 1})}
    return [
        EmployeeHistoryEntry(
            id=row["_id"], field=row["field"], previous_value=row.get("previous_value"),
            new_value=row.get("new_value"), changed_by=users.get(row.get("changed_by")), created_at=row["created_at"],
        )
        for row in rows
    ]


def employee_summary(db: Database) -> EmployeeSummary:
    by_status = {row["_id"]: row["count"] for row in db[EMPLOYEES].aggregate([{"$group": {"_id": "$status", "count": {"$sum": 1}}}])}
    by_type = {
        row["_id"]: row["count"]
        for row in db[EMPLOYEES].aggregate([
            {"$match": {"status": {"$in": list(CURRENT_STATUSES)}}},
            {"$group": {"_id": "$employment_type", "count": {"$sum": 1}}},
        ])
    }
    departments = {item.id: item for item in list_departments(db)}
    unassigned = db[EMPLOYEES].count_documents({"status": {"$in": list(CURRENT_STATUSES)}, "department_id": None})
    by_department = [
        {"department_id": item.id, "name": item.name, "count": item.active_employee_count} for item in departments.values()
    ]
    if unassigned:
        by_department.append({"department_id": None, "name": "No department", "count": unassigned})
    return EmployeeSummary(
        total=sum(by_status.values()), by_status=by_status, by_department=by_department, by_employment_type=by_type,
    )


# --- Employee self-service accounts ---------------------------------------------------------------

def find_signup_employee(db: Database, email: str) -> dict:
    """Employees may only create an account for a current directory record that has none yet."""
    employee = db[EMPLOYEES].find_one(
        {"email": email.strip().lower(), "status": {"$in": list(CURRENT_STATUSES)}}, {"_id": 1, "user_id": 1}
    )
    if employee is None:
        raise HTTPException(
            status_code=403,
            detail="We couldn't find a current employee with this work email. Ask HR to add you to the directory first.",
        )
    if employee.get("user_id"):
        raise HTTPException(status_code=409, detail="An account already exists for this employee. Please sign in.")
    return employee


def link_employee_account(db: Database, employee_id: str, user_id: str) -> bool:
    """Attach a login to an employee record. False if another account claimed it first."""
    result = db[EMPLOYEES].update_one({"_id": employee_id, "user_id": None}, {"$set": {"user_id": user_id}})
    return result.modified_count == 1


def _own_employee(db: Database, user: dict) -> dict:
    employee = db[EMPLOYEES].find_one({"_id": user.get("employee_id"), "user_id": user["_id"]})
    if employee is None:
        raise HTTPException(status_code=404, detail="Your account is not linked to an employee record. Contact HR.")
    return employee


def own_employee_record(db: Database, user: dict) -> dict:
    """The raw employee document linked to a signed-in employee account (for other self-service modules)."""
    return _own_employee(db, user)


def get_own_profile(db: Database, user: dict) -> EmployeeRead:
    # People may always see their own salary, even though other non-admin users cannot.
    return _serialize_many(db, [_own_employee(db, user)], user, show_pay=True)[0]


def update_own_profile(db: Database, user: dict, phone: str | None) -> EmployeeRead:
    employee = _own_employee(db, user)
    update_employee(db, employee["_id"], EmployeeUpdate(phone=phone), user)
    return get_own_profile(db, user)
