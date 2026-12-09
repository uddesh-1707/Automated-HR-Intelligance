"""Password resets for employee accounts: an administrator creates a one-time link, the employee chooses the password."""

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import jwt
import pytest

from app.core.config import settings
from app.core.database import get_database
from app.models import AUDIT_LOGS, PASSWORD_RESETS, USERS
from app.services import password_resets
from helpers import signup_employee

OLD = "employee-password-123"
NEW = "a-brand-new-password-9"
RESET = "/api/v1/auth/password-reset"


@pytest.fixture
def db(client):
    return next(client.app.dependency_overrides[get_database]())


@pytest.fixture
def asha(client, admin_headers):
    employee = client.post("/api/v1/employees", json={"full_name": "Asha Rao", "email": "asha@example.com", "date_of_joining": "2024-01-15"},
                           headers=admin_headers).json()
    signup = signup_employee(client, "asha@example.com", OLD)
    assert signup.status_code == 201, signup.text
    return {"id": employee["id"], "headers": {"Authorization": f"Bearer {signup.json()['access_token']}"}}


def _token(created: dict) -> str:
    return parse_qs(urlparse(created["reset_url"]).query)["token"][0]


def _login(client, password):
    return client.post("/api/v1/auth/login", json={"email": "asha@example.com", "password": password})


def test_admin_link_lets_the_employee_choose_a_new_password_once(client, admin_headers, asha, db):
    created = client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "pending" and body["email"] == "asha@example.com" and not body["emailed"] and body["email_error"]
    token = _token(body)
    stored = db[PASSWORD_RESETS].find_one({})
    assert token not in str(stored) and stored["token_hash"]  # only the hash is kept
    # The page can show whose link it is without using it up, and the old password still works until it's used.
    assert client.post(f"{RESET}/check", json={"token": token}).json()["email"] == "asha@example.com"
    assert _login(client, OLD).status_code == 200

    assert client.post(RESET, json={"token": token, "password": "short"}).status_code == 422  # same 12-character rule as signup
    done = client.post(RESET, json={"token": token, "password": NEW})
    assert done.status_code == 200
    assert _login(client, OLD).status_code == 401 and _login(client, NEW).status_code == 200
    # Signed out everywhere: the token from before the reset no longer works; a new sign-in does.
    assert client.get("/api/v1/me/profile", headers=asha["headers"]).status_code == 401
    fresh = {"Authorization": f"Bearer {_login(client, NEW).json()['access_token']}"}
    assert client.get("/api/v1/me/profile", headers=fresh).status_code == 200
    # The link works once.
    assert client.post(RESET, json={"token": token, "password": "yet-another-password-1"}).status_code == 422
    assert client.post(f"{RESET}/check", json={"token": token}).status_code == 422
    latest = client.get(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).json()
    assert latest["status"] == "used" and "reset_url" not in latest
    events = [e["event"] for e in db[AUDIT_LOGS].find({"employee_id": asha["id"], "event": {"$regex": "^password_reset"}})]
    assert events == ["password_reset_link_created", "password_reset_completed"]
    assert NEW not in str(list(db[AUDIT_LOGS].find({})))


def test_only_admins_reset_and_only_accounts_that_can_sign_in(client, admin_headers, asha, db):
    recruiter_token = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"}).json()["access_token"]
    recruiter = {"Authorization": f"Bearer {recruiter_token}"}
    assert client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=recruiter).status_code == 403
    assert client.get(f"/api/v1/employees/{asha['id']}/password-reset", headers=recruiter).status_code == 403
    assert client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=asha["headers"]).status_code == 403
    assert client.post("/api/v1/employees/missing/password-reset", headers=admin_headers).status_code == 404

    other = client.post("/api/v1/employees", json={"full_name": "Ravi K", "email": "ravi@example.com", "date_of_joining": "2024-01-15"},
                        headers=admin_headers).json()
    no_account = client.post(f"/api/v1/employees/{other['id']}/password-reset", headers=admin_headers)
    assert no_account.status_code == 409 and "Invite" in no_account.json()["detail"]

    # A link made before the person left can't be used afterwards.
    token = _token(client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).json())
    client.post(f"/api/v1/employees/{asha['id']}/exit", json={"date_of_exit": "2025-06-30", "reason": "Resigned"}, headers=admin_headers)
    assert client.post(RESET, json={"token": token, "password": NEW}).status_code == 409
    # The link is closed without a change, and the page says so (not "Password changed").
    assert client.get(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).json()["status"] == "cancelled"
    assert db[USERS].find_one({"email": "asha@example.com"}).get("session_version") is None
    assert client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).status_code == 409


def test_the_employee_is_told_and_a_failed_change_leaves_the_link_usable(client, admin_headers, asha, db, monkeypatch):
    sent = []
    monkeypatch.setattr(password_resets, "email_enabled", lambda: True)
    monkeypatch.setattr(password_resets, "send_email", lambda **kwargs: sent.append(kwargs))
    token = _token(client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).json())

    real_hash = password_resets.hash_password
    def broken(_password):
        raise password_resets.PyMongoError("database went away")
    monkeypatch.setattr(password_resets, "hash_password", broken)
    with pytest.raises(password_resets.PyMongoError):
        client.post(RESET, json={"token": token, "password": NEW})
    monkeypatch.setattr(password_resets, "hash_password", real_hash)
    assert client.post(RESET, json={"token": token, "password": NEW}).status_code == 200  # the same link still works

    notice = db["notifications"].find_one({"type": "password_changed"})
    user = db[USERS].find_one({"email": "asha@example.com"})
    assert notice["user_id"] == user["_id"] and "If you didn't do this" in notice["body"]
    assert [m["subject"] for m in sent] == ["Reset your password", "Your password was changed"]


def test_two_open_links_can_never_exist_for_one_account(client, admin_headers, asha, db):
    client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers)
    open_link = db[PASSWORD_RESETS].find_one({"used_at": None, "revoked_at": None})
    from pymongo.errors import DuplicateKeyError
    with pytest.raises(DuplicateKeyError):  # what a second admin racing the first would hit
        db[PASSWORD_RESETS].insert_one({**open_link, "_id": "other", "token_hash": "other-hash"})


def test_only_the_newest_link_works_and_links_expire(client, admin_headers, asha, monkeypatch):
    first = _token(client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).json())
    second = _token(client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).json())
    assert client.post(RESET, json={"token": first, "password": NEW}).status_code == 422
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    monkeypatch.setattr(password_resets, "_now", lambda: later)
    expired = client.post(RESET, json={"token": second, "password": NEW})
    assert expired.status_code == 422 and "expired" in expired.json()["detail"]
    assert client.post(RESET, json={"token": "made-up", "password": NEW}).status_code == 422


def test_reset_link_is_emailed_when_email_is_set_up(client, admin_headers, asha, monkeypatch):
    sent = []
    monkeypatch.setattr(password_resets, "email_enabled", lambda: True)
    monkeypatch.setattr(password_resets, "send_email", lambda **kwargs: sent.append(kwargs))
    created = client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).json()
    assert created["emailed"] and sent[0]["recipient"] == "asha@example.com" and created["reset_url"] in sent[0]["body"]


def test_tokens_issued_before_session_versions_keep_working_until_a_reset(client, asha, db):
    """Accounts never reset have no session version, so tokens issued before this change (no "sv") still work."""
    user = db[USERS].find_one({"email": "asha@example.com"})
    legacy = jwt.encode({"sub": user["_id"], "role": "employee", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                        settings.jwt_secret_key, algorithm="HS256")
    assert client.get("/api/v1/me/profile", headers={"Authorization": f"Bearer {legacy}"}).status_code == 200


def _race_new_link_then(db, asha, after):
    """hash_password runs after the link is marked used: create a newer link there (an admin pressing Reset at that
    moment), then do ``after`` (fail or deactivate)."""
    real_hash = password_resets.hash_password
    admin = db[USERS].find_one({"_id": "admin-id"})

    def racing(password):
        password_resets.create_reset(db, asha["id"], admin)
        return after(password, real_hash)
    return racing


def test_a_failed_change_while_a_newer_link_was_made_reports_the_real_error(client, admin_headers, asha, db, monkeypatch):
    first = _token(client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).json())

    def fail(_password, _real):
        raise password_resets.PyMongoError("database went away")
    monkeypatch.setattr(password_resets, "hash_password", _race_new_link_then(db, asha, fail))
    with pytest.raises(password_resets.PyMongoError) as caught:
        password_resets.complete_reset(db, first, NEW)
    assert type(caught.value) is password_resets.PyMongoError  # not a DuplicateKeyError from undoing it
    statuses = {r["token_hash"] == password_resets._hash(first): password_resets.reset_status(r) for r in db[PASSWORD_RESETS].find()}
    assert statuses == {True: "replaced", False: "pending"}  # the newer link is the one that works
    assert db[PASSWORD_RESETS].count_documents({"open": True}) == 1


def test_a_deactivation_during_the_change_closes_the_link_even_with_a_newer_one(client, admin_headers, asha, db, monkeypatch):
    first = _token(client.post(f"/api/v1/employees/{asha['id']}/password-reset", headers=admin_headers).json())

    def deactivate(password, real):
        db[USERS].update_one({"email": "asha@example.com"}, {"$set": {"disabled": True}})
        return real(password)
    monkeypatch.setattr(password_resets, "hash_password", _race_new_link_then(db, asha, deactivate))
    response = client.post(RESET, json={"token": first, "password": NEW})
    assert response.status_code == 409 and "deactivated" in response.json()["detail"]
    old = db[PASSWORD_RESETS].find_one({"token_hash": password_resets._hash(first)})
    assert password_resets.reset_status(old) == "cancelled" and old["used_at"] is None and "open" not in old
