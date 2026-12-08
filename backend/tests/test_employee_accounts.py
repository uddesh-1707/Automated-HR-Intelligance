"""Employee signup (HR invitation or email verification), sign-in, self-service and the separation between
employee and HR access."""

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

import pytest

from app.core.database import get_database
from app.models import SIGNUP_VERIFICATIONS, USERS
from app.services import employee_accounts as accounts
from app.services import invites
from app.services.email_notifications import EmailNotSent
from helpers import signup_employee

PASSWORD = "employee-password-123"


def _add_employee(client, admin_headers, email="asha@example.com", **extra):
    payload = {"full_name": "Asha Rao", "email": email, "date_of_joining": "2024-01-15", **extra}
    response = client.post("/api/v1/employees", json=payload, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def _employee_signup(client, email="asha@example.com"):
    return signup_employee(client, email, PASSWORD)


def _headers(response):
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _recruiter(client):
    token = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _signup(client, email, token=None, account_type="employee"):
    body = {"email": email, "password": PASSWORD, "account_type": account_type}
    if token:
        body["invite_token"] = token
    return client.post("/api/v1/auth/signup", json=body)


def test_hr_signup_needs_an_invitation(client, admin_headers):
    refused = client.post("/api/v1/auth/signup", json={"email": "new-hr@example.com", "password": PASSWORD})
    assert refused.status_code == 403
    invite = client.post("/api/v1/auth/invites", json={"email": "new-hr@example.com"}, headers=admin_headers).json()
    response = client.post(
        "/api/v1/auth/signup", json={"email": "new-hr@example.com", "password": PASSWORD, "invite_token": invite["token"]}
    )
    assert response.status_code == 201
    assert response.json()["user"]["role"] == "recruiter"


def test_knowing_a_work_email_is_not_enough_to_claim_an_account(client, admin_headers):
    _add_employee(client, admin_headers)
    # The old way (email only) is refused, whatever the email.
    assert _signup(client, "asha@example.com").status_code == 403
    assert _signup(client, "stranger@example.com").status_code == 403
    assert _signup(client, "asha@example.com", token="made-up-token").status_code == 403
    assert client.post("/api/v1/auth/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 401


def test_hr_invitation_link_creates_a_linked_employee_account(client, admin_headers):
    employee = _add_employee(client, admin_headers)
    assert client.get(f"/api/v1/employees/{employee['id']}/invite", headers=admin_headers).json() is None
    # Recruiters can invite too (they manage people records); the link is returned to copy when email is off.
    invite = client.post(f"/api/v1/employees/{employee['id']}/invite", headers=_recruiter(client))
    assert invite.status_code == 201, invite.text
    invite = invite.json()
    assert invite["role"] == "employee" and invite["employee_id"] == employee["id"] and invite["status"] == "pending"
    assert invite["emailed"] is False and "copy the link" in invite["email_error"]
    assert "type=employee" in invite["signup_url"] and invite["token"] in invite["signup_url"]

    # The link only works for this email, and only as an employee account.
    assert _signup(client, "someone@example.com", invite["token"]).status_code == 403
    assert _signup(client, "asha@example.com", invite["token"], account_type="hr").status_code == 403

    created = _signup(client, "ASHA@example.com", invite["token"])
    assert created.status_code == 201, created.text
    user = created.json()["user"]
    assert user["role"] == "employee" and user["employee_id"] == employee["id"]
    assert _signup(client, "asha@example.com", invite["token"]).status_code == 403  # each link works once
    assert client.get(f"/api/v1/employees/{employee['id']}/invite", headers=admin_headers).json()["status"] == "used"
    # The account exists now, so there is nothing left to invite.
    assert client.post(f"/api/v1/employees/{employee['id']}/invite", headers=admin_headers).status_code == 409
    login = client.post("/api/v1/auth/login", json={"email": "asha@example.com", "password": PASSWORD})
    assert login.status_code == 200 and login.json()["user"]["role"] == "employee"


def test_employee_invitation_rules(client, admin_headers):
    employee = _add_employee(client, admin_headers)
    first = client.post(f"/api/v1/employees/{employee['id']}/invite", headers=admin_headers).json()
    second = client.post(f"/api/v1/employees/{employee['id']}/invite", headers=admin_headers).json()
    assert _signup(client, "asha@example.com", first["token"]).status_code == 403  # only the newest link works
    # An HR invitation token can't be used for an employee account either.
    hr_invite = client.post("/api/v1/auth/invites", json={"email": "hr2@example.com"}, headers=admin_headers).json()
    assert _signup(client, "hr2@example.com", hr_invite["token"]).status_code == 403
    # Employee invitations don't appear on the Team access (HR invitations) list.
    assert [i["email"] for i in client.get("/api/v1/auth/invites", headers=admin_headers).json()] == ["hr2@example.com"]

    # The record's email changed after the link was sent: the old link no longer creates an account.
    client.patch(f"/api/v1/employees/{employee['id']}", json={"email": "asha.rao@example.com"}, headers=admin_headers)
    assert _signup(client, "asha@example.com", second["token"]).status_code in (403, 409)

    exited = _add_employee(client, admin_headers, email="gone@example.com")
    client.post(f"/api/v1/employees/{exited['id']}/exit", json={"date_of_exit": "2025-06-30", "reason": "Resigned"}, headers=admin_headers)
    assert client.post(f"/api/v1/employees/{exited['id']}/invite", headers=admin_headers).status_code == 409
    assert client.post("/api/v1/employees/missing/invite", headers=admin_headers).status_code == 404


def test_invitations_are_emailed_when_email_is_set_up(client, admin_headers, monkeypatch):
    sent = []
    monkeypatch.setattr(invites, "email_enabled", lambda: True)
    monkeypatch.setattr(invites, "send_email", lambda **kwargs: sent.append(kwargs))
    employee = _add_employee(client, admin_headers)
    invite = client.post(f"/api/v1/employees/{employee['id']}/invite", headers=admin_headers).json()
    hr_invite = client.post("/api/v1/auth/invites", json={"email": "hr2@example.com"}, headers=admin_headers).json()
    assert invite["emailed"] is True and invite["email_error"] is None and hr_invite["emailed"] is True
    assert [m["recipient"] for m in sent] == ["asha@example.com", "hr2@example.com"]
    assert invite["signup_url"] in sent[0]["body"] and hr_invite["signup_url"] in sent[1]["body"]

    def broken(**_kwargs):
        raise EmailNotSent("down")

    monkeypatch.setattr(invites, "send_email", broken)
    retry = client.post(f"/api/v1/employees/{employee['id']}/invite", headers=admin_headers).json()
    assert retry["emailed"] is False and "couldn't be sent" in retry["email_error"] and retry["token"]


@pytest.fixture
def db(client):
    return next(client.app.dependency_overrides[get_database]())


@pytest.fixture
def mailbox(monkeypatch):
    """Email verification needs email: turn it on and keep what would have been sent."""
    sent = []
    monkeypatch.setattr(accounts, "email_enabled", lambda: True)
    monkeypatch.setattr(accounts, "send_email", lambda **kwargs: sent.append(kwargs))
    return sent


def _link_token(message):
    match = re.search(r"/verify-email\?token=([^\s]+)", message["body"])
    assert match, message["body"]
    return unquote(match.group(1))


def _start(client, email="asha@example.com"):
    return client.post("/api/v1/auth/signup/verify-email", json={"email": email, "password": PASSWORD})


def test_self_signup_creates_the_account_only_after_the_email_link(client, admin_headers, mailbox, db):
    employee = _add_employee(client, admin_headers)
    started = _start(client, "Asha@Example.com")
    assert started.status_code == 202 and "we've sent a link" in started.json()["message"]
    assert [m["recipient"] for m in mailbox] == ["asha@example.com"]
    assert db[USERS].find_one({"email": "asha@example.com"}) is None  # nothing is created yet
    assert client.post("/api/v1/auth/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 401

    token = _link_token(mailbox[0])
    created = client.post("/api/v1/auth/signup/verify-email/confirm", json={"token": token})
    assert created.status_code == 201, created.text
    assert created.json()["user"]["role"] == "employee" and created.json()["user"]["employee_id"] == employee["id"]
    assert db[SIGNUP_VERIFICATIONS].count_documents({}) == 0  # the stored password hash is gone
    assert client.post("/api/v1/auth/signup/verify-email/confirm", json={"token": token}).status_code == 422
    assert client.post("/api/v1/auth/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 200


def test_self_signup_reveals_nothing_about_the_directory(client, admin_headers, mailbox):
    _add_employee(client, admin_headers)
    known = _start(client)
    unknown = _start(client, "stranger@example.com")
    assert known.status_code == unknown.status_code == 202 and known.json() == unknown.json()
    assert [m["recipient"] for m in mailbox] == ["asha@example.com"]  # only a real record gets an email

    # Once the account exists, the reply is still the same and nothing is sent.
    client.post("/api/v1/auth/signup/verify-email/confirm", json={"token": _link_token(mailbox[0])})
    assert _start(client).json() == unknown.json() and len(mailbox) == 1


def test_self_signup_without_email_points_to_hr(client, admin_headers):
    _add_employee(client, admin_headers)
    response = _start(client)
    assert response.status_code == 503 and "invitation link" in response.json()["detail"]


def test_self_signup_links_expire_and_only_the_newest_works(client, admin_headers, mailbox, monkeypatch):
    _add_employee(client, admin_headers)
    # Anchored to the real clock: mongomock applies the TTL index on expires_at against real time, so a fixed past
    # date would let the record "expire" before the cooldown check once that date is a day old.
    start = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr(accounts, "_now", lambda: start)
    _start(client)
    _start(client)  # within a minute: no second email
    assert len(mailbox) == 1
    monkeypatch.setattr(accounts, "_now", lambda: start + timedelta(minutes=2))
    _start(client)
    assert len(mailbox) == 2
    old, new = _link_token(mailbox[0]), _link_token(mailbox[1])
    assert client.post("/api/v1/auth/signup/verify-email/confirm", json={"token": old}).status_code == 422
    monkeypatch.setattr(accounts, "_now", lambda: start + timedelta(hours=25))
    assert client.post("/api/v1/auth/signup/verify-email/confirm", json={"token": new}).status_code == 422


def test_self_signup_rechecks_the_record_when_the_link_is_opened(client, admin_headers, mailbox):
    employee = _add_employee(client, admin_headers)
    _start(client)
    client.post(f"/api/v1/employees/{employee['id']}/exit", json={"date_of_exit": "2025-06-30", "reason": "Resigned"}, headers=admin_headers)
    refused = client.post("/api/v1/auth/signup/verify-email/confirm", json={"token": _link_token(mailbox[0])})
    assert refused.status_code == 409


def test_employee_sees_own_profile_and_salary_only(client, admin_headers):
    _add_employee(client, admin_headers, compensation={"annual_ctc": 1200000, "currency": "INR"}, phone="+91 1")
    headers = _headers(_employee_signup(client))

    profile = client.get("/api/v1/me/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["full_name"] == "Asha Rao"
    assert profile.json()["compensation"]["annual_ctc"] == 1200000

    updated = client.patch("/api/v1/me/profile", json={"phone": "+91 2"}, headers=headers)
    assert updated.status_code == 200 and updated.json()["phone"] == "+91 2"
    # Self-service cannot change HR-owned fields; unknown fields are ignored.
    client.patch("/api/v1/me/profile", json={"designation": "CEO"}, headers=headers)
    unchanged = client.get("/api/v1/me/profile", headers=headers).json()
    assert unchanged["designation"] is None and unchanged["phone"] == "+91 2"


def test_employee_cannot_use_hr_endpoints(client, admin_headers):
    _add_employee(client, admin_headers)
    headers = _headers(_employee_signup(client))
    for path in ("/api/v1/employees", "/api/v1/recruitment/jobs", "/api/v1/recruitment/applications"):
        assert client.get(path, headers=headers).status_code == 403, path
    # And HR accounts cannot use the employee-only endpoints.
    assert client.get("/api/v1/me/profile", headers=admin_headers).status_code == 403


def test_exit_deactivates_the_employee_account(client, admin_headers):
    employee = _add_employee(client, admin_headers)
    headers = _headers(_employee_signup(client))
    exited = client.post(
        f"/api/v1/employees/{employee['id']}/exit", json={"date_of_exit": "2025-06-30", "reason": "Resigned"}, headers=admin_headers
    )
    assert exited.status_code == 200
    assert client.get("/api/v1/me/profile", headers=headers).status_code == 401
    login = client.post("/api/v1/auth/login", json={"email": "asha@example.com", "password": PASSWORD})
    assert login.status_code == 403
