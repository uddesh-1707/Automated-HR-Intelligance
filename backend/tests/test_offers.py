"""Job offers: HR drafts, an administrator sets the pay and approves, HR sends, the candidate answers by link."""

import re
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.database import get_database
from app.models import APPLICATIONS, AUDIT_LOGS, EMAIL_LOGS, NOTIFICATIONS, OFFERS, USERS
from app.services import interview_notifications, offers
from test_interview_workflow import create_application, create_job

LINK = re.compile(r"/offer\?token=([\w-]+)")


@pytest.fixture
def db(client):
    return next(client.app.dependency_overrides[get_database]())


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(interview_notifications, "send_email", lambda **mail: sent.append(mail))
    return sent


@pytest.fixture
def recruiter_headers(client):
    response = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def job_id(client, admin_headers):
    company = client.patch("/api/v1/payroll/settings", headers=admin_headers, json={"company_name": "Acme Private Limited"})
    assert company.status_code == 200, company.text  # printed on the letter; offers aren't sent without it
    return create_job(client, admin_headers)


@pytest.fixture
def application_id(client, job_id):
    return create_application(client, job_id, "asha@example.com", "Asha Patil")


def _create(client, headers, application_id, **fields):
    response = client.post("/api/v1/offers", headers=headers, json={"application_id": application_id, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def _post(client, headers, path, body=None, status=200):
    response = client.post(f"/api/v1/offers/{path}", headers=headers, json=body)
    assert response.status_code == status, response.text
    return response.json()


def _approved(client, admin_headers, recruiter_headers, application_id, ctc=1_200_000):
    offer = _create(client, recruiter_headers, application_id)
    _post(client, recruiter_headers, f"{offer['id']}/submit")
    response = client.patch(f"/api/v1/offers/{offer['id']}", headers=admin_headers, json={"annual_ctc": ctc})
    assert response.status_code == 200, response.text
    return _post(client, admin_headers, f"{offer['id']}/approve")


def _sent(client, admin_headers, recruiter_headers, application_id, mails):
    offer = _approved(client, admin_headers, recruiter_headers, application_id)
    sent = _post(client, recruiter_headers, f"{offer['id']}/send")
    token = LINK.search(mails[-1]["body"]).group(1)
    return sent, token


def test_offer_from_draft_to_accepted_keeps_pay_with_admins(client, admin_headers, recruiter_headers, application_id, db, mails):
    offer = _create(client, recruiter_headers, application_id)
    assert offer["status"] == "draft" and offer["version"] == 1 and offer["code"].startswith("OFR-")
    assert offer["position_title"] == "Workflow Engineer" and offer["joining_date"] > date.today().isoformat()
    assert "annual_ctc" not in offer and "salary" not in offer and offer["pay_set"] is False
    # Pay is admin-only: a recruiter can't set it.
    refused = client.patch(f"/api/v1/offers/{offer['id']}", headers=recruiter_headers, json={"annual_ctc": 900000})
    assert refused.status_code == 403

    _post(client, recruiter_headers, f"{offer['id']}/submit")
    admin_id = db[USERS].find_one({"role": "admin"})["_id"]
    assert db[NOTIFICATIONS].find_one({"type": "offer_approval_needed"})["user_id"] == admin_id
    assert client.post(f"/api/v1/offers/{offer['id']}/approve", headers=recruiter_headers).status_code == 403
    assert client.post(f"/api/v1/offers/{offer['id']}/approve", headers=admin_headers).status_code == 422  # no CTC yet

    priced = client.patch(f"/api/v1/offers/{offer['id']}", headers=admin_headers, json={"annual_ctc": 1_200_000}).json()
    assert priced["annual_ctc"] == 1_200_000 and priced["salary"]["monthly_ctc"] == 100_000
    approved = _post(client, admin_headers, f"{offer['id']}/approve")
    assert approved["status"] == "approved"
    as_recruiter = client.get(f"/api/v1/offers/{offer['id']}", headers=recruiter_headers).json()
    assert "annual_ctc" not in as_recruiter and "salary" not in as_recruiter and as_recruiter["pay_set"] is True
    # Approved offers can't be edited, only revised.
    assert client.patch(f"/api/v1/offers/{offer['id']}", headers=admin_headers, json={"notes": "x"}).status_code == 409

    sent = _post(client, recruiter_headers, f"{offer['id']}/send")
    assert sent["status"] == "sent" and sent["email_status"] == "sent"
    assert db[APPLICATIONS].find_one({"_id": application_id})["stage"] == "offer"
    token = LINK.search(mails[-1]["body"]).group(1)
    stored = db[EMAIL_LOGS].find_one({"email_type": "offer_letter"})
    assert token not in stored["body"] and "not stored" in stored["body"]  # HR can't answer for the candidate
    assert db[OFFERS].find_one({"_id": offer["id"]})["token_hash"] != token  # only a hash is kept

    seen = client.post("/api/v1/public/offers/view", json={"token": token}).json()
    assert seen["candidate_name"] == "Asha Patil" and seen["annual_ctc"] == 1_200_000 and seen["salary"]["gross"] > 0
    letter = client.post("/api/v1/public/offers/letter", json={"token": token})
    assert letter.status_code == 200 and letter.content.startswith(b"%PDF")
    unsigned = client.post("/api/v1/public/offers/respond", json={"token": token, "decision": "accept"})
    assert unsigned.status_code == 422
    accepted = client.post("/api/v1/public/offers/respond", json={"token": token, "decision": "accept", "signed_name": "Asha Patil"})
    assert accepted.status_code == 200 and accepted.json()["status"] == "accepted"
    again = client.post("/api/v1/public/offers/respond", json={"token": token, "decision": "decline"})
    assert again.status_code == 409
    told = db[NOTIFICATIONS].find_one({"type": "offer_accepted"})
    assert told and "1,200,000" not in (told["body"] or "") and "12,00,000" not in (told["body"] or "")
    events = [entry["event"] for entry in db[AUDIT_LOGS].find({"offer_id": offer["id"]})]
    assert events == ["offer_created", "offer_submitted", "offer_updated", "offer_approved", "offer_sent", "offer_accepted"]


def test_revising_a_sent_offer_needs_approval_again_and_retires_the_link(client, admin_headers, recruiter_headers, application_id, mails):
    sent, token = _sent(client, admin_headers, recruiter_headers, application_id, mails)
    revised = _post(client, recruiter_headers, f"{sent['id']}/revise", {"note": "Higher pay"})
    assert revised["status"] == "draft" and revised["version"] == 2 and "approved_by" not in revised
    assert client.post("/api/v1/public/offers/view", json={"token": token}).status_code == 404
    assert client.post(f"/api/v1/offers/{sent['id']}/send", headers=recruiter_headers).status_code == 409  # not approved


def test_resending_issues_a_new_link_and_keeps_the_deadline(client, admin_headers, recruiter_headers, application_id, mails):
    sent, first = _sent(client, admin_headers, recruiter_headers, application_id, mails)
    resent = _post(client, recruiter_headers, f"{sent['id']}/send")
    second = LINK.search(mails[-1]["body"]).group(1)
    assert second != first and resent["expires_at"] == sent["expires_at"]
    assert client.post("/api/v1/public/offers/view", json={"token": first}).status_code == 404
    assert client.post("/api/v1/public/offers/view", json={"token": second}).status_code == 200


def test_declining_tells_hr_with_the_reason(client, admin_headers, recruiter_headers, application_id, db, mails):
    sent, token = _sent(client, admin_headers, recruiter_headers, application_id, mails)
    response = client.post("/api/v1/public/offers/respond", json={"token": token, "decision": "decline", "reason": "Another offer"})
    assert response.status_code == 200 and response.json()["status"] == "declined"
    note = db[NOTIFICATIONS].find_one({"type": "offer_declined"})
    assert "Another offer" in note["body"]
    assert db[APPLICATIONS].find_one({"_id": application_id})["pipeline_status"] == "Offer declined"


def test_an_unanswered_offer_expires_and_can_no_longer_be_accepted(client, admin_headers, recruiter_headers, application_id, db, mails, monkeypatch):
    sent, token = _sent(client, admin_headers, recruiter_headers, application_id, mails)
    assert offers.expire_offers(db) == 0
    later = datetime.now(timezone.utc) + timedelta(days=9)
    monkeypatch.setattr(offers, "_now", lambda: later)
    assert offers.expire_offers(db) == 1 and offers.expire_offers(db) == 0
    assert db[OFFERS].find_one({"_id": sent["id"]})["status"] == "expired"
    assert db[NOTIFICATIONS].count_documents({"type": "offer_expired"}) >= 1
    answer = client.post("/api/v1/public/offers/respond", json={"token": token, "decision": "accept", "signed_name": "Asha Patil"})
    assert answer.status_code == 410


def test_a_link_past_its_deadline_expires_when_opened(client, admin_headers, recruiter_headers, application_id, db, mails, monkeypatch):
    sent, token = _sent(client, admin_headers, recruiter_headers, application_id, mails)
    monkeypatch.setattr(offers, "_now", lambda: datetime.now(timezone.utc) + timedelta(days=9))
    answer = client.post("/api/v1/public/offers/respond", json={"token": token, "decision": "accept", "signed_name": "Asha Patil"})
    assert answer.status_code == 410 and db[OFFERS].find_one({"_id": sent["id"]})["status"] == "expired"


def test_withdrawing_a_sent_offer_tells_the_candidate_and_frees_the_application(client, admin_headers, recruiter_headers, application_id, db, mails):
    sent, token = _sent(client, admin_headers, recruiter_headers, application_id, mails)
    duplicate = client.post("/api/v1/offers", headers=recruiter_headers, json={"application_id": application_id})
    assert duplicate.status_code == 409
    withdrawn = _post(client, recruiter_headers, f"{sent['id']}/withdraw", {"reason": "Role put on hold"})
    assert withdrawn["status"] == "withdrawn" and withdrawn["email_status"] == "sent"
    assert "withdrawn" in mails[-1]["body"] and token not in mails[-1]["body"]
    assert client.post("/api/v1/public/offers/view", json={"token": token}).status_code == 404
    assert _create(client, recruiter_headers, application_id)["version"] == 1  # a new offer is allowed now


def test_offer_is_not_sent_when_email_is_not_set_up(client, admin_headers, recruiter_headers, application_id, db):
    offer = _approved(client, admin_headers, recruiter_headers, application_id)
    response = client.post(f"/api/v1/offers/{offer['id']}/send", headers=recruiter_headers)
    assert response.status_code == 503
    stored = db[OFFERS].find_one({"_id": offer["id"]})
    assert stored["status"] == "approved" and not stored.get("token_hash") and not stored.get("sending_since")
    assert db[APPLICATIONS].find_one({"_id": application_id})["stage"] != "offer"


def test_offer_rules_on_dates_closed_applications_and_send_back(client, admin_headers, recruiter_headers, job_id, application_id, db):
    offer = _create(client, recruiter_headers, application_id, joining_date=(date.today() - timedelta(days=2)).isoformat())
    assert client.post(f"/api/v1/offers/{offer['id']}/submit", headers=recruiter_headers).status_code == 422
    client.patch(f"/api/v1/offers/{offer['id']}", headers=recruiter_headers,
                 json={"joining_date": (date.today() + timedelta(days=20)).isoformat()})
    _post(client, recruiter_headers, f"{offer['id']}/submit")
    # Waiting for approval: only an administrator changes it, or sends it back with a reason.
    assert client.patch(f"/api/v1/offers/{offer['id']}", headers=recruiter_headers, json={"notes": "x"}).status_code == 409
    assert client.post(f"/api/v1/offers/{offer['id']}/send-back", headers=recruiter_headers, json={"reason": "Fix it"}).status_code == 403
    back = _post(client, admin_headers, f"{offer['id']}/send-back", {"reason": "Check the joining date"})
    assert back["status"] == "draft"
    assert "Check the joining date" in db[NOTIFICATIONS].find_one({"type": "offer_sent_back"})["body"]

    other = create_application(client, job_id, "ravi@example.com", "Ravi Kumar")
    client.patch(f"/api/v1/recruitment/applications/{other}", headers=admin_headers,
                 json={"name": "Ravi Kumar", "email": "ravi@example.com", "stage": "rejected"})
    assert client.post("/api/v1/offers", headers=recruiter_headers, json={"application_id": other}).status_code == 409


def test_the_admin_letter_and_employee_access(client, admin_headers, recruiter_headers, application_id):
    offer = _approved(client, admin_headers, recruiter_headers, application_id)
    letter = client.get(f"/api/v1/offers/{offer['id']}/letter", headers=admin_headers)
    assert letter.status_code == 200 and letter.content.startswith(b"%PDF")
    assert client.get(f"/api/v1/offers/{offer['id']}/letter", headers=recruiter_headers).status_code == 403
    found = client.get(f"/api/v1/offers/application/{application_id}", headers=recruiter_headers).json()["offer"]
    assert found["id"] == offer["id"] and [entry["action"] for entry in found["history"]] == ["created", "submitted", "edited", "approved"]
    assert client.post("/api/v1/public/offers/view", json={"token": "not-a-real-token"}).status_code == 404


# --- From the HR assistant (rules path; pay never reaches a tool result) ----------------------------------------------

def _ask(client, headers, message):
    response = client.post("/api/v1/agent/chat", headers=headers, json={"message": message})
    assert response.status_code == 200, response.text
    return response.json()


def _confirm(client, headers, reply):
    assert reply["actions"], reply["reply"]
    response = client.post(f"/api/v1/agent/actions/{reply['actions'][0]['id']}/confirm", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_the_assistant_prepares_tracks_and_sends_an_offer(client, admin_headers, recruiter_headers, application_id, db, mails):
    prepared = _ask(client, recruiter_headers, "prepare an offer for Asha Patil")
    assert prepared["specialist"] == "recruitment" and prepared["actions"][0]["tool"] == "prepare_offer"
    assert "No pay is set and nothing is sent" in prepared["reply"]
    assert db[OFFERS].count_documents({}) == 0  # only a proposal until HR confirms
    _confirm(client, recruiter_headers, prepared)
    offer = db[OFFERS].find_one({"application_id": application_id})
    assert offer["status"] == "draft" and offer["annual_ctc"] is None

    status = _ask(client, recruiter_headers, "offer status for Asha Patil")
    assert status["tool_calls"][0]["name"] == "offer_status" and status["actions"] == []
    assert "is draft" in status["reply"] and "send it for approval" in status["reply"]
    early = _ask(client, recruiter_headers, "send the offer to Asha Patil")
    assert early["actions"] == [] and "can't be sent" in early["reply"]

    _post(client, recruiter_headers, f"{offer['_id']}/submit")
    client.patch(f"/api/v1/offers/{offer['_id']}", headers=admin_headers, json={"annual_ctc": 1_500_000})
    _post(client, admin_headers, f"{offer['_id']}/approve")
    # Even for an administrator, the tool result the model would read carries no pay.
    from app.services.agent.recruitment_tools import CandidateArgs, offer_status

    result = offer_status(db, db[USERS].find_one({"role": "admin"}), CandidateArgs(candidate="Asha Patil"))
    assert "1500000" not in str(result) and result["offer"]["pay_set"] is True

    send = _ask(client, recruiter_headers, "send the offer to Asha Patil")
    assert send["actions"][0]["tool"] == "send_offer" and "one-time link" in send["reply"]
    assert not mails
    _confirm(client, recruiter_headers, send)
    assert db[OFFERS].find_one({"_id": offer["_id"]})["status"] == "sent" and len(mails) == 1
    accepted = _ask(client, recruiter_headers, "has Asha accepted the offer?")
    assert "waiting for the candidate" in accepted["reply"]


def test_the_assistant_needs_the_words_and_stays_with_hr(client, admin_headers, application_id):
    from helpers import signup_employee

    client.post("/api/v1/employees", headers=admin_headers,
                json={"full_name": "Meera Iyer", "email": "meera@example.com", "date_of_joining": "2025-06-01"})
    token = signup_employee(client, "meera@example.com", "employee-password-123").json()["access_token"]
    reply = _ask(client, {"Authorization": f"Bearer {token}"}, "prepare an offer for Asha Patil")
    assert all(call["name"] != "prepare_offer" for call in reply["tool_calls"]) and not reply["actions"]

    from app.services.agent.recruitment_tools import PrepareOfferArgs, guard_prepare_offer, guard_send_offer

    assert guard_prepare_offer(PrepareOfferArgs(candidate="Asha"), "what about Asha?")
    assert guard_send_offer(None, "prepare an offer for Asha")
    assert guard_send_offer(None, "send the offer to Asha") is None


def test_an_offer_is_not_sent_without_the_company_name(client, admin_headers, recruiter_headers, application_id, db, mails):
    offer = _approved(client, admin_headers, recruiter_headers, application_id)
    db["settings"].update_one({"_id": "payroll"}, {"$unset": {"company_name": ""}})
    response = client.post(f"/api/v1/offers/{offer['id']}/send", headers=recruiter_headers)
    assert response.status_code == 422 and "company name" in response.json()["detail"] and not mails
