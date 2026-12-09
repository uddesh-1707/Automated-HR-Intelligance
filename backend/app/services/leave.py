"""Leave management (proposal feature 4): leave types, yearly balances, apply / approve / reject / cancel.

Rules:
- Leave year = calendar year. Yearly quotas are pro-rated by joining month in the year someone joins
  (rounded down to the nearest half day). HR can add or remove days with a reason (e.g. carry-forward, comp-off).
- Available = entitlement + adjustments - approved - pending. Pending requests hold their days so nobody can
  over-book. Types without a quota (leave without pay) have no limit.
- Days are counted with the attendance rules (weekly offs and holidays are skipped unless the type counts all days),
  using the shared ``attendance.leave_portions`` so attendance and leave never disagree.
- Approval follows the leave type's chain (``services/leave_approvals.py``): the reporting manager by default, then
  optionally the skip-level manager and HR. Levels nobody can act on are skipped with a reason; when none is left HR
  (HR managers and administrators) decides. Levels left waiting past the escalation time move on; approvers can
  delegate. HR managers and administrators can override any level, or overturn a rejection, with a reason (audited
  as ``leave_overridden``). Nobody decides on their own request. Recruiters have no access to leave.
  Rejections need a note. Employees may cancel pending leave, or approved leave that has not started; HR managers and
  administrators may cancel any (approved leave needs a reason).
- Approved leave appears in attendance as on_leave / half_day_leave. Paid leave is not loss of pay; unpaid leave is.
"""

import copy
import logging
import math
import re
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from pymongo.database import Database
from pymongo.errors import BulkWriteError, DuplicateKeyError

from app.models import AUDIT_LOGS, DEPARTMENTS, EMPLOYEES, LEAVE_ADJUSTMENTS, LEAVE_REQUESTS, LEAVE_TYPES, USERS, new_id
from app.security import can_manage_leave
from app.services import leave_approvals as chain
from app.services import notifications

logger = logging.getLogger(__name__)
from app.schemas.leave import (
    LeaveAdjustmentCreate,
    LeaveApply,
    LeaveBalance,
    LeaveCancel,
    LeaveDelegationCreate,
    LeaveDecision,
    LeaveEmployeeRef,
    LeaveRequestPage,
    LeaveRequestRead,
    LeaveTypeCreate,
    LeaveTypeRead,
    LeaveTypeUpdate,
    WorkingDaysQuote,
)
from app.services.attendance import ensure_month_open, get_settings, holiday_map, leave_portions, today_ist
from app.services.employees import CURRENT_STATUSES, own_employee_record

OPEN_STATUSES = ("pending", "approved")
BACKDATE_LIMIT_DAYS = 30
WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

# Common Indian defaults. Admins can change quotas or add types; codes are permanent.
DEFAULT_TYPES = [
    {"code": "CL", "name": "Casual Leave", "annual_quota": 12, "paid": True, "allow_half_day": True, "counts_all_days": False},
    {"code": "SL", "name": "Sick Leave", "annual_quota": 12, "paid": True, "allow_half_day": True, "counts_all_days": False},
    {"code": "EL", "name": "Earned Leave", "annual_quota": 15, "paid": True, "allow_half_day": False, "counts_all_days": False},
    # Maternity Benefit Act, 1961 (as amended in 2017): 26 weeks, counted in calendar days.
    {"code": "ML", "name": "Maternity Leave", "annual_quota": 182, "paid": True, "allow_half_day": False, "counts_all_days": True},
    {"code": "LWP", "name": "Leave Without Pay", "annual_quota": None, "paid": False, "allow_half_day": True, "counts_all_days": False},
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _audit(db: Database, event: str, user: dict, **extra) -> None:
    db[AUDIT_LOGS].insert_one({"event": event, "user_id": user["_id"], "created_at": _now(), **extra})


# --- Leave types ----------------------------------------------------------------------------------

def ensure_default_types(db: Database) -> None:
    if db[LEAVE_TYPES].count_documents({}, limit=1):
        return
    try:
        db[LEAVE_TYPES].insert_many(
            [{"_id": new_id(), **item, "active": True, "created_at": _now()} for item in DEFAULT_TYPES], ordered=False
        )
    except (BulkWriteError, DuplicateKeyError):
        pass  # another request created them at the same moment


def _type_read(item: dict) -> LeaveTypeRead:
    return LeaveTypeRead(
        id=item["_id"], code=item["code"], name=item["name"], annual_quota=item.get("annual_quota"), paid=item["paid"],
        allow_half_day=item.get("allow_half_day", True), counts_all_days=item.get("counts_all_days", False),
        active=item.get("active", True), approval_chain=chain.chain_for(item),
    )


def list_types(db: Database, include_inactive: bool = False) -> list[LeaveTypeRead]:
    ensure_default_types(db)
    query = {} if include_inactive else {"active": True}
    return [_type_read(item) for item in db[LEAVE_TYPES].find(query).sort("code", 1)]


def _type_or_404(db: Database, type_id: str) -> dict:
    ensure_default_types(db)
    item = db[LEAVE_TYPES].find_one({"_id": type_id})
    if item is None:
        raise HTTPException(status_code=404, detail="Leave type not found.")
    return item


def create_type(db: Database, data: LeaveTypeCreate, user: dict) -> LeaveTypeRead:
    ensure_default_types(db)
    item = {"_id": new_id(), **data.model_dump(), "created_at": _now()}
    try:
        db[LEAVE_TYPES].insert_one(item)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail=f"A leave type with code {data.code} already exists.")
    _audit(db, "leave_type_created", user, leave_type_id=item["_id"], code=data.code)
    return _type_read(item)


def update_type(db: Database, type_id: str, data: LeaveTypeUpdate, user: dict) -> LeaveTypeRead:
    existing = _type_or_404(db, type_id)
    changes = data.model_dump(exclude_unset=True)
    for required in ("name", "paid", "allow_half_day", "counts_all_days", "active", "approval_chain"):
        if required in changes and changes[required] is None:
            raise HTTPException(status_code=422, detail=f"{required.replace('_', ' ').capitalize()} cannot be empty.")
    if changes:
        db[LEAVE_TYPES].update_one({"_id": type_id}, {"$set": {**changes, "updated_at": _now()}})
        _audit(db, "leave_type_updated", user, leave_type_id=type_id, code=existing["code"],
               before={key: existing.get(key) for key in changes}, after=changes)
    return _type_read(db[LEAVE_TYPES].find_one({"_id": type_id}))


# --- Counting days and balances -------------------------------------------------------------------

def _count_days(db: Database, leave_type: dict, start: str, end: str, half_day: str | None) -> tuple[float, list[str], dict[str, float]]:
    settings, holidays = get_settings(db), holiday_map(db, start, end)
    portions = leave_portions(start, end, half_day, leave_type.get("counts_all_days", False), settings, holidays)
    skipped = []
    current = date.fromisoformat(start)
    while current.isoformat() <= end:
        day = current.isoformat()
        if day not in portions:
            skipped.append(f"{current.strftime('%d %b')} ({WEEKDAY_NAMES[current.weekday()]}): {holidays.get(day, 'weekly off')}")
        current += timedelta(days=1)
    return sum(portions.values()), skipped, portions


def entitlement(leave_type: dict, employee: dict, year: int) -> float | None:
    quota = leave_type.get("annual_quota")
    if quota is None:
        return None
    joined = date.fromisoformat(employee["date_of_joining"])
    if joined.year > year:
        return 0.0
    if joined.year < year:
        return float(quota)
    months = 13 - joined.month  # the joining month counts in full
    return math.floor(quota * months / 12 * 2) / 2


def _balances(db: Database, employee: dict, year: int, types: list[dict] | None = None) -> list[LeaveBalance]:
    ensure_default_types(db)
    types = types if types is not None else list(db[LEAVE_TYPES].find({"active": True}).sort("code", 1))
    taken: dict[tuple[str, str], float] = {}
    for row in db[LEAVE_REQUESTS].find(
        {"employee_id": employee["_id"], "year": year, "status": {"$in": list(OPEN_STATUSES)}}, {"leave_type_id": 1, "status": 1, "days": 1}
    ):
        key = (row["leave_type_id"], row["status"])
        taken[key] = taken.get(key, 0.0) + row["days"]
    adjusted: dict[str, float] = {}
    for row in db[LEAVE_ADJUSTMENTS].find({"employee_id": employee["_id"], "year": year}, {"leave_type_id": 1, "days": 1}):
        adjusted[row["leave_type_id"]] = adjusted.get(row["leave_type_id"], 0.0) + row["days"]
    balances = []
    for leave_type in types:
        entitled = entitlement(leave_type, employee, year)
        used, pending = taken.get((leave_type["_id"], "approved"), 0.0), taken.get((leave_type["_id"], "pending"), 0.0)
        adjustments = adjusted.get(leave_type["_id"], 0.0)
        available = None if entitled is None else entitled + adjustments - used - pending
        balances.append(LeaveBalance(
            leave_type=_type_read(leave_type), year=year, entitled=entitled, adjustments=adjustments,
            used=used, pending=pending, available=available,
        ))
    return balances


def _employee_or_404(db: Database, employee_id: str) -> dict:
    employee = db[EMPLOYEES].find_one({"_id": employee_id})
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return employee


def employee_balances(db: Database, employee_id: str, year: int) -> list[LeaveBalance]:
    return _balances(db, _employee_or_404(db, employee_id), year)


def my_balances(db: Database, user: dict, year: int) -> list[LeaveBalance]:
    return _balances(db, own_employee_record(db, user), year)


def add_adjustment(db: Database, employee_id: str, data: LeaveAdjustmentCreate, user: dict) -> list[LeaveBalance]:
    employee = _employee_or_404(db, employee_id)
    leave_type = _type_or_404(db, data.leave_type_id)
    if leave_type.get("annual_quota") is None:
        raise HTTPException(status_code=422, detail=f"{leave_type['name']} has no limit, so it has no balance to adjust.")
    db[LEAVE_ADJUSTMENTS].insert_one({
        "_id": new_id(), "employee_id": employee_id, "leave_type_id": leave_type["_id"], "year": data.year,
        "days": data.days, "reason": data.reason.strip(), "created_by": user["_id"], "created_at": _now(),
    })
    _audit(db, "leave_balance_adjusted", user, employee_id=employee_id, leave_type=leave_type["code"],
           year=data.year, days=data.days, reason=data.reason.strip())
    return _balances(db, employee, data.year)


# --- Serialising requests -------------------------------------------------------------------------

def _is_own_request(request: dict, viewer: dict, employee: dict | None) -> bool:
    """Whether this request is the viewer's own leave. HR accounts aren't linked to an employee record the way
    employee accounts are, so the record's account and work email count too."""
    if viewer.get("employee_id") and viewer["employee_id"] == request["employee_id"]:
        return True
    if employee is None:
        return False
    if employee.get("user_id") and employee["user_id"] == viewer.get("_id"):
        return True
    email = (employee.get("email") or "").strip().lower()
    return bool(email) and email == (viewer.get("email") or "").strip().lower()


def _can_cancel(request: dict, viewer: dict, today: str) -> bool:
    if request["status"] not in OPEN_STATUSES:
        return False
    if can_manage_leave(viewer):
        return True
    if viewer.get("role") != "employee" or viewer.get("employee_id") != request["employee_id"]:
        return False
    return request["status"] == "pending" or request["start_date"] > today


def _viewer_delegators(db: Database, viewer: dict, today: str) -> list[str]:
    own = viewer.get("employee_id") if viewer.get("role") == "employee" else None
    return chain.active_delegators(db, own, today)


def _involved(request: dict, viewer: dict, delegators: list[str]) -> bool:
    """Whether the viewer may see a request they don't own: HR managers and administrators, an approver at any of its
    levels (skipped ones included, e.g. a manager who has left), or someone handling such an approver's approvals.
    Everyone else is told it doesn't exist, so its status and approvers stay private."""
    if can_manage_leave(viewer):
        return True
    mine = viewer.get("employee_id") if viewer.get("role") == "employee" else None
    if not mine:
        return False
    approvers = {step.get("approver_employee_id") for step in request.get("approval_steps") or []} - {None}
    return mine in approvers or bool(approvers & set(delegators))


def _ensure_chain(db: Database, request: dict) -> dict:
    """Requests applied for before approval chains existed get one the first time they are seen pending."""
    if request.get("status") != "pending" or request.get("approval_steps"):
        return request
    employee = db[EMPLOYEES].find_one({"_id": request["employee_id"]}, {"manager_id": 1})
    if employee is None:
        return request
    leave_type = db[LEAVE_TYPES].find_one({"_id": request["leave_type_id"]}) or {}
    fields = chain.new_chain(db, employee, leave_type, _now())
    db[LEAVE_REQUESTS].update_one({"_id": request["_id"], "status": "pending", "approval_steps": {"$exists": False}}, {"$set": fields})
    return db[LEAVE_REQUESTS].find_one({"_id": request["_id"]}) or request


def _ensure_chains(db: Database, query: dict) -> None:
    for request in db[LEAVE_REQUESTS].find({**query, "status": "pending", "approval_steps": {"$exists": False}}).limit(500):
        _ensure_chain(db, request)


def _serialize(db: Database, requests: list[dict], viewer: dict) -> list[LeaveRequestRead]:
    requests = [_ensure_chain(db, r) for r in requests]
    steps = [step for r in requests for step in r.get("approval_steps") or []]
    approver_ids = {step[key] for step in steps for key in ("approver_employee_id", "on_behalf_of") if step.get(key)}
    employee_ids = list({r["employee_id"] for r in requests} | approver_ids)
    employees = {e["_id"]: e for e in db[EMPLOYEES].find({"_id": {"$in": employee_ids}})}
    names = {key: value.get("full_name", "Unknown employee") for key, value in employees.items()}
    department_ids = list({e["department_id"] for e in employees.values() if e.get("department_id")})
    departments = {d["_id"]: d["name"] for d in db[DEPARTMENTS].find({"_id": {"$in": department_ids}}, {"name": 1})}
    types = {t["_id"]: t for t in db[LEAVE_TYPES].find({"_id": {"$in": list({r["leave_type_id"] for r in requests})}})}
    user_ids = list({r[key] for r in requests for key in ("decided_by", "cancelled_by") if r.get(key)}
                    | {step["decided_by"] for step in steps if step.get("decided_by")})
    emails = {u["_id"]: u["email"] for u in db[USERS].find({"_id": {"$in": user_ids}}, {"email": 1})}
    today = today_ist().isoformat()
    delegators = _viewer_delegators(db, viewer, today)
    items = []
    for request in requests:
        employee = employees.get(request["employee_id"], {})
        own = _is_own_request(request, viewer, employees.get(request["employee_id"]))
        how, behalf = chain.authority(request, viewer, own, delegators)
        approval, waiting = chain.describe(request, names, emails)
        items.append(LeaveRequestRead(
            id=request["_id"],
            employee=LeaveEmployeeRef(
                id=request["employee_id"], employee_code=employee.get("employee_code", "—"),
                full_name=employee.get("full_name", "Unknown employee"),
                department_name=departments.get(employee.get("department_id")), manager_id=employee.get("manager_id"),
            ),
            leave_type=_type_read(types[request["leave_type_id"]]),
            start_date=request["start_date"], end_date=request["end_date"], half_day=request.get("half_day"),
            days=request["days"], reason=request["reason"], status=request["status"], applied_at=request["applied_at"],
            decided_by=emails.get(request.get("decided_by")), decided_at=request.get("decided_at"),
            decision_note=request.get("decision_note"),
            cancelled_by=emails.get(request.get("cancelled_by")), cancelled_at=request.get("cancelled_at"),
            cancel_reason=request.get("cancel_reason"),
            can_cancel=_can_cancel(request, viewer, today),
            can_decide=how is not None, decide_as=how, on_behalf_of=names.get(behalf) if behalf else None,
            can_override=request["status"] == "rejected" and not own and can_manage_leave(viewer),
            approval=approval, waiting_for=waiting, overridden=bool(request.get("overridden")),
        ))
    return items


def request_view(db: Database, request_id: str, viewer: dict) -> LeaveRequestRead:
    """One request as the viewer sees it (who it waits for, whether they can decide). Used by the assistant.
    404 for a request that is neither the viewer's own nor one they are involved in."""
    request = _ensure_chain(db, _request_or_404(db, request_id))
    employee = db[EMPLOYEES].find_one({"_id": request["employee_id"]})
    if not _is_own_request(request, viewer, employee) and not _involved(
            request, viewer, _viewer_delegators(db, viewer, today_ist().isoformat())):
        raise HTTPException(status_code=404, detail="Leave request not found.")
    return _serialize(db, [request], viewer)[0]


def _request_or_404(db: Database, request_id: str) -> dict:
    request = db[LEAVE_REQUESTS].find_one({"_id": request_id})
    if request is None:
        raise HTTPException(status_code=404, detail="Leave request not found.")
    return request


# --- Applying -------------------------------------------------------------------------------------

def _validate_dates(employee: dict, leave_type: dict, start: date, end: date, half_day: str | None) -> None:
    """Every rule that does not need the database beyond the employee and type. Shared by quote and apply."""
    if not leave_type.get("active", True):
        raise HTTPException(status_code=422, detail=f"{leave_type['name']} is no longer available.")
    if end < start:
        raise HTTPException(status_code=422, detail="The end date cannot be before the start date.")
    if start.year != end.year:
        raise HTTPException(status_code=422, detail="Leave cannot cross into the next year. Apply separately for each year.")
    if half_day and start != end:
        raise HTTPException(status_code=422, detail="A half day must start and end on the same date.")
    if half_day and not leave_type.get("allow_half_day", True):
        raise HTTPException(status_code=422, detail=f"{leave_type['name']} cannot be taken as a half day.")
    today = today_ist()
    if start.isoformat() < employee["date_of_joining"]:
        raise HTTPException(status_code=422, detail="Leave cannot start before your joining date.")
    if employee.get("date_of_exit") and end.isoformat() > employee["date_of_exit"]:
        raise HTTPException(status_code=422, detail=f"Leave cannot go past your last working day ({employee['date_of_exit']}).")
    if start < today - timedelta(days=BACKDATE_LIMIT_DAYS):
        raise HTTPException(status_code=422, detail=f"Leave can be applied for at most {BACKDATE_LIMIT_DAYS} days in the past. Contact HR for older dates.")
    if start.year > today.year + 1:
        raise HTTPException(status_code=422, detail="You can apply for leave this year and next year only.")


def quote(db: Database, user: dict, leave_type_id: str, start: date, end: date, half_day: str | None) -> WorkingDaysQuote:
    leave_type = _type_or_404(db, leave_type_id)
    _validate_dates(own_employee_record(db, user), leave_type, start, end, half_day)
    days, skipped, _ = _count_days(db, leave_type, start.isoformat(), end.isoformat(), half_day)
    return WorkingDaysQuote(days=days, skipped=skipped)


def _months(start: str, end: str) -> list[str]:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    months, current = [], first.replace(day=1)
    while current <= last:
        months.append(current.isoformat()[:7])
        current = (current + timedelta(days=32)).replace(day=1)
    return months


def apply(db: Database, user: dict, data: LeaveApply) -> LeaveRequestRead:
    employee = own_employee_record(db, user)
    if employee["status"] not in CURRENT_STATUSES:
        raise HTTPException(status_code=403, detail="Only current employees can apply for leave.")
    leave_type = _type_or_404(db, data.leave_type_id)
    _validate_dates(employee, leave_type, data.start_date, data.end_date, data.half_day)
    start, end = data.start_date.isoformat(), data.end_date.isoformat()
    days, _, portions = _count_days(db, leave_type, start, end, data.half_day)
    if days == 0:
        raise HTTPException(status_code=422, detail="Those dates are all weekly offs or holidays, so no leave is needed.")
    ensure_month_open(db, _months(start, end))
    clash = db[LEAVE_REQUESTS].find_one({
        "employee_id": employee["_id"], "status": {"$in": list(OPEN_STATUSES)}, "start_date": {"$lte": end}, "end_date": {"$gte": start},
    })
    if clash:
        raise HTTPException(
            status_code=409,
            detail=f"You already have {clash['status']} leave from {clash['start_date']} to {clash['end_date']} that overlaps these dates.",
        )
    balance = _balances(db, employee, data.start_date.year, [leave_type])[0]
    if balance.available is not None and days > balance.available:
        raise HTTPException(
            status_code=422,
            detail=f"Not enough {leave_type['name']}: {balance.available:g} day(s) available, {days:g} requested.",
        )
    request = {
        "_id": new_id(), "employee_id": employee["_id"], "leave_type_id": leave_type["_id"], "start_date": start, "end_date": end,
        "half_day": data.half_day, "days": days, "year": data.start_date.year, "reason": data.reason.strip(),
        # Snapshot of how the days were counted, used by attendance and payroll (see attendance.approved_leave_map).
        "paid": leave_type["paid"], "covered": [{"date": day, "portion": portion} for day, portion in sorted(portions.items())],
        "status": "pending", "applied_by": user["_id"], "applied_at": _now(), "updated_at": _now(),
        **chain.new_chain(db, employee, leave_type, _now()),
    }
    db[LEAVE_REQUESTS].insert_one(request)
    # The checks above and the insert are separate steps. Re-check now that this request is stored, so two
    # simultaneous applications (double click, two tabs) can never both get through. If both collide, both are undone.
    raced = db[LEAVE_REQUESTS].find_one({
        "_id": {"$ne": request["_id"]}, "employee_id": employee["_id"], "status": {"$in": list(OPEN_STATUSES)},
        "start_date": {"$lte": end}, "end_date": {"$gte": start},
    })
    recheck = _balances(db, employee, data.start_date.year, [leave_type])[0]
    if raced or (recheck.available is not None and recheck.available < 0):
        db[LEAVE_REQUESTS].delete_one({"_id": request["_id"]})
        raise HTTPException(status_code=409, detail="Another leave request was submitted at the same moment. Refresh and try again.")
    _audit(db, "leave_applied", user, employee_id=employee["_id"], leave_request_id=request["_id"],
           leave_type=leave_type["code"], start_date=start, end_date=end, days=days)
    _notify_applied(db, employee, leave_type, request)
    return _serialize(db, [request], user)[0]


# --- Notifications (called after the change is saved; never raises) -----------------------------

def _describe(request: dict, leave_type: dict | None = None) -> str:
    name = (leave_type or {}).get("name") or "Leave"
    dates = request["start_date"] if request["start_date"] == request["end_date"] else f"{request['start_date']} to {request['end_date']}"
    return f"{name}, {dates} ({request['days']:g} day{'s' if request['days'] != 1 else ''})"


def _notify_applied(db: Database, employee: dict, leave_type: dict, request: dict) -> None:
    try:
        _send_applied(db, employee, leave_type, request)
    except Exception:  # noqa: BLE001 - the leave change is already saved; never fail it over a notification
        logger.exception("Could not notify approvers about leave request %s", request.get("_id"))


def _send_applied(db: Database, employee: dict, leave_type: dict, request: dict) -> None:
    notifications.notify(
        db, chain.approver_user_ids(db, request, employee.get("user_id"), today_ist().isoformat()), "leave_requested",
        f"{employee.get('full_name', 'An employee')} applied for leave",
        _describe(request, leave_type) + (f". Reason: {request['reason']}" if request.get("reason") else ""),
        "/leave",
    )


def _notify_employee(db: Database, request: dict, actor: dict, type: str, title: str, note: str | None) -> None:
    try:
        _send_to_employee(db, request, actor, type, title, note)
    except Exception:  # noqa: BLE001 - the leave change is already saved; never fail it over a notification
        logger.exception("Could not notify the employee about leave request %s", request.get("_id"))


def _send_to_employee(db: Database, request: dict, actor: dict, type: str, title: str, note: str | None) -> None:
    owner = notifications.user_id_for_employee(db, request["employee_id"])
    if owner and owner != actor["_id"]:
        leave_type = db[LEAVE_TYPES].find_one({"_id": request["leave_type_id"]}, {"name": 1})
        notifications.notify(db, [owner], type, title, _describe(request, leave_type) + (f". Note: {note}" if note else ""), "/leave")


# --- Deciding and cancelling ----------------------------------------------------------------------

def _notify_level(db: Database, request: dict, employee: dict | None, title_suffix: str = "applied for leave") -> None:
    """Tell whoever the request now waits for (approver and their delegate, or HR). Never raises."""
    try:
        leave_type = db[LEAVE_TYPES].find_one({"_id": request["leave_type_id"]}, {"name": 1})
        notifications.notify(
            db, chain.approver_user_ids(db, request, (employee or {}).get("user_id"), today_ist().isoformat()), "leave_requested",
            f"{(employee or {}).get('full_name', 'An employee')} {title_suffix}",
            _describe(request, leave_type) + (f". Reason: {request['reason']}" if request.get("reason") else ""), "/leave",
        )
    except Exception:  # noqa: BLE001 - the leave change is already saved; never fail it over a notification
        logger.exception("Could not notify the next approver about leave request %s", request.get("_id"))


def _after_change(action, request_id: str) -> None:
    """Run notifications for a leave change that is already saved. Never raises."""
    try:
        action()
    except Exception:  # noqa: BLE001 - the leave change is already saved; never fail it over a notification
        logger.exception("Could not send leave notifications for request %s", request_id)


def _check_approvable(db: Database, request: dict, employee: dict) -> None:
    """What must hold when leave becomes approved (it changes attendance and pay)."""
    if employee.get("status") not in CURRENT_STATUSES:
        raise HTTPException(status_code=409, detail="This person has left the company, so the leave can't be approved.")
    leave_type = _type_or_404(db, request["leave_type_id"])
    ensure_month_open(db, _months(request["start_date"], request["end_date"]))
    balance = _balances(db, employee, request["year"], [leave_type])[0]
    held = request["days"] if request["status"] not in OPEN_STATUSES else 0  # a rejected request holds no days
    if balance.available is not None and balance.available - held < 0:  # open requests (this one included) are deducted
        raise HTTPException(status_code=422, detail=f"Approving would exceed the {leave_type['name']} balance. Adjust the balance first.")


def decide(db: Database, request_id: str, data: LeaveDecision, user: dict) -> LeaveRequestRead:
    """Approve or reject the level the request is waiting at. The approver, their delegate, or HR (at the HR level)
    decide normally; an HR manager or administrator at any other level decides as an override (reason required).
    Approving the last level approves the request; a rejection at any level rejects it."""
    request = _ensure_chain(db, _request_or_404(db, request_id))
    employee = db[EMPLOYEES].find_one({"_id": request["employee_id"]})
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    own = _is_own_request(request, user, employee)
    if own:
        raise HTTPException(status_code=403, detail="You can't decide on your own leave request.")
    delegators = _viewer_delegators(db, user, today_ist().isoformat())
    if not _involved(request, user, delegators):  # before any status or approver is revealed
        raise HTTPException(status_code=404, detail="Leave request not found.")
    if request["status"] == "rejected" and data.decision == "approve" and can_manage_leave(user):
        return _overturn_rejection(db, request, employee, data, user)
    if request["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"This request is already {request['status']}.")
    how, behalf = chain.authority(request, user, own, delegators)
    waiting = _serialize(db, [request], user)[0].waiting_for
    if how is None:
        raise HTTPException(status_code=403, detail=f"This request is waiting for {waiting}. Only they (or someone they "
                                                     "delegated to) or an HR manager can decide it.")
    note = (data.note or "").strip() or None
    override = how == "override"
    if override and len(note or "") < 3:
        raise HTTPException(status_code=422, detail=f"An override needs a reason: say why you are deciding instead of {waiting}.")
    index, now = request["current_step"], _now()
    steps = copy.deepcopy(request["approval_steps"])
    bypassed = steps[index].get("approver_employee_id")
    approved = data.decision == "approve"
    steps[index].update(status="approved" if approved else "rejected", decided_by=user["_id"], decided_at=now, note=note,
                        on_behalf_of=behalf, override=override, decided_as=how)
    next_index = chain.activate(db, steps, index + 1, employee, now, finish_when_done=True) if approved and not override else None
    status = "pending" if next_index is not None else ("approved" if approved else "rejected")
    if status != "pending":
        for later in steps[index + 1:]:
            if later["status"] == "waiting":
                later.update(status="skipped", skip_reason="overridden" if override else "not_needed", decided_at=now)
    if status == "approved":
        _check_approvable(db, request, employee)
    fields = {**chain.position(steps, next_index), "status": status, "updated_at": now}
    if status != "pending":
        fields.update(decided_by=user["_id"], decided_at=now, decision_note=note, overridden=override)
    result = db[LEAVE_REQUESTS].update_one({"_id": request_id, "status": "pending", "current_step": index}, {"$set": fields})
    if result.modified_count != 1:
        raise HTTPException(status_code=409, detail="Someone else acted on this request a moment ago. Refresh to see it.")
    level = steps[index]["kind"]
    if override:
        # Who, when and why: kept separately so overrides can be reviewed on their own.
        _audit(db, "leave_overridden", user, actor_email=user.get("email"), actor_role=user.get("role"),
               employee_id=request["employee_id"], leave_request_id=request_id, decision=data.decision, level=level,
               bypassed_approver_employee_id=bypassed, waiting_for=waiting, reason=note)
    saved = _request_or_404(db, request_id)
    view = _serialize(db, [saved], user)[0]
    if status == "pending":
        _audit(db, "leave_level_approved", user, employee_id=request["employee_id"], leave_request_id=request_id,
               level=level, decided_as=how, on_behalf_of=behalf, note=note)
        _notify_level(db, saved, employee, "applied for leave (approved at the previous level)")
        _after_change(lambda: notifications.notify(
            db, [notifications.user_id_for_employee(db, request["employee_id"])], "leave_progress",
            "Your leave moved to the next approver", f"{_describe(saved)}. Now waiting for {view.waiting_for}.", "/leave",
        ), request_id)
    else:
        _audit(db, f"leave_{status}", user, employee_id=request["employee_id"], leave_request_id=request_id, note=note,
               level=level, decided_as=how, on_behalf_of=behalf, override=override)
        _notify_employee(db, request, user, f"leave_{status}", f"Your leave was {status}", note)
        if override and bypassed:
            _after_change(lambda: notifications.notify(
                db, [notifications.user_id_for_employee(db, bypassed)], "leave_overridden",
                f"HR decided {employee.get('full_name', 'an employee')}'s leave",
                f"{_describe(saved)} was {status} by HR while it waited for you. Reason: {note}", "/leave",
            ), request_id)
    return view


def _overturn_rejection(db: Database, request: dict, employee: dict, data: LeaveDecision, user: dict) -> LeaveRequestRead:
    """An HR manager or administrator approves leave that was rejected (a dispute). Reason required; audited."""
    note = (data.note or "").strip()
    if len(note) < 3:
        raise HTTPException(status_code=422, detail="Give a reason for overturning the rejection.")
    clash = db[LEAVE_REQUESTS].find_one({
        "_id": {"$ne": request["_id"]}, "employee_id": request["employee_id"], "status": {"$in": list(OPEN_STATUSES)},
        "start_date": {"$lte": request["end_date"]}, "end_date": {"$gte": request["start_date"]},
    })
    if clash:
        raise HTTPException(status_code=409, detail=f"The employee now has {clash['status']} leave from {clash['start_date']} "
                                                     f"to {clash['end_date']} on these dates. Cancel it first.")
    _check_approvable(db, request, employee)
    now = _now()
    step = {"kind": "hr", "status": "approved", "override": True, "decided_by": user["_id"], "decided_at": now,
            "note": note, "decided_as": "override"}
    result = db[LEAVE_REQUESTS].update_one(
        {"_id": request["_id"], "status": "rejected"},
        {"$set": {"status": "approved", "decided_by": user["_id"], "decided_at": now, "decision_note": note, "overridden": True,
                  "updated_at": now, "previous_decision": {"status": "rejected", "decided_by": request.get("decided_by"),
                                                            "decided_at": request.get("decided_at"), "note": request.get("decision_note")}},
         "$push": {"approval_steps": step}},
    )
    if result.modified_count != 1:
        raise HTTPException(status_code=409, detail="This request changed a moment ago. Refresh to see it.")
    _audit(db, "leave_overridden", user, actor_email=user.get("email"), actor_role=user.get("role"),
           employee_id=request["employee_id"], leave_request_id=request["_id"], decision="approve", level="rejected",
           previous_decided_by=request.get("decided_by"), reason=note)
    _audit(db, "leave_approved", user, employee_id=request["employee_id"], leave_request_id=request["_id"], note=note, override=True)
    _notify_employee(db, request, user, "leave_approved", "Your leave was approved after HR review", note)
    if request.get("decided_by") and request["decided_by"] != user["_id"]:
        _after_change(lambda: notifications.notify(
            db, [request["decided_by"]], "leave_overridden", "HR approved leave you rejected",
            f"{employee.get('full_name', 'An employee')}: {_describe(request)}. Reason: {note}", "/leave",
        ), request["_id"])
    return _serialize(db, [_request_or_404(db, request["_id"])], user)[0]


def escalate_overdue(db: Database) -> int:
    """Background job: move requests on from a level that can no longer act (the approver left or lost their
    account) or that waited past the escalation time. HR, the last level, never moves. Idempotent."""
    _ensure_chains(db, {})
    now = _now()
    overdue = {r["_id"]: r for r in db[LEAVE_REQUESTS].find({"status": "pending", "current_due_at": {"$lte": now}}).limit(500)}
    approvers = db[LEAVE_REQUESTS].distinct("current_approver_employee_id", {"status": "pending", "current_approver_employee_id": {"$ne": None}})
    stuck = [a for a in approvers if chain.approver_problem(db, a, "") in ("left", "no_account")]
    for request in db[LEAVE_REQUESTS].find({"status": "pending", "current_approver_employee_id": {"$in": stuck}}).limit(500):
        overdue.setdefault(request["_id"], request)
    moved = 0
    for request in overdue.values():
        index, steps = request.get("current_step"), copy.deepcopy(request.get("approval_steps") or [])
        if index is None or index >= len(steps) or steps[index]["kind"] == "hr":
            continue
        employee = db[EMPLOYEES].find_one({"_id": request["employee_id"]})
        if employee is None:
            continue
        problem = chain.approver_problem(db, steps[index].get("approver_employee_id"), employee["_id"])
        if problem:
            steps[index].update(status="skipped", skip_reason=problem, decided_at=now)
        else:
            steps[index].update(status="escalated", skip_reason="no_response", decided_at=now)
        next_index = chain.activate(db, steps, index + 1, employee, now)
        result = db[LEAVE_REQUESTS].update_one(
            {"_id": request["_id"], "status": "pending", "current_step": index},
            {"$set": {**chain.position(steps, next_index), "updated_at": now}},
        )
        if result.modified_count != 1:
            continue
        moved += 1
        db[AUDIT_LOGS].insert_one({"event": "leave_escalated", "user_id": None, "employee_id": request["employee_id"],
                                   "leave_request_id": request["_id"], "from_level": steps[index]["kind"],
                                   "reason": steps[index]["skip_reason"], "to_level": steps[next_index]["kind"], "created_at": now})
        saved = db[LEAVE_REQUESTS].find_one({"_id": request["_id"]})
        _notify_level(db, saved, employee, "is waiting for a leave decision (escalated)")
    return moved


def cancel(db: Database, request_id: str, data: LeaveCancel, user: dict) -> LeaveRequestRead:
    request = _request_or_404(db, request_id)
    if not can_manage_leave(user) and (user.get("role") != "employee" or user.get("employee_id") != request["employee_id"]):
        raise HTTPException(status_code=403, detail="You can only cancel your own leave.")
    if request["status"] not in OPEN_STATUSES:
        raise HTTPException(status_code=409, detail=f"This request is already {request['status']}.")
    if not _can_cancel(request, user, today_ist().isoformat()):
        raise HTTPException(status_code=409, detail="This leave has already started. Ask HR to cancel it.")
    reason = (data.reason or "").strip() or None
    if can_manage_leave(user) and request["status"] == "approved" and not reason:
        raise HTTPException(status_code=422, detail="Please give a reason for cancelling approved leave.")
    if request["status"] == "approved":  # pending leave never affected pay
        ensure_month_open(db, _months(request["start_date"], request["end_date"]))
    result = db[LEAVE_REQUESTS].update_one(
        {"_id": request_id, "status": request["status"]},
        {"$set": {"status": "cancelled", "cancelled_by": user["_id"], "cancelled_at": _now(), "cancel_reason": reason, "updated_at": _now()}},
    )
    if result.modified_count != 1:
        raise HTTPException(status_code=409, detail="This request changed a moment ago. Refresh to see it.")
    _audit(db, "leave_cancelled", user, employee_id=request["employee_id"], leave_request_id=request_id,
           previous_status=request["status"], reason=reason)
    _notify_employee(db, request, user, "leave_cancelled", "Your leave was cancelled", reason)
    return _serialize(db, [_request_or_404(db, request_id)], user)[0]


# --- Lists ----------------------------------------------------------------------------------------

def _page(db: Database, query: dict, order: list, viewer: dict, page: int, page_size: int, counts: dict) -> LeaveRequestPage:
    total = db[LEAVE_REQUESTS].count_documents(query)
    rows = list(db[LEAVE_REQUESTS].find(query).sort(order).skip((page - 1) * page_size).limit(page_size))
    return LeaveRequestPage(items=_serialize(db, rows, viewer), total=total, page=page, page_size=page_size, counts=counts)


def _status_counts(db: Database, query: dict) -> dict[str, int]:
    counts = {status: 0 for status in ("pending", "approved", "rejected", "cancelled")}
    for row in db[LEAVE_REQUESTS].aggregate([{"$match": query}, {"$group": {"_id": "$status", "count": {"$sum": 1}}}]):
        counts[row["_id"]] = row["count"]
    return counts


def my_requests(db: Database, user: dict, year: int, page: int, page_size: int) -> LeaveRequestPage:
    employee = own_employee_record(db, user)
    query = {"employee_id": employee["_id"], "year": year}
    return _page(db, query, [("start_date", -1), ("_id", 1)], user, page, page_size, _status_counts(db, query))


def team_requests(db: Database, user: dict, status_filter: str, page: int, page_size: int) -> LeaveRequestPage:
    """The approver's queue: pending requests waiting for them (or for someone whose approvals they hold today),
    soonest first; other statuses: their direct reports' requests and requests they were an approver on."""
    manager = own_employee_record(db, user)
    report_ids = [e["_id"] for e in db[EMPLOYEES].find({"manager_id": manager["_id"]}, {"_id": 1})]
    _ensure_chains(db, {"employee_id": {"$in": report_ids}})
    acting_for = [manager["_id"], *chain.active_delegators(db, manager["_id"], today_ist().isoformat())]
    queue = {"status": "pending", "current_approver_employee_id": {"$in": acting_for}}
    history = {"$or": [{"employee_id": {"$in": report_ids}}, {"approval_steps.approver_employee_id": manager["_id"]}]}
    counts = {**_status_counts(db, history), "pending": db[LEAVE_REQUESTS].count_documents(queue)}
    if status_filter == "pending":
        return _page(db, queue, [("start_date", 1), ("_id", 1)], user, page, page_size, counts)
    return _page(db, {**history, "status": status_filter}, [("start_date", -1), ("_id", 1)], user, page, page_size, counts)


def list_requests(
    db: Database, viewer: dict, *, status_filter: str | None, employee_id: str | None, department_id: str | None,
    q: str | None, start: date | None, end: date | None, page: int, page_size: int, waiting_for_hr: bool = False,
) -> LeaveRequestPage:
    _ensure_chains(db, {})
    query: dict = {}
    employee_filter: dict = {}
    if department_id:
        employee_filter["department_id"] = department_id
    if q and q.strip():
        pattern = {"$regex": re.escape(q.strip()), "$options": "i"}
        employee_filter["$or"] = [{"full_name": pattern}, {"employee_code": pattern}, {"email": pattern}]
    if employee_filter:
        ids = [e["_id"] for e in db[EMPLOYEES].find(employee_filter, {"_id": 1})]
        query["employee_id"] = {"$in": [i for i in ids if not employee_id or i == employee_id]}
    elif employee_id:
        query["employee_id"] = employee_id
    if end:
        query["start_date"] = {"$lte": end.isoformat()}
    if start:
        query["end_date"] = {"$gte": start.isoformat()}
    counts = _status_counts(db, query)
    if waiting_for_hr:  # the HR queue: requests whose chain reached the HR level
        query.update(status="pending", current_level="hr")
    elif status_filter:
        query["status"] = status_filter
    # Queues of pending requests (the HR queue too) show the soonest leave first; history shows the latest first.
    soonest_first = waiting_for_hr or status_filter == "pending"
    order = [("start_date", 1), ("_id", 1)] if soonest_first else [("start_date", -1), ("_id", 1)]
    return _page(db, query, order, viewer, page, page_size, counts)


# --- Delegation (self-service) ---------------------------------------------------------------------

def my_delegations(db: Database, user: dict) -> list[dict]:
    return chain.list_delegations(db, today_ist().isoformat(), own_employee_record(db, user)["_id"])


def delegate_my_approvals(db: Database, user: dict, data: LeaveDelegationCreate) -> dict:
    """A manager hands their leave approvals to a colleague for a period (for example while on leave)."""
    me = own_employee_record(db, user)
    if data.delegator_employee_id and data.delegator_employee_id != me["_id"]:
        raise HTTPException(status_code=403, detail="You can only hand over your own approvals.")
    if not db[EMPLOYEES].count_documents({"manager_id": me["_id"], "status": {"$in": list(CURRENT_STATUSES)}}, limit=1):
        raise HTTPException(status_code=422, detail="Nobody reports to you, so you have no leave approvals to hand over.")
    # The same colleagues the screen offers, checked here too: the API must not hand a team's leave to anyone at all.
    if not db[EMPLOYEES].count_documents({**_delegate_query(me), "_id": data.delegate_employee_id}, limit=1):
        raise HTTPException(status_code=422, detail="Choose a colleague close to your team: your manager, a peer, "
                                                    "someone in your team or in your department.")
    return chain.create_delegation(db, user, me["_id"], data.delegate_employee_id, data.start_date, data.end_date,
                                   data.note, today_ist())


def revoke_my_delegation(db: Database, user: dict, delegation_id: str) -> dict:
    me = own_employee_record(db, user)
    return chain.revoke_delegation(db, user, delegation_id, today_ist().isoformat(), only_delegator=me["_id"])


def delegate_candidates(db: Database, user: dict) -> list[dict]:
    """Who a manager can hand approvals to: their own manager, peers, direct reports and department colleagues who
    can sign in. Not the whole directory (least privilege)."""
    me = own_employee_record(db, user)
    rows = db[EMPLOYEES].find(_delegate_query(me), {"full_name": 1}).sort("full_name", 1).limit(200)
    return [{"id": row["_id"], "name": row.get("full_name", "Unknown employee")} for row in rows]


def _delegate_query(me: dict) -> dict:
    """Current colleagues near ``me`` who can sign in: their manager, peers, direct reports and department."""
    near = [{"manager_id": me["_id"]}]
    if me.get("manager_id"):
        near += [{"_id": me["manager_id"]}, {"manager_id": me["manager_id"]}]
    if me.get("department_id"):
        near.append({"department_id": me["department_id"]})
    return {"$or": near, "_id": {"$ne": me["_id"]}, "status": {"$in": list(CURRENT_STATUSES)}, "user_id": {"$nin": [None, ""]}}


def approved_leave_dates(db: Database, emails: list[str], start: date, end: date) -> set[str]:
    """ISO dates between ``start`` and ``end`` on which any of these people (by work email) has approved leave.

    Half days count as away (an interview can't be fitted around them safely). Uses each request's ``covered`` snapshot;
    requests from before it existed use their whole date range.
    """
    wanted = [email.strip().lower() for email in emails if email and "@" in email]
    if not wanted:
        return set()
    ids = [row["_id"] for row in db[EMPLOYEES].find({"email": {"$in": wanted}}, {"_id": 1})]
    if not ids:
        return set()
    first, last = start.isoformat(), end.isoformat()
    days: set[str] = set()
    for request in db[LEAVE_REQUESTS].find({"employee_id": {"$in": ids}, "status": "approved",
                                            "start_date": {"$lte": last}, "end_date": {"$gte": first}},
                                           {"covered": 1, "start_date": 1, "end_date": 1}):
        covered = [item["date"] for item in request.get("covered") or [] if item.get("date")]
        if not covered:
            day, stop = date.fromisoformat(request["start_date"]), date.fromisoformat(request["end_date"])
            while day <= stop:
                covered.append(day.isoformat())
                day += timedelta(days=1)
        days.update(d for d in covered if first <= d <= last)
    return days
