"""Leave: types, balances and pro-rating, applying, manager/HR decisions, cancelling, and the effect on attendance and LOP."""

from datetime import datetime, timezone

import pytest

from app.services import attendance as attendance_service
from helpers import signup_employee

PASSWORD = "employee-password-123"
ME = "/api/v1/me/leave"
HR = "/api/v1/leave"


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    # Wednesday 2 December 2026, 09:30 IST. Leave reads "today" through the attendance service.
    monkeypatch.setattr(attendance_service, "_now", lambda: datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc))


def _employee(client, admin_headers, email, name, joined="2025-06-01", **extra):
    response = client.post("/api/v1/employees", json={"full_name": name, "email": email, "date_of_joining": joined, **extra}, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def _account(client, email):
    response = signup_employee(client, email, PASSWORD)
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _types(client, headers, path=f"{ME}/types"):
    return {t["code"]: t for t in client.get(path, headers=headers).json()}


def _apply(client, headers, type_id, start, end=None, half_day=None, reason="Family function"):
    return client.post(f"{ME}/requests", json={
        "leave_type_id": type_id, "start_date": start, "end_date": end or start, "half_day": half_day, "reason": reason,
    }, headers=headers)


@pytest.fixture
def asha(client, admin_headers):
    employee = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    return employee, _account(client, "asha@example.com")


def test_default_indian_leave_types(client, admin_headers, asha):
    types = _types(client, asha[1])
    assert set(types) == {"CL", "SL", "EL", "ML", "LWP"}
    assert types["ML"]["annual_quota"] == 182 and types["ML"]["counts_all_days"] is True
    assert types["LWP"]["annual_quota"] is None and types["LWP"]["paid"] is False
    assert types["EL"]["allow_half_day"] is False


def test_working_days_skip_weekends_and_holidays(client, admin_headers, asha):
    client.post("/api/v1/attendance/holidays", json={"date": "2026-12-09", "name": "Company Day"}, headers=admin_headers)
    cl = _types(client, asha[1])["CL"]["id"]
    quote = client.get(f"{ME}/quote", params={"leave_type_id": cl, "from": "2026-12-04", "to": "2026-12-09"}, headers=asha[1]).json()
    assert quote["days"] == 3  # Fri 4, Mon 7, Tue 8 (Sat, Sun and the holiday are skipped)
    assert any("Company Day" in note for note in quote["skipped"]) and len(quote["skipped"]) == 3

    created = _apply(client, asha[1], cl, "2026-12-04", "2026-12-09")
    assert created.status_code == 201 and created.json()["days"] == 3 and created.json()["status"] == "pending"
    overlap = _apply(client, asha[1], cl, "2026-12-08")
    assert overlap.status_code == 409


def test_half_days_and_validation(client, admin_headers, asha):
    types = _types(client, asha[1])
    half = _apply(client, asha[1], types["SL"]["id"], "2026-12-03", half_day="first_half")
    assert half.status_code == 201 and half.json()["days"] == 0.5
    assert _apply(client, asha[1], types["EL"]["id"], "2026-12-10", half_day="first_half").status_code == 422
    assert _apply(client, asha[1], types["CL"]["id"], "2026-12-10", "2026-12-11", half_day="first_half").status_code == 422
    assert _apply(client, asha[1], types["CL"]["id"], "2026-12-05").status_code == 422  # Saturday only
    assert _apply(client, asha[1], types["CL"]["id"], "2026-10-01").status_code == 422  # more than 30 days back
    assert _apply(client, asha[1], types["CL"]["id"], "2026-12-30", "2027-01-02").status_code == 422  # crosses the year


def test_balance_pro_rating_and_limits(client, admin_headers):
    _employee(client, admin_headers, "new@example.com", "New Joiner", joined="2026-07-15")
    headers = _account(client, "new@example.com")
    balances = {b["leave_type"]["code"]: b for b in client.get(f"{ME}/balances", headers=headers).json()}
    assert balances["CL"]["entitled"] == 6  # July to December = 6 of 12 months
    assert balances["EL"]["entitled"] == 7.5
    assert balances["LWP"]["available"] is None

    cl = balances["CL"]["leave_type"]["id"]
    assert _apply(client, headers, cl, "2026-12-07", "2026-12-11").status_code == 201  # 5 days, pending
    too_many = _apply(client, headers, cl, "2026-12-14", "2026-12-15")
    assert too_many.status_code == 422 and "1 day(s) available" in too_many.json()["detail"]
    after = {b["leave_type"]["code"]: b for b in client.get(f"{ME}/balances", headers=headers).json()}
    assert after["CL"]["pending"] == 5 and after["CL"]["available"] == 1


def test_manager_approves_direct_reports_only(client, admin_headers):
    lead = _employee(client, admin_headers, "lead@example.com", "Lead Person")
    member = _employee(client, admin_headers, "member@example.com", "Team Member", manager_id=lead["id"])
    _employee(client, admin_headers, "other@example.com", "Other Person")
    lead_auth, member_auth, other_auth = _account(client, "lead@example.com"), _account(client, "member@example.com"), _account(client, "other@example.com")

    request = _apply(client, member_auth, _types(client, member_auth)["CL"]["id"], "2026-12-07").json()
    team = client.get(f"{ME}/team-requests", headers=lead_auth).json()  # pending by default
    assert [item["id"] for item in team["items"]] == [request["id"]] and team["counts"]["pending"] == 1
    assert client.get(f"{ME}/team-requests", headers=other_auth).json()["total"] == 0

    decision = {"decision": "approve", "note": "Enjoy"}
    # Not their report: told it does not exist (no status or approver), 404 since the 2026-12-10 review.
    assert client.post(f"{ME}/team-requests/{request['id']}/decision", json=decision, headers=other_auth).status_code == 404
    assert client.post(f"{ME}/team-requests/{request['id']}/decision", json=decision, headers=member_auth).status_code == 403
    approved = client.post(f"{ME}/team-requests/{request['id']}/decision", json=decision, headers=lead_auth)
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert approved.json()["decided_by"] == "lead@example.com"
    assert client.post(f"{ME}/team-requests/{request['id']}/decision", json=decision, headers=lead_auth).status_code == 409

    balance = {b["leave_type"]["code"]: b for b in client.get(f"{ME}/balances", headers=member_auth).json()}["CL"]
    assert balance["used"] == 1 and balance["pending"] == 0 and balance["available"] == 11
    assert member["id"] == approved.json()["employee"]["id"]


def test_hr_rejects_with_note_and_lists_requests(client, admin_headers, asha):
    request = _apply(client, asha[1], _types(client, asha[1])["CL"]["id"], "2026-12-07").json()
    assert client.post(f"{HR}/requests/{request['id']}/decision", json={"decision": "reject"}, headers=admin_headers).status_code == 422
    rejected = client.post(f"{HR}/requests/{request['id']}/decision", json={"decision": "reject", "note": "Quarter-end freeze"}, headers=admin_headers)
    assert rejected.status_code == 200 and rejected.json()["decision_note"] == "Quarter-end freeze"

    page = client.get(f"{HR}/requests", headers=admin_headers).json()
    assert page["total"] == 1 and page["counts"]["rejected"] == 1
    assert client.get(f"{HR}/requests", params={"status": "pending"}, headers=admin_headers).json()["total"] == 0
    assert client.get(f"{HR}/requests", params={"q": "asha"}, headers=admin_headers).json()["total"] == 1
    assert client.get(f"{HR}/requests", params={"q": "nobody"}, headers=admin_headers).json()["total"] == 0


def test_cancellation_rules(client, admin_headers, asha):
    types = _types(client, asha[1])
    pending = _apply(client, asha[1], types["CL"]["id"], "2026-12-07").json()
    assert pending["can_cancel"] is True
    assert client.post(f"{ME}/requests/{pending['id']}/cancel", json={}, headers=asha[1]).json()["status"] == "cancelled"

    future = _apply(client, asha[1], types["CL"]["id"], "2026-12-08").json()
    client.post(f"{HR}/requests/{future['id']}/decision", json={"decision": "approve"}, headers=admin_headers)
    assert client.post(f"{ME}/requests/{future['id']}/cancel", json={}, headers=asha[1]).status_code == 200

    started = _apply(client, asha[1], types["SL"]["id"], "2026-11-30", "2026-12-02").json()
    client.post(f"{HR}/requests/{started['id']}/decision", json={"decision": "approve"}, headers=admin_headers)
    assert client.post(f"{ME}/requests/{started['id']}/cancel", json={}, headers=asha[1]).status_code == 409
    assert client.post(f"{HR}/requests/{started['id']}/cancel", json={}, headers=admin_headers).status_code == 422
    hr_cancel = client.post(f"{HR}/requests/{started['id']}/cancel", json={"reason": "Came to work after all"}, headers=admin_headers)
    assert hr_cancel.status_code == 200 and hr_cancel.json()["cancelled_by"] == "admin@example.com"


def test_approved_leave_feeds_attendance_and_loss_of_pay(client, admin_headers, asha):
    employee, headers = asha
    types = _types(client, headers)
    for code, day, half in (("CL", "2026-11-30", None), ("LWP", "2026-11-27", None), ("SL", "2026-11-26", "second_half")):
        request = _apply(client, headers, types[code]["id"], day, half_day=half).json()
        assert client.post(f"{HR}/requests/{request['id']}/decision", json={"decision": "approve"}, headers=admin_headers).status_code == 200

    month = client.get(f"/api/v1/attendance/employees/{employee['id']}", params={"month": "2026-11"}, headers=admin_headers).json()
    days = {d["date"]: d for d in month["days"]}
    assert days["2026-11-30"]["status"] == "on_leave" and days["2026-11-30"]["leave_code"] == "CL" and days["2026-11-30"]["lop"] == 0
    assert days["2026-11-27"]["status"] == "on_leave" and days["2026-11-27"]["lop"] == 1  # unpaid leave
    assert days["2026-11-26"]["status"] == "half_day_leave" and days["2026-11-26"]["lop"] == 0.5  # other half not worked
    summary = month["summary"]
    assert summary["paid_leave_days"] == 1.5 and summary["unpaid_leave_days"] == 1
    # November 2026 has 21 working days, all otherwise absent: 18 full absences + 1 LWP + 0.5 missed half = 19.5
    assert summary["absent"] == 18 and summary["lop_days"] == 19.5


def test_cannot_check_in_on_a_day_of_approved_leave(client, admin_headers, asha):
    request = _apply(client, asha[1], _types(client, asha[1])["CL"]["id"], "2026-12-02").json()
    client.post(f"{HR}/requests/{request['id']}/decision", json={"decision": "approve"}, headers=admin_headers)
    today = client.get("/api/v1/me/attendance/today", headers=asha[1]).json()
    assert today["day"]["status"] == "on_leave" and today["can_check_in"] is False
    assert client.post("/api/v1/me/attendance/check-in", headers=asha[1]).status_code == 409


def test_hr_adjusts_balances(client, admin_headers, asha):
    employee = asha[0]
    types = _types(client, admin_headers, f"{HR}/types")
    added = client.post(f"{HR}/employees/{employee['id']}/adjustments", json={
        "leave_type_id": types["EL"]["id"], "year": 2026, "days": 4.5, "reason": "Carried forward from 2025",
    }, headers=admin_headers)
    assert added.status_code == 201
    el = {b["leave_type"]["code"]: b for b in added.json()}["EL"]
    assert el["adjustments"] == 4.5 and el["available"] == 19.5
    assert client.post(f"{HR}/employees/{employee['id']}/adjustments", json={
        "leave_type_id": types["LWP"]["id"], "year": 2026, "days": 1, "reason": "No limit",
    }, headers=admin_headers).status_code == 422
    assert client.post(f"{HR}/employees/{employee['id']}/adjustments", json={
        "leave_type_id": types["EL"]["id"], "year": 2026, "days": 0.3, "reason": "Odd",
    }, headers=admin_headers).status_code == 422


def test_balance_adjustments_are_admin_only(client, admin_headers, asha):
    recruiter = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    headers = {"Authorization": f"Bearer {recruiter.json()['access_token']}"}
    types = _types(client, admin_headers, f"{HR}/types")
    response = client.post(f"{HR}/employees/{asha[0]['id']}/adjustments", json={
        "leave_type_id": types["EL"]["id"], "year": 2026, "days": 2, "reason": "Adjustments change pay",
    }, headers=headers)
    assert response.status_code == 403


def test_leave_types_admin_only_and_access_separation(client, admin_headers, asha):
    recruiter = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    recruiter_auth = {"Authorization": f"Bearer {recruiter.json()['access_token']}"}
    new_type = {"code": "co", "name": "Compensatory Off", "annual_quota": 0}
    assert client.post(f"{HR}/types", json=new_type, headers=recruiter_auth).status_code == 403
    created = client.post(f"{HR}/types", json=new_type, headers=admin_headers)
    assert created.status_code == 201 and created.json()["code"] == "CO"
    assert client.post(f"{HR}/types", json=new_type, headers=admin_headers).status_code == 409
    hidden = client.patch(f"{HR}/types/{created.json()['id']}", json={"active": False}, headers=admin_headers)
    assert hidden.status_code == 200 and "CO" not in _types(client, asha[1])

    assert client.get(f"{HR}/requests", headers=asha[1]).status_code == 403
    assert client.get(f"{ME}/balances", headers=admin_headers).status_code == 403


# --- Regression tests for code-review findings ---------------------------------------------------

def test_hr_cannot_silently_correct_a_day_of_full_leave(client, admin_headers, asha):
    employee, headers = asha
    request = _apply(client, headers, _types(client, headers)["CL"]["id"], "2026-11-30").json()
    client.post(f"{HR}/requests/{request['id']}/decision", json={"decision": "approve"}, headers=admin_headers)
    correction = client.put(f"/api/v1/attendance/employees/{employee['id']}/days/2026-11-30",
                            json={"status": "present", "reason": "Came in after all"}, headers=admin_headers)
    assert correction.status_code == 409 and "Cancel the leave" in correction.json()["detail"]


def test_leave_cannot_run_past_the_exit_date(client, admin_headers, asha):
    employee, headers = asha
    client.patch(f"/api/v1/employees/{employee['id']}", json={"status": "on_notice"}, headers=admin_headers)
    client.post(f"/api/v1/employees/{employee['id']}/exit", json={"date_of_exit": "2026-12-15", "reason": "Resigned"}, headers=admin_headers)
    # The account is now deactivated, so check the rule through the service directly with the stored records.
    from app.core.database import get_database
    from app.schemas.leave import LeaveApply
    from app.services import leave as leave_service

    db = next(client.app.dependency_overrides[get_database]())
    stored = db["employees"].find_one({"_id": employee["id"]})
    db["employees"].update_one({"_id": employee["id"]}, {"$set": {"status": "on_notice"}})  # serving notice, exit date set
    user = db["users"].find_one({"employee_id": employee["id"]})
    cl = _types(client, admin_headers, f"{HR}/types")["CL"]["id"]
    with pytest.raises(Exception) as error:
        leave_service.apply(db, user, LeaveApply(leave_type_id=cl, start_date="2026-12-14", end_date="2026-12-17", reason="Moving house"))
    assert "last working day" in str(error.value.detail) and stored["date_of_exit"] == "2026-12-15"


def test_attendance_uses_the_snapshot_taken_when_leave_was_approved(client, admin_headers, asha):
    employee, headers = asha
    types = _types(client, headers)
    request = _apply(client, headers, types["EL"]["id"], "2026-11-23", "2026-11-27").json()  # Mon to Fri = 5 days
    client.post(f"{HR}/requests/{request['id']}/decision", json={"decision": "approve"}, headers=admin_headers)
    # Afterwards an admin adds a holiday inside the leave and makes EL unpaid. Neither may change past leave.
    client.post("/api/v1/attendance/holidays", json={"date": "2026-11-25", "name": "Late addition"}, headers=admin_headers)
    client.patch(f"{HR}/types/{types['EL']['id']}", json={"paid": False}, headers=admin_headers)

    summary = client.get(f"/api/v1/attendance/employees/{employee['id']}", params={"month": "2026-11"}, headers=admin_headers).json()["summary"]
    balance = {b["leave_type"]["code"]: b for b in client.get(f"{ME}/balances", headers=headers).json()}["EL"]
    assert balance["used"] == 5 and summary["paid_leave_days"] == 5 and summary["unpaid_leave_days"] == 0


def test_quote_applies_the_same_rules_as_apply(client, admin_headers, asha):
    types = _types(client, asha[1])
    half_el = client.get(f"{ME}/quote", params={"leave_type_id": types["EL"]["id"], "from": "2026-12-10", "to": "2026-12-10", "half_day": "first_half"}, headers=asha[1])
    assert half_el.status_code == 422
    across_years = client.get(f"{ME}/quote", params={"leave_type_id": types["CL"]["id"], "from": "2026-12-30", "to": "2027-01-02"}, headers=asha[1])
    assert across_years.status_code == 422


def test_renaming_a_type_tidies_spaces(client, admin_headers):
    el = _types(client, admin_headers, f"{HR}/types")["EL"]
    renamed = client.patch(f"{HR}/types/{el['id']}", json={"name": "  Earned   Leave "}, headers=admin_headers)
    assert renamed.json()["name"] == "Earned Leave"


def test_simultaneous_applications_cannot_overbook(client, admin_headers, monkeypatch):
    """Simulate the race: the first balance check runs before the other request is stored."""
    from app.services import leave as leave_service

    _employee(client, admin_headers, "new@example.com", "New Joiner", joined="2026-12-01")  # 1 month: CL entitlement 1
    headers = _account(client, "new@example.com")
    cl = _types(client, headers)["CL"]["id"]
    original = leave_service._balances
    calls = {"n": 0}

    def stale_first_check(db, employee, year, types=None):
        calls["n"] += 1
        if calls["n"] == 1:  # the first check pretends the other request does not exist yet...
            db["leave_requests"].insert_one({
                "_id": "other", "employee_id": employee["_id"], "leave_type_id": cl, "start_date": "2026-12-08",
                "end_date": "2026-12-08", "half_day": None, "days": 1.0, "year": 2026, "reason": "Other tab",
                "status": "pending", "applied_at": datetime(2026, 12, 2, tzinfo=timezone.utc),
            })
            balances = original(db, employee, year, types)
            for item in balances:
                item.pending -= 1
                item.available += 1
            return balances
        return original(db, employee, year, types)

    monkeypatch.setattr(leave_service, "_balances", stale_first_check)
    raced = _apply(client, headers, cl, "2026-12-07")
    assert raced.status_code == 409
    monkeypatch.setattr(leave_service, "_balances", original)
    balance = {b["leave_type"]["code"]: b for b in client.get(f"{ME}/balances", headers=headers).json()}["CL"]
    assert balance["available"] == 0 and balance["pending"] == 1  # only the other request remains


def _recruiter_auth(client):
    token = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_recruiters_have_no_access_to_leave(client, admin_headers, asha):
    """Least privilege: leave is people data, not recruitment data. Recruiters are refused on every leave endpoint."""
    recruiter = _recruiter_auth(client)
    request = _apply(client, asha[1], _types(client, asha[1])["CL"]["id"], "2026-12-07").json()
    for method, path, body in (
        ("get", f"{HR}/requests", None), ("get", f"{HR}/types", None), ("get", f"{HR}/settings", None),
        ("get", f"{HR}/delegations", None), ("get", f"{HR}/employees/{asha[0]['id']}/balances", None),
        ("post", f"{HR}/requests/{request['id']}/decision", {"decision": "approve"}),
        ("post", f"{HR}/requests/{request['id']}/cancel", {"reason": "Mistake"}),
    ):
        response = getattr(client, method)(path, headers=recruiter, **({"json": body} if body else {}))
        assert response.status_code == 403, (path, response.status_code)
        assert "HR managers and administrators" in response.json()["detail"]
    # Asha has no manager, so her request goes straight to HR: the administrator decides it as HR, not as an override.
    listed = {i["id"]: i for i in client.get(f"{HR}/requests", headers=admin_headers).json()["items"]}
    assert listed[request["id"]]["can_decide"] is True and listed[request["id"]]["decide_as"] == "hr"
    approved = client.post(f"{HR}/requests/{request['id']}/decision", json={"decision": "approve"}, headers=admin_headers)
    assert approved.status_code == 200 and approved.json()["status"] == "approved" and approved.json()["overridden"] is False
    assert client.post(f"{HR}/requests/{request['id']}/cancel", json={"reason": "Mistake"}, headers=admin_headers).status_code == 200


def test_nobody_decides_their_own_leave(client, admin_headers, asha, db_from_client):
    db = db_from_client
    # The administrator is also in the directory (same work email). A request on that record is their own.
    admin_record = _employee(client, admin_headers, "admin@example.com", "Admin Person")
    request = _apply(client, asha[1], _types(client, asha[1])["CL"]["id"], "2026-12-07").json()
    db["leave_requests"].update_one({"_id": request["id"]}, {"$set": {"employee_id": admin_record["id"]}})
    listed = {i["id"]: i for i in client.get(f"{HR}/requests", headers=admin_headers).json()["items"]}
    assert listed[request["id"]]["can_decide"] is False
    refused = client.post(f"{HR}/requests/{request['id']}/decision", json={"decision": "approve"}, headers=admin_headers)
    assert refused.status_code == 403 and "your own" in refused.json()["detail"]
    # A manager can't decide their own request through the team endpoint either.
    lead = _employee(client, admin_headers, "lead@example.com", "Lead Person")
    lead_auth = _account(client, "lead@example.com")
    own = _apply(client, lead_auth, _types(client, lead_auth)["CL"]["id"], "2026-12-08").json()
    assert client.post(f"{ME}/team-requests/{own['id']}/decision", json={"decision": "approve"}, headers=lead_auth).status_code == 403
    assert lead["id"] == own["employee"]["id"]


@pytest.fixture
def db_from_client(client):
    from app.core.database import get_database

    return next(client.app.dependency_overrides[get_database]())
