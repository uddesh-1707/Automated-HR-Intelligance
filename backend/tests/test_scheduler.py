"""Background jobs: claiming, resetting stuck records, and document expiry reminders. The loop itself never runs in tests."""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.database import get_database
from app.models import AUDIT_LOGS, EMAIL_LOGS, EMPLOYEE_DOCUMENTS, INTERVIEW_PLANS, NOTIFICATIONS, USERS
from app.services import scheduler
from helpers import signup_employee

NOW = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 2)


@pytest.fixture
def db(client):
    return next(client.app.dependency_overrides[get_database]())


def test_a_job_is_claimed_once_per_period(db):
    job = scheduler.Job("example", timedelta(minutes=5), lambda _db: None)
    assert scheduler.claim(db, job, NOW) is True
    assert scheduler.claim(db, job, NOW + timedelta(minutes=1)) is False  # not due, or another worker has it
    assert scheduler.claim(db, job, NOW + timedelta(minutes=5)) is True


def test_a_failing_job_does_not_stop_the_others(db):
    ran = []

    def broken(_db):
        raise RuntimeError("boom")

    jobs = (scheduler.Job("broken", timedelta(minutes=5), broken), scheduler.Job("fine", timedelta(minutes=5), lambda _db: ran.append(1)))
    assert scheduler.run_due_jobs(db, jobs) == ["broken", "fine"]
    assert ran == [1]
    assert db["scheduler_jobs"].find_one({"_id": "broken"})["last_status"] == "failed"


def test_stuck_emails_become_unknown_and_are_never_marked_sent(db):
    old = NOW - timedelta(minutes=20)
    db[EMAIL_LOGS].insert_many([
        {"_id": "stuck", "idempotency_key": "stuck", "delivery_status": "sending", "created_at": old, "updated_at": old},
        {"_id": "fresh", "idempotency_key": "fresh", "delivery_status": "sending", "created_at": NOW - timedelta(minutes=2)},
        # A draft written long ago but approved two minutes ago is still being sent, not stuck.
        {"_id": "just-approved", "idempotency_key": "just-approved", "delivery_status": "sending", "created_at": old, "updated_at": old, "approved_at": NOW - timedelta(minutes=2)},
        {"_id": "sent", "idempotency_key": "sent", "delivery_status": "sent", "created_at": old},
    ])
    assert scheduler.reset_stuck_records(db, NOW) == {"emails": 1, "plans": 0}
    stuck = db[EMAIL_LOGS].find_one({"_id": "stuck"})
    assert stuck["delivery_status"] == "unknown" and stuck["delivery_failure_type"] == "unknown"
    assert db[EMAIL_LOGS].find_one({"_id": "fresh"})["delivery_status"] == "sending"
    assert db[EMAIL_LOGS].find_one({"_id": "just-approved"})["delivery_status"] == "sending"
    assert db[EMAIL_LOGS].find_one({"_id": "sent"})["delivery_status"] == "sent"
    assert db[AUDIT_LOGS].count_documents({"event": "email_stuck_reset"}) == 1
    assert scheduler.reset_stuck_records(db, NOW) == {"emails": 0, "plans": 0}  # running again changes nothing


def test_stuck_plan_confirmations_fail_and_the_confirmer_is_told(db):
    admin = db[USERS].find_one({"email": "admin@example.com"})
    db[INTERVIEW_PLANS].insert_many([
        {"_id": "stuck", "status": "confirming", "confirmed_at": NOW - timedelta(hours=3), "confirmed_by": admin["_id"], "job_id": "j"},
        {"_id": "running", "status": "confirming", "confirmed_at": NOW - timedelta(minutes=30), "confirmed_by": admin["_id"], "job_id": "j"},
    ])
    assert scheduler.reset_stuck_records(db, NOW) == {"emails": 0, "plans": 1}
    assert db[INTERVIEW_PLANS].find_one({"_id": "stuck"})["status"] == "failed"
    assert db[INTERVIEW_PLANS].find_one({"_id": "running"})["status"] == "confirming"
    assert db[NOTIFICATIONS].count_documents({"user_id": admin["_id"], "type": "plan_confirmation_interrupted"}) == 1


def _employee(client, admin_headers, email, name):
    response = client.post("/api/v1/employees", json={"full_name": name, "email": email, "date_of_joining": "2025-06-01"}, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_document_expiry_reminders_are_sent_once_and_respect_sensitive_types(client, admin_headers, db):
    asha = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    account = signup_employee(client, "asha@example.com", "employee-password-123")
    asha_user = account.json()["user"]["id"]
    admin = db[USERS].find_one({"email": "admin@example.com"})["_id"]
    recruiter = db[USERS].find_one({"email": "recruiter@example.com"})["_id"]
    soon, later = (TODAY + timedelta(days=10)).isoformat(), (TODAY + timedelta(days=90)).isoformat()
    db[EMPLOYEE_DOCUMENTS].insert_many([
        {"_id": "address", "group_id": "address", "version": 1, "employee_id": asha["id"], "type": "ADDRESS", "title": "Rent agreement", "status": "verified", "expires_on": soon},
        {"_id": "passport", "group_id": "passport", "version": 1, "employee_id": asha["id"], "type": "ID_PROOF", "title": "Passport", "status": "verified", "expires_on": soon},
        {"_id": "far", "group_id": "far", "version": 1, "employee_id": asha["id"], "type": "ADDRESS", "title": "Later", "status": "verified", "expires_on": later},
        {"_id": "old", "group_id": "old", "version": 1, "employee_id": asha["id"], "type": "ADDRESS", "title": "Replaced", "status": "superseded", "expires_on": soon},
    ])
    assert scheduler.send_document_expiry_reminders(db, TODAY) == 2
    assert db[NOTIFICATIONS].count_documents({"user_id": asha_user, "type": "document_expiring"}) == 2
    assert db[NOTIFICATIONS].count_documents({"user_id": admin, "type": "document_expiring"}) == 2
    recruiter_notes = list(db[NOTIFICATIONS].find({"user_id": recruiter, "type": "document_expiring"}))
    assert len(recruiter_notes) == 1 and "Address proof" in recruiter_notes[0]["body"]  # no identity documents for recruiters

    assert scheduler.send_document_expiry_reminders(db, TODAY) == 0  # once per document
    # Renewed with a new expiry date: remind again for the new date.
    db[EMPLOYEE_DOCUMENTS].update_one({"_id": "address"}, {"$set": {"expires_on": (TODAY + timedelta(days=20)).isoformat()}})
    assert scheduler.send_document_expiry_reminders(db, TODAY) == 1


def test_no_reminders_for_people_who_have_left(client, admin_headers, db):
    gone = _employee(client, admin_headers, "gone@example.com", "Gone Person")
    db["employees"].update_one({"_id": gone["id"]}, {"$set": {"status": "exited"}})
    db[EMPLOYEE_DOCUMENTS].insert_one(
        {"_id": "d", "group_id": "d", "version": 1, "employee_id": gone["id"], "type": "ADDRESS", "title": "x", "status": "verified", "expires_on": (TODAY + timedelta(days=5)).isoformat()}
    )
    assert scheduler.send_document_expiry_reminders(db, TODAY) == 0


def test_a_failed_reminder_is_retried_next_time(client, admin_headers, db, monkeypatch):
    asha = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    db[EMPLOYEE_DOCUMENTS].insert_one(
        {"_id": "d", "group_id": "d", "version": 1, "employee_id": asha["id"], "type": "ADDRESS", "title": "x", "status": "verified",
         "expires_on": (TODAY + timedelta(days=5)).isoformat()}
    )
    monkeypatch.setattr(scheduler.notifications, "notify", lambda *args, **kwargs: 0)
    assert scheduler.send_document_expiry_reminders(db, TODAY) == 0
    monkeypatch.undo()
    assert scheduler.send_document_expiry_reminders(db, TODAY) == 1


def test_a_partly_delivered_reminder_retries_only_the_missed_people(client, admin_headers, db, monkeypatch):
    asha = _employee(client, admin_headers, "asha@example.com", "Asha Rao")
    asha_user = signup_employee(client, "asha@example.com", "employee-password-123").json()["user"]["id"]
    db[EMPLOYEE_DOCUMENTS].insert_one(
        {"_id": "d", "group_id": "d", "version": 1, "employee_id": asha["id"], "type": "ADDRESS", "title": "x", "status": "verified",
         "expires_on": (TODAY + timedelta(days=5)).isoformat()}
    )
    real_notify = scheduler.notifications.notify

    def employee_side_down(database, user_ids, *args, **kwargs):
        return 0 if list(user_ids) == [asha_user] else real_notify(database, user_ids, *args, **kwargs)

    monkeypatch.setattr(scheduler.notifications, "notify", employee_side_down)
    assert scheduler.send_document_expiry_reminders(db, TODAY) == 1  # HR was told
    hr_count = db[NOTIFICATIONS].count_documents({"type": "document_expiring", "user_id": {"$ne": asha_user}})
    assert db[EMPLOYEE_DOCUMENTS].find_one({"_id": "d"})["expiry_reminder_retry"] == ["employee"]
    monkeypatch.undo()
    assert scheduler.send_document_expiry_reminders(db, TODAY) == 1  # now the employee
    assert db[NOTIFICATIONS].count_documents({"type": "document_expiring", "user_id": asha_user}) == 1
    assert db[NOTIFICATIONS].count_documents({"type": "document_expiring", "user_id": {"$ne": asha_user}}) == hr_count  # HR not told twice
    assert scheduler.send_document_expiry_reminders(db, TODAY) == 0


def test_expired_meeting_links_are_retired_by_the_scheduler(monkeypatch, db):
    called = []
    monkeypatch.setattr("app.services.meetings.expire_overdue_meetings", lambda database: called.append(database) or 3)
    assert scheduler.expire_meetings(db) == 3 and called == [db]
    assert "expire_meetings" in {job.name for job in scheduler.JOBS}
