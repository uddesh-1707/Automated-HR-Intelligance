"""Payroll: Indian rules (unit tests with hand-worked figures) and the run lifecycle through the API."""

import calendar
from datetime import date, datetime, timezone

import pytest

from app.core.database import get_database
from app.schemas.payroll import PayrollSettings
from app.services import attendance as attendance_service
from app.services.payroll_rules import (
    amount_in_words,
    calculate_month,
    income_tax,
    indian_format,
    months_left_in_financial_year,
    professional_tax,
    rupees,
    salary_structure,
)

SETTINGS = PayrollSettings()
NEW, OLD = SETTINGS.tax_rules["new"], SETTINGS.tax_rules["old"]
PASSWORD = "employee-password-123"


# --- Rules -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("taxable, expected", [
    (1_200_000, 0),          # 87A rebate wipes out the 60,000 slab tax
    (1_210_000, 10_400),     # marginal relief: tax capped at the 10,000 above 12 lakh, plus 4% cess
    (2_000_000, 208_000),    # 20,000 + 40,000 + 60,000 + 80,000, plus cess
    (2_303_400, 286_884),    # the 24 LPA example below
])
def test_new_regime_income_tax(taxable, expected):
    assert income_tax(taxable, NEW) == expected


def test_old_regime_income_tax():
    assert income_tax(500_000, OLD) == 0  # rebate up to 12,500
    assert income_tax(1_000_000, OLD) == 117_000  # 12,500 + 1,00,000, plus cess


def test_salary_structure_from_ctc():
    s = salary_structure(1_200_000, SETTINGS, pf_applicable=True)
    assert (s.monthly_ctc, s.basic, s.hra, s.special_allowance, s.gross) == (100_000, 50_000, 20_000, 28_200, 98_200)
    assert s.employer_pf == 1_800 and s.esi_applicable is False  # PF on the 15,000 wage ceiling
    assert s.basic >= s.gross / 2  # Labour Codes: wages at least 50% of pay


def test_esi_applies_to_low_salaries_and_ctc_still_adds_up():
    s = salary_structure(240_000, SETTINGS, pf_applicable=True)
    assert s.esi_applicable and s.gross == 18_208 and s.employer_pf == 1_200 and s.employer_esi == 592
    assert s.gross + s.employer_pf + s.employer_esi == s.monthly_ctc


def test_professional_tax_slabs_and_february():
    mh = SETTINGS.professional_tax["MH"]
    assert [professional_tax(mh, g, 3) for g in (7_000, 9_000, 25_000)] == [0, 175, 200]
    assert professional_tax(mh, 25_000, 2) == 300
    assert professional_tax(SETTINGS.professional_tax["DL"], 90_000, 3) == 0
    assert professional_tax(None, 90_000, 3) == 0


def test_helpers():
    assert [months_left_in_financial_year(m) for m in (4, 12, 3)] == [12, 4, 1]
    assert indian_format(12_345_678) == "1,23,45,678" and indian_format(999) == "999"
    assert amount_in_words(96_200) == "Ninety Six Thousand Two Hundred Rupees Only"
    assert amount_in_words(10_000_001) == "One Crore One Rupees Only"


def _month(ctc, month="2026-04", days=30, paid=30, regime="new", pt_state="MH", ytd_gross=0, ytd_tds=0):
    return calculate_month(
        structure=salary_structure(ctc, SETTINGS, True), month=month, days_in_month=days, paid_days=paid, settings=SETTINGS,
        tax_regime=regime, pt_state=pt_state, pf_applicable=True, old_regime_deductions=0,
        ytd_gross=ytd_gross, ytd_tds=ytd_tds, ytd_professional_tax=0,
    )


def test_full_month_at_12_lakh_has_no_tds():
    result = _month(1_200_000)
    assert result["gross_earnings"] == 98_200
    assert result["deductions"] == {"pf": 1_800, "esi": 0, "professional_tax": 200, "tds": 0}
    assert result["net_pay"] == 96_200


def test_tds_spread_over_the_year_at_24_lakh():
    result = _month(2_400_000)
    assert result["tax_projection"]["taxable_income"] == 2_303_400  # 1,98,200 x 12 - 75,000 standard deduction
    assert result["deductions"]["tds"] == 23_907  # 2,86,884 / 12 months


def test_loss_of_pay_prorates_every_component():
    result = _month(1_200_000, month="2026-11", days=30, paid=27)
    assert result["earnings"] == {"basic": 45_000, "hra": 18_000, "special_allowance": 25_380}
    assert result["deductions"]["pf"] == 1_800  # 12% of the 15,000 ceiling still applies


def test_zero_paid_days_means_zero_pay_and_no_negative_net():
    result = _month(2_400_000, paid=0)
    assert result["gross_earnings"] == 0 and result["net_pay"] == 0 and result["deductions"]["tds"] == 0


# --- API lifecycle --------------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(attendance_service, "_now", lambda: datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc))


def _db(client):
    return next(client.app.dependency_overrides[get_database]())


def _employee(client, admin_headers, email, name, ctc=1_200_000, joined="2025-06-01"):
    payload = {"full_name": name, "email": email, "date_of_joining": joined}
    if ctc:
        payload["compensation"] = {"annual_ctc": ctc, "currency": "INR"}
    response = client.post("/api/v1/employees", json=payload, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def _profile(client, admin_headers, employee_id, **overrides):
    body = {"tax_regime": "new", "pt_state": "MH", "pf_applicable": True, "pan": "ABCDE1234F", "uan": "100200300400",
            "bank_account": "123456789012", "ifsc": "HDFC0001234", **overrides}
    response = client.put(f"/api/v1/payroll/employees/{employee_id}/profile", json=body, headers=admin_headers)
    assert response.status_code == 200, response.text


def _present_all_month(client, employee_id, month):
    """Insert a 'present' record for every working day of the month."""
    year, number = int(month[:4]), int(month[5:])
    db = _db(client)
    for day in range(1, calendar.monthrange(year, number)[1] + 1):
        current = date(year, number, day)
        if current.weekday() < 5:
            db["attendance"].insert_one({"_id": f"{employee_id}-{current}", "employee_id": employee_id, "date": current.isoformat(),
                                         "check_in": None, "check_out": None, "status_override": "present", "source": "hr"})


def _run(client, admin_headers, month):
    response = client.post("/api/v1/payroll/runs", json={"month": month}, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_run_calculates_payslips_from_attendance(client, admin_headers):
    full = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    partial = _employee(client, admin_headers, "ravi@example.com", "Ravi Kumar")
    _employee(client, admin_headers, "nosalary@example.com", "No Salary", ctc=None)
    for person in (full, partial):
        _profile(client, admin_headers, person["id"])
    _present_all_month(client, full["id"], "2026-11")

    run = _run(client, admin_headers, "2026-11")
    assert run["status"] == "draft" and run["employee_count"] == 2
    assert run["skipped"] == ["No Salary (EMP-0003): no salary set"]
    slips = {s["full_name"]: s for s in run["payslips"]}
    asha = slips["Asha Rao"]
    assert (asha["paid_days"], asha["lop_days"], asha["gross_earnings"], asha["net_pay"]) == (30, 0, 98_200, 96_200)
    assert asha["deductions"] == {"pf": 1_800, "esi": 0, "professional_tax": 200, "tds": 0}
    assert asha["bank_account_last4"] == "9012" and "bank_account" not in asha

    # Ravi has no attendance at all in November: 21 working days of LOP, paid for the 9 weekend days only.
    ravi = slips["Ravi Kumar"]
    assert ravi["lop_days"] == 21 and ravi["paid_days"] == 9 and ravi["gross_earnings"] == rupees(50_000 * 9 / 30) + rupees(20_000 * 9 / 30) + rupees(28_200 * 9 / 30)
    assert run["totals"]["net_pay"] == asha["net_pay"] + ravi["net_pay"]

    assert client.post("/api/v1/payroll/runs", json={"month": "2026-11"}, headers=admin_headers).status_code == 409
    assert client.post("/api/v1/payroll/runs", json={"month": "2027-01"}, headers=admin_headers).status_code == 422


def test_finalize_rules_and_employee_payslips(client, admin_headers):
    employee = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    _profile(client, admin_headers, employee["id"], pan=None)  # missing PAN only matters when TDS is due
    _present_all_month(client, employee["id"], "2026-11")
    headers = {"Authorization": "Bearer " + client.post("/api/v1/auth/signup", json={
        "email": "asha@example.com", "password": PASSWORD, "account_type": "employee"}).json()["access_token"]}

    november = _run(client, admin_headers, "2026-11")
    assert client.get("/api/v1/me/payslips", headers=headers).json()["items"] == []  # drafts are invisible to employees

    december = _run(client, admin_headers, "2026-12")
    early = client.post(f"/api/v1/payroll/runs/{december['id']}/finalize", json={}, headers=admin_headers)
    assert early.status_code == 409 and "ended" in early.json()["detail"]

    finalized = client.post(f"/api/v1/payroll/runs/{november['id']}/finalize", json={}, headers=admin_headers)
    assert finalized.status_code == 200 and finalized.json()["finalized_by"] == "admin@example.com"
    assert client.post(f"/api/v1/payroll/runs/{november['id']}/recalculate", headers=admin_headers).status_code == 409
    assert client.delete(f"/api/v1/payroll/runs/{november['id']}", headers=admin_headers).status_code == 409
    assert client.delete(f"/api/v1/payroll/runs/{december['id']}", headers=admin_headers).status_code == 204

    mine = client.get("/api/v1/me/payslips", headers=headers).json()["items"]
    assert [(s["month"], s["net_pay"]) for s in mine] == [("2026-11", 96_200)]
    pdf = client.get(f"/api/v1/me/payslips/{mine[0]['id']}/pdf", headers=headers)
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF")
    assert client.get(f"/api/v1/payroll/payslips/{mine[0]['id']}/pdf", headers=admin_headers).content.startswith(b"%PDF")


def test_warnings_need_acknowledgement(client, admin_headers):
    employee = _employee(client, admin_headers, "asha@example.com", "Asha Rao")  # no payroll profile at all
    run = _run(client, admin_headers, "2026-11")
    assert any("No professional tax state set" in w for w in run["warnings"])
    assert any("No bank account" in w for w in run["warnings"])
    blocked = client.post(f"/api/v1/payroll/runs/{run['id']}/finalize", json={}, headers=admin_headers)
    assert blocked.status_code == 409 and "warning" in blocked.json()["detail"]
    ok = client.post(f"/api/v1/payroll/runs/{run['id']}/finalize", json={"acknowledge_warnings": True}, headers=admin_headers)
    assert ok.status_code == 200 and employee["id"] == ok.json()["payslips"][0]["employee_id"]


def test_months_finalize_in_order_and_tds_carries_forward(client, admin_headers):
    employee = _employee(client, admin_headers, "rich@example.com", "High Earner", ctc=2_400_000)
    _profile(client, admin_headers, employee["id"])
    for month in ("2026-10", "2026-11"):
        _present_all_month(client, employee["id"], month)
    october, november = _run(client, admin_headers, "2026-10"), _run(client, admin_headers, "2026-11")

    out_of_order = client.post(f"/api/v1/payroll/runs/{november['id']}/finalize", json={}, headers=admin_headers)
    assert out_of_order.status_code == 409 and "2026-10" in out_of_order.json()["detail"]

    # Payroll started mid-year (nothing for April to September), so the run warns that earlier months were assumed.
    assert any("assumed full salary" in w for w in october["warnings"])
    october = client.post(f"/api/v1/payroll/runs/{october['id']}/finalize", json={"acknowledge_warnings": True}, headers=admin_headers).json()
    october_slip = october["payslips"][0]
    # 6 assumed months + October + 5 projected = the full year: 1,98,200 x 12 - 75,000 = 23,03,400 taxable -> 2,86,884 tax.
    assert october_slip["tax_projection"]["annual_tax"] == 286_884
    assert october_slip["deductions"]["tds"] == 47_814  # 2,86,884 / 6 months left (October to March)
    november = client.get(f"/api/v1/payroll/runs/{november['id']}", headers=admin_headers).json()  # recalculated on finalize
    november_slip = november["payslips"][0]
    assert november_slip["tax_projection"]["tds_paid_before"] == october_slip["deductions"]["tds"] > 0
    expected = rupees((november_slip["tax_projection"]["annual_tax"] - october_slip["deductions"]["tds"]) / 5)
    assert november_slip["deductions"]["tds"] == expected


def test_opening_balance_replaces_the_mid_year_assumption(client, admin_headers):
    employee = _employee(client, admin_headers, "rich@example.com", "High Earner", ctc=2_400_000)
    # Previous payroll software paid 6 months (April to September) and deducted 1,40,000 TDS.
    _profile(client, admin_headers, employee["id"], opening_fy="2026-27", opening_gross=1_189_200, opening_tds=140_000)
    _present_all_month(client, employee["id"], "2026-10")
    slip = _run(client, admin_headers, "2026-10")["payslips"][0]
    assert slip["tax_projection"]["tds_paid_before"] == 140_000
    assert slip["deductions"]["tds"] == rupees((286_884 - 140_000) / 6)
    assert not any("assumed" in w for w in slip["warnings"])


def test_profile_validation_and_audit_hides_identifiers(client, admin_headers):
    employee = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    url = f"/api/v1/payroll/employees/{employee['id']}/profile"
    assert client.put(url, json={"pan": "BADPAN"}, headers=admin_headers).status_code == 422
    assert client.put(url, json={"pt_state": "ZZ"}, headers=admin_headers).status_code == 422
    assert client.put(url, json={"pan": "abcde1234f", "ifsc": "hdfc0001234", "bank_account": "1234 5678 9012"}, headers=admin_headers).json()["pan"] == "ABCDE1234F"
    audit = _db(client)["audit_logs"].find_one({"event": "payroll_profile_updated", "employee_id": employee["id"]}, sort=[("created_at", -1)])
    assert "ABCDE1234F" not in str(audit) and "123456789012" not in str(audit)
    structure = client.get(f"/api/v1/payroll/employees/{employee['id']}/structure", headers=admin_headers).json()
    assert structure["gross"] == 98_200


def test_payroll_is_admin_only(client, admin_headers):
    recruiter = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    recruiter_auth = {"Authorization": f"Bearer {recruiter.json()['access_token']}"}
    for path in ("/api/v1/payroll/runs", "/api/v1/payroll/settings"):
        assert client.get(path, headers=recruiter_auth).status_code == 403
    _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    employee_auth = {"Authorization": "Bearer " + client.post("/api/v1/auth/signup", json={
        "email": "asha@example.com", "password": PASSWORD, "account_type": "employee"}).json()["access_token"]}
    assert client.get("/api/v1/payroll/runs", headers=employee_auth).status_code == 403


def test_employee_cannot_download_someone_elses_payslip(client, admin_headers):
    for email, name in (("asha@example.com", "Asha Rao"), ("ravi@example.com", "Ravi Kumar")):
        _profile(client, admin_headers, _employee(client, admin_headers, email, name)["id"])
    run = _run(client, admin_headers, "2026-11")
    client.post(f"/api/v1/payroll/runs/{run['id']}/finalize", json={"acknowledge_warnings": True}, headers=admin_headers)
    ravi_slip = next(s for s in run["payslips"] if s["full_name"] == "Ravi Kumar")
    asha = {"Authorization": "Bearer " + client.post("/api/v1/auth/signup", json={
        "email": "asha@example.com", "password": PASSWORD, "account_type": "employee"}).json()["access_token"]}
    assert client.get(f"/api/v1/me/payslips/{ravi_slip['id']}/pdf", headers=asha).status_code == 404


def test_csv_export_neutralises_spreadsheet_formulas(client, admin_headers):
    employee = _employee(client, admin_headers, "evil@example.com", "=HYPERLINK(\"http://x\")")
    _profile(client, admin_headers, employee["id"])
    run = _run(client, admin_headers, "2026-11")
    csv_text = client.get(f"/api/v1/payroll/runs/{run['id']}/export", headers=admin_headers).text
    assert "'=HYPERLINK" in csv_text and "123456789012" in csv_text


# --- Regression tests from the code review ---------------------------------------------------------

def test_finalize_recalculates_and_stops_when_figures_changed(client, admin_headers):
    employee = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    _profile(client, admin_headers, employee["id"])
    _present_all_month(client, employee["id"], "2026-11")
    run = _run(client, admin_headers, "2026-11")
    slip_id = run["payslips"][0]["id"]
    # Attendance is corrected after the draft was calculated: 2 working days become absent.
    db = _db(client)
    for day in ("2026-11-02", "2026-11-03"):
        db["attendance"].update_one({"employee_id": employee["id"], "date": day}, {"$set": {"status_override": "absent"}})

    stale = client.post(f"/api/v1/payroll/runs/{run['id']}/finalize", json={"acknowledge_warnings": True}, headers=admin_headers)
    assert stale.status_code == 409 and "recalculated" in stale.json()["detail"]
    fresh = client.get(f"/api/v1/payroll/runs/{run['id']}", headers=admin_headers).json()
    assert fresh["status"] == "draft" and fresh["payslips"][0]["lop_days"] == 2
    assert fresh["payslips"][0]["id"] == slip_id  # ids survive recalculation

    done = client.post(f"/api/v1/payroll/runs/{run['id']}/finalize", json={"acknowledge_warnings": True}, headers=admin_headers)
    assert done.status_code == 200 and done.json()["payslips"][0]["lop_days"] == 2


def test_busy_run_cannot_be_changed_by_a_second_request(client, admin_headers):
    _profile(client, admin_headers, _employee(client, admin_headers, "asha@example.com", "Asha Rao")["id"])
    run = _run(client, admin_headers, "2026-11")
    db = _db(client)
    db["payroll_runs"].update_one({"_id": run["id"]}, {"$set": {"busy_since": datetime.now(timezone.utc)}})
    for method, path in (("post", "recalculate"), ("post", "finalize"), ("delete", "")):
        url = f"/api/v1/payroll/runs/{run['id']}" + (f"/{path}" if path else "")
        response = getattr(client, method)(url, **({"json": {"acknowledge_warnings": True}} if path == "finalize" else {}), headers=admin_headers)
        assert response.status_code == 409 and "another request" in response.json()["detail"], (path, response.text)
    # A claim left behind by a crashed request expires.
    db["payroll_runs"].update_one({"_id": run["id"]}, {"$set": {"busy_since": datetime(2020, 1, 1, tzinfo=timezone.utc)}})
    assert client.post(f"/api/v1/payroll/runs/{run['id']}/recalculate", headers=admin_headers).status_code == 200
    assert db["payroll_runs"].find_one({"_id": run["id"]})["busy_since"] is None


def test_earlier_month_cannot_be_added_after_a_later_one_is_final(client, admin_headers):
    _profile(client, admin_headers, _employee(client, admin_headers, "asha@example.com", "Asha Rao")["id"])
    november = _run(client, admin_headers, "2026-11")
    assert client.post(f"/api/v1/payroll/runs/{november['id']}/finalize", json={"acknowledge_warnings": True}, headers=admin_headers).status_code == 200
    late = client.post("/api/v1/payroll/runs", json={"month": "2026-10"}, headers=admin_headers)
    assert late.status_code == 409 and "opening balance" in late.json()["detail"]
    assert client.post("/api/v1/payroll/runs", json={"month": "2026-03"}, headers=admin_headers).status_code == 201  # previous FY is fine


def test_professional_tax_state_in_use_cannot_be_removed_and_missing_rules_warn(client, admin_headers):
    employee = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    _profile(client, admin_headers, employee["id"], pt_state="KA")
    rules = client.get("/api/v1/payroll/settings", headers=admin_headers).json()["professional_tax"]
    without_ka = {code: rule for code, rule in rules.items() if code != "KA"}
    blocked = client.patch("/api/v1/payroll/settings", json={"professional_tax": without_ka}, headers=admin_headers)
    assert blocked.status_code == 422 and "KA" in blocked.json()["detail"]
    # If the rules disappear anyway (e.g. edited in the database), the run says so instead of silently deducting 0.
    _db(client)["settings"].update_one({"_id": "payroll"}, {"$set": {"professional_tax": without_ka}}, upsert=True)
    run = _run(client, admin_headers, "2026-11")
    assert any("No professional tax rules for state KA" in w for w in run["warnings"])


def test_exit_month_collects_the_rest_of_the_years_tax():
    # 24 LPA, leaving in December after 8 months paid (no TDS so far): no salary is projected for January to March.
    structure = salary_structure(2_400_000, SETTINGS, True)
    result = calculate_month(
        structure=structure, month="2026-12", days_in_month=31, paid_days=31, settings=SETTINGS, tax_regime="new",
        pt_state=None, pf_applicable=True, old_regime_deductions=0, ytd_gross=structure.gross * 8, ytd_tds=0,
        ytd_professional_tax=0, months_employed_left=1,
    )
    assert result["tax_projection"]["projected_annual_gross"] == structure.gross * 9
    assert result["tax_projection"]["months_remaining"] == 1
    assert result["deductions"]["tds"] == result["tax_projection"]["annual_tax"]


def test_payroll_profile_history_is_masked_and_admin_only(client, admin_headers):
    employee = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    _profile(client, admin_headers, employee["id"])
    _profile(client, admin_headers, employee["id"], bank_account="999988887777")
    history = client.get(f"/api/v1/employees/{employee['id']}/history", headers=admin_headers).json()
    bank = [h for h in history if h["field"] == "payroll" and "Bank account" in h["new_value"]]
    assert bank and bank[0]["new_value"] == "Bank account: ending 7777" and bank[0]["previous_value"] == "Bank account: ending 9012"
    assert "999988887777" not in str(history)
    recruiter = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"}).json()
    hidden = client.get(f"/api/v1/employees/{employee['id']}/history", headers={"Authorization": f"Bearer {recruiter['access_token']}"}).json()
    assert not any(h["field"] == "payroll" for h in hidden)


def test_run_list_is_paginated(client, admin_headers):
    for month in ("2026-09", "2026-10", "2026-11"):
        _run(client, admin_headers, month)
    page = client.get("/api/v1/payroll/runs?page=2&page_size=2", headers=admin_headers).json()
    assert page["total"] == 3 and [r["month"] for r in page["items"]] == ["2026-09"]
