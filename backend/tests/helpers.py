"""Helpers shared by test modules (pytest puts this folder on sys.path, so tests can `from helpers import ...`)."""

ADMIN_LOGIN = {"email": "admin@example.com", "password": "test-password-123"}


def signup_employee(client, email: str, password: str):
    """Create an employee account the supported way: HR invites the directory record, the employee uses the link.

    Returns the signup response. With no current record for the email there is nothing to invite, so this returns
    what a stranger trying to sign up would get.
    """
    admin = {"Authorization": "Bearer " + client.post("/api/v1/auth/login", json=ADMIN_LOGIN).json()["access_token"]}
    found = client.get("/api/v1/employees", params={"q": email, "status": "all"}, headers=admin).json()["items"]
    match = next((e for e in found if (e.get("email") or "").lower() == email.lower()), None)
    if match is None:
        return client.post("/api/v1/auth/signup", json={"email": email, "password": password, "account_type": "employee"})
    invite = client.post(f"/api/v1/employees/{match['id']}/invite", headers=admin)
    if invite.status_code != 201:
        return invite
    return client.post("/api/v1/auth/signup", json={
        "email": email, "password": password, "account_type": "employee", "invite_token": invite.json()["token"],
    })
