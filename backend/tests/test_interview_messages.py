"""Interview emails after booking: cancellations, and reschedules back to an earlier time."""

import re
from datetime import datetime, timedelta

import pytest

from app.api.v1 import interview_workflow
from app.core.database import get_database
from app.services import interview_notifications
from test_interview_workflow import AvailableCalendar, configure_rounds, create_application, create_job, record_round_one

READ_ONLY = {"id", "candidate_name", "candidate_email", "job_title", "pipeline_status", "email_status", "meeting_status",
             "meeting_url", "meeting_error"}


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(interview_notifications, "send_email", lambda **mail: sent.append(mail))
    monkeypatch.setattr(interview_workflow, "GoogleCalendar", lambda: AvailableCalendar())
    return sent


@pytest.fixture
def booked(client, admin_headers, mails):
    """Round 2 booked for one candidate through a confirmed plan (which emails candidate and interviewer)."""
    job_id = create_job(client, admin_headers)
    configure_rounds(client, admin_headers, job_id)
    application = create_application(client, job_id, "nisha@example.com", "Nisha Rao")
    record_round_one(client, admin_headers, application, "passed")
    db = next(client.app.dependency_overrides[get_database]())
    plan = db["interview_plans"].find_one({"automatic": True})  # prepared by the pipeline trigger
    confirmed = client.post(f"/api/v1/interviews/scheduling-plans/{plan['_id']}/confirm", headers=admin_headers)
    assert confirmed.status_code == 200 and confirmed.json()["counts"]["scheduled"] == 1, confirmed.text
    interview = next(i for i in client.get("/api/v1/interviews", headers=admin_headers).json()["items"] if i["round_id"] == "technical-2")
    return {"db": db, "interview": interview}


def _put(client, headers, interview, **changes):
    payload = {key: value for key, value in interview.items() if key not in READ_ONLY}
    payload.update(changes)
    response = client.put(f"/api/v1/interviews/{interview['id']}", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_cancelling_tells_everyone_who_was_invited_once(client, admin_headers, booked, mails):
    mails.clear()
    _put(client, admin_headers, booked["interview"], status="cancelled")
    cancelled = {mail["recipient"]: mail for mail in mails}
    assert set(cancelled) == {"nisha@example.com", "interviewer@example.com"}
    assert cancelled["nisha@example.com"]["subject"].startswith("Cancelled: Technical Interview 2")
    assert "Nisha Rao" in cancelled["interviewer@example.com"]["body"]
    assert booked["db"]["audit_logs"].find_one({"event": "interview_cancellation_notified", "sent": 2})

    mails.clear()
    _put(client, admin_headers, booked["interview"], status="cancelled")  # saving it again sends nothing
    assert mails == []


def test_nobody_hears_of_a_cancellation_for_an_interview_they_were_never_told_about(client, admin_headers, booked, mails):
    booked["db"]["email_logs"].delete_many({"communication_context_id": booked["interview"]["id"]})
    mails.clear()
    _put(client, admin_headers, booked["interview"], status="cancelled")
    assert mails == []


def test_moving_an_interview_back_to_an_earlier_time_emails_again(client, admin_headers, booked, mails):
    first = booked["interview"]
    original = datetime.fromisoformat(first["starts_at"].replace("Z", "+00:00"))
    moved = _put(client, admin_headers, first, starts_at=(original + timedelta(hours=2)).isoformat())
    back = _put(client, admin_headers, {**first, **moved}, starts_at=original.isoformat())
    assert back["starts_at"].startswith(first["starts_at"][:16])
    to_candidate = [mail for mail in mails if mail["recipient"] == "nisha@example.com"]
    assert len(to_candidate) == 3  # booked at A, moved to B, moved back to A


def _starts(interview):
    return datetime.fromisoformat(interview["starts_at"].replace("Z", "+00:00"))


def test_missing_feedback_gets_one_reminder_with_a_working_link(client, admin_headers, booked, mails):
    db, interview = booked["db"], booked["interview"]
    mails.clear()
    assert interview_notifications.send_feedback_reminders(db, now=_starts(interview) + timedelta(hours=12)) == 0
    later = _starts(interview) + timedelta(hours=26)
    assert interview_notifications.send_feedback_reminders(db, now=later) == 1
    assert [mail["recipient"] for mail in mails] == ["interviewer@example.com"]
    assert mails[0]["subject"] == "Feedback needed: Nisha Rao \u2014 Technical Interview 2"
    token = re.search(r"/evaluate/([\w-]+)", mails[0]["body"]).group(1)
    assert client.get(f"/api/v1/evaluations/{token}").status_code == 200
    note = db["notifications"].find_one({"type": "evaluation_overdue"})
    assert note and "Nisha Rao" in note["title"]
    mails.clear()
    assert interview_notifications.send_feedback_reminders(db, now=later + timedelta(days=1)) == 0
    assert mails == []


def test_no_reminder_once_an_outcome_is_recorded_or_for_old_interviews(client, admin_headers, booked, mails):
    db, interview = booked["db"], booked["interview"]
    db["interviews"].update_one({"_id": interview["id"]}, {"$set": {"status": "completed", "outcome": "passed"}})
    assert interview_notifications.send_feedback_reminders(db, now=_starts(interview) + timedelta(hours=26)) == 0
    db["interviews"].update_one({"_id": interview["id"]}, {"$set": {"status": "scheduled", "outcome": "pending_evaluation"}})
    assert interview_notifications.send_feedback_reminders(db, now=_starts(interview) + timedelta(days=20)) == 0
