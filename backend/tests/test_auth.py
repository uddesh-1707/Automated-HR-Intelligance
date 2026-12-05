def test_hr_endpoints_require_authentication(client):
    assert client.get("/api/v1/recruitment/applications").status_code == 401
    assert client.get("/api/v1/interviews").status_code == 401


from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.database import get_database
from app.models import HR_INVITES

PASSWORD = "another-secure-password"


def _invite(client, admin_headers, email="new@example.com"):
    response = client.post("/api/v1/auth/invites", json={"email": email}, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def _hr_signup(client, email, token):
    return client.post(
        "/api/v1/auth/signup", json={"email": email, "password": PASSWORD, "account_type": "hr", "invite_token": token}
    )


def _recruiter_headers(client):
    token = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def test_hr_signup_without_an_invitation_is_refused(client):
    response = client.post("/api/v1/auth/signup", json={"email": "stranger@example.com", "password": PASSWORD})
    assert response.status_code == 403
    assert "invitation" in response.json()["detail"]
    assert _hr_signup(client, "stranger@example.com", "made-up-token").status_code == 403


def test_invited_signup_creates_a_recruiter_and_never_grants_admin(client, admin_headers):
    invite = _invite(client, admin_headers)
    assert invite["status"] == "pending" and invite["token"] in invite["signup_url"]
    created = client.post("/api/v1/auth/signup", json={
        "email": "NEW@example.com", "password": PASSWORD, "invite_token": invite["token"], "role": "admin",
    })
    assert created.status_code == 201, created.text
    assert created.json()["user"]["role"] == "recruiter"
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {created.json()['access_token']}"})
    assert me.json()["email"] == "new@example.com"
    # One invitation, one account.
    assert _hr_signup(client, "new@example.com", invite["token"]).status_code == 403
    listed = client.get("/api/v1/auth/invites", headers=admin_headers).json()
    assert [item["status"] for item in listed] == ["used"]


def test_invitation_only_works_for_the_invited_email(client, admin_headers):
    invite = _invite(client, admin_headers, "invited@example.com")
    assert _hr_signup(client, "someone-else@example.com", invite["token"]).status_code == 403
    assert _hr_signup(client, "invited@example.com", invite["token"]).status_code == 201


def test_revoked_replaced_and_expired_invitations_are_refused(client, admin_headers):
    first = _invite(client, admin_headers, "a@example.com")
    second = _invite(client, admin_headers, "a@example.com")  # replaces the first
    assert _hr_signup(client, "a@example.com", first["token"]).status_code == 403
    revoked = client.post(f"/api/v1/auth/invites/{second['id']}/revoke", headers=admin_headers)
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    refused = _hr_signup(client, "a@example.com", second["token"])
    assert refused.status_code == 403 and "revoked" in refused.json()["detail"]
    assert client.post(f"/api/v1/auth/invites/{second['id']}/revoke", headers=admin_headers).status_code == 409

    expired = _invite(client, admin_headers, "b@example.com")
    database = next(client.app.dependency_overrides[get_database]())
    database[HR_INVITES].update_one(
        {"_id": expired["id"]}, {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)}}
    )
    refused = _hr_signup(client, "b@example.com", expired["token"])
    assert refused.status_code == 403 and "expired" in refused.json()["detail"]


def test_only_admins_manage_invitations(client, admin_headers):
    recruiter = _recruiter_headers(client)
    assert client.post("/api/v1/auth/invites", json={"email": "x@example.com"}, headers=recruiter).status_code == 403
    assert client.get("/api/v1/auth/invites", headers=recruiter).status_code == 403
    assert client.post("/api/v1/auth/invites", json={"email": "x@example.com"}).status_code == 401
    # Existing accounts can't be invited again.
    assert client.post("/api/v1/auth/invites", json={"email": "recruiter@example.com"}, headers=admin_headers).status_code == 409


def test_jwt_secret_is_required(monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    monkeypatch.setenv("JWT_SECRET_KEY", "too-short")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
