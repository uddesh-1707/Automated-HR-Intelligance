"""Document management: employee documents (upload rules, verification, versions, expiry, access) and policies."""

from datetime import datetime, timezone

import pytest

from app.core.config import settings
from app.core.database import get_database
from app.services import attendance as attendance_service

PDF = b"%PDF-1.4 synthetic test document"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
PASSWORD = "employee-password-123"


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(attendance_service, "_now", lambda: datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc))


def _db(client):
    return next(client.app.dependency_overrides[get_database]())


def _employee(client, admin_headers, email="asha@example.com", name="Asha Rao"):
    response = client.post("/api/v1/employees", json={"full_name": name, "email": email, "date_of_joining": "2025-06-01"}, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def _login(client, email, password="test-password-123"):
    return {"Authorization": "Bearer " + client.post("/api/v1/auth/login", json={"email": email, "password": password}).json()["access_token"]}


def _employee_auth(client, email="asha@example.com"):
    response = client.post("/api/v1/auth/signup", json={"email": email, "password": PASSWORD, "account_type": "employee"})
    assert response.status_code == 201, response.text
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def _upload(client, headers, url, type="EDUCATION", content=PDF, filename="degree.pdf", **fields):
    data = {"type": type, **{k: v for k, v in fields.items() if v is not None}}
    return client.post(url, data=data, files={"file": (filename, content, "application/pdf")}, headers=headers)


def test_hr_upload_is_verified_listed_and_downloaded_as_an_attachment(client, admin_headers):
    employee = _employee(client, admin_headers)
    response = _upload(client, admin_headers, f"/api/v1/documents/employees/{employee['id']}", filename="C:\\fakepath\\B.Tech degree.pdf")
    assert response.status_code == 201, response.text
    doc = response.json()
    assert doc["status"] == "verified" and doc["version"] == 1 and doc["title"] == "Education certificate"
    assert doc["file"]["original_name"] == "B.Tech degree.pdf" and "stored_name" not in doc["file"]

    listed = client.get(f"/api/v1/documents?employee_id={employee['id']}", headers=admin_headers).json()
    assert [d["id"] for d in listed["items"]] == [doc["id"]]
    download = client.get(f"/api/v1/documents/{doc['id']}/download", headers=admin_headers)
    assert download.content == PDF and download.headers["content-type"] == "application/pdf"
    assert download.headers["content-disposition"].startswith("attachment;") and download.headers["x-content-type-options"] == "nosniff"
    assert _db(client)["audit_logs"].find_one({"event": "document_downloaded", "document_id": doc["id"]})


def test_file_checks(client, admin_headers, monkeypatch):
    url = f"/api/v1/documents/employees/{_employee(client, admin_headers)['id']}"
    assert _upload(client, admin_headers, url, filename="script.exe", content=b"MZ").status_code == 415
    assert _upload(client, admin_headers, url, filename="fake.pdf", content=b"<html>not a pdf</html>").status_code == 415
    assert _upload(client, admin_headers, url, filename="scan.png", content=PNG).status_code == 201
    assert _upload(client, admin_headers, url, content=b"").status_code == 422
    monkeypatch.setattr(settings, "max_document_size_bytes", 40)
    assert _upload(client, admin_headers, url, content=PDF + b"x" * 40).status_code == 413
    assert _upload(client, admin_headers, url, type="NOPE").status_code == 422


def test_identity_documents_are_admin_only_on_the_hr_side(client, admin_headers):
    employee = _employee(client, admin_headers)
    recruiter = _login(client, "recruiter@example.com")
    url = f"/api/v1/documents/employees/{employee['id']}"
    assert _upload(client, recruiter, url, type="PAN").status_code == 403
    pan = _upload(client, admin_headers, url, type="PAN").json()
    _upload(client, recruiter, url, type="EDUCATION")

    assert {d["type"]["code"] for d in client.get("/api/v1/documents", headers=recruiter).json()["items"]} == {"EDUCATION"}
    assert {d["type"]["code"] for d in client.get("/api/v1/documents", headers=admin_headers).json()["items"]} == {"EDUCATION", "PAN"}
    for path in (f"/api/v1/documents/{pan['id']}", f"/api/v1/documents/{pan['id']}/download", "/api/v1/documents?type=PAN"):
        assert client.get(path, headers=recruiter).status_code == 403
    assert "PAN" not in {t["code"] for t in client.get("/api/v1/documents/types", headers=recruiter).json()}
    # Employees hold valid tokens too, but HR endpoints refuse them.
    assert client.get("/api/v1/documents", headers=_employee_auth(client)).status_code == 403


def test_employee_upload_needs_verification_and_replacement_keeps_the_verified_version(client, admin_headers):
    employee = _employee(client, admin_headers)
    me = _employee_auth(client)
    first = _upload(client, me, "/api/v1/me/documents", type="ADDRESS", title="Rent agreement").json()
    assert first["status"] == "pending" and first["uploaded_by_employee"]
    assert client.get("/api/v1/documents?status=pending", headers=admin_headers).json()["total"] == 1

    no_note = client.post(f"/api/v1/documents/{first['id']}/review", json={"decision": "reject"}, headers=admin_headers)
    assert no_note.status_code == 422
    verified = client.post(f"/api/v1/documents/{first['id']}/review", json={"decision": "verify"}, headers=admin_headers).json()
    assert verified["status"] == "verified" and verified["reviewed_by"] == "admin@example.com"
    assert client.post(f"/api/v1/documents/{first['id']}/review", json={"decision": "verify"}, headers=admin_headers).status_code == 409

    second = _upload(client, me, "/api/v1/me/documents", type="ADDRESS", replaces_id=first["id"]).json()
    assert second["version"] == 2 and second["group_id"] == first["group_id"]
    third = _upload(client, me, "/api/v1/me/documents", type="ADDRESS", replaces_id=first["id"])
    assert third.status_code == 409 and "already waiting" in third.json()["detail"]
    statuses = {d["id"]: d["status"] for d in client.get("/api/v1/me/documents", headers=me).json()["items"]}
    assert statuses == {first["id"]: "verified", second["id"]: "pending"}  # the old one is still valid meanwhile

    rejected = client.post(f"/api/v1/documents/{second['id']}/review", json={"decision": "reject", "note": "Blurry scan"}, headers=admin_headers).json()
    assert rejected["status"] == "rejected" and rejected["review_note"] == "Blurry scan"
    third = _upload(client, me, "/api/v1/me/documents", type="ADDRESS", replaces_id=first["id"]).json()
    client.post(f"/api/v1/documents/{third['id']}/review", json={"decision": "verify"}, headers=admin_headers)
    history = client.get(f"/api/v1/documents/{first['id']}/versions", headers=admin_headers).json()
    assert [(d["version"], d["status"]) for d in history] == [(3, "verified"), (2, "rejected"), (1, "superseded")]
    mismatch = _upload(client, me, "/api/v1/me/documents", type="EDUCATION", replaces_id=third["id"])
    assert mismatch.status_code == 422
    assert employee["id"] == history[0]["employee"]["id"]


def test_employee_limits(client, admin_headers):
    mine = _employee(client, admin_headers)
    other = _employee(client, admin_headers, "ravi@example.com", "Ravi Kumar")
    me = _employee_auth(client)
    assert _upload(client, me, "/api/v1/me/documents", type="OFFER_LETTER").status_code == 403
    assert "OFFER_LETTER" not in {t["code"] for t in client.get("/api/v1/me/documents/types", headers=me).json()}
    others = _upload(client, admin_headers, f"/api/v1/documents/employees/{other['id']}").json()
    assert client.get(f"/api/v1/me/documents/{others['id']}/download", headers=me).status_code == 404
    assert _upload(client, me, "/api/v1/me/documents", replaces_id=others["id"]).status_code == 404

    pan = _upload(client, me, "/api/v1/me/documents", type="PAN").json()  # employees see and upload their own identity documents
    assert client.get(f"/api/v1/me/documents/{pan['id']}/download", headers=me).content == PDF
    assert client.post(f"/api/v1/me/documents/{pan['id']}/withdraw", headers=me).json()["status"] == "archived"
    hr_doc = _upload(client, admin_headers, f"/api/v1/documents/employees/{mine['id']}").json()
    assert client.post(f"/api/v1/me/documents/{hr_doc['id']}/withdraw", headers=me).status_code == 409


def test_dates_expiry_summary_and_archive(client, admin_headers):
    employee = _employee(client, admin_headers)
    url = f"/api/v1/documents/employees/{employee['id']}"
    assert _upload(client, admin_headers, url, type="EDUCATION", expires_on="2030-01-01").status_code == 422  # no expiry for degrees
    assert _upload(client, admin_headers, url, type="CONTRACT", issued_on="2026-12-25").status_code == 422  # future issue date
    assert _upload(client, admin_headers, url, type="CONTRACT", issued_on="2026-01-01", expires_on="2025-01-01").status_code == 422
    soon = _upload(client, admin_headers, url, type="CONTRACT", expires_on="2026-12-20").json()
    _upload(client, admin_headers, url, type="WORK_PERMIT", expires_on="2026-11-30")  # already expired
    _upload(client, admin_headers, url, type="WORK_PERMIT", expires_on="2027-06-30")  # fine
    assert client.get("/api/v1/documents/summary", headers=admin_headers).json() == {"pending_verification": 0, "expiring_soon": 1, "expired": 1}
    expiring = client.get("/api/v1/documents?expiring_within=30", headers=admin_headers).json()["items"]
    assert [d["expires_on"] for d in expiring] == ["2026-11-30", "2026-12-20"]

    archived = client.post(f"/api/v1/documents/{soon['id']}/archive", json={"reason": "Contract ended"}, headers=admin_headers).json()
    assert archived["status"] == "archived" and archived["archived_reason"] == "Contract ended"
    assert client.post(f"/api/v1/documents/{soon['id']}/archive", json={"reason": "Again"}, headers=admin_headers).status_code == 409
    assert client.get(f"/api/v1/documents?employee_id={employee['id']}&status=archived", headers=admin_headers).json()["total"] == 1
    assert client.get("/api/v1/documents?q=(", headers=admin_headers).status_code == 200  # search input is escaped


def test_exited_employee_documents_are_read_only(client, admin_headers):
    employee = _employee(client, admin_headers)
    client.post(f"/api/v1/employees/{employee['id']}/exit", json={"date_of_exit": "2026-11-30", "reason": "Resigned"}, headers=admin_headers)
    response = _upload(client, admin_headers, f"/api/v1/documents/employees/{employee['id']}")
    assert response.status_code == 409


def test_policies_publish_acknowledge_and_track(client, admin_headers):
    _employee(client, admin_headers)
    _employee(client, admin_headers, "ravi@example.com", "Ravi Kumar")
    me = _employee_auth(client)
    recruiter = _login(client, "recruiter@example.com")
    published = client.post("/api/v1/policies", data={"title": "Code of conduct", "version_label": "2026"},
                            files={"file": ("conduct.pdf", PDF, "application/pdf")}, headers=recruiter)
    assert published.status_code == 201, published.text
    policy = published.json()
    assert policy["audience_count"] == 2 and policy["acknowledged_count"] == 0
    info = client.post("/api/v1/policies", data={"title": "Holiday list", "requires_acknowledgement": "false"},
                       files={"file": ("holidays.pdf", PDF, "application/pdf")}, headers=admin_headers).json()

    mine = {p["title"]: p for p in client.get("/api/v1/me/policies", headers=me).json()}
    assert mine["Code of conduct"]["acknowledged_at"] is None and mine["Code of conduct"]["acknowledged_count"] is None
    assert client.get(f"/api/v1/me/policies/{policy['id']}/download", headers=me).content == PDF
    first = client.post(f"/api/v1/me/policies/{policy['id']}/acknowledge", headers=me).json()["acknowledged_at"]
    again = client.post(f"/api/v1/me/policies/{policy['id']}/acknowledge", headers=me).json()["acknowledged_at"]
    assert first == again  # idempotent
    assert client.post(f"/api/v1/me/policies/{info['id']}/acknowledge", headers=me).status_code == 409

    listed = {p["title"]: p for p in client.get("/api/v1/policies", headers=admin_headers).json()["items"]}
    assert listed["Code of conduct"]["acknowledged_count"] == 1
    pending = client.get(f"/api/v1/policies/{policy['id']}/acknowledgements", headers=admin_headers).json()
    assert [r["employee"]["full_name"] for r in pending["items"]] == ["Ravi Kumar"]
    done = client.get(f"/api/v1/policies/{policy['id']}/acknowledgements?acknowledged=true", headers=admin_headers).json()
    assert [r["employee"]["full_name"] for r in done["items"]] == ["Asha Rao"] and done["items"][0]["acknowledged_at"]

    assert client.get("/api/v1/policies", headers=me).status_code == 403  # HR list is HR-only
    assert client.post(f"/api/v1/policies/{policy['id']}/archive", headers=admin_headers).status_code == 204
    assert client.post(f"/api/v1/policies/{policy['id']}/archive", headers=admin_headers).status_code == 409
    assert [p["title"] for p in client.get("/api/v1/me/policies", headers=me).json()] == ["Holiday list"]
    assert client.get(f"/api/v1/me/policies/{policy['id']}/download", headers=me).status_code == 404
    assert client.get(f"/api/v1/policies/{policy['id']}/download", headers=admin_headers).status_code == 200  # HR keeps access
