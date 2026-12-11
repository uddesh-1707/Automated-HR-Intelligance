"""The candidate's status page: one-time link, plain words, nothing internal, rejection only after HR's email."""

import re
from datetime import datetime, timedelta, timezone

import pytest

from app.models import APPLICATIONS, AUDIT_LOGS, EMAIL_LOGS, INTERVIEWS, new_id
from app.services import application_processing
from test_offers import _sent, application_id, db, job_id, mails, recruiter_headers  # noqa: F401

STATUS_LINK = re.compile(r"/application-status\?token=([\w-]+)")


@pytest.fixture
def confirmations(monkeypatch):
    sent = []
    monkeypatch.setattr(application_processing, "email_enabled", lambda: True)
    monkeypatch.setattr(application_processing, "send_email", lambda **mail: sent.append(mail))
    return sent


def _view(client, token, status=200):
    response = client.post("/api/v1/recruitment/public/application-status", json={"token": token})
    assert response.status_code == status, response.text
    return response.json()


def _link(client, headers, application_id):
    response = client.post(f"/api/v1/recruitment/applications/{application_id}/status-link", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _token(url):
    return STATUS_LINK.search(url).group(1)


def test_the_received_email_links_to_a_status_page_that_shows_nothing_internal(client, job_id, confirmations, db):
    from test_interview_workflow import create_application

    application_id = create_application(client, job_id, "ravi@example.com", "Ravi Kumar")
    mail = next(m for m in confirmations if m["recipient"] == "ravi@example.com")
    token = _token(mail["body"])
    stored = db[APPLICATIONS].find_one({"_id": application_id})
    assert stored["status_token_hash"] != token and stored["source"] == "google_forms"  # only a hash is kept

    page = _view(client, token)
    assert page["candidate_first_name"] == "Ravi" and page["job_title"] == "Workflow Engineer"
    assert page["company_name"] == "Acme Private Limited" and page["status"] == "needs_review"
    assert page["title"] == "Under review" and [s["state"] for s in page["steps"]] == ["done", "current", "upcoming", "upcoming", "upcoming"]
    for internal in ("match", "score", "recommendation", "notes", "assessment", "interviewer"):
        assert internal not in str(page).lower(), internal

    _view(client, "not-a-real-token", status=404)
    _view(client, "x" * 129, status=422)


def test_hr_sends_a_new_link_and_the_old_one_stops_working(client, admin_headers, recruiter_headers, application_id, db, mails):
    first = _link(client, recruiter_headers, application_id)
    assert first["emailed"] is True and first["expires_in_days"] == 180
    assert _token(first["status_url"]) in mails[-1]["body"]
    stored = db[EMAIL_LOGS].find_one({"email_type": "status_link"})
    assert _token(first["status_url"]) not in stored["body"]  # the email history never holds a working link
    second = _link(client, admin_headers, application_id)
    _view(client, _token(first["status_url"]), status=404)
    assert _view(client, _token(second["status_url"]))["status"] == "needs_review"
    assert db[AUDIT_LOGS].count_documents({"event": "application_status_link_sent", "application_id": application_id}) == 2
    assert client.post(f"/api/v1/recruitment/applications/{application_id}/status-link").status_code == 401
    assert client.post("/api/v1/recruitment/applications/missing/status-link", headers=admin_headers).status_code == 404

    db[APPLICATIONS].update_one({"_id": application_id},
                                {"$set": {"status_token_expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)}})
    _view(client, _token(second["status_url"]), status=404)


def test_interviews_show_date_and_round_but_not_who_or_how_it_went(client, recruiter_headers, application_id, db, mails):
    token = _token(_link(client, recruiter_headers, application_id)["status_url"])
    now = datetime.now(timezone.utc)
    base = {"application_id": application_id, "timezone": "Asia/Kolkata", "interview_type": "technical",
            "interviewers": ["Priya Sharma"], "duration_minutes": 60, "outcome": "passed", "feedback": "Strong"}
    db[INTERVIEWS].insert_many([
        {**base, "_id": new_id(), "round_name": "Technical Interview 1", "status": "completed", "starts_at": now - timedelta(days=2)},
        {**base, "_id": new_id(), "round_name": "HR Round", "status": "scheduled",
         "starts_at": datetime(2030, 1, 15, 5, 30, tzinfo=timezone.utc), "outcome": "pending_evaluation"},
        {**base, "_id": new_id(), "round_name": "Cancelled Round", "status": "cancelled", "starts_at": now + timedelta(days=3)},
    ])
    db[APPLICATIONS].update_one({"_id": application_id}, {"$set": {"stage": "interview"}})

    page = _view(client, token)
    assert page["status"] == "interview" and page["interviews_completed"] == 1
    assert page["upcoming_interviews"] == [{"round": "HR Round", "type": "technical", "duration_minutes": 60,
                                            "date": "2030-01-15", "time": "11:00", "timezone": "Asia/Kolkata"}]
    assert "Priya" not in str(page) and "Strong" not in str(page) and "passed" not in str(page)


def test_a_rejection_shows_only_after_hr_sends_the_rejection_email(client, recruiter_headers, application_id, db, mails):
    token = _token(_link(client, recruiter_headers, application_id)["status_url"])
    db[APPLICATIONS].update_one({"_id": application_id}, {"$set": {"stage": "rejected"}})
    db[AUDIT_LOGS].insert_one({"event": "application_review_updated", "application_id": application_id,
                               "previous_stage": "screening", "new_stage": "rejected", "created_at": datetime.now(timezone.utc)})
    page = _view(client, token)
    assert page["status"] == "screening" and page["title"] == "Under review"  # HR hasn't told the candidate yet

    rejection = db[EMAIL_LOGS].insert_one({"_id": new_id(), "application_id": application_id, "email_type": "rejection",
                                           "delivery_status": "not_configured", "idempotency_key": new_id()}).inserted_id
    assert _view(client, token)["status"] == "screening"  # an email that didn't go out doesn't count
    db[EMAIL_LOGS].update_one({"_id": rejection}, {"$set": {"delivery_status": "sent"}})
    page = _view(client, token)
    assert page["status"] == "rejected" and page["title"] == "Not moving forward"
    assert page["steps"][-1] == {"key": "decision", "label": "Closed", "state": "done"}


def test_an_offer_shows_once_it_is_sent_and_never_its_pay(client, admin_headers, recruiter_headers, application_id, db, mails):
    token = _token(_link(client, recruiter_headers, application_id)["status_url"])
    db[APPLICATIONS].update_one({"_id": application_id}, {"$set": {"stage": "offer"}})  # an unsent offer isn't shown
    assert _view(client, token)["status"] == "offer_waiting" and _view(client, token)["offer"] is None

    db[APPLICATIONS].update_one({"_id": application_id}, {"$set": {"stage": "screening"}})
    sent, offer_token = _sent(client, admin_headers, recruiter_headers, application_id, mails)
    page = _view(client, token)
    assert page["status"] == "offer_sent" and page["offer"]["status"] == "sent" and page["offer"]["answer_by"]
    assert "1200000" not in str(page) and "ctc" not in str(page).lower()

    answer = client.post("/api/v1/public/offers/respond", json={"token": offer_token, "decision": "accept", "signed_name": "Asha Patil"})
    assert answer.status_code == 200, answer.text
    page = _view(client, token)
    assert page["status"] == "offer_accepted" and page["offer"]["joining_date"] == sent["joining_date"]
