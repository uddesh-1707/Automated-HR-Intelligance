"""Payroll (proposal feature 5): monthly runs, payslips, statutory deductions (PF, ESI, professional tax, TDS).

Workflow:
- An administrator creates a run for a month. It is a *draft*: it can be recalculated as attendance or leave
  changes, or deleted.
- Finalizing recalculates the draft first: if attendance, leave or salary changed since the admin last looked, the
  new figures are saved and the admin is asked to review them again. Only months that have ended can be finalized,
  in order within a financial year (TDS for a month depends on what was deducted earlier), and a month can't be
  started once a later month of the same year is finalized. Finalizing recalculates later draft runs of the year.
- Recalculate, delete and finalize first *claim* the run (a short-lived ``busy_since`` marker set atomically), so
  two of them can never interleave and leave a finalized run with draft or missing payslips.
- Employees see only their own *finalized* payslips.
Salary data is admin-only (see app.security.can_view_compensation), so every payroll endpoint is admin-only.
"""

import calendar
import csv
import io
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from pydantic import ValidationError
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.models import AUDIT_LOGS, DEPARTMENTS, EMPLOYEE_HISTORY, EMPLOYEES, PAYROLL_RUNS, PAYSLIPS, SETTINGS, USERS, new_id
from app.schemas.payroll import (
    PayrollProfile,
    PayrollRunDetail,
    PayrollRunPage,
    PayrollRunRead,
    PayrollSettings,
    PayrollSettingsUpdate,
    PayslipPage,
    PayslipRead,
    SalaryStructure,
)
from app.services import attendance
from app.services.employees import own_employee_record
from app.services.payroll_rules import calculate_month, salary_structure

SETTINGS_ID = "payroll"
TOTAL_KEYS = ("gross", "deductions", "net_pay", "employer_cost", "pf", "esi", "professional_tax", "tds")
CLAIM_TIMEOUT = timedelta(minutes=5)  # a claim left by a crashed request expires after this
# Profile fields whose changes go to employee_history. Sensitive values are masked there.
PROFILE_HISTORY = {
    "tax_regime": "Tax regime", "pt_state": "Professional tax state", "pf_applicable": "PF applies", "pan": "PAN",
    "uan": "UAN", "bank_account": "Bank account", "ifsc": "IFSC", "old_regime_deductions": "Old-regime deductions",
    "opening_fy": "Opening balance year", "opening_gross": "Opening gross salary", "opening_tds": "Opening TDS",
}
MASKED = {"pan", "uan", "bank_account"}

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _audit(db: Database, event: str, user: dict, **extra) -> None:
    db[AUDIT_LOGS].insert_one({"event": event, "user_id": user["_id"], "created_at": _now(), **extra})


def financial_year_label(month: str) -> str:
    """'2026-12' -> '2026-27'."""
    start = int(financial_year_start(month)[:4])
    return f"{start}-{(start + 1) % 100:02d}"


def _months_between(first: str, last_exclusive: str) -> list[str]:
    months, year, number = [], int(first[:4]), int(first[5:7])
    while f"{year}-{number:02d}" < last_exclusive:
        months.append(f"{year}-{number:02d}")
        year, number = (year + 1, 1) if number == 12 else (year, number + 1)
    return months


def financial_year_start(month: str) -> str:
    """'2026-12' -> '2026-04'; '2027-02' -> '2026-04'."""
    year, number = int(month[:4]), int(month[5:7])
    return f"{year if number >= 4 else year - 1}-04"


# --- Settings and profiles ------------------------------------------------------------------------

def get_settings(db: Database) -> PayrollSettings:
    stored = db[SETTINGS].find_one({"_id": SETTINGS_ID}) or {}
    for key in ("_id", "updated_at", "updated_by"):
        stored.pop(key, None)
    return PayrollSettings(**stored)


def update_settings(db: Database, data: PayrollSettingsUpdate, user: dict) -> PayrollSettings:
    current = get_settings(db)
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    try:
        updated = PayrollSettings(**{**current.model_dump(), **changes})
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"].removeprefix("Value error, "))
    if "professional_tax" in changes:
        in_use = db[EMPLOYEES].distinct("payroll.pt_state", {"payroll.pt_state": {"$nin": [None, *updated.professional_tax]}})
        if in_use:
            raise HTTPException(status_code=422, detail=(
                f"Employees still use professional tax state(s) {', '.join(sorted(in_use))}. Move them to another state first."
            ))
    db[SETTINGS].update_one(
        {"_id": SETTINGS_ID}, {"$set": {**updated.model_dump(), "updated_at": _now(), "updated_by": user["_id"]}}, upsert=True
    )
    _audit(db, "payroll_settings_updated", user, fields=sorted(changes))
    return updated


def _employee_or_404(db: Database, employee_id: str) -> dict:
    employee = db[EMPLOYEES].find_one({"_id": employee_id})
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return employee


def get_profile(db: Database, employee_id: str) -> PayrollProfile:
    return PayrollProfile(**(_employee_or_404(db, employee_id).get("payroll") or {}))


def set_profile(db: Database, employee_id: str, data: PayrollProfile, user: dict) -> PayrollProfile:
    employee = _employee_or_404(db, employee_id)
    if data.pt_state and data.pt_state not in get_settings(db).professional_tax:
        raise HTTPException(status_code=422, detail=f"No professional tax rules for state {data.pt_state}. Add them in payroll settings first.")
    before = PayrollProfile(**(employee.get("payroll") or {})).model_dump()
    after = data.model_dump()
    changed = sorted(key for key, value in after.items() if before.get(key) != value)
    if not changed and employee.get("payroll") is not None:
        return data
    now = _now()
    db[EMPLOYEES].update_one({"_id": employee_id}, {"$set": {"payroll": after, "updated_at": now}})
    if changed:
        # Stored as field "payroll", which employee_history shows to administrators only (like salary).
        db[EMPLOYEE_HISTORY].insert_many([{
            "_id": new_id(), "employee_id": employee_id, "field": "payroll", "label": PROFILE_HISTORY[key],
            "previous_value": f"{PROFILE_HISTORY[key]}: {_profile_value(key, before.get(key))}",
            "new_value": f"{PROFILE_HISTORY[key]}: {_profile_value(key, after.get(key))}",
            "changed_by": user["_id"], "created_at": now,
        } for key in changed])
    _audit(db, "payroll_profile_updated", user, employee_id=employee_id, fields=changed)  # field names only: no PAN/bank values
    return data


def _profile_value(key: str, value) -> str:
    if value is None or value == "":
        return "not set"
    if key in MASKED:
        return f"ending {str(value)[-4:]}"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def structure_preview(db: Database, employee_id: str) -> SalaryStructure:
    employee = _employee_or_404(db, employee_id)
    compensation = employee.get("compensation")
    if not compensation or not compensation.get("annual_ctc"):
        raise HTTPException(status_code=422, detail="Set this employee's annual salary (CTC) first.")
    profile = PayrollProfile(**(employee.get("payroll") or {}))
    return salary_structure(int(compensation["annual_ctc"]), get_settings(db), profile.pf_applicable)


# --- Calculating a run ----------------------------------------------------------------------------

def _year_to_date(db: Database, employee_ids: list[str], month: str) -> dict[str, dict[str, int]]:
    totals: dict[str, dict[str, int]] = {}
    rows = db[PAYSLIPS].find(
        {"employee_id": {"$in": employee_ids}, "status": "finalized", "month": {"$gte": financial_year_start(month), "$lt": month}},
        {"employee_id": 1, "month": 1, "gross_earnings": 1, "deductions": 1},
    )
    for row in rows:
        entry = totals.setdefault(row["employee_id"], {"gross": 0, "tds": 0, "professional_tax": 0, "months": set()})
        entry["months"].add(row["month"])
        entry["gross"] += row["gross_earnings"]
        entry["tds"] += row["deductions"]["tds"]
        entry["professional_tax"] += row["deductions"]["professional_tax"]
    return totals


def _calculate(db: Database, run: dict) -> tuple[list[dict], dict, list[str], list[str]]:
    month = run["month"]
    settings = get_settings(db)
    employees = attendance.employees_in_month(db, month)
    summaries = attendance.month_summaries(db, employees, month)
    ytd = _year_to_date(db, [e["_id"] for e in employees], month)
    department_ids = list({e["department_id"] for e in employees if e.get("department_id")})
    departments = {d["_id"]: d["name"] for d in db[DEPARTMENTS].find({"_id": {"$in": department_ids}}, {"name": 1})}
    days_in_month = calendar.monthrange(int(month[:4]), int(month[5:7]))[1]
    payslips, warnings, skipped = [], [], []
    totals = dict.fromkeys(TOTAL_KEYS, 0)
    for employee in employees:
        label = f"{employee['full_name']} ({employee['employee_code']})"
        compensation = employee.get("compensation") or {}
        if not compensation.get("annual_ctc"):
            skipped.append(f"{label}: no salary set")
            continue
        if compensation.get("currency", "INR") != "INR":
            skipped.append(f"{label}: salary is in {compensation['currency']}; Indian payroll needs INR")
            continue
        profile = PayrollProfile(**(employee.get("payroll") or {}))
        structure = salary_structure(int(compensation["annual_ctc"]), settings, profile.pf_applicable)
        summary = summaries[employee["_id"]]
        previous = ytd.get(employee["_id"], {"gross": 0, "tds": 0, "professional_tax": 0, "months": set()})
        # Salary already received this financial year but not through a finalized payslip here.
        earlier = _months_between(max(financial_year_start(month), employee["date_of_joining"][:7]), month)
        missing = [m for m in earlier if m not in previous["months"]]
        if profile.opening_fy == financial_year_label(month):
            prior_gross, prior_tds, assumed = profile.opening_gross, profile.opening_tds, False
        else:
            prior_gross, prior_tds, assumed = structure.gross * len(missing), 0, bool(missing)
        exit_month = (employee.get("date_of_exit") or "")[:7] or None
        result = calculate_month(
            structure=structure, month=month, days_in_month=days_in_month, paid_days=summary.paid_days, settings=settings,
            tax_regime=profile.tax_regime, pt_state=profile.pt_state, pf_applicable=profile.pf_applicable,
            old_regime_deductions=profile.old_regime_deductions, ytd_gross=previous["gross"] + prior_gross,
            ytd_tds=previous["tds"] + prior_tds, ytd_professional_tax=previous["professional_tax"],
            months_employed_left=len(_months_between(month, exit_month)) + 1 if exit_month else None,
        )
        slip_warnings = []
        if assumed and result["tax_projection"]["annual_tax"]:
            slip_warnings.append(
                f"{len(missing)} earlier month(s) of FY {financial_year_label(month)} have no payslip here; assumed full salary "
                "with no TDS. Record opening salary and TDS in the payroll profile if tax was deducted elsewhere"
            )
        if summary.incomplete:
            slip_warnings.append(f"{summary.incomplete} day(s) without a check-out are counted as paid; correct attendance if needed")
        if not profile.pt_state:
            slip_warnings.append("No professional tax state set")
        elif profile.pt_state not in settings.professional_tax:
            slip_warnings.append(f"No professional tax rules for state {profile.pt_state}, so none was deducted")
        if result["deductions"]["tds"] and not profile.pan:
            slip_warnings.append("No PAN on file: TDS may have to be deducted at 20% (section 206AA)")
        if not (profile.bank_account and profile.ifsc):
            slip_warnings.append("No bank account details for salary transfer")
        warnings.extend(f"{label}: {text}" for text in slip_warnings)
        department = departments.get(employee.get("department_id"))
        payslips.append({
            "_id": new_id(), "run_id": run["_id"], "month": month, "status": "draft", "employee_id": employee["_id"],
            "employee_code": employee["employee_code"], "full_name": employee["full_name"], "designation": employee.get("designation"),
            "department_name": department, "date_of_joining": employee["date_of_joining"], "pan": profile.pan, "uan": profile.uan,
            "bank_account": profile.bank_account, "ifsc": profile.ifsc, "tax_regime": profile.tax_regime, "pt_state": profile.pt_state,
            "days_in_month": days_in_month, "employed_days": summary.employed_days, "paid_days": summary.paid_days,
            "lop_days": summary.lop_days, "structure": structure.model_dump(), **result, "warnings": slip_warnings,
        })
        totals["gross"] += result["gross_earnings"]
        totals["deductions"] += result["total_deductions"]
        totals["net_pay"] += result["net_pay"]
        totals["employer_cost"] += result["gross_earnings"] + sum(result["employer_contributions"].values())
        totals["pf"] += result["deductions"]["pf"] + result["employer_contributions"]["pf"]
        totals["esi"] += result["deductions"]["esi"] + result["employer_contributions"]["esi"]
        totals["professional_tax"] += result["deductions"]["professional_tax"]
        totals["tds"] += result["deductions"]["tds"]
    return payslips, totals, warnings, skipped


def _store_calculation(db: Database, run: dict) -> dict:
    """Recalculate a draft run the caller has claimed. Returns the stored run."""
    payslips, totals, warnings, skipped = _calculate(db, run)
    existing = {row["employee_id"]: row["_id"] for row in db[PAYSLIPS].find({"run_id": run["_id"]}, {"employee_id": 1})}
    for slip in payslips:  # keep each person's payslip id stable, so links to it keep working
        slip["_id"] = existing.get(slip["employee_id"], slip["_id"])
    db[PAYSLIPS].delete_many({"run_id": run["_id"]})
    if payslips:
        db[PAYSLIPS].insert_many(payslips)
    return db[PAYROLL_RUNS].find_one_and_update({"_id": run["_id"]}, {"$set": {
        "employee_count": len(payslips), "totals": totals, "warnings": warnings, "skipped": skipped, "calculated_at": _now(),
    }}, return_document=True)


@contextmanager
def _claimed(db: Database, run_id: str, action: str):
    """Hold a draft run exclusively while it is recalculated, deleted or finalized. 409 if it isn't a draft or is busy."""
    now = _now()
    run = db[PAYROLL_RUNS].find_one_and_update(
        {"_id": run_id, "status": "draft", "$or": [{"busy_since": None}, {"busy_since": {"$lt": now - CLAIM_TIMEOUT}}]},
        {"$set": {"busy_since": now}}, return_document=True,
    )
    if run is None:
        current = _run_or_404(db, run_id)
        if current["status"] != "draft":
            raise HTTPException(status_code=409, detail=f"A finalized payroll run can't be {action}.")
        raise HTTPException(status_code=409, detail="This payroll run is being updated by another request. Try again in a moment.")
    try:
        yield run
    finally:
        db[PAYROLL_RUNS].update_one({"_id": run_id, "busy_since": now}, {"$set": {"busy_since": None}})


def _run_or_404(db: Database, run_id: str) -> dict:
    run = db[PAYROLL_RUNS].find_one({"_id": run_id})
    if run is None:
        raise HTTPException(status_code=404, detail="Payroll run not found.")
    return run


def create_run(db: Database, month: str, user: dict) -> PayrollRunDetail:
    if month > attendance.today_ist().strftime("%Y-%m"):
        raise HTTPException(status_code=422, detail="Payroll can't be run for a future month.")
    year_end = f"{int(financial_year_start(month)[:4]) + 1}-03"
    later = db[PAYROLL_RUNS].find_one({"status": "finalized", "month": {"$gt": month, "$lte": year_end}}, {"month": 1})
    if later:
        raise HTTPException(status_code=409, detail=(
            f"{later['month']} is already finalized. Earlier months of the same financial year can't be added afterwards, "
            "because their TDS would not be counted. Record the salary and TDS as an opening balance in the payroll profile instead."
        ))
    run = {
        "_id": new_id(), "month": month, "status": "draft", "employee_count": 0, "totals": dict.fromkeys(TOTAL_KEYS, 0),
        "warnings": [], "skipped": [], "created_by": user["_id"], "created_at": _now(), "calculated_at": _now(),
        "busy_since": _now(),
    }
    try:
        db[PAYROLL_RUNS].insert_one(run)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail=f"A payroll run for {month} already exists.")
    try:
        _store_calculation(db, run)
    finally:
        db[PAYROLL_RUNS].update_one({"_id": run["_id"]}, {"$set": {"busy_since": None}})
    _audit(db, "payroll_run_created", user, run_id=run["_id"], month=month)
    return get_run(db, run["_id"])


def recalculate(db: Database, run_id: str, user: dict) -> PayrollRunDetail:
    with _claimed(db, run_id, "recalculated") as run:
        _store_calculation(db, run)
    _audit(db, "payroll_run_recalculated", user, run_id=run_id, month=run["month"])
    return get_run(db, run_id)


def delete_run(db: Database, run_id: str, user: dict) -> None:
    with _claimed(db, run_id, "deleted") as run:
        db[PAYROLL_RUNS].delete_one({"_id": run_id, "status": "draft"})  # the run first: its payslips are useless without it
        db[PAYSLIPS].delete_many({"run_id": run_id})
    _audit(db, "payroll_run_deleted", user, run_id=run_id, month=run["month"])


def finalize(db: Database, run_id: str, acknowledge_warnings: bool, user: dict) -> PayrollRunDetail:
    with _claimed(db, run_id, "finalized again") as run:
        if run["month"] >= attendance.today_ist().strftime("%Y-%m"):
            raise HTTPException(status_code=409, detail="A month can be finalized only after it has ended, when attendance is complete.")
        earlier = db[PAYROLL_RUNS].find_one(
            {"status": "draft", "month": {"$gte": financial_year_start(run["month"]), "$lt": run["month"]}}, {"month": 1}
        )
        if earlier:
            raise HTTPException(status_code=409, detail=f"Finalize {earlier['month']} first. TDS depends on earlier months of the financial year.")
        # Never lock figures the admin has not seen: recalculate, and stop if anything moved.
        fresh = _store_calculation(db, run)
        if (fresh["totals"], fresh["warnings"], fresh["skipped"], fresh["employee_count"]) != (
            run["totals"], run["warnings"], run["skipped"], run["employee_count"]
        ):
            raise HTTPException(status_code=409, detail=(
                "Attendance, leave or salary changed since this draft was calculated. It has been recalculated: "
                "review the new figures and finalize again."
            ))
        if fresh["warnings"] and not acknowledge_warnings:
            raise HTTPException(status_code=409, detail=f"This run has {len(fresh['warnings'])} warning(s). Review them and confirm to finalize.")
        if not fresh["employee_count"]:
            raise HTTPException(status_code=409, detail="There are no payslips in this run.")
        db[PAYSLIPS].update_many({"run_id": run_id}, {"$set": {"status": "finalized"}})
        db[PAYROLL_RUNS].update_one(
            {"_id": run_id, "status": "draft"},
            {"$set": {"status": "finalized", "finalized_at": _now(), "finalized_by": user["_id"]}},
        )
    _audit(db, "payroll_run_finalized", user, run_id=run_id, month=run["month"], totals=fresh["totals"])
    # Later draft months of the same financial year used the old year-to-date figures for TDS: refresh them.
    # A later draft that is busy is skipped; it is recalculated again when it is finalized anyway.
    year_end = f"{int(financial_year_start(run['month'])[:4]) + 1}-03"
    for later in db[PAYROLL_RUNS].find({"status": "draft", "month": {"$gt": run["month"], "$lte": year_end}}, {"_id": 1}):
        try:
            with _claimed(db, later["_id"], "recalculated") as claimed:
                _store_calculation(db, claimed)
        except HTTPException as error:
            # Not fatal: finalizing that month recalculates it first. But say so instead of hiding it.
            logger.warning("Could not refresh later payroll draft %s after finalizing %s: %s", later["_id"], run["month"], error.detail)
    return get_run(db, run_id)


# --- Reading --------------------------------------------------------------------------------------

def _payslip_read(slip: dict) -> PayslipRead:
    account = slip.get("bank_account")
    return PayslipRead(
        id=slip["_id"], **{k: slip.get(k) for k in (
            "run_id", "month", "status", "employee_id", "employee_code", "full_name", "designation", "department_name",
            "date_of_joining", "pan", "uan", "tax_regime", "pt_state", "days_in_month", "employed_days", "paid_days",
            "lop_days", "earnings", "gross_earnings", "deductions", "total_deductions", "employer_contributions",
            "net_pay", "tax_projection",
        )},
        bank_account_last4=account[-4:] if account else None,
        structure=SalaryStructure(**slip["structure"]),
        warnings=slip.get("warnings", []),
    )


def _run_read(run: dict, emails: dict[str, str]) -> dict:
    return dict(
        id=run["_id"], month=run["month"], status=run["status"], employee_count=run.get("employee_count", 0),
        totals=run.get("totals", {}), warnings=run.get("warnings", []), skipped=run.get("skipped", []),
        created_at=run["created_at"], calculated_at=run.get("calculated_at", run["created_at"]),
        finalized_at=run.get("finalized_at"), finalized_by=emails.get(run.get("finalized_by")),
    )


def _emails(db: Database, runs: list[dict]) -> dict[str, str]:
    ids = list({run["finalized_by"] for run in runs if run.get("finalized_by")})
    return {u["_id"]: u["email"] for u in db[USERS].find({"_id": {"$in": ids}}, {"email": 1})} if ids else {}


def list_runs(db: Database, page: int, page_size: int) -> PayrollRunPage:
    total = db[PAYROLL_RUNS].count_documents({})
    runs = list(db[PAYROLL_RUNS].find().sort("month", -1).skip((page - 1) * page_size).limit(page_size))
    emails = _emails(db, runs)
    return PayrollRunPage(items=[PayrollRunRead(**_run_read(run, emails)) for run in runs], total=total, page=page, page_size=page_size)


def get_run(db: Database, run_id: str) -> PayrollRunDetail:
    run = _run_or_404(db, run_id)
    slips = db[PAYSLIPS].find({"run_id": run_id}).sort([("full_name", 1), ("_id", 1)])
    return PayrollRunDetail(**_run_read(run, _emails(db, [run])), payslips=[_payslip_read(s) for s in slips])


def get_payslip(db: Database, payslip_id: str) -> PayslipRead:
    slip = db[PAYSLIPS].find_one({"_id": payslip_id})
    if slip is None:
        raise HTTPException(status_code=404, detail="Payslip not found.")
    return _payslip_read(slip)


def my_payslips(db: Database, user: dict, page: int, page_size: int) -> PayslipPage:
    employee = own_employee_record(db, user)
    query = {"employee_id": employee["_id"], "status": "finalized"}
    rows = db[PAYSLIPS].find(query).sort("month", -1).skip((page - 1) * page_size).limit(page_size)
    return PayslipPage(items=[_payslip_read(row) for row in rows], total=db[PAYSLIPS].count_documents(query), page=page, page_size=page_size)


def my_payslip(db: Database, user: dict, payslip_id: str) -> PayslipRead:
    employee = own_employee_record(db, user)
    slip = db[PAYSLIPS].find_one({"_id": payslip_id, "employee_id": employee["_id"], "status": "finalized"})
    if slip is None:
        raise HTTPException(status_code=404, detail="Payslip not found.")
    return _payslip_read(slip)


def _csv_safe(value) -> str:
    """Stop spreadsheet formula injection: a cell starting with = + - @ is treated as text."""
    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export_csv(db: Database, run_id: str, user: dict) -> str:
    run = _run_or_404(db, run_id)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "Employee code", "Name", "PAN", "UAN", "Bank account", "IFSC", "Paid days", "LOP days", "Gross earnings",
        "PF (employee)", "PF (employer)", "ESI (employee)", "ESI (employer)", "Professional tax", "TDS", "Net pay",
    ])
    for slip in db[PAYSLIPS].find({"run_id": run_id}).sort([("full_name", 1), ("_id", 1)]):
        writer.writerow([_csv_safe(v) for v in (
            slip["employee_code"], slip["full_name"], slip.get("pan"), slip.get("uan"), slip.get("bank_account"), slip.get("ifsc"),
            slip["paid_days"], slip["lop_days"], slip["gross_earnings"], slip["deductions"]["pf"], slip["employer_contributions"]["pf"],
            slip["deductions"]["esi"], slip["employer_contributions"]["esi"], slip["deductions"]["professional_tax"],
            slip["deductions"]["tds"], slip["net_pay"],
        )])
    _audit(db, "payroll_run_exported", user, run_id=run_id, month=run["month"])  # the file contains bank details
    return buffer.getvalue()
