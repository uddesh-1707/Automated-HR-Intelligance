import pytest

BASE = "/api/v1/employees"


@pytest.fixture
def recruiter_headers(client):
    response = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _department(client, headers, name="Engineering"):
    response = client.post(f"{BASE}/departments", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _employee(client, headers, **overrides):
    payload = {
        "full_name": "Asha Rao",
        "email": "asha@example.com",
        "date_of_joining": "2024-01-15",
        "employment_type": "full_time",
        **overrides,
    }
    response = client.post(BASE, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_employee_endpoints_require_hr_login(client):
    assert client.get(BASE).status_code == 401
    assert client.get(f"{BASE}/departments").status_code == 401


def test_create_assigns_sequential_codes_and_rejects_duplicate_email(client, admin_headers):
    department = _department(client, admin_headers)
    first = _employee(client, admin_headers, department_id=department["id"], designation="Backend Engineer")
    second = _employee(client, admin_headers, full_name="Ravi Kumar", email="ravi@example.com")
    assert first["employee_code"] == "EMP-0001"
    assert second["employee_code"] == "EMP-0002"
    assert first["department_name"] == "Engineering"
    assert first["status"] == "active"
    duplicate = client.post(
        BASE, json={"full_name": "Other", "email": "ASHA@example.com", "date_of_joining": "2024-02-01"}, headers=admin_headers
    )
    assert duplicate.status_code == 409


def test_list_search_filter_and_paginate(client, admin_headers):
    engineering = _department(client, admin_headers)
    sales = _department(client, admin_headers, "Sales")
    for index in range(5):
        _employee(client, admin_headers, full_name=f"Engineer {index}", email=f"eng{index}@example.com", department_id=engineering["id"])
    _employee(client, admin_headers, full_name="Seller One", email="seller@example.com", department_id=sales["id"], employment_type="contract")

    page = client.get(BASE, params={"page_size": 4}, headers=admin_headers).json()
    assert page["total"] == 6 and len(page["items"]) == 4
    assert client.get(BASE, params={"page_size": 4, "page": 2}, headers=admin_headers).json()["items"].__len__() == 2
    by_department = client.get(BASE, params={"department_id": sales["id"]}, headers=admin_headers).json()
    assert [item["full_name"] for item in by_department["items"]] == ["Seller One"]
    searched = client.get(BASE, params={"q": "eng3"}, headers=admin_headers).json()
    assert [item["email"] for item in searched["items"]] == ["eng3@example.com"]
    contracts = client.get(BASE, params={"employment_type": "contract"}, headers=admin_headers).json()
    assert contracts["total"] == 1
    # Regex characters in search are treated literally.
    assert client.get(BASE, params={"q": ".*"}, headers=admin_headers).json()["total"] == 0


def test_partial_update_records_history_and_keeps_unsent_fields(client, admin_headers):
    department = _department(client, admin_headers)
    employee = _employee(client, admin_headers, phone="+91 99999 00000")
    updated = client.patch(
        f"{BASE}/{employee['id']}",
        json={"designation": "Senior Engineer", "department_id": department["id"]},
        headers=admin_headers,
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["designation"] == "Senior Engineer"
    assert body["phone"] == "+91 99999 00000"  # not sent, so unchanged
    history = client.get(f"{BASE}/{employee['id']}/history", headers=admin_headers).json()
    fields = {item["field"]: item for item in history}
    assert fields["department_id"]["new_value"] == "Engineering"
    assert fields["designation"]["previous_value"] is None
    assert fields["designation"]["changed_by"] == "admin@example.com"


def test_salary_is_admin_only(client, admin_headers, recruiter_headers):
    employee = _employee(client, admin_headers, compensation={"annual_ctc": 1200000, "currency": "INR"})
    assert employee["compensation"]["annual_ctc"] == 1200000
    as_recruiter = client.get(f"{BASE}/{employee['id']}", headers=recruiter_headers).json()
    assert as_recruiter["compensation"] is None and as_recruiter["compensation_visible"] is False
    forbidden = client.patch(
        f"{BASE}/{employee['id']}", json={"compensation": {"annual_ctc": 1, "currency": "INR"}}, headers=recruiter_headers
    )
    assert forbidden.status_code == 403
    client.patch(f"{BASE}/{employee['id']}", json={"compensation": {"annual_ctc": 1500000, "currency": "INR"}}, headers=admin_headers)
    recruiter_history = client.get(f"{BASE}/{employee['id']}/history", headers=recruiter_headers).json()
    assert all(item["field"] != "compensation" for item in recruiter_history)
    admin_history = client.get(f"{BASE}/{employee['id']}/history", headers=admin_headers).json()
    assert any(item["field"] == "compensation" for item in admin_history)


def test_manager_rules_prevent_self_and_loops(client, admin_headers):
    lead = _employee(client, admin_headers, full_name="Lead", email="lead@example.com")
    member = _employee(client, admin_headers, full_name="Member", email="member@example.com", manager_id=lead["id"])
    assert member["manager_name"] == "Lead"
    assert client.get(f"{BASE}/{lead['id']}", headers=admin_headers).json()["direct_report_count"] == 1
    assert client.patch(f"{BASE}/{lead['id']}", json={"manager_id": lead["id"]}, headers=admin_headers).status_code == 422
    loop = client.patch(f"{BASE}/{lead['id']}", json={"manager_id": member["id"]}, headers=admin_headers)
    assert loop.status_code == 422 and "loop" in loop.json()["detail"]


def test_exit_is_a_soft_delete_and_blocks_managers_with_reports(client, admin_headers):
    lead = _employee(client, admin_headers, full_name="Lead", email="lead@example.com")
    member = _employee(client, admin_headers, full_name="Member", email="member@example.com", manager_id=lead["id"])
    blocked = client.post(f"{BASE}/{lead['id']}/exit", json={"date_of_exit": "2025-06-30", "reason": "Resigned"}, headers=admin_headers)
    assert blocked.status_code == 409
    exited = client.post(f"{BASE}/{member['id']}/exit", json={"date_of_exit": "2025-06-30", "reason": "Resigned"}, headers=admin_headers)
    assert exited.status_code == 200 and exited.json()["status"] == "exited"
    assert client.get(BASE, headers=admin_headers).json()["total"] == 1  # default list shows current staff
    assert client.get(BASE, params={"status": "exited"}, headers=admin_headers).json()["total"] == 1
    assert client.patch(f"{BASE}/{member['id']}", json={"designation": "x"}, headers=admin_headers).status_code == 409
    early = client.post(f"{BASE}/{lead['id']}/exit", json={"date_of_exit": "2020-01-01", "reason": "Resigned"}, headers=admin_headers)
    assert early.status_code == 422


def test_departments_unique_and_protected_from_deletion(client, admin_headers):
    department = _department(client, admin_headers)
    assert client.post(f"{BASE}/departments", json={"name": "engineering"}, headers=admin_headers).status_code == 409
    _employee(client, admin_headers, department_id=department["id"])
    assert client.delete(f"{BASE}/departments/{department['id']}", headers=admin_headers).status_code == 409
    renamed = client.patch(f"{BASE}/departments/{department['id']}", json={"name": "Platform Engineering"}, headers=admin_headers)
    assert renamed.status_code == 200 and renamed.json()["active_employee_count"] == 1
    empty = _department(client, admin_headers, "Empty")
    assert client.delete(f"{BASE}/departments/{empty['id']}", headers=admin_headers).status_code == 204


def test_summary_counts(client, admin_headers):
    department = _department(client, admin_headers)
    _employee(client, admin_headers, department_id=department["id"])
    _employee(client, admin_headers, full_name="Intern", email="intern@example.com", employment_type="intern")
    summary = client.get(f"{BASE}/summary", headers=admin_headers).json()
    assert summary["total"] == 2
    assert summary["by_status"] == {"active": 2, "on_notice": 0, "exited": 0}
    assert summary["by_employment_type"] == {"full_time": 1, "intern": 1}
    assert {row["name"]: row["count"] for row in summary["by_department"]} == {"Engineering": 1, "No department": 1}
