"""Tool registry for the HR assistant.

Rules every tool follows:
- It calls an existing service function, so the assistant can never do more than the person could in the UI.
- ``roles`` is checked before a tool is offered to the model and again before it runs.
- Arguments are validated with a Pydantic model that forbids unknown fields. Nothing that says *who* (employee or
  user ids of the caller) is ever an argument: handlers take the signed-in user.
- Results are compact, JSON-safe and contain only what that person may already see. Salary stays admin-only and an
  employee's own; identity and bank document details are never returned.
"""

import re
from datetime import date, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from pymongo.database import Database

from app.models import DEPARTMENTS, EMPLOYEES, LEAVE_REQUESTS, LEAVE_TYPES
from app.schemas.leave import LeaveApply, LeaveCancel, LeaveDecision
from app.services import attendance as attendance_service
from app.services import documents as documents_service
from app.services import employees as employee_service
from app.services import leave as leave_service
from app.services import notifications as notification_service
from app.services import payroll as payroll_service
from app.services.agent.base import EMPLOYEE, EVERYONE, HR, HR_ROLES, LEAVE_DECIDERS, LEAVE_HR, Domain, Tool  # noqa: F401 (re-exported)
from app.services.agent.onboarding_tools import ONBOARDING_TOOLS
from app.services.agent.recruitment_tools import RECRUITMENT_TOOLS


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class YearArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    year: int | None = Field(default=None, ge=2000, le=2100, description="Calendar year; defaults to this year.")


class MonthArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    month: str | None = Field(default=None, pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$", description="YYYY-MM; defaults to this month.")


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str | None = Field(default=None, min_length=1, max_length=100, description="Name, email, employee code or designation.")
    department: str | None = Field(default=None, min_length=1, max_length=100,
                                   description="Department name, e.g. Engineering: only people in that department.")


class DateRangeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_date: date = Field(description="First day, YYYY-MM-DD.")
    end_date: date = Field(description="Last day, YYYY-MM-DD (at most 62 days after the first).")


class ApplyLeaveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    leave_type_code: str = Field(min_length=2, max_length=10, description="Leave type code, e.g. CL, SL, EL.")
    start_date: date
    end_date: date
    half_day: Literal["first_half", "second_half"] | None = None
    reason: str = Field(min_length=3, max_length=1000)


class RequestIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=64)
    reason: str | None = Field(default=None, max_length=1000)


class DecideArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=64)
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=1000)


# --- Helpers -------------------------------------------------------------------------------------

def _this_year() -> int:
    return attendance_service.today_ist().year


def _leave_type_by_code(db: Database, code: str) -> dict:
    wanted = code.strip().upper()
    for item in leave_service.list_types(db):
        if item.code.upper() == wanted and item.active:
            return item.model_dump()
    raise HTTPException(status_code=422, detail=f"There is no active leave type with the code {code}.")


def _request_brief(item) -> dict:
    return {
        "id": item.id, "employee": item.employee.full_name, "type": item.leave_type.code, "type_name": item.leave_type.name,
        "start_date": item.start_date, "end_date": item.end_date, "half_day": item.half_day, "days": item.days,
        "status": item.status, "reason": item.reason, "can_cancel": item.can_cancel,
        # Who must act now, and whether the person asking can: so replies never send someone to a button they don't have.
        "waiting_for": item.waiting_for, "you_can_decide": item.can_decide,
    }


def _dates(start: date, end: date, half_day: str | None) -> str:
    text = start.isoformat() if start == end else f"{start.isoformat()} to {end.isoformat()}"
    return text + (f" ({half_day.replace('_', ' ')})" if half_day else "")


# --- Leave ---------------------------------------------------------------------------------------

def my_leave_balances(db: Database, user: dict, args: YearArgs) -> dict:
    balances = leave_service.my_balances(db, user, args.year or _this_year())
    return {"year": args.year or _this_year(), "balances": [
        {"code": b.leave_type.code, "name": b.leave_type.name, "available": b.available, "used": b.used,
         "pending": b.pending, "entitled": b.entitled, "adjustments": b.adjustments, "paid": b.leave_type.paid}
        for b in balances
    ]}


def my_leave_requests(db: Database, user: dict, args: YearArgs) -> dict:
    page = leave_service.my_requests(db, user, args.year or _this_year(), 1, 20)
    return {"total": page.total, "requests": [_request_brief(item) for item in page.items]}


def team_pending_leave(db: Database, user: dict, _args: NoArgs) -> dict:
    page = leave_service.team_requests(db, user, "pending", 1, 20)
    return {"total": page.total, "requests": [_request_brief(item) for item in page.items]}


def hr_pending_leave(db: Database, user: dict, _args: NoArgs) -> dict:
    page = leave_service.list_requests(db, user, status_filter="pending", employee_id=None, department_id=None,
                                       q=None, start=None, end=None, page=1, page_size=20)
    return {"total": page.total, "requests": [_request_brief(item) for item in page.items]}


def on_leave_today(db: Database, user: dict, _args: NoArgs) -> dict:
    today = attendance_service.today_ist()
    page = leave_service.list_requests(db, user, status_filter="approved", employee_id=None, department_id=None,
                                       q=None, start=today, end=today, page=1, page_size=100)
    people = [_request_brief(item) for item in page.items if item.start_date <= today.isoformat() <= item.end_date]
    return {"date": today.isoformat(), "total": len(people), "requests": people}


def on_leave_between(db: Database, user: dict, args: DateRangeArgs) -> dict:
    """Approved leave overlapping a date range: who is away, so meetings and interviews can avoid them."""
    if args.end_date < args.start_date or args.end_date - args.start_date > timedelta(days=62):
        raise HTTPException(status_code=422, detail="Choose a range of at most 62 days, with the end after the start.")
    page = leave_service.list_requests(db, user, status_filter="approved", employee_id=None, department_id=None,
                                       q=None, start=args.start_date, end=args.end_date, page=1, page_size=100)
    start, end = args.start_date.isoformat(), args.end_date.isoformat()
    people = [_request_brief(item) for item in page.items if item.start_date <= end and item.end_date >= start]
    return {"start_date": start, "end_date": end, "total": len(people), "requests": people}


def apply_leave(db: Database, user: dict, args: ApplyLeaveArgs) -> dict:
    leave_type = _leave_type_by_code(db, args.leave_type_code)
    created = leave_service.apply(db, user, LeaveApply(
        leave_type_id=leave_type["id"], start_date=args.start_date, end_date=args.end_date, half_day=args.half_day, reason=args.reason,
    ))
    return _request_brief(created)


def summarize_apply_leave(db: Database, user: dict, args: ApplyLeaveArgs) -> str:
    leave_type = _leave_type_by_code(db, args.leave_type_code)
    quote = leave_service.quote(db, user, leave_type["id"], args.start_date, args.end_date, args.half_day)
    if quote.days == 0:
        raise HTTPException(status_code=422, detail="Those dates are all weekly offs or holidays, so no leave is needed.")
    balance = next((b for b in leave_service.my_balances(db, user, args.start_date.year) if b.leave_type.id == leave_type["id"]), None)
    if balance is not None and balance.available is not None and quote.days > balance.available:
        raise HTTPException(status_code=422, detail=f"That needs {quote.days:g} day(s) but you have {balance.available:g} "
                                                    f"{leave_type['code']} available.")
    after = "" if balance is None or balance.available is None else f" You'll have {balance.available - quote.days:g} left."
    return (f"Apply for {leave_type['name']} on {_dates(args.start_date, args.end_date, args.half_day)}: "
            f"{quote.days:g} working day{'s' if quote.days != 1 else ''}.{after} Reason: {args.reason}")


def cancel_my_leave(db: Database, user: dict, args: RequestIdArgs) -> dict:
    return _request_brief(leave_service.cancel(db, args.request_id, LeaveCancel(reason=args.reason), user))


def _request_preview(db: Database, request_id: str) -> dict:
    request = db[LEAVE_REQUESTS].find_one({"_id": request_id})
    if request is None:
        raise HTTPException(status_code=404, detail="I couldn't find that leave request.")
    employee = db[EMPLOYEES].find_one({"_id": request["employee_id"]}, {"full_name": 1, "manager_id": 1}) or {}
    leave_type = db[LEAVE_TYPES].find_one({"_id": request["leave_type_id"]}, {"name": 1}) or {}
    when = request["start_date"] if request["start_date"] == request["end_date"] else f"{request['start_date']} to {request['end_date']}"
    return {"request": request, "employee": employee, "type_name": leave_type.get("name", "leave"), "when": when}


def summarize_cancel(db: Database, user: dict, args: RequestIdArgs) -> str:
    info = _request_preview(db, args.request_id)
    if info["request"]["employee_id"] != user.get("employee_id"):
        raise HTTPException(status_code=404, detail="I couldn't find that leave request among yours.")
    if info["request"]["status"] not in leave_service.OPEN_STATUSES:
        raise HTTPException(status_code=409, detail=f"That request is already {info['request']['status']}.")
    return f"Cancel your {info['type_name']} on {info['when']}." + (f" Reason: {args.reason}" if args.reason else "")


def decide_leave(db: Database, user: dict, args: DecideArgs) -> dict:
    decided = leave_service.decide(db, args.request_id, LeaveDecision(decision=args.decision, note=args.note), user)
    return _request_brief(decided)


def summarize_decide(db: Database, user: dict, args: DecideArgs) -> str:
    LeaveDecision(decision=args.decision, note=args.note)  # a rejection needs a reason: say so before proposing
    info = _request_preview(db, args.request_id)
    request = info["request"]
    view = leave_service.request_view(db, args.request_id, user)  # the same rules the decision itself applies
    overturn = request["status"] == "rejected" and args.decision == "approve" and view.can_override
    if request["status"] != "pending" and not overturn:
        raise HTTPException(status_code=409, detail=f"That request is already {request['status']}.")
    if not (view.can_decide or overturn):
        raise HTTPException(status_code=403, detail=f"That request is waiting for {view.waiting_for}, not for you." if view.waiting_for
                            else "That request isn't waiting for your decision.")
    if (overturn or view.decide_as == "override") and len((args.note or "").strip()) < 3:
        raise HTTPException(status_code=422, detail=f"It is waiting for {view.waiting_for}. Deciding instead of them is an HR "
                                                    "override: give a reason (\"approve <ref> because …\")." if not overturn
                            else "Overturning a rejection needs a reason (\"approve <ref> because …\").")
    verb = "Approve" if args.decision == "approve" else "Reject"
    how = {"delegate": f" on behalf of {view.on_behalf_of}", "override": " as an HR override"}.get(view.decide_as or "", "")
    if overturn:
        how = " (overturning the rejection)"
    return (f"{verb} {info['employee'].get('full_name', 'this employee')}'s {info['type_name']} on {info['when']} "
            f"({request['days']:g} day(s)){how}.") + (f" Note: {args.note}" if args.note else "")


# --- Attendance ----------------------------------------------------------------------------------

def my_attendance_today(db: Database, user: dict, _args: NoArgs) -> dict:
    today = attendance_service.my_today(db, user)
    return {
        "date": today.date, "now": today.server_time, "working_day": today.is_working_day, "holiday": today.holiday_name,
        "status": today.day.status, "checked_in": today.day.check_in_time, "checked_out": today.day.check_out_time,
        "late": today.day.is_late, "can_check_in": today.can_check_in, "can_check_out": today.can_check_out,
        "work_start": today.work_start,
    }


def my_attendance_month(db: Database, user: dict, args: MonthArgs) -> dict:
    return attendance_service.my_month(db, user, args.month).summary.model_dump()


def check_in(db: Database, user: dict, _args: NoArgs) -> dict:
    return my_attendance_today_from(attendance_service.check_in(db, user))


def check_out(db: Database, user: dict, _args: NoArgs) -> dict:
    return my_attendance_today_from(attendance_service.check_out(db, user))


def my_attendance_today_from(today) -> dict:
    return {"date": today.date, "checked_in": today.day.check_in_time, "checked_out": today.day.check_out_time, "status": today.day.status}


def summarize_check_in(db: Database, user: dict, _args: NoArgs) -> str:
    today = attendance_service.my_today(db, user)
    if not today.can_check_in:
        raise HTTPException(status_code=409, detail="You can't check in right now (already checked in, on leave, or not a working day).")
    return f"Check you in for {today.date} at the time you confirm (it's {today.server_time} IST now)."


def summarize_check_out(db: Database, user: dict, _args: NoArgs) -> str:
    today = attendance_service.my_today(db, user)
    if not today.can_check_out:
        raise HTTPException(status_code=409, detail="You can't check out right now (not checked in yet, or already checked out).")
    return f"Check you out for {today.date} at the time you confirm (it's {today.server_time} IST now)."


# --- People (HR) ---------------------------------------------------------------------------------

def search_people(db: Database, user: dict, args: SearchArgs) -> dict:
    if not args.query and not args.department:
        raise HTTPException(status_code=422, detail="Say who to look for: a name, a designation or a department.")
    department_id = None
    if args.department:
        found = db[DEPARTMENTS].find_one({"name": {"$regex": re.escape(args.department.strip()), "$options": "i"}}, {"_id": 1})
        if found is None:
            raise HTTPException(status_code=404, detail=f"No department called {args.department}.")
        department_id = found["_id"]
    page = employee_service.list_employees(db, user, q=args.query, department_id=department_id,
                                           status_filter="current" if args.department else "all",
                                           employment_type=None, page=1, page_size=25 if args.department else 10)
    return {"total": page.total, "people": [
        {"id": e.id, "code": e.employee_code, "name": e.full_name, "email": e.email, "designation": e.designation,
         "department": e.department_name, "manager": e.manager_name, "status": e.status,
         "joined": e.date_of_joining.isoformat()}  # never salary: replies can reach an external LLM
        for e in page.items
    ]}


def headcount(db: Database, user: dict, _args: NoArgs) -> dict:
    return employee_service.employee_summary(db).model_dump()


# --- Documents, payslips, notifications (self-service) -----------------------------------------

def my_documents(db: Database, user: dict, _args: NoArgs) -> dict:
    page = documents_service.my_documents(db, user, include_history=False, page=1, page_size=50)
    return {"total": page.total, "documents": [
        {"type": d.type.name, "title": d.title, "status": d.status, "expires_on": d.expires_on} for d in page.items
    ]}


def my_payslips(db: Database, user: dict, _args: NoArgs) -> dict:
    page = payroll_service.my_payslips(db, user, 1, 6)
    return {"total": page.total, "payslips": [
        {"month": p.month, "net_pay": p.net_pay, "gross_earnings": p.gross_earnings, "total_deductions": p.total_deductions,
         "paid_days": p.paid_days, "lop_days": p.lop_days, "tds": p.deductions.get("tds", 0)}
        for p in page.items
    ]}


def my_notifications(db: Database, user: dict, _args: NoArgs) -> dict:
    page = notification_service.list_for_user(db, user, 1, 10, unread_only=True)
    return {"unread": page.unread, "items": [{"title": n.title, "body": n.body, "created_at": n.created_at.isoformat()} for n in page.items]}


# --- Registry ------------------------------------------------------------------------------------

TOOLS: dict[str, Tool] = {tool.name: tool for tool in [*RECRUITMENT_TOOLS, *ONBOARDING_TOOLS,
    Tool("my_leave_balances", "leave", "The signed-in employee's leave balances for a year.", EMPLOYEE, "read", YearArgs, my_leave_balances),
    Tool("my_leave_requests", "leave", "The signed-in employee's own leave requests for a year.", EMPLOYEE, "read", YearArgs, my_leave_requests),
    Tool("team_pending_leave", "leave", "Pending leave requests from the signed-in manager's direct reports.", EMPLOYEE, "read", NoArgs, team_pending_leave),
    Tool("hr_pending_leave", "leave", "All pending leave requests across the company, each with who it waits for "
         "(HR managers and administrators).", LEAVE_HR, "read", NoArgs, hr_pending_leave),
    Tool("on_leave_today", "leave", "Employees on approved leave today.", LEAVE_HR, "read", NoArgs, on_leave_today),
    Tool("on_leave_between", "leave", "Employees on approved leave at any time between two dates (at most 62 days), e.g. to "
         "find who is away next week.", LEAVE_HR, "read", DateRangeArgs, on_leave_between),
    Tool("apply_leave", "leave", "Propose a leave application for the signed-in employee. The person must confirm it.", EMPLOYEE, "write",
         ApplyLeaveArgs, apply_leave, summarize_apply_leave),
    Tool("cancel_my_leave", "leave", "Propose cancelling one of the signed-in employee's own leave requests. Needs confirmation.", EMPLOYEE, "write",
         RequestIdArgs, cancel_my_leave, summarize_cancel),
    Tool("decide_leave", "leave", "Propose approving or rejecting a leave request at the level it waits for: the reporting "
         "manager (or their delegate), then any later level; HR managers and administrators decide at the HR level and may "
         "override any level or overturn a rejection, with a reason. Rejections need a note. Needs confirmation.",
         LEAVE_DECIDERS, "write", DecideArgs, decide_leave, summarize_decide),
    Tool("my_attendance_today", "attendance", "Today's attendance for the signed-in employee.", EMPLOYEE, "read", NoArgs, my_attendance_today),
    Tool("my_attendance_month", "attendance", "Monthly attendance summary (present, absent, late, LOP) for the signed-in employee.",
         EMPLOYEE, "read", MonthArgs, my_attendance_month),
    Tool("check_in", "attendance", "Propose checking the signed-in employee in for today. Needs confirmation.", EMPLOYEE, "write",
         NoArgs, check_in, summarize_check_in),
    Tool("check_out", "attendance", "Propose checking the signed-in employee out for today. Needs confirmation.", EMPLOYEE, "write",
         NoArgs, check_out, summarize_check_out),
    Tool("search_people", "people", "Search the employee directory (HR) by name, email, code or designation, and/or by "
         "department (current employees only when a department is given).", HR, "read", SearchArgs, search_people),
    Tool("headcount", "people", "Headcount summary (HR).", HR, "read", NoArgs, headcount),
    Tool("my_documents", "documents", "The signed-in employee's current documents and expiry dates.", EMPLOYEE, "read", NoArgs, my_documents),
    Tool("my_payslips", "payroll", "The signed-in employee's recent finalized payslips (own only).", EMPLOYEE, "read", NoArgs, my_payslips),
    Tool("my_notifications", "notifications", "The signed-in user's unread notifications.", EVERYONE, "read", NoArgs, my_notifications),
]}


def tools_for(user: dict) -> list[Tool]:
    return [tool for tool in TOOLS.values() if tool.allowed(user)]


def get_tool(name: str, user: dict) -> Tool:
    tool = TOOLS.get(name)
    if tool is None or not tool.allowed(user):
        # Same answer for "doesn't exist" and "not yours", so the model can't probe for other roles' tools.
        raise HTTPException(status_code=403, detail="That action isn't available to you.")
    return tool
