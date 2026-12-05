"""Attendance (proposal feature 3): web check-in/check-out, holidays, HR corrections and monthly loss-of-pay figures.

Rules:
- All attendance days are India Standard Time (UTC+05:30, no daylight saving). Instants are stored in UTC.
- One record per employee per day (unique index). Day status is *derived* when read, from the record and the current
  settings, so the rules are applied the same way everywhere (employee view, HR register, payroll).
- Worked minutes >= full day -> present; >= half day -> half_day; less -> absent. HR may override with a reason.
- Loss of pay (LOP) = absent working days + 0.5 x half days. Paid days = days employed in the month - LOP.
  Days with no check-out ("incomplete") are not counted as LOP; they are flagged for HR to correct.
"""

import calendar
import re
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from pydantic import ValidationError
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.models import (
    ATTENDANCE, AUDIT_LOGS, DEPARTMENTS, EMPLOYEES, HOLIDAYS, LEAVE_REQUESTS, LEAVE_TYPES, PAYROLL_RUNS, SETTINGS, new_id,
)
from app.schemas.attendance import (
    AttendanceCorrection,
    AttendanceDay,
    AttendanceSettings,
    AttendanceSettingsUpdate,
    DailyRegister,
    DailyRow,
    EmployeeMonth,
    EmployeeRef,
    HolidayCreate,
    HolidayRead,
    MonthlyPage,
    MonthlyRow,
    MonthSummary,
    TodayAttendance,
)
from app.services.employees import CURRENT_STATUSES, own_employee_record

IST = timezone(timedelta(hours=5, minutes=30), "IST")
SETTINGS_ID = "attendance"
MONTH_PATTERN = re.compile(r"^(19|20)\d{2}-(0[1-9]|1[0-2])$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def today_ist() -> date:
    return _now().astimezone(IST).date()


def _audit(db: Database, event: str, user: dict, **extra) -> None:
    db[AUDIT_LOGS].insert_one({"event": event, "user_id": user["_id"], "created_at": _now(), **extra})


# --- Settings and holidays ------------------------------------------------------------------------

def get_settings(db: Database) -> AttendanceSettings:
    stored = db[SETTINGS].find_one({"_id": SETTINGS_ID}) or {}
    stored.pop("_id", None)
    stored.pop("updated_at", None)
    stored.pop("updated_by", None)
    return AttendanceSettings(**stored)


def update_settings(db: Database, data: AttendanceSettingsUpdate, user: dict) -> AttendanceSettings:
    current = get_settings(db)
    merged = {**current.model_dump(), **data.model_dump(exclude_unset=True, exclude_none=True)}
    try:
        updated = AttendanceSettings(**merged)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"].removeprefix("Value error, "))
    db[SETTINGS].update_one(
        {"_id": SETTINGS_ID},
        {"$set": {**updated.model_dump(exclude={"timezone_label"}), "updated_at": _now(), "updated_by": user["_id"]}},
        upsert=True,
    )
    _audit(db, "attendance_settings_updated", user, before=current.model_dump(), after=updated.model_dump())
    return updated


def list_holidays(db: Database, year: int) -> list[HolidayRead]:
    rows = db[HOLIDAYS].find({"date": {"$gte": f"{year}-01-01", "$lte": f"{year}-12-31"}}).sort("date", 1)
    return [HolidayRead(id=row["_id"], date=row["date"], name=row["name"]) for row in rows]


def create_holiday(db: Database, data: HolidayCreate, user: dict) -> HolidayRead:
    holiday = {"_id": new_id(), "date": data.date.isoformat(), "name": data.name, "created_by": user["_id"], "created_at": _now()}
    ensure_month_open(db, [holiday["date"][:7]])  # a holiday turns an absence into a paid day
    try:
        db[HOLIDAYS].insert_one(holiday)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="There is already a holiday on this date.")
    _audit(db, "holiday_created", user, holiday_date=holiday["date"], name=data.name)
    return HolidayRead(id=holiday["_id"], date=holiday["date"], name=holiday["name"])


def delete_holiday(db: Database, holiday_id: str, user: dict) -> None:
    existing = db[HOLIDAYS].find_one({"_id": holiday_id})
    if existing is None:
        raise HTTPException(status_code=404, detail="Holiday not found.")
    ensure_month_open(db, [existing["date"][:7]])
    holiday = db[HOLIDAYS].find_one_and_delete({"_id": holiday_id})
    if holiday is None:
        raise HTTPException(status_code=404, detail="Holiday not found.")
    _audit(db, "holiday_deleted", user, holiday_date=holiday["date"], name=holiday["name"])


def holiday_map(db: Database, start: str, end: str) -> dict[str, str]:
    return {row["date"]: row["name"] for row in db[HOLIDAYS].find({"date": {"$gte": start, "$lte": end}})}


# --- Deriving a day's status ----------------------------------------------------------------------

def _minutes_of(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def _local_hhmm(moment: datetime | None) -> str | None:
    return _aware(moment).astimezone(IST).strftime("%H:%M") if moment else None


def _employed_on(employee: dict, day: str) -> bool:
    if day < employee["date_of_joining"]:
        return False
    return not (employee.get("date_of_exit") and day > employee["date_of_exit"])


def leave_portions(
    start: str, end: str, half_day: str | None, counts_all_days: bool, settings: AttendanceSettings, holidays: dict[str, str]
) -> dict[str, float]:
    """Days a leave covers between start and end, and how much of each (1 or 0.5).

    Weekly offs and holidays are skipped unless the leave type counts all calendar days (e.g. maternity).
    Shared by attendance and leave so both always count leave the same way."""
    covered = {}
    for day in _days_between(start, end):
        if not counts_all_days and (date.fromisoformat(day).weekday() not in settings.working_days or day in holidays):
            continue
        covered[day] = 0.5 if half_day else 1.0
    return covered


def approved_leave_map(
    db: Database, employee_ids: list[str], start: str, end: str, settings: AttendanceSettings, holidays: dict[str, str]
) -> dict[tuple[str, str], dict]:
    """(employee_id, date) -> approved leave on that day. ``holidays`` must cover start..end."""
    requests = list(db[LEAVE_REQUESTS].find({
        "employee_id": {"$in": employee_ids}, "status": "approved", "start_date": {"$lte": end}, "end_date": {"$gte": start},
    }))
    types = {t["_id"]: t for t in db[LEAVE_TYPES].find({"_id": {"$in": list({r["leave_type_id"] for r in requests})}})}
    covered: dict[tuple[str, str], dict] = {}
    for request in requests:
        leave_type = types.get(request["leave_type_id"])
        if leave_type is None:
            continue
        if "covered" in request:
            # Snapshot taken when the leave was applied for, so later edits to the leave type or the holiday
            # calendar can never make attendance (and payroll) disagree with the days deducted from the balance.
            portions = {item["date"]: item["portion"] for item in request["covered"] if start <= item["date"] <= end}
            paid = request.get("paid", leave_type["paid"])
        else:
            portions = leave_portions(
                max(request["start_date"], start), min(request["end_date"], end), request.get("half_day"),
                leave_type.get("counts_all_days", False), settings, holidays,
            )
            paid = leave_type["paid"]
        for day, portion in portions.items():
            covered[(request["employee_id"], day)] = {
                "portion": portion, "paid": paid, "code": leave_type["code"], "name": leave_type["name"],
            }
    return covered


def build_day(
    day: str, record: dict | None, employee: dict, settings: AttendanceSettings, holidays: dict[str, str], today: str,
    leave: dict | None = None,
) -> AttendanceDay:
    weekday = date.fromisoformat(day).weekday()
    holiday = holidays.get(day)
    working_day = weekday in settings.working_days and holiday is None
    base = {"date": day, "weekday": weekday, "holiday_name": holiday}
    if not _employed_on(employee, day):
        return AttendanceDay(**base, status="not_employed")
    if leave:
        base.update(leave_code=leave["code"], leave_name=leave["name"], leave_paid=leave["paid"], leave_portion=leave["portion"])
    if leave and leave["portion"] == 1:
        return AttendanceDay(**base, status="on_leave", lop=0.0 if leave["paid"] else 1.0)

    times: dict = {}
    if record:
        check_in, check_out = _aware(record.get("check_in")), _aware(record.get("check_out"))
        minutes = int((check_out - check_in).total_seconds() // 60) if check_in and check_out else None
        if record.get("status_override"):
            status = record["status_override"]
        elif check_in and check_out:
            status = ("present" if minutes >= settings.full_day_minutes
                      else "half_day" if minutes >= settings.half_day_minutes else "absent")
        elif check_in:
            status = "checked_in" if day == today else "incomplete"
        else:
            status = "absent"
        late = bool(
            check_in and working_day
            and _minutes_of(_local_hhmm(check_in)) > _minutes_of(settings.work_start) + settings.grace_minutes
        )
        times = dict(
            is_late=late, check_in=check_in, check_out=check_out, check_in_time=_local_hhmm(check_in),
            check_out_time=_local_hhmm(check_out), work_minutes=minutes,
            corrected=record.get("source") == "hr", correction_reason=record.get("correction_reason"),
        )
        overridden = bool(record.get("status_override"))
    else:
        overridden = False
        if holiday:
            status = "holiday"
        elif weekday not in settings.working_days:
            status = "weekly_off"
        elif day > today:
            status = "upcoming"
        elif day == today:
            status = "not_checked_in"
        elif employee.get("status") == "exited" and day >= employee.get("exit_recorded_on", "9999-12-31"):
            status = "relieved"  # exit recorded with a later exit date: login is off, so this is paid notice
        else:
            status = "absent"

    if leave:  # half-day leave: the other half must still be worked (at least the half-day hours)
        missed_other_half = day < today and status == "absent"
        lop = (0.0 if leave["paid"] else 0.5) + (0.5 if missed_other_half else 0.0)
        return AttendanceDay(**{**base, **times, "is_late": False}, status="half_day_leave", lop=lop)

    if not working_day and not overridden:
        lop = 0.0  # time worked on a weekly off or holiday never costs pay
    else:
        lop = 1.0 if status == "absent" else 0.5 if status == "half_day" else 0.0
    return AttendanceDay(**base, **times, status=status, lop=lop)


def summarise(month: str, days: list[AttendanceDay], settings: AttendanceSettings, holidays: dict[str, str]) -> MonthSummary:
    employed = [d for d in days if d.status != "not_employed"]
    count = lambda status: sum(1 for d in employed if d.status == status)  # noqa: E731
    lop = sum(d.lop for d in employed)
    return MonthSummary(
        month=month,
        employed_days=len(employed),
        working_days=sum(1 for d in employed if d.weekday in settings.working_days and d.date not in holidays),
        present=count("present"),
        half_day=count("half_day"),
        absent=count("absent"),
        incomplete=count("incomplete"),
        late=sum(1 for d in employed if d.is_late),
        holidays=sum(1 for d in employed if d.holiday_name),
        weekly_offs=count("weekly_off"),
        paid_leave_days=sum(d.leave_portion for d in employed if d.leave_paid),
        unpaid_leave_days=sum(d.leave_portion for d in employed if d.leave_paid is False),
        lop_days=lop,
        paid_days=len(employed) - lop,
    )


# --- Lookups --------------------------------------------------------------------------------------

def _month_range(month: str | None) -> tuple[str, str, str]:
    month = month or today_ist().strftime("%Y-%m")
    if not MONTH_PATTERN.match(month):
        raise HTTPException(status_code=422, detail="Month must look like 2026-12.")
    year, number = int(month[:4]), int(month[5:])
    last = calendar.monthrange(year, number)[1]
    return month, f"{month}-01", f"{month}-{last:02d}"


def _days_between(start: str, end: str) -> list[str]:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    return [(first + timedelta(days=offset)).isoformat() for offset in range((last - first).days + 1)]


def _employees_in_period(start: str, end: str, department_id: str | None) -> dict:
    """Mongo filter for people employed at some point between start and end (ISO dates compare as strings)."""
    query: dict = {
        "date_of_joining": {"$lte": end},
        "$or": [{"status": {"$in": list(CURRENT_STATUSES)}}, {"date_of_exit": {"$gte": start}}],
    }
    if department_id:
        query["department_id"] = department_id
    return query


def _employee_refs(db: Database, employees: list[dict]) -> dict[str, EmployeeRef]:
    department_ids = list({e["department_id"] for e in employees if e.get("department_id")})
    departments = {d["_id"]: d["name"] for d in db[DEPARTMENTS].find({"_id": {"$in": department_ids}}, {"name": 1})}
    return {
        e["_id"]: EmployeeRef(
            id=e["_id"], employee_code=e["employee_code"], full_name=e["full_name"],
            department_name=departments.get(e.get("department_id")), designation=e.get("designation"),
        )
        for e in employees
    }


def _employee_or_404(db: Database, employee_id: str) -> dict:
    employee = db[EMPLOYEES].find_one({"_id": employee_id})
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return employee


# --- Monthly views --------------------------------------------------------------------------------

def employee_month(db: Database, employee: dict, month: str | None) -> EmployeeMonth:
    month, start, end = _month_range(month)
    settings, holidays, today = get_settings(db), holiday_map(db, start, end), today_ist().isoformat()
    records = {r["date"]: r for r in db[ATTENDANCE].find({"employee_id": employee["_id"], "date": {"$gte": start, "$lte": end}})}
    leaves = approved_leave_map(db, [employee["_id"]], start, end, settings, holidays)
    days = [
        build_day(day, records.get(day), employee, settings, holidays, today, leaves.get((employee["_id"], day)))
        for day in _days_between(start, end)
    ]
    return EmployeeMonth(
        employee=_employee_refs(db, [employee])[employee["_id"]], summary=summarise(month, days, settings, holidays), days=days
    )


def employee_month_by_id(db: Database, employee_id: str, month: str | None) -> EmployeeMonth:
    return employee_month(db, _employee_or_404(db, employee_id), month)


def month_summaries(db: Database, employees: list[dict], month: str) -> dict[str, MonthSummary]:
    """Attendance summary (paid days, LOP, leave) for many employees in one month, with batched queries.

    Used by the HR monthly view and by payroll, so both always agree."""
    month, start, end = _month_range(month)
    settings, holidays, today = get_settings(db), holiday_map(db, start, end), today_ist().isoformat()
    ids = [e["_id"] for e in employees]
    records: dict[tuple[str, str], dict] = {
        (r["employee_id"], r["date"]): r
        for r in db[ATTENDANCE].find({"employee_id": {"$in": ids}, "date": {"$gte": start, "$lte": end}})
    }
    leaves = approved_leave_map(db, ids, start, end, settings, holidays)
    days_in_month = _days_between(start, end)
    summaries = {}
    for employee in employees:
        days = [
            build_day(d, records.get((employee["_id"], d)), employee, settings, holidays, today, leaves.get((employee["_id"], d)))
            for d in days_in_month
        ]
        summaries[employee["_id"]] = summarise(month, days, settings, holidays)
    return summaries


def employees_in_month(db: Database, month: str, department_id: str | None = None) -> list[dict]:
    """Everyone employed at some point in the month, sorted by name."""
    _, start, end = _month_range(month)
    return list(db[EMPLOYEES].find(_employees_in_period(start, end, department_id)).sort([("full_name", 1), ("_id", 1)]))


def monthly_summary(
    db: Database, *, month: str | None, department_id: str | None, q: str | None, page: int, page_size: int
) -> MonthlyPage:
    month, start, end = _month_range(month)
    query = _employees_in_period(start, end, department_id)
    if q and q.strip():
        pattern = {"$regex": re.escape(q.strip()), "$options": "i"}
        query["$and"] = [{"$or": [{"full_name": pattern}, {"employee_code": pattern}, {"email": pattern}]}]
    total = db[EMPLOYEES].count_documents(query)
    employees = list(db[EMPLOYEES].find(query).sort([("full_name", 1), ("_id", 1)]).skip((page - 1) * page_size).limit(page_size))
    summaries, refs = month_summaries(db, employees, month), _employee_refs(db, employees)
    items = [MonthlyRow(employee=refs[e["_id"]], summary=summaries[e["_id"]]) for e in employees]
    return MonthlyPage(month=month, items=items, total=total, page=page, page_size=page_size)


# --- Daily register -------------------------------------------------------------------------------

def daily_register(
    db: Database, *, day: date | None, department_id: str | None, status_filter: str | None, page: int, page_size: int
) -> DailyRegister:
    today = today_ist().isoformat()
    day_str = (day or today_ist()).isoformat()
    settings, holidays = get_settings(db), holiday_map(db, day_str, day_str)
    employees = list(db[EMPLOYEES].find(_employees_in_period(day_str, day_str, department_id)).sort([("full_name", 1), ("_id", 1)]))
    employees = [e for e in employees if _employed_on(e, day_str)]
    records = {r["employee_id"]: r for r in db[ATTENDANCE].find({"date": day_str, "employee_id": {"$in": [e["_id"] for e in employees]}})}
    leaves = approved_leave_map(db, [e["_id"] for e in employees], day_str, day_str, settings, holidays)
    rows = [
        (e, build_day(day_str, records.get(e["_id"]), e, settings, holidays, today, leaves.get((e["_id"], day_str))))
        for e in employees
    ]
    counts: dict[str, int] = {"employees": len(rows), "late": sum(1 for _, d in rows if d.is_late)}
    for _, built in rows:
        counts[built.status] = counts.get(built.status, 0) + 1
    if status_filter == "late":
        rows = [row for row in rows if row[1].is_late]
    elif status_filter:
        rows = [row for row in rows if row[1].status == status_filter]
    page_rows = rows[(page - 1) * page_size: page * page_size]
    refs = _employee_refs(db, [e for e, _ in page_rows])
    weekday = date.fromisoformat(day_str).weekday()
    return DailyRegister(
        date=day_str,
        is_working_day=weekday in settings.working_days and day_str not in holidays,
        holiday_name=holidays.get(day_str),
        counts=counts,
        items=[DailyRow(employee=refs[e["_id"]], day=built) for e, built in page_rows],
        total=len(rows),
        page=page,
        page_size=page_size,
    )


# --- Employee self-service ------------------------------------------------------------------------

def _today_view(db: Database, employee: dict) -> TodayAttendance:
    now_local = _now().astimezone(IST)
    today = now_local.date().isoformat()
    settings, holidays = get_settings(db), holiday_map(db, today, today)
    record = db[ATTENDANCE].find_one({"employee_id": employee["_id"], "date": today})
    leave = approved_leave_map(db, [employee["_id"]], today, today, settings, holidays).get((employee["_id"], today))
    built = build_day(today, record, employee, settings, holidays, today, leave)
    employed = built.status != "not_employed" and built.status != "on_leave"
    return TodayAttendance(
        date=today,
        server_time=now_local.strftime("%H:%M"),
        is_working_day=now_local.weekday() in settings.working_days and today not in holidays,
        holiday_name=holidays.get(today),
        work_start=settings.work_start,
        day=built,
        can_check_in=employed and record is None,
        can_check_out=employed and bool(record and record.get("check_in") and not record.get("check_out")
                                        and not record.get("status_override")),
    )


def _current_employee(db: Database, user: dict) -> dict:
    employee = own_employee_record(db, user)
    if employee["status"] not in CURRENT_STATUSES:
        raise HTTPException(status_code=403, detail="Attendance is only recorded for current employees.")
    return employee


def my_today(db: Database, user: dict) -> TodayAttendance:
    return _today_view(db, own_employee_record(db, user))


def my_month(db: Database, user: dict, month: str | None) -> EmployeeMonth:
    return employee_month(db, own_employee_record(db, user), month)


def check_in(db: Database, user: dict) -> TodayAttendance:
    employee = _current_employee(db, user)
    now = _now()
    today = now.astimezone(IST).date().isoformat()
    if today < employee["date_of_joining"]:
        raise HTTPException(status_code=409, detail="You can check in from your joining date onwards.")
    if _today_view(db, employee).day.status == "on_leave":
        raise HTTPException(status_code=409, detail="You are on approved leave today. Cancel the leave first if you are working.")
    existing = db[ATTENDANCE].find_one({"employee_id": employee["_id"], "date": today})
    if existing:
        when = _local_hhmm(existing.get("check_in"))
        raise HTTPException(
            status_code=409,
            detail=f"You already checked in today at {when} IST." if when else "HR has already recorded today's attendance.",
        )
    try:
        db[ATTENDANCE].insert_one({
            "_id": new_id(), "employee_id": employee["_id"], "date": today, "check_in": now, "check_out": None,
            "source": "self", "created_at": now, "updated_at": now,
        })
    except DuplicateKeyError:  # a second click raced the first one
        raise HTTPException(status_code=409, detail="You have already checked in today.")
    return _today_view(db, employee)


def check_out(db: Database, user: dict) -> TodayAttendance:
    employee = _current_employee(db, user)
    now = _now()
    today = now.astimezone(IST).date().isoformat()
    result = db[ATTENDANCE].update_one(
        {"employee_id": employee["_id"], "date": today, "check_in": {"$ne": None}, "check_out": None,
         "status_override": {"$in": [None]}},
        {"$set": {"check_out": now, "updated_at": now}},
    )
    if result.modified_count != 1:
        existing = db[ATTENDANCE].find_one({"employee_id": employee["_id"], "date": today})
        if existing is None or not existing.get("check_in"):
            raise HTTPException(status_code=409, detail="Check in first. There is no check-in for today.")
        raise HTTPException(status_code=409, detail="You have already checked out today.")
    return _today_view(db, employee)


# --- HR corrections -------------------------------------------------------------------------------

def _instant(day: str, hhmm: str) -> datetime:
    hours, minutes = (int(part) for part in hhmm.split(":"))
    return datetime.combine(date.fromisoformat(day), datetime.min.time(), IST).replace(hour=hours, minute=minutes).astimezone(timezone.utc)


def ensure_month_open(db: Database, months) -> None:
    """Refuse changes that would alter pay in a month whose payroll is already finalized (there are no arrears yet)."""
    closed = sorted({row["month"] for row in db[PAYROLL_RUNS].find({"month": {"$in": sorted(set(months))}, "status": "finalized"}, {"month": 1})})
    if closed:
        raise HTTPException(status_code=409, detail=(
            f"Payroll for {', '.join(closed)} is already finalized, so this would change pay that was already paid. "
            "Ask an administrator to handle it as an adjustment."))


def correct_day(db: Database, employee_id: str, day: date, data: AttendanceCorrection, user: dict) -> EmployeeMonth:
    employee = _employee_or_404(db, employee_id)
    day_str = day.isoformat()
    if day_str > today_ist().isoformat():
        raise HTTPException(status_code=422, detail="You can't record attendance for a future date.")
    if not _employed_on(employee, day_str):
        raise HTTPException(status_code=422, detail="This person was not employed on that date.")
    leave = approved_leave_map(db, [employee_id], day_str, day_str, get_settings(db), holiday_map(db, day_str, day_str))
    if leave.get((employee_id, day_str), {}).get("portion") == 1:
        raise HTTPException(
            status_code=409, detail="Approved full-day leave covers this date. Cancel the leave first if the person worked.",
        )
    ensure_month_open(db, [day_str[:7]])
    existing = db[ATTENDANCE].find_one({"employee_id": employee_id, "date": day_str}) or {}
    sent = data.model_fields_set
    fields = {
        # A time that wasn't sent keeps the punch on record; sending null clears it explicitly.
        "check_in": (_instant(day_str, data.check_in) if data.check_in else None) if "check_in" in sent else existing.get("check_in"),
        "check_out": (_instant(day_str, data.check_out) if data.check_out else None) if "check_out" in sent else existing.get("check_out"),
        "status_override": data.status,
        "source": "hr",
        "correction_reason": data.reason.strip(),
        "corrected_by": user["_id"],
        "updated_at": _now(),
    }
    db[ATTENDANCE].update_one(
        {"employee_id": employee_id, "date": day_str},
        {"$set": fields, "$setOnInsert": {"_id": new_id(), "created_at": _now()}},
        upsert=True,
    )
    before = None
    if existing.get("_id"):
        before = {key: existing.get(key) for key in ("check_in", "check_out", "status_override", "source")}
    _audit(db, "attendance_corrected", user, employee_id=employee_id, date=day_str, before=before,
           after={key: fields[key] for key in ("check_in", "check_out", "status_override")}, reason=fields["correction_reason"])
    return employee_month(db, employee, day_str[:7])
