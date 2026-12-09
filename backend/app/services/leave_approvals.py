"""Leave approval workflow: who decides a request, in what order, and what happens when nobody can or does.

Modelled on how Indian HR systems (Keka, greytHR, Zoho People) and SAP SuccessFactors route leave:

- **Approval chain per leave type** (administrators set it): the reporting manager, optionally the skip-level manager
  (the manager's manager) and optionally HR. The default is the reporting manager only: HR is not part of everyday
  approvals. Levels act in order; the request is approved when the last level approves, rejected at the first "no".
- **Nobody to act at a level** (no manager, the manager has no account or has left, or it would be the applicant):
  that level is skipped and the reason recorded. When no level is left the request goes to **HR** (HR managers and
  administrators), so a request never gets stuck (for example a VP with no manager).
- **Escalation:** a manager level not acted on within ``escalation_days`` (admin setting, 0 = off) moves on to the next
  level and finally to HR. HR is the last level and is never skipped or approved automatically.
- **Delegation:** an approver can hand their approvals to a colleague for a date range (holidays); the delegate acts
  for them and the decision records both.
- **Override:** HR managers and administrators can approve or reject at any level, with a reason. It is audited as an
  override and shown on the request.

This module holds the chain and delegation logic; ``services/leave.py`` applies decisions and sends notifications.
"""

from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from pymongo.database import Database

from app.models import AUDIT_LOGS, EMPLOYEES, LEAVE_DELEGATIONS, LEAVE_REQUESTS, SETTINGS, USERS, new_id
from app.security import can_manage_leave
from app.services import notifications

SETTINGS_ID = "leave"
DEFAULT_ESCALATION_DAYS = 3
MAX_DELEGATION_DAYS = 92
KINDS = ("manager", "skip_manager", "hr")
DEFAULT_CHAIN = ["manager"]
KIND_LABELS = {"manager": "Reporting manager", "skip_manager": "Skip-level manager", "hr": "HR"}
SKIP_REASONS = {
    "no_manager": "no one at this level",
    "no_account": "has no account to sign in with",
    "left": "has left the company",
    "same_person": "would be deciding on their own leave",
    "already_approved": "already approved at an earlier level",
    "no_response": "did not respond in time, so it moved on",
    "overridden": "decided by an HR override",
    "not_needed": "not needed after the decision",
}
CURRENT = ("active", "on_notice")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Settings ------------------------------------------------------------------------------------

def get_settings(db: Database) -> dict:
    stored = db[SETTINGS].find_one({"_id": SETTINGS_ID}) or {}
    return {"escalation_days": int(stored.get("escalation_days", DEFAULT_ESCALATION_DAYS))}


def update_settings(db: Database, escalation_days: int, user: dict) -> dict:
    before = get_settings(db)
    db[SETTINGS].update_one({"_id": SETTINGS_ID}, {"$set": {"escalation_days": escalation_days, "updated_at": _now(),
                                                           "updated_by": user["_id"]}}, upsert=True)
    rescheduled = _reschedule_pending(db, escalation_days)
    db[AUDIT_LOGS].insert_one({"event": "leave_settings_updated", "user_id": user["_id"], "before": before,
                               "after": {"escalation_days": escalation_days}, "rescheduled_requests": rescheduled,
                               "created_at": _now()})
    return get_settings(db)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _reschedule_pending(db: Database, days: int) -> int:
    """Apply a new escalation time to requests already waiting at a manager level: due ``days`` after the level
    started (so a level that has already waited longer moves on at the next run), or never when ``days`` is 0.
    HR levels never have a due date."""
    now, changed = _now(), 0
    # A rare admin action over the requests waiting at a manager level: one conditional update each (a request
    # decided or moved on meanwhile is left alone).
    for request in list(db[LEAVE_REQUESTS].find({"status": "pending", "current_level": {"$in": ["manager", "skip_manager"]}},
                                                {"current_step": 1, "approval_steps": 1})):
        index, steps = request.get("current_step"), request.get("approval_steps") or []
        if index is None or index >= len(steps):
            continue
        due = _aware(steps[index].get("entered_at") or now) + timedelta(days=days) if days > 0 else None
        changed += db[LEAVE_REQUESTS].update_one(
            {"_id": request["_id"], "status": "pending", "current_step": index},
            {"$set": {f"approval_steps.{index}.due_at": due, "current_due_at": due}}).modified_count
    return changed


def chain_for(leave_type: dict) -> list[str]:
    chain = [kind for kind in (leave_type.get("approval_chain") or DEFAULT_CHAIN) if kind in KINDS]
    return chain or list(DEFAULT_CHAIN)


# --- Who can act ---------------------------------------------------------------------------------

def approver_problem(db: Database, approver_id: str | None, applicant_id: str) -> str | None:
    """Why this person can't act at a level (a skip reason), or None when they can."""
    if not approver_id:
        return "no_manager"
    if approver_id == applicant_id:
        return "same_person"
    approver = db[EMPLOYEES].find_one({"_id": approver_id}, {"status": 1, "user_id": 1})
    if approver is None or approver.get("status") not in CURRENT:
        return "left"
    account = db[USERS].find_one({"_id": approver.get("user_id")}, {"disabled": 1}) if approver.get("user_id") else None
    if account is None or account.get("disabled"):
        return "no_account"
    return None


def _approver_for(db: Database, kind: str, employee: dict) -> str | None:
    if kind == "manager":
        return employee.get("manager_id")
    if kind == "skip_manager" and employee.get("manager_id"):
        manager = db[EMPLOYEES].find_one({"_id": employee["manager_id"]}, {"manager_id": 1})
        return (manager or {}).get("manager_id")
    return None


def activate(db: Database, steps: list[dict], start: int, employee: dict, now: datetime,
             finish_when_done: bool = False) -> int | None:
    """Make the first level from ``start`` that someone can act on the pending one; skip the others (recorded).
    With no level left: None (the request is approved) when ``finish_when_done``, which is the case after an
    approval; otherwise HR takes the request, so it never waits for nobody. Returns the pending level's index."""
    days = get_settings(db)["escalation_days"]
    done_by = {s.get("approver_employee_id") for s in steps[:start] if s.get("status") == "approved"}
    for index in range(start, len(steps)):
        step = steps[index]
        if step["kind"] == "hr":
            step.update(status="pending", entered_at=now, due_at=None)  # HR is the last level: never escalated
            return index
        approver = _approver_for(db, step["kind"], employee)
        problem = approver_problem(db, approver, employee["_id"])
        if problem is None and approver in done_by:
            problem = "already_approved"
        if problem:
            step.update(status="skipped", approver_employee_id=approver, skip_reason=problem, decided_at=now)
            continue
        step.update(status="pending", approver_employee_id=approver, entered_at=now,
                    due_at=now + timedelta(days=days) if days > 0 else None)
        return index
    if finish_when_done:
        return None
    steps.append({"kind": "hr", "fallback": True, "status": "pending", "entered_at": now, "due_at": None})
    return len(steps) - 1


def new_chain(db: Database, employee: dict, leave_type: dict, now: datetime) -> dict:
    steps = [{"kind": kind, "status": "waiting"} for kind in chain_for(leave_type)]
    return position(steps, activate(db, steps, 0, employee, now))


def position(steps: list[dict], index: int | None) -> dict:
    """The fields stored on the request for the level now pending (queried by queues and the escalation job)."""
    step = steps[index] if index is not None else {}
    return {"approval_steps": steps, "current_step": index, "current_level": step.get("kind"),
            "current_approver_employee_id": step.get("approver_employee_id") if step.get("kind") != "hr" else None,
            "current_due_at": step.get("due_at")}


# --- Delegation ----------------------------------------------------------------------------------

def active_delegators(db: Database, employee_id: str | None, today: str) -> list[str]:
    """Approvers whose approvals this employee is handling today."""
    if not employee_id:
        return []
    return [d["delegator_employee_id"] for d in db[LEAVE_DELEGATIONS].find(
        {"delegate_employee_id": employee_id, "revoked_at": None, "start_date": {"$lte": today}, "end_date": {"$gte": today}},
        {"delegator_employee_id": 1})]


def active_delegate(db: Database, delegator_id: str | None, today: str) -> str | None:
    if not delegator_id:
        return None
    found = db[LEAVE_DELEGATIONS].find_one(
        {"delegator_employee_id": delegator_id, "revoked_at": None, "start_date": {"$lte": today}, "end_date": {"$gte": today}},
        {"delegate_employee_id": 1})
    return found["delegate_employee_id"] if found else None


def authority(request: dict, viewer: dict, own: bool, delegators: list[str]) -> tuple[str | None, str | None]:
    """How the viewer may act on the pending level: ("approver" | "delegate" | "hr" | "override", on_behalf_of) or
    (None, None). ``delegators``: the approvers whose approvals the viewer handles today (``active_delegators``).
    Nobody acts on their own request."""
    if request.get("status") != "pending" or own:
        return None, None
    steps, index = request.get("approval_steps") or [], request.get("current_step")
    if index is None or index >= len(steps):
        return None, None
    step = steps[index]
    if step["kind"] == "hr":
        return ("hr", None) if can_manage_leave(viewer) else (None, None)
    approver = step.get("approver_employee_id")
    mine = viewer.get("employee_id") if viewer.get("role") == "employee" else None
    if mine and mine == approver:
        return "approver", None
    if mine and approver and approver in delegators:
        return "delegate", approver
    if can_manage_leave(viewer):
        return "override", None
    return None, None


def approver_user_ids(db: Database, request: dict, applicant_user_id: str | None, today: str) -> list[str]:
    """Accounts to tell that a request is waiting for them: the level's approver and their delegate, or HR."""
    steps, index = request.get("approval_steps") or [], request.get("current_step")
    if index is None:
        return []
    step = steps[index]
    if step["kind"] == "hr":
        ids = notifications.hr_user_ids(db, roles=("hr_manager", "admin"))
    else:
        ids = [notifications.user_id_for_employee(db, step.get("approver_employee_id")),
               notifications.user_id_for_employee(db, active_delegate(db, step.get("approver_employee_id"), today))]
    return [i for i in dict.fromkeys(ids) if i and i != applicant_user_id]


# --- Delegation records --------------------------------------------------------------------------

def _employee_name(db: Database, employee_id: str | None) -> str:
    found = db[EMPLOYEES].find_one({"_id": employee_id}, {"full_name": 1}) if employee_id else None
    return (found or {}).get("full_name", "Unknown employee")


def _names(db: Database, employee_ids: set[str]) -> dict[str, str]:
    return {e["_id"]: e.get("full_name", "Unknown employee")
            for e in db[EMPLOYEES].find({"_id": {"$in": list(employee_ids)}}, {"full_name": 1})}


def delegation_read(db: Database, item: dict, today: str, names: dict[str, str] | None = None) -> dict:
    """One delegation for display. Lists pass ``names`` (one batched lookup) instead of a query per row."""
    if names is None:
        names = _names(db, {item["delegator_employee_id"], item["delegate_employee_id"]})
    status = ("revoked" if item.get("revoked_at") else "ended" if item["end_date"] < today
              else "scheduled" if item["start_date"] > today else "active")
    return {"id": item["_id"],
            "delegator": {"id": item["delegator_employee_id"], "name": names.get(item["delegator_employee_id"], "Unknown employee")},
            "delegate": {"id": item["delegate_employee_id"], "name": names.get(item["delegate_employee_id"], "Unknown employee")},
            "start_date": item["start_date"], "end_date": item["end_date"], "note": item.get("note"), "status": status,
            "created_at": item["created_at"]}


def create_delegation(db: Database, user: dict, delegator_id: str, delegate_id: str, start: date, end: date,
                      note: str | None, today: date) -> dict:
    if delegator_id == delegate_id:
        raise HTTPException(status_code=422, detail="Choose someone else to handle the approvals.")
    if end < start:
        raise HTTPException(status_code=422, detail="The end date can't be before the start date.")
    if end < today:
        raise HTTPException(status_code=422, detail="That period has already ended.")
    if (end - start).days + 1 > MAX_DELEGATION_DAYS:
        raise HTTPException(status_code=422, detail=f"A delegation can last at most {MAX_DELEGATION_DAYS} days. Add another one later if needed.")
    if db[EMPLOYEES].find_one({"_id": delegator_id}, {"_id": 1}) is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    if approver_problem(db, delegate_id, delegator_id):
        raise HTTPException(status_code=422, detail="The colleague must be a current employee who can sign in to self-service.")
    overlap = db[LEAVE_DELEGATIONS].find_one({"delegator_employee_id": delegator_id, "revoked_at": None,
                                             "start_date": {"$lte": end.isoformat()}, "end_date": {"$gte": start.isoformat()}})
    if overlap:
        raise HTTPException(status_code=409, detail=f"There is already a delegation from {overlap['start_date']} to {overlap['end_date']}. Revoke it first.")
    item = {"_id": new_id(), "delegator_employee_id": delegator_id, "delegate_employee_id": delegate_id,
            "start_date": start.isoformat(), "end_date": end.isoformat(), "note": (note or "").strip() or None,
            "created_by": user["_id"], "created_at": _now(), "revoked_at": None}
    db[LEAVE_DELEGATIONS].insert_one(item)
    db[AUDIT_LOGS].insert_one({"event": "leave_delegation_created", "user_id": user["_id"], "delegation_id": item["_id"],
                               "delegator_employee_id": delegator_id, "delegate_employee_id": delegate_id,
                               "start_date": item["start_date"], "end_date": item["end_date"], "created_at": _now()})
    notifications.notify(db, [notifications.user_id_for_employee(db, delegate_id)], "leave_delegation",
                         f"You're approving leave for {_employee_name(db, delegator_id)}",
                         f"From {item['start_date']} to {item['end_date']}, leave requests waiting for them also come to you.", "/leave")
    return delegation_read(db, item, today.isoformat())


def revoke_delegation(db: Database, user: dict, delegation_id: str, today: str, only_delegator: str | None = None) -> dict:
    query = {"_id": delegation_id}
    if only_delegator:
        query["delegator_employee_id"] = only_delegator
    item = db[LEAVE_DELEGATIONS].find_one(query)
    if item is None:
        raise HTTPException(status_code=404, detail="Delegation not found.")
    if item.get("revoked_at") or item["end_date"] < today:
        raise HTTPException(status_code=409, detail="This delegation has already ended.")
    db[LEAVE_DELEGATIONS].update_one({"_id": delegation_id, "revoked_at": None}, {"$set": {"revoked_at": _now(), "revoked_by": user["_id"]}})
    db[AUDIT_LOGS].insert_one({"event": "leave_delegation_revoked", "user_id": user["_id"], "delegation_id": delegation_id, "created_at": _now()})
    return delegation_read(db, db[LEAVE_DELEGATIONS].find_one({"_id": delegation_id}), today)


def list_delegations(db: Database, today: str, employee_id: str | None = None) -> list[dict]:
    """Delegations still running or scheduled (for one employee, as delegator or delegate, or for everyone)."""
    query: dict = {"revoked_at": None, "end_date": {"$gte": today}}
    if employee_id:
        query["$or"] = [{"delegator_employee_id": employee_id}, {"delegate_employee_id": employee_id}]
    items = list(db[LEAVE_DELEGATIONS].find(query).sort("start_date", 1).limit(200))
    names = _names(db, {i[key] for i in items for key in ("delegator_employee_id", "delegate_employee_id")})
    return [delegation_read(db, item, today, names) for item in items]


# --- Describing the chain ------------------------------------------------------------------------

def describe(request: dict, names: dict[str, str], emails: dict[str, str]) -> tuple[list[dict], str | None]:
    """Each level for display, and who the request waits for now (None once decided)."""
    out = []
    for step in request.get("approval_steps") or []:
        approver = step.get("approver_employee_id")
        out.append({
            "kind": step["kind"], "label": KIND_LABELS[step["kind"]], "fallback": bool(step.get("fallback")),
            "approver_name": names.get(approver) if approver else ("HR managers and administrators" if step["kind"] == "hr" else None),
            "status": step["status"], "skip_reason": SKIP_REASONS.get(step.get("skip_reason")) if step.get("skip_reason") else None,
            "decided_by": emails.get(step.get("decided_by")), "decided_at": step.get("decided_at"), "note": step.get("note"),
            "on_behalf_of": names.get(step.get("on_behalf_of")) if step.get("on_behalf_of") else None,
            "override": bool(step.get("override")),
            "due_at": step.get("due_at") if step["status"] == "pending" else None,
        })
    waiting = None
    if request.get("status") == "pending" and request.get("current_step") is not None and out:
        current = out[request["current_step"]]
        waiting = "HR (an HR manager or administrator)" if current["kind"] == "hr" else f"{current['approver_name']} ({current['label'].lower()})"
    return out, waiting
