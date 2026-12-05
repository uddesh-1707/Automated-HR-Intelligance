"""Regression tests for the codebase-wide bug review (recruitment, HR core, reliability)."""

import io
import smtplib
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.core.database import get_database
from app.models import APPLICATIONS, PAYROLL_RUNS
from app.schemas.payroll import PayrollProfile
from app.services import application_processing, attendance as attendance_service, email_notifications, scheduler
from app.services.email_notifications import EmailDeliveryError, EmailNotSent
from app.services.resume_parser import extract_text
from app.services.skills import find_skill


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    # Wednesday 2 December 2026, 09:30 IST.
    monkeypatch.setattr(attendance_service, "_now", lambda: datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc))


@pytest.fixture
def db(client):
    return next(client.app.dependency_overrides[get_database]())


@pytest.fixture
def recruiter_headers(client):
    response = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _employee(client, admin_headers, email="asha@example.com", name="Asha Rao", joined="2025-06-01"):
    response = client.post("/api/v1/employees", json={"full_name": name, "email": email, "date_of_joining": joined}, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


# --- Reliability ---------------------------------------------------------------------------------

def test_unexpected_processing_error_marks_the_application_failed(db, monkeypatch):
    db[APPLICATIONS].insert_one({"_id": "app-1", "candidate_id": "c-1", "job_id": "j-1", "resume_path": "/nope",
                                 "resume_filename": "cv.pdf", "processing_status": "pending"})
    monkeypatch.setattr(application_processing, "send_application_confirmation", lambda *_: (_ for _ in ()).throw(RuntimeError("smtp")))
    monkeypatch.setattr(application_processing, "extract_text", lambda *_: (_ for _ in ()).throw(KeyError("surprise")))
    monkeypatch.setattr(application_processing.Path, "read_bytes", lambda _self: b"x")
    application_processing.process_application(db, "app-1")  # must not raise
    stored = db[APPLICATIONS].find_one({"_id": "app-1"})
    assert stored["processing_status"] == "failed" and "retry" in stored["processing_error"]


class _FakeSMTP:
    fail_on = None

    def __init__(self, *_args, **_kwargs):
        if self.fail_on == "connect":
            raise ConnectionRefusedError("refused")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def ehlo(self):
        pass

    def starttls(self):
        pass

    def login(self, *_):
        if self.fail_on == "login":
            raise smtplib.SMTPAuthenticationError(535, b"bad password")

    def send_message(self, message):
        _FakeSMTP.last = message
        if self.fail_on == "send":
            raise smtplib.SMTPServerDisconnected("gone mid-send")
        return {}


@pytest.mark.parametrize(("fail_on", "error"), [("connect", EmailNotSent), ("login", EmailNotSent)])
def test_smtp_failures_before_sending_are_retryable(monkeypatch, fail_on, error):
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from_email", "hr@example.com")
    monkeypatch.setattr(settings, "smtp_username", "hr")
    monkeypatch.setattr(_FakeSMTP, "fail_on", fail_on)
    monkeypatch.setattr(email_notifications.smtplib, "SMTP", _FakeSMTP)
    with pytest.raises(error):
        email_notifications.send_email(recipient="a@example.com", subject="Hi", body="x", message_id="<1@x>")


def test_failure_during_send_stays_ambiguous_and_subjects_lose_line_breaks(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from_email", "hr@example.com")
    monkeypatch.setattr(email_notifications.smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(_FakeSMTP, "fail_on", "send")
    with pytest.raises(EmailDeliveryError) as raised:
        email_notifications.send_email(recipient="a@example.com", subject="Hi", body="x", message_id="<1@x>")
    assert not isinstance(raised.value, EmailNotSent)
    monkeypatch.setattr(_FakeSMTP, "fail_on", None)
    email_notifications.send_email(recipient="a@example.com", subject="Interview: Bob\nBcc: x@y.z", body="x", message_id="<2@x>")
    assert _FakeSMTP.last["Subject"] == "Interview: Bob Bcc: x@y.z" and _FakeSMTP.last["Bcc"] is None


def test_failed_scheduler_job_records_why_and_retries_soon(db):
    def broken(_db):
        raise RuntimeError("database hiccup")

    job = scheduler.Job("weekly", timedelta(days=7), broken)
    scheduler.run_due_jobs(db, (job,))
    stored = db["scheduler_jobs"].find_one({"_id": "weekly"})
    assert stored["last_error"] == "RuntimeError: database hiccup"
    next_run = stored["next_run_at"] if stored["next_run_at"].tzinfo else stored["next_run_at"].replace(tzinfo=timezone.utc)
    assert next_run - datetime.now(timezone.utc) <= scheduler.FAILED_JOB_RETRY


# --- Recruitment ---------------------------------------------------------------------------------

def test_damaged_resumes_give_a_readable_error():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("[Content_Types].xml", "<broken")
        archive.writestr("word/document.xml", "<broken")
    for name, content in [("cv.docx", buf.getvalue()), ("cv.pdf", b"not a pdf"), ("cv.txt", b"\xff\xfe\x00bad")]:
        with pytest.raises(ValueError, match="unreadable or damaged"):
            extract_text(name, content)


def test_mandatory_criteria_need_a_whole_word():
    assert find_skill("Worked at Google on JavaScript apps", "Go") is None
    assert find_skill("Worked at Google on JavaScript apps", "Java") is None
    assert find_skill("Built services in Go and Java", "Go") is not None


def test_job_patch_is_partial_and_open_jobs_are_counted(client, admin_headers):
    job = client.post("/api/v1/recruitment/jobs", json={"title": "Platform Engineer", "description": "Build things.",
                                                        "openings": 3}, headers=admin_headers).json()
    assert client.post(f"/api/v1/recruitment/jobs/{job['id']}/publish", headers=admin_headers).status_code == 200
    client.post("/api/v1/recruitment/jobs", json={"title": "Draft Role", "description": "Later."}, headers=admin_headers)
    renamed = client.patch(f"/api/v1/recruitment/jobs/{job['id']}", json={"title": "Senior Platform Engineer"}, headers=admin_headers)
    assert renamed.status_code == 200, renamed.text
    body = renamed.json()
    assert body["title"] == "Senior Platform Engineer" and body["status"] == "published" and body["openings"] == 3
    assert client.patch(f"/api/v1/recruitment/jobs/{job['id']}", json={"openings": 0}, headers=admin_headers).status_code == 422
    assert client.patch(f"/api/v1/recruitment/jobs/{job['id']}", json={"public_token": "x"}, headers=admin_headers).status_code == 422
    summary = client.get("/api/v1/recruitment/dashboard", headers=admin_headers)
    if summary.status_code == 404:
        summary = client.get("/api/v1/recruitment/dashboard/summary", headers=admin_headers)
    assert summary.json()["open_jobs"] == 1


def test_working_day_ending_at_midnight_finds_late_slots(db):
    from zoneinfo import ZoneInfo

    from app.api.v1.interview_workflow import _find_slot
    from app.schemas import InterviewRoundConfig

    config = InterviewRoundConfig(name="Late round", order=1, working_day_start_hour=22, working_day_end_hour=24,
                                  required_interviewers=["lead@example.com"])
    zone = ZoneInfo("Asia/Kolkata")
    window_start = datetime(2026, 12, 10, 0, 0, tzinfo=zone)
    taken = (datetime(2026, 12, 10, 22, 0, tzinfo=zone), datetime(2026, 12, 10, 23, 0, tzinfo=zone))
    start, problem = _find_slot(db, None, config, "Asia/Kolkata", window_start, window_start + timedelta(days=1), [taken])
    assert problem is None and start.astimezone(zone).hour == 23  # 23:00-24:00 is inside the day (used to crash)


# --- HR core -------------------------------------------------------------------------------------

def test_future_exit_date_counts_notice_days_as_paid_not_absent(client, admin_headers, db, monkeypatch):
    from app.services import employees as employee_service

    monkeypatch.setattr(employee_service, "_now", lambda: datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc))
    employee = _employee(client, admin_headers)
    response = client.post(f"/api/v1/employees/{employee['id']}/exit",
                           json={"date_of_exit": "2026-12-20", "reason": "Resigned"}, headers=admin_headers)
    assert response.status_code == 200
    month = client.get(f"/api/v1/attendance/employees/{employee['id']}", params={"month": "2026-12"}, headers=admin_headers).json()
    statuses = {day["date"]: day["status"] for day in month["days"]}
    assert statuses["2026-12-01"] == "absent"  # before the exit was recorded: a real absence
    assert statuses["2026-12-02"] == "not_checked_in"  # today, exit recorded today: still the normal view
    assert statuses["2026-12-03"] == "upcoming"
    assert month["summary"]["lop_days"] == 1  # only 1 Dec, not the notice period
    # A week later: the days after the exit was recorded are paid notice ("relieved"), not absences.
    monkeypatch.setattr(attendance_service, "_now", lambda: datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))
    later = client.get(f"/api/v1/attendance/employees/{employee['id']}", params={"month": "2026-12"}, headers=admin_headers).json()
    statuses = {day["date"]: day["status"] for day in later["days"]}
    assert statuses["2026-12-03"] == "relieved" and statuses["2026-12-08"] == "relieved"
    assert later["summary"]["lop_days"] == 1 and later["summary"]["absent"] == 1


def test_status_only_correction_keeps_the_punches(client, admin_headers, db):
    employee = _employee(client, admin_headers)
    url = f"/api/v1/attendance/employees/{employee['id']}/days/2026-12-01"
    client.put(url, json={"check_in": "09:00", "check_out": "12:00", "reason": "Forgot to punch"}, headers=admin_headers)
    corrected = client.put(url, json={"status": "present", "reason": "Client visit in the afternoon"}, headers=admin_headers)
    day = next(d for d in corrected.json()["days"] if d["date"] == "2026-12-01")
    assert day["status"] == "present" and day["check_in_time"] == "09:00" and day["check_out_time"] == "12:00"
    # Sending a time explicitly still replaces it.
    moved = client.put(url, json={"check_in": "09:00", "check_out": "18:00", "reason": "Stayed late"}, headers=admin_headers)
    day = next(d for d in moved.json()["days"] if d["date"] == "2026-12-01")
    assert day["check_in_time"] == "09:00" and day["check_out_time"] == "18:00"


def test_finalized_payroll_months_are_protected(client, admin_headers, db):
    employee = _employee(client, admin_headers)
    db[PAYROLL_RUNS].insert_one({"_id": "run-nov", "month": "2026-11", "status": "finalized"})
    correction = client.put(f"/api/v1/attendance/employees/{employee['id']}/days/2026-11-27",
                            json={"status": "present", "reason": "Late fix"}, headers=admin_headers)
    assert correction.status_code == 409 and "finalized" in correction.json()["detail"]
    holiday = client.post("/api/v1/attendance/holidays", json={"date": "2026-11-20", "name": "Late holiday"}, headers=admin_headers)
    assert holiday.status_code == 409
    # December is still open.
    ok = client.put(f"/api/v1/attendance/employees/{employee['id']}/days/2026-12-01",
                    json={"status": "present", "reason": "Fix"}, headers=admin_headers)
    assert ok.status_code == 200


def test_numeric_uan_is_kept_and_bad_types_are_rejected():
    assert PayrollProfile(uan=123456789012).uan == "123456789012"
    with pytest.raises(ValueError):
        PayrollProfile(uan=["1"])


def test_year_zero_month_is_rejected_not_a_server_error(client, admin_headers):
    assert client.get("/api/v1/attendance/monthly", params={"month": "0000-01"}, headers=admin_headers).status_code == 422
    assert client.post("/api/v1/payroll/runs", json={"month": "0000-01"}, headers=admin_headers).status_code == 422


def test_offer_letters_are_admin_only(client, admin_headers, recruiter_headers):
    employee = _employee(client, admin_headers)
    uploaded = client.post(f"/api/v1/documents/employees/{employee['id']}", data={"type": "OFFER_LETTER"},
                           files={"file": ("offer.pdf", b"%PDF-1.4 offer", "application/pdf")}, headers=admin_headers)
    assert uploaded.status_code == 201, uploaded.text
    listed = client.get("/api/v1/documents", params={"employee_id": employee["id"]}, headers=recruiter_headers).json()
    assert all(item["type"]["code"] != "OFFER_LETTER" for item in listed["items"])
    assert client.get(f"/api/v1/documents/{uploaded.json()['id']}/download", headers=recruiter_headers).status_code in (403, 404)
