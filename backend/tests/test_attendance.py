"""Attendance: self check-in/out, late and half-day rules, HR register, monthly loss of pay, corrections, holidays, rules."""

from datetime import datetime, timezone

import pytest

from app.core.database import get_database
from app.models import AUDIT_LOGS
from app.services import attendance as attendance_service

PASSWORD = "employee-password-123"
BASE = "/api/v1/attendance"
ME = "/api/v1/me/attendance"


class Clock:
    """Controls 'now' for the attendance service. Times are given in IST (UTC+05:30)."""

    def __init__(self, monkeypatch):
        self.value = datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc)  # Wed 2 Dec 2026, 09:30 IST
        monkeypatch.setattr(attendance_service, "_now", lambda: self.value)

    def set_ist(self, day: str, hhmm: str) -> None:
        local = datetime.fromisoformat(f"{day}T{hhmm}:00+05:30")
        self.value = local.astimezone(timezone.utc)


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def _employee(client, admin_headers, email="asha@example.com", joined="2026-11-01", **extra):
    payload = {"full_name": extra.pop("full_name", "Asha Rao"), "email": email, "date_of_joining": joined, **extra}
    response = client.post("/api/v1/employees", json=payload, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def _login_as_employee(client, email="asha@example.com"):
    response = client.post("/api/v1/auth/signup", json={"email": email, "password": PASSWORD, "account_type": "employee"})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_check_in_and_out_full_day(client, admin_headers, clock):
    _employee(client, admin_headers)
    headers = _login_as_employee(client)

    clock.set_ist("2026-12-02", "09:20")
    today = client.get(f"{ME}/today", headers=headers).json()
    assert today["date"] == "2026-12-02" and today["can_check_in"] and today["day"]["status"] == "not_checked_in"

    checked_in = client.post(f"{ME}/check-in", headers=headers)
    assert checked_in.status_code == 200
    body = checked_in.json()
    assert body["day"]["status"] == "checked_in" and body["day"]["check_in_time"] == "09:20"
    assert body["day"]["is_late"] is False and body["can_check_out"] and not body["can_check_in"]

    again = client.post(f"{ME}/check-in", headers=headers)
    assert again.status_code == 409 and "09:20" in again.json()["detail"]

    clock.set_ist("2026-12-02", "18:05")
    day = client.post(f"{ME}/check-out", headers=headers).json()["day"]
    assert day["status"] == "present" and day["work_minutes"] == 525 and day["check_out_time"] == "18:05"
    assert client.post(f"{ME}/check-out", headers=headers).status_code == 409


def test_late_arrival_and_half_day(client, admin_headers, clock):
    _employee(client, admin_headers)
    headers = _login_as_employee(client)
    clock.set_ist("2026-12-02", "10:05")
    assert client.post(f"{ME}/check-in", headers=headers).json()["day"]["is_late"] is True
    clock.set_ist("2026-12-02", "15:05")  # 5 hours: at least a half day, short of a full day
    day = client.post(f"{ME}/check-out", headers=headers).json()["day"]
    assert day["status"] == "half_day" and day["is_late"] is True


def test_check_out_requires_check_in_and_joining_date_is_respected(client, admin_headers, clock):
    _employee(client, admin_headers)
    headers = _login_as_employee(client)
    assert client.post(f"{ME}/check-out", headers=headers).status_code == 409

    _employee(client, admin_headers, email="future@example.com", full_name="Future Joiner", joined="2027-01-04")
    future = _login_as_employee(client, "future@example.com")
    assert client.post(f"{ME}/check-in", headers=future).status_code == 409


def test_monthly_loss_of_pay(client, admin_headers, clock):
    """November 2026: 30 days, 9 weekend days, 21 weekdays; 13 Nov is made a holiday, leaving 20 working days."""
    employee = _employee(client, admin_headers)
    assert client.post(f"{BASE}/holidays", json={"date": "2026-11-13", "name": "Company holiday"}, headers=admin_headers).status_code == 201
    corrections = {
        "2026-11-02": {"check_in": "09:00", "check_out": "18:00"},   # 9 h  -> present
        "2026-11-03": {"check_in": "09:00", "check_out": "13:30"},   # 4.5 h -> half day
        "2026-11-04": {"status": "absent"},                          # marked absent by HR
        "2026-11-05": {"check_in": "09:45"},                         # no check-out -> incomplete (late too)
    }
    for day, payload in corrections.items():
        response = client.put(f"{BASE}/employees/{employee['id']}/days/{day}", json={**payload, "reason": "Back-filled"}, headers=admin_headers)
        assert response.status_code == 200, response.text

    month = client.get(f"{BASE}/employees/{employee['id']}", params={"month": "2026-11"}, headers=admin_headers).json()
    summary = month["summary"]
    assert summary["working_days"] == 20 and summary["holidays"] == 1 and summary["weekly_offs"] == 9
    assert (summary["present"], summary["half_day"], summary["incomplete"], summary["late"]) == (1, 1, 1, 1)
    assert summary["absent"] == 17  # 20 working days - present - half day - incomplete
    assert summary["lop_days"] == 17.5 and summary["paid_days"] == 12.5
    by_date = {d["date"]: d for d in month["days"]}
    assert by_date["2026-11-13"]["status"] == "holiday" and by_date["2026-11-01"]["status"] == "weekly_off"
    assert by_date["2026-11-02"]["corrected"] is True and by_date["2026-11-02"]["correction_reason"] == "Back-filled"

    page = client.get(f"{BASE}/monthly", params={"month": "2026-11"}, headers=admin_headers).json()
    assert page["total"] == 1 and page["items"][0]["summary"]["lop_days"] == 17.5


def test_partial_month_counts_only_employed_days(client, admin_headers, clock):
    employee = _employee(client, admin_headers, joined="2026-11-16")  # Monday
    summary = client.get(f"{BASE}/employees/{employee['id']}", params={"month": "2026-11"}, headers=admin_headers).json()["summary"]
    assert summary["employed_days"] == 15 and summary["working_days"] == 11 and summary["lop_days"] == 11


def test_future_days_in_current_month_are_not_loss_of_pay(client, admin_headers, clock):
    employee = _employee(client, admin_headers, joined="2026-12-01")
    clock.set_ist("2026-12-02", "08:00")  # Tue 1 Dec has passed with no attendance; today and later have not
    summary = client.get(f"{BASE}/employees/{employee['id']}", params={"month": "2026-12"}, headers=admin_headers).json()["summary"]
    assert summary["absent"] == 1 and summary["lop_days"] == 1 and summary["paid_days"] == 30


def test_daily_register_counts_and_filters(client, admin_headers, clock):
    _employee(client, admin_headers)
    _employee(client, admin_headers, email="ravi@example.com", full_name="Ravi Kumar")
    headers = _login_as_employee(client)
    clock.set_ist("2026-12-02", "09:45")
    client.post(f"{ME}/check-in", headers=headers)

    register = client.get(f"{BASE}/daily", headers=admin_headers).json()
    assert register["date"] == "2026-12-02" and register["is_working_day"] is True
    assert register["counts"]["employees"] == 2
    assert register["counts"]["checked_in"] == 1 and register["counts"]["not_checked_in"] == 1 and register["counts"]["late"] == 1
    late = client.get(f"{BASE}/daily", params={"status": "late"}, headers=admin_headers).json()
    assert [row["employee"]["full_name"] for row in late["items"]] == ["Asha Rao"]

    past = client.get(f"{BASE}/daily", params={"date": "2026-12-01"}, headers=admin_headers).json()
    assert past["counts"].get("absent") == 2


def test_holiday_makes_day_non_working(client, admin_headers, clock):
    _employee(client, admin_headers)
    created = client.post(f"{BASE}/holidays", json={"date": "2026-12-02", "name": "Test  Holiday"}, headers=admin_headers)
    assert created.status_code == 201 and created.json()["name"] == "Test Holiday"
    assert client.post(f"{BASE}/holidays", json={"date": "2026-12-02", "name": "Again"}, headers=admin_headers).status_code == 409
    register = client.get(f"{BASE}/daily", headers=admin_headers).json()
    assert register["is_working_day"] is False and register["holiday_name"] == "Test Holiday"
    assert register["counts"]["holiday"] == 1
    assert [h["name"] for h in client.get(f"{BASE}/holidays", params={"year": 2026}, headers=admin_headers).json()] == ["Test Holiday"]
    assert client.delete(f"{BASE}/holidays/{created.json()['id']}", headers=admin_headers).status_code == 204


def test_rules_are_admin_only_and_validated(client, admin_headers, clock):
    recruiter = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    recruiter_auth = {"Authorization": f"Bearer {recruiter.json()['access_token']}"}
    assert client.get(f"{BASE}/settings", headers=recruiter_auth).json()["work_start"] == "09:30"
    assert client.patch(f"{BASE}/settings", json={"work_start": "10:00"}, headers=recruiter_auth).status_code == 403
    invalid = client.patch(f"{BASE}/settings", json={"half_day_minutes": 600}, headers=admin_headers)
    assert invalid.status_code == 422 and "Half-day" in invalid.json()["detail"]

    _employee(client, admin_headers)
    headers = _login_as_employee(client)
    clock.set_ist("2026-12-02", "09:50")
    client.post(f"{ME}/check-in", headers=headers)
    assert client.get(f"{ME}/today", headers=headers).json()["day"]["is_late"] is True
    updated = client.patch(f"{BASE}/settings", json={"work_start": "09:45", "grace_minutes": 10, "working_days": [5, 0, 1, 2, 3, 4]}, headers=admin_headers)
    assert updated.status_code == 200 and updated.json()["working_days"] == [0, 1, 2, 3, 4, 5]
    assert client.get(f"{ME}/today", headers=headers).json()["day"]["is_late"] is False  # rules apply when read


def test_corrections_are_validated_and_audited(client, admin_headers, clock):
    employee = _employee(client, admin_headers)
    url = f"{BASE}/employees/{employee['id']}/days"
    assert client.put(f"{url}/2026-12-10", json={"status": "present", "reason": "Future"}, headers=admin_headers).status_code == 422
    assert client.put(f"{url}/2026-10-30", json={"status": "present", "reason": "Before joining"}, headers=admin_headers).status_code == 422
    assert client.put(f"{url}/2026-11-02", json={"check_out": "18:00", "reason": "No check-in"}, headers=admin_headers).status_code == 422
    assert client.put(f"{url}/2026-11-02", json={"check_in": "18:00", "check_out": "09:00", "reason": "Backwards"}, headers=admin_headers).status_code == 422
    assert client.put(f"{url}/2026-11-02", json={"status": "present"}, headers=admin_headers).status_code == 422  # reason required

    ok = client.put(f"{url}/2026-11-02", json={"check_in": "09:00", "check_out": "18:00", "reason": "Forgot to check out"}, headers=admin_headers)
    assert ok.status_code == 200
    second = client.put(f"{url}/2026-11-02", json={"status": "half_day", "reason": "Left early, approved"}, headers=admin_headers)
    day = {d["date"]: d for d in second.json()["days"]}["2026-11-02"]
    assert day["status"] == "half_day" and day["correction_reason"] == "Left early, approved"
    db = next(client.app.dependency_overrides[get_database]())
    audits = list(db[AUDIT_LOGS].find({"event": "attendance_corrected", "employee_id": employee["id"]}))
    assert len(audits) == 2 and audits[1]["before"]["check_out"] is not None and audits[1]["reason"] == "Left early, approved"


def test_access_is_separated_between_employees_and_hr(client, admin_headers, clock):
    _employee(client, admin_headers)
    headers = _login_as_employee(client)
    for path in (f"{BASE}/daily", f"{BASE}/monthly", f"{BASE}/settings", f"{BASE}/holidays"):
        assert client.get(path, headers=headers).status_code == 403, path
    assert client.get(f"{ME}/today", headers=admin_headers).status_code == 403
    mine = client.get(ME, params={"month": "2026-12"}, headers=headers)
    assert mine.status_code == 200 and mine.json()["employee"]["full_name"] == "Asha Rao"
