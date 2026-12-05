"""Employee signup, sign-in, self-service and the separation between employee and HR access."""

PASSWORD = "employee-password-123"


def _add_employee(client, admin_headers, email="asha@example.com", **extra):
    payload = {"full_name": "Asha Rao", "email": email, "date_of_joining": "2024-01-15", **extra}
    response = client.post("/api/v1/employees", json=payload, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def _employee_signup(client, email="asha@example.com"):
    return client.post("/api/v1/auth/signup", json={"email": email, "password": PASSWORD, "account_type": "employee"})


def _headers(response):
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_hr_signup_needs_an_invitation(client, admin_headers):
    refused = client.post("/api/v1/auth/signup", json={"email": "new-hr@example.com", "password": PASSWORD})
    assert refused.status_code == 403
    invite = client.post("/api/v1/auth/invites", json={"email": "new-hr@example.com"}, headers=admin_headers).json()
    response = client.post(
        "/api/v1/auth/signup", json={"email": "new-hr@example.com", "password": PASSWORD, "invite_token": invite["token"]}
    )
    assert response.status_code == 201
    assert response.json()["user"]["role"] == "recruiter"


def test_employee_signup_requires_a_directory_record(client, admin_headers):
    unknown = _employee_signup(client, "stranger@example.com")
    assert unknown.status_code == 403 and "Ask HR" in unknown.json()["detail"]

    employee = _add_employee(client, admin_headers)
    created = _employee_signup(client, "ASHA@example.com")
    assert created.status_code == 201, created.text
    user = created.json()["user"]
    assert user["role"] == "employee" and user["employee_id"] == employee["id"]

    assert _employee_signup(client).status_code == 409  # one account per employee
    login = client.post("/api/v1/auth/login", json={"email": "asha@example.com", "password": PASSWORD})
    assert login.status_code == 200 and login.json()["user"]["role"] == "employee"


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
