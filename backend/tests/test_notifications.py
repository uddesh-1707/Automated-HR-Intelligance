"""In-app notifications: the API, the WebSocket stream, and leave events that create them."""

from datetime import datetime, timezone

import pytest
from starlette.websockets import WebSocketDisconnect

from app.core.database import get_database
from app.models import LEAVE_REQUESTS, USERS
from app.services import attendance as attendance_service
from app.services import notifications
from app.services.notification_hub import NotificationHub
from helpers import signup_employee

PASSWORD = "employee-password-123"
ME = "/api/v1/me/leave"
HR = "/api/v1/leave"
API = "/api/v1/notifications"


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(attendance_service, "_now", lambda: datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc))


@pytest.fixture
def db(client):
    return next(client.app.dependency_overrides[get_database]())


def _login(client, email, password="test-password-123"):
    token = client.post("/api/v1/auth/login", json={"email": email, "password": password}).json()["access_token"]
    return token, {"Authorization": f"Bearer {token}"}


def _employee(client, admin_headers, email, name, **extra):
    response = client.post("/api/v1/employees", json={"full_name": name, "email": email, "date_of_joining": "2025-06-01", **extra}, headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def _account(client, email):
    response = signup_employee(client, email, PASSWORD)
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _apply(client, headers, start="2026-12-07"):
    types = {t["code"]: t for t in client.get(f"{ME}/types", headers=headers).json()}
    response = client.post(f"{ME}/requests", json={
        "leave_type_id": types["CL"]["id"], "start_date": start, "end_date": start, "half_day": None, "reason": "Family function",
    }, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _titles(client, headers):
    return [item["title"] for item in client.get(API, headers=headers).json()["items"]]


@pytest.fixture
def team(client, admin_headers):
    """Ravi manages Asha; both have accounts."""
    ravi = _employee(client, admin_headers, "ravi@example.com", "Ravi Kumar")
    asha = _employee(client, admin_headers, "asha@example.com", "Asha Rao", manager_id=ravi["id"])
    return {"ravi": _account(client, "ravi@example.com"), "asha": _account(client, "asha@example.com"), "asha_id": asha["id"]}


def test_notification_api_lists_counts_and_marks_read(client, admin_headers, db):
    admin = db[USERS].find_one({"email": "admin@example.com"})
    _token, recruiter = _login(client, "recruiter@example.com")
    assert notifications.notify(db, [admin["_id"], admin["_id"], None], "test", "First") == 1  # de-duplicated
    notifications.notify(db, [admin["_id"]], "test", "Second", "Body", "/leave")

    page = client.get(API, headers=admin_headers).json()
    assert page["unread"] == 2 and page["total"] == 2
    assert [item["title"] for item in page["items"]] == ["Second", "First"] or {i["title"] for i in page["items"]} == {"First", "Second"}
    assert client.get(f"{API}/unread-count", headers=admin_headers).json() == {"unread": 2}

    first = page["items"][0]
    assert client.post(f"{API}/{first['id']}/read", headers=recruiter).status_code == 404  # not theirs
    read = client.post(f"{API}/{first['id']}/read", headers=admin_headers)
    assert read.status_code == 200 and read.json()["read_at"]
    assert client.get(f"{API}/unread-count", headers=admin_headers).json() == {"unread": 1}
    assert client.get(API, params={"unread_only": True}, headers=admin_headers).json()["total"] == 1
    assert client.post(f"{API}/read-all", headers=admin_headers).json() == {"updated": 1}
    assert client.get(f"{API}/unread-count", headers=admin_headers).json() == {"unread": 0}
    assert client.get(API, headers=recruiter).json()["total"] == 0
    assert client.get(API).status_code == 401


def test_notify_never_raises(db, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("database down")

    monkeypatch.setattr(notifications, "new_id", broken)  # fails inside notify, after the arguments are checked
    assert notifications.notify(db, ["someone"], "test", "Title") == 0


def test_hub_publish_without_a_loop_does_nothing():
    NotificationHub().publish("user", {"type": "notification"})


def test_leave_application_notifies_the_manager_and_decisions_notify_the_employee(client, admin_headers, team):
    request = _apply(client, team["asha"])
    assert _titles(client, team["ravi"]) == ["Asha Rao applied for leave"]
    assert _titles(client, admin_headers) == []  # the manager handles it, so HR isn't notified
    assert _titles(client, team["asha"]) == []  # never told about your own action

    decided = client.post(f"/api/v1/me/leave/team-requests/{request['id']}/decision", json={"decision": "approve"}, headers=team["ravi"])
    assert decided.status_code == 200, decided.text
    assert _titles(client, team["asha"]) == ["Your leave was approved"]

    cancelled = client.post(f"{HR}/requests/{request['id']}/cancel", json={"reason": "Project deadline"}, headers=admin_headers)
    assert cancelled.status_code == 200, cancelled.text
    titles = _titles(client, team["asha"])
    assert titles[0] == "Your leave was cancelled"
    body = client.get(API, headers=team["asha"]).json()["items"][0]["body"]
    assert "Project deadline" in body


def test_without_a_manager_administrators_are_notified(client, admin_headers):
    _employee(client, admin_headers, "solo@example.com", "Solo Person")
    headers = _account(client, "solo@example.com")
    request = _apply(client, headers)
    _token, recruiter = _login(client, "recruiter@example.com")
    assert _titles(client, admin_headers) == ["Solo Person applied for leave"]
    assert _titles(client, recruiter) == []  # recruiters can't decide leave, so they aren't asked to
    rejected = client.post(f"{HR}/requests/{request['id']}/decision", json={"decision": "reject", "note": "Short staffed"}, headers=admin_headers)
    assert rejected.status_code == 200
    assert _titles(client, headers) == ["Your leave was rejected"]


def test_leave_still_works_when_notifications_fail(client, admin_headers, team, db, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("database down")

    monkeypatch.setattr(notifications, "new_id", broken)
    request = _apply(client, team["asha"])
    assert db[LEAVE_REQUESTS].find_one({"_id": request["id"]})["status"] == "pending"
    decided = client.post(f"{ME}/team-requests/{request['id']}/decision", json={"decision": "approve"}, headers=team["ravi"])
    assert decided.status_code == 200 and decided.json()["status"] == "approved"


def test_websocket_requires_a_valid_token_sent_as_the_first_message(client):
    with client.websocket_connect(f"{API}/stream") as socket:
        socket.send_json({"type": "auth", "token": "not-a-token"})
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
    assert closed.value.code == 1008


def test_websocket_refuses_other_sites(client):
    token, _headers = _login(client, "admin@example.com")
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"{API}/stream", headers={"origin": "https://evil.example"}) as socket:
            socket.send_json({"type": "auth", "token": token})
            socket.receive_json()


def test_websocket_pushes_new_notifications(client, db):
    token, _headers = _login(client, "admin@example.com")
    admin = db[USERS].find_one({"email": "admin@example.com"})
    with client.websocket_connect(f"{API}/stream") as socket:
        socket.send_json({"type": "auth", "token": token})
        assert socket.receive_json() == {"type": "ready"}
        notifications.notify(db, [admin["_id"]], "test", "Pushed", link="/leave")
        message = socket.receive_json()
    assert message["type"] == "notification" and message["notification"]["title"] == "Pushed"


def test_websocket_refuses_disabled_accounts(client, db):
    token, _headers = _login(client, "recruiter@example.com")
    db[USERS].update_one({"email": "recruiter@example.com"}, {"$set": {"disabled": True}})
    with client.websocket_connect(f"{API}/stream") as socket:
        socket.send_json({"type": "auth", "token": token})
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
    assert closed.value.code == 1008


def test_websocket_disconnects_an_account_disabled_mid_session(client, db, monkeypatch):
    from app.api.v1 import notifications as router

    monkeypatch.setattr(router, "RECHECK_SECONDS", 0.05)
    token, _headers = _login(client, "recruiter@example.com")
    with client.websocket_connect(f"{API}/stream") as socket:
        socket.send_json({"type": "auth", "token": token})
        assert socket.receive_json() == {"type": "ready"}
        db[USERS].update_one({"email": "recruiter@example.com"}, {"$set": {"disabled": True}})
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
    assert closed.value.code == 1008


def test_websocket_refuses_and_drops_sessions_from_before_a_password_reset(client, db, monkeypatch):
    from app.api.v1 import notifications as router

    monkeypatch.setattr(router, "RECHECK_SECONDS", 0.05)
    token, _headers = _login(client, "recruiter@example.com")
    with client.websocket_connect(f"{API}/stream") as socket:
        socket.send_json({"type": "auth", "token": token})
        assert socket.receive_json() == {"type": "ready"}
        db[USERS].update_one({"email": "recruiter@example.com"}, {"$inc": {"session_version": 1}})  # what a reset does
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
    assert closed.value.code == 1008
    with client.websocket_connect(f"{API}/stream") as socket:
        socket.send_json({"type": "auth", "token": token})
        with pytest.raises(WebSocketDisconnect) as refused:
            socket.receive_json()
    assert refused.value.code == 1008


def test_a_broken_notification_lookup_never_fails_a_decision(client, admin_headers, team, monkeypatch):
    from app.services import leave as leave_service

    request = _apply(client, team["asha"])

    def broken(*_args, **_kwargs):
        raise KeyError("days")

    monkeypatch.setattr(leave_service, "_describe", broken)
    decided = client.post(f"{ME}/team-requests/{request['id']}/decision", json={"decision": "approve"}, headers=team["ravi"])
    assert decided.status_code == 200 and decided.json()["status"] == "approved"
    # An HR override notifies the bypassed manager too; a broken body still never fails the decision.
    other = _apply(client, team["asha"], start="2026-12-15")
    overridden = client.post(f"{HR}/requests/{other['id']}/decision", json={"decision": "reject", "note": "Team offsite"},
                             headers=admin_headers)
    assert overridden.status_code == 200 and overridden.json()["overridden"] is True
