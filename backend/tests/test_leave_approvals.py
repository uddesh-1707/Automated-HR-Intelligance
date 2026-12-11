"""Leave approval workflow: reporting manager first, skip-level and HR levels per leave type, skipped levels,
escalation, delegation, HR manager overrides (audited: who, when, why), and admin-only HR manager role assignment."""

from datetime import datetime, timedelta, timezone

import pytest

from app.models import AUDIT_LOGS, LEAVE_DELEGATIONS, LEAVE_REQUESTS, NOTIFICATIONS, USERS
from app.security import hash_password
from app.services import leave as leave_service
from tests.helpers import signup_employee

PASSWORD = "employee-password-123"
ME = "/api/v1/me/leave"
HR = "/api/v1/leave"


@pytest.fixture
def db(client):
    from app.core.database import get_database

    return next(client.app.dependency_overrides[get_database]())


def _employee(client, admin_headers, email, name, **extra):
    response = client.post("/api/v1/employees", json={"full_name": name, "email": email, "date_of_joining": "2025-06-01", **extra},
                           headers=admin_headers)
    assert response.status_code == 201, response.text
    return response.json()


def _account(client, email):
    response = signup_employee(client, email, PASSWORD)
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _login(client, email, password="test-password-123"):
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def recruiter_headers(client):
    return _login(client, "recruiter@example.com")


@pytest.fixture
def hr_manager(client, db):
    db[USERS].insert_one({"_id": "hr-manager-id", "email": "hrm@example.com", "password_hash": hash_password("test-password-123"),
                          "role": "hr_manager"})
    return _login(client, "hrm@example.com")


@pytest.fixture
def org(client, admin_headers):
    """Vikram (director) manages Ravi (team lead), who manages Asha. Meera is Ravi's peer. Everyone has an account."""
    vikram = _employee(client, admin_headers, "vikram@example.com", "Vikram Shah")
    ravi = _employee(client, admin_headers, "ravi@example.com", "Ravi Kumar", manager_id=vikram["id"])
    asha = _employee(client, admin_headers, "asha@example.com", "Asha Rao", manager_id=ravi["id"])
    meera = _employee(client, admin_headers, "meera@example.com", "Meera Iyer", manager_id=vikram["id"])
    return {
        "ids": {"vikram": vikram["id"], "ravi": ravi["id"], "asha": asha["id"], "meera": meera["id"]},
        "vikram": _account(client, "vikram@example.com"), "ravi": _account(client, "ravi@example.com"),
        "asha": _account(client, "asha@example.com"), "meera": _account(client, "meera@example.com"),
    }


def _types(client, headers):
    return {t["code"]: t for t in client.get(f"{ME}/types", headers=headers).json()}


def _apply(client, headers, day="2026-12-14", code="CL"):
    response = client.post(f"{ME}/requests", json={"leave_type_id": _types(client, headers)[code]["id"], "start_date": day,
                                                    "end_date": day, "half_day": None, "reason": "Family function"}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _decide(client, headers, request_id, decision="approve", note=None, hr=False):
    path = f"{HR}/requests/{request_id}/decision" if hr else f"{ME}/team-requests/{request_id}/decision"
    return client.post(path, json={"decision": decision, "note": note}, headers=headers)


def _set_chain(client, admin_headers, headers, code, chain):
    type_id = _types(client, headers)[code]["id"]
    response = client.patch(f"{HR}/types/{type_id}", json={"approval_chain": chain}, headers=admin_headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_reporting_manager_approves_by_default_not_hr(client, admin_headers, org, db):
    request = _apply(client, org["asha"])
    assert [step["kind"] for step in request["approval"]] == ["manager"]
    assert request["waiting_for"] == "Ravi Kumar (reporting manager)" and request["approval"][0]["status"] == "pending"
    ravi_user = db[USERS].find_one({"email": "ravi@example.com"})
    assert db[NOTIFICATIONS].count_documents({"user_id": ravi_user["_id"], "type": "leave_requested"}) == 1
    assert db[NOTIFICATIONS].count_documents({"user_id": "admin-id", "type": "leave_requested"}) == 0  # HR is not bothered

    queue = client.get(f"{ME}/team-requests", headers=org["ravi"]).json()
    assert [item["id"] for item in queue["items"]] == [request["id"]] and queue["items"][0]["decide_as"] == "approver"
    # The skip-level manager is not an approver for this type: nothing waits for Vikram.
    assert client.get(f"{ME}/team-requests", headers=org["vikram"]).json()["total"] == 0
    assert _decide(client, org["vikram"], request["id"]).status_code == 404  # not involved: not told it exists

    approved = _decide(client, org["ravi"], request["id"])
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert approved.json()["approval"][0]["decided_by"] == "ravi@example.com" and approved.json()["overridden"] is False


def test_two_level_chain_goes_to_the_skip_level_manager_then_finishes(client, admin_headers, org, db):
    _set_chain(client, admin_headers, org["asha"], "EL", ["manager", "skip_manager"])
    request = _apply(client, org["asha"], code="EL")
    first = _decide(client, org["ravi"], request["id"]).json()
    assert first["status"] == "pending" and first["waiting_for"] == "Vikram Shah (skip-level manager)"
    assert [s["status"] for s in first["approval"]] == ["approved", "pending"]
    vikram_user = db[USERS].find_one({"email": "vikram@example.com"})
    assert db[NOTIFICATIONS].count_documents({"user_id": vikram_user["_id"], "type": "leave_requested"}) == 1
    assert db[AUDIT_LOGS].count_documents({"event": "leave_level_approved", "leave_request_id": request["id"]}) == 1
    assert _decide(client, org["ravi"], request["id"]).status_code == 403  # Ravi's level is done
    done = _decide(client, org["vikram"], request["id"]).json()
    assert done["status"] == "approved" and done["waiting_for"] is None


def test_levels_nobody_can_act_on_are_skipped_and_hr_takes_over(client, admin_headers, org, hr_manager):
    # Vikram has no manager (like a VP): his request goes to HR, with the reason shown.
    request = _apply(client, org["vikram"])
    assert request["approval"][0]["status"] == "skipped" and request["approval"][0]["skip_reason"] == "no one at this level"
    assert request["approval"][1]["kind"] == "hr" and request["approval"][1]["fallback"] is True
    assert request["waiting_for"] == "HR (an HR manager or administrator)"
    hr_queue = client.get(f"{HR}/requests", params={"waiting_for_hr": True}, headers=hr_manager).json()
    assert [item["id"] for item in hr_queue["items"]] == [request["id"]] and hr_queue["items"][0]["decide_as"] == "hr"
    decided = _decide(client, hr_manager, request["id"], hr=True)  # deciding at the HR level is not an override
    assert decided.status_code == 200 and decided.json()["status"] == "approved" and decided.json()["overridden"] is False

    # Ravi's skip-level manager would be Vikram's manager, who doesn't exist: that level is skipped and the request
    # finishes once Vikram approves (an approval is never sent on to HR just because a later level was empty).
    _set_chain(client, admin_headers, org["ravi"], "SL", ["manager", "skip_manager"])
    ravi_request = _apply(client, org["ravi"], code="SL")
    assert [s["status"] for s in ravi_request["approval"]] == ["pending", "waiting"]
    finished = _decide(client, org["vikram"], ravi_request["id"]).json()
    assert finished["status"] == "approved" and finished["approval"][1]["status"] == "skipped"


def test_hr_override_needs_a_reason_and_is_audited(client, org, hr_manager, db):
    request = _apply(client, org["asha"])
    listed = {i["id"]: i for i in client.get(f"{HR}/requests", headers=hr_manager).json()["items"]}
    assert listed[request["id"]]["decide_as"] == "override"
    missing = _decide(client, hr_manager, request["id"], hr=True)
    assert missing.status_code == 422 and "reason" in missing.json()["detail"] and "Ravi Kumar" in missing.json()["detail"]
    decided = _decide(client, hr_manager, request["id"], "reject", "Year-end freeze agreed with the director", hr=True)
    assert decided.status_code == 200 and decided.json()["status"] == "rejected" and decided.json()["overridden"] is True
    assert decided.json()["approval"][0]["override"] is True
    audit = db[AUDIT_LOGS].find_one({"event": "leave_overridden", "leave_request_id": request["id"]})
    assert audit["user_id"] == "hr-manager-id" and audit["actor_email"] == "hrm@example.com" and audit["actor_role"] == "hr_manager"
    assert audit["reason"] == "Year-end freeze agreed with the director" and audit["created_at"]
    assert audit["bypassed_approver_employee_id"] == org["ids"]["ravi"]
    ravi_user = db[USERS].find_one({"email": "ravi@example.com"})
    assert db[NOTIFICATIONS].count_documents({"user_id": ravi_user["_id"], "type": "leave_overridden"}) == 1


def test_hr_manager_can_overturn_a_rejection_with_a_reason(client, org, hr_manager, recruiter_headers, db):
    request = _apply(client, org["asha"])
    assert _decide(client, org["ravi"], request["id"], "reject", "Release week").status_code == 200
    listed = {i["id"]: i for i in client.get(f"{HR}/requests", headers=hr_manager).json()["items"]}
    assert listed[request["id"]]["can_override"] is True
    assert _decide(client, hr_manager, request["id"], hr=True).status_code == 422  # reason needed
    assert _decide(client, org["ravi"], request["id"]).status_code == 409  # managers can't reopen it
    assert _decide(client, recruiter_headers, request["id"], "approve", "Please", hr=True).status_code == 403
    overturned = _decide(client, hr_manager, request["id"], "approve", "Dispute: leave was planned in October", hr=True)
    assert overturned.status_code == 200 and overturned.json()["status"] == "approved" and overturned.json()["overridden"] is True
    stored = db[LEAVE_REQUESTS].find_one({"_id": request["id"]})
    assert stored["previous_decision"]["status"] == "rejected" and stored["previous_decision"]["note"] == "Release week"
    assert db[AUDIT_LOGS].find_one({"event": "leave_overridden", "leave_request_id": request["id"], "decision": "approve"})


def test_unanswered_levels_escalate_and_hr_never_does(client, org, hr_manager, db):
    request = _apply(client, org["asha"])
    assert db[LEAVE_REQUESTS].find_one({"_id": request["id"]})["current_due_at"] is not None  # default 3 days
    assert leave_service.escalate_overdue(db) == 0  # not due yet
    db[LEAVE_REQUESTS].update_one({"_id": request["id"]}, {"$set": {"current_due_at": datetime.now(timezone.utc) - timedelta(minutes=1)}})
    assert leave_service.escalate_overdue(db) == 1
    view = client.get(f"{HR}/requests", headers=hr_manager).json()["items"][0]
    assert view["approval"][0]["status"] == "escalated" and view["waiting_for"] == "HR (an HR manager or administrator)"
    assert db[AUDIT_LOGS].find_one({"event": "leave_escalated", "leave_request_id": request["id"], "to_level": "hr"})
    assert _decide(client, org["ravi"], request["id"]).status_code == 403  # the manager's turn has passed
    assert leave_service.escalate_overdue(db) == 0  # HR is the last level: it waits for HR


def test_a_level_whose_approver_can_no_longer_sign_in_moves_on(client, admin_headers, org, db):
    request = _apply(client, org["asha"])
    db[USERS].update_one({"email": "ravi@example.com"}, {"$set": {"disabled": True}})
    assert leave_service.escalate_overdue(db) == 1  # straight away, without waiting for the escalation time
    stored = db[LEAVE_REQUESTS].find_one({"_id": request["id"]})
    assert stored["approval_steps"][0]["skip_reason"] == "no_account" and stored["current_level"] == "hr"


def test_escalation_time_is_an_admin_setting(client, admin_headers, org, hr_manager, db):
    assert client.get(f"{HR}/settings", headers=hr_manager).json() == {"escalation_days": 3}
    assert client.patch(f"{HR}/settings", json={"escalation_days": 0}, headers=hr_manager).status_code == 403
    assert client.patch(f"{HR}/settings", json={"escalation_days": 0}, headers=admin_headers).json() == {"escalation_days": 0}
    request = _apply(client, org["asha"])
    assert db[LEAVE_REQUESTS].find_one({"_id": request["id"]})["current_due_at"] is None  # 0 = never moves on


def test_delegation_lets_a_colleague_decide_on_the_managers_behalf(client, org, hr_manager, db):
    request = _apply(client, org["asha"])
    assert client.post(f"{ME}/delegations", json={"delegate_employee_id": org["ids"]["meera"], "start_date": "2026-12-01",
                                                   "end_date": "2026-12-31"}, headers=org["asha"]).status_code == 422  # no reports
    assert client.post(f"{ME}/delegations", json={"delegate_employee_id": org["ids"]["ravi"], "start_date": "2026-12-01",
                                                   "end_date": "2026-12-31"}, headers=org["ravi"]).status_code == 422  # yourself
    created = client.post(f"{ME}/delegations", json={"delegate_employee_id": org["ids"]["meera"], "start_date": "2026-12-01",
                                                      "end_date": "2026-12-31", "note": "On leave"}, headers=org["ravi"])
    assert created.status_code == 201 and created.json()["status"] == "active"
    overlap = client.post(f"{ME}/delegations", json={"delegate_employee_id": org["ids"]["vikram"], "start_date": "2026-12-20",
                                                      "end_date": "2027-01-05"}, headers=org["ravi"])
    assert overlap.status_code == 409

    queue = client.get(f"{ME}/team-requests", headers=org["meera"]).json()
    assert queue["items"][0]["id"] == request["id"] and queue["items"][0]["decide_as"] == "delegate"
    assert queue["items"][0]["on_behalf_of"] == "Ravi Kumar"
    decided = _decide(client, org["meera"], request["id"]).json()
    assert decided["status"] == "approved" and decided["approval"][0]["on_behalf_of"] == "Ravi Kumar"
    assert decided["approval"][0]["decided_by"] == "meera@example.com"

    # Only the delegator (or HR) can revoke it; HR sees every delegation.
    delegation_id = created.json()["id"]
    assert client.post(f"{ME}/delegations/{delegation_id}/revoke", headers=org["meera"]).status_code == 404
    assert [d["id"] for d in client.get(f"{HR}/delegations", headers=hr_manager).json()] == [delegation_id]
    assert client.post(f"{ME}/delegations/{delegation_id}/revoke", headers=org["ravi"]).json()["status"] == "revoked"
    later = _apply(client, org["asha"], day="2026-12-16")
    assert _decide(client, org["meera"], later["id"]).status_code == 404  # no longer handling Ravi's approvals


def test_requests_from_before_approval_chains_get_one(client, org, hr_manager, db):
    request = _apply(client, org["asha"])
    db[LEAVE_REQUESTS].update_one({"_id": request["id"]}, {"$unset": {"approval_steps": "", "current_step": "", "current_level": "",
                                                                       "current_approver_employee_id": "", "current_due_at": ""}})
    queue = client.get(f"{ME}/team-requests", headers=org["ravi"]).json()
    assert queue["total"] == 1 and queue["items"][0]["waiting_for"] == "Ravi Kumar (reporting manager)"
    assert db[LEAVE_REQUESTS].find_one({"_id": request["id"]})["current_approver_employee_id"] == org["ids"]["ravi"]


def test_approval_chains_are_validated_and_admin_only(client, admin_headers, org, hr_manager):
    type_id = _types(client, org["asha"])["CL"]["id"]
    for bad in ([], ["hr", "manager"], ["manager", "manager"], ["boss"]):
        assert client.patch(f"{HR}/types/{type_id}", json={"approval_chain": bad}, headers=admin_headers).status_code == 422, bad
    assert client.patch(f"{HR}/types/{type_id}", json={"approval_chain": None}, headers=admin_headers).status_code == 422
    assert client.patch(f"{HR}/types/{type_id}", json={"approval_chain": ["hr"]}, headers=hr_manager).status_code == 403
    updated = client.patch(f"{HR}/types/{type_id}", json={"approval_chain": ["manager", "hr"]}, headers=admin_headers).json()
    assert updated["approval_chain"] == ["manager", "hr"]
    request = _apply(client, org["asha"])
    after_manager = _decide(client, org["ravi"], request["id"]).json()
    assert after_manager["status"] == "pending" and after_manager["waiting_for"] == "HR (an HR manager or administrator)"
    assert _decide(client, hr_manager, request["id"], hr=True).json()["status"] == "approved"


def test_hr_managers_cancel_approved_leave_with_a_reason(client, org, hr_manager):
    request = _apply(client, org["asha"])
    _decide(client, org["ravi"], request["id"])
    assert client.post(f"{HR}/requests/{request['id']}/cancel", json={}, headers=hr_manager).status_code == 422
    cancelled = client.post(f"{HR}/requests/{request['id']}/cancel", json={"reason": "Booked twice"}, headers=hr_manager)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"


def test_only_admins_assign_or_revoke_the_hr_manager_role(client, admin_headers, hr_manager, recruiter_headers, db):
    invite = client.post("/api/v1/auth/invites", json={"email": "new.hrm@example.com", "role": "hr_manager"}, headers=admin_headers)
    assert invite.status_code == 201 and invite.json()["role"] == "hr_manager"
    assert client.post("/api/v1/auth/invites", json={"email": "x@example.com", "role": "hr_manager"}, headers=hr_manager).status_code == 403
    assert client.post("/api/v1/auth/invites", json={"email": "x@example.com", "role": "admin"}, headers=admin_headers).status_code == 422
    signup = client.post("/api/v1/auth/signup", json={"email": "new.hrm@example.com", "password": "a-long-password-123",
                                                       "invite_token": invite.json()["token"], "account_type": "hr"})
    assert signup.status_code == 201 and signup.json()["user"]["role"] == "hr_manager"

    for headers in (hr_manager, recruiter_headers):
        assert client.get("/api/v1/auth/hr-users", headers=headers).status_code == 403
        assert client.patch("/api/v1/auth/users/recruiter-id/role", json={"role": "hr_manager"}, headers=headers).status_code == 403
    listed = {u["email"]: u for u in client.get("/api/v1/auth/hr-users", headers=admin_headers).json()}
    assert listed["recruiter@example.com"]["role_label"] == "Recruiter" and listed["admin@example.com"]["role"] == "admin"

    assert client.patch("/api/v1/auth/users/admin-id/role", json={"role": "recruiter"}, headers=admin_headers).status_code == 409
    granted = client.patch("/api/v1/auth/users/recruiter-id/role", json={"role": "hr_manager", "reason": "Promoted"}, headers=admin_headers)
    assert granted.status_code == 200 and granted.json()["role"] == "hr_manager"
    ended = client.get(f"{HR}/requests", headers=recruiter_headers)  # old session ends: sign in again
    assert ended.status_code == 401 and "password" not in ended.json()["detail"].split("(")[0]  # not "password changed"
    assert "session has ended" in ended.json()["detail"]
    assert client.get(f"{HR}/requests", headers=_login(client, "recruiter@example.com")).status_code == 200
    audit = db[AUDIT_LOGS].find_one({"event": "hr_role_changed", "target_user_id": "recruiter-id"})
    assert audit["user_id"] == "admin-id" and audit["before"] == "recruiter" and audit["after"] == "hr_manager" and audit["reason"] == "Promoted"

    revoked = client.patch("/api/v1/auth/users/recruiter-id/role", json={"role": "recruiter"}, headers=admin_headers)
    assert revoked.json()["role"] == "recruiter"
    assert client.get(f"{HR}/requests", headers=_login(client, "recruiter@example.com")).status_code == 403


# --- Regression tests from the code review of the approval workflow -----------------------------------------------

def test_changing_the_escalation_time_applies_to_requests_already_waiting(client, admin_headers, org, db):
    request = _apply(client, org["asha"])
    assert db[LEAVE_REQUESTS].find_one({"_id": request["id"]})["current_due_at"] is not None  # default 3 days
    # The level has already waited 5 days. Escalation off means nothing moves, also for requests made before.
    five_days_ago = datetime.now(timezone.utc) - timedelta(days=5)
    db[LEAVE_REQUESTS].update_one({"_id": request["id"]}, {"$set": {"approval_steps.0.entered_at": five_days_ago}})
    assert client.patch(f"{HR}/settings", json={"escalation_days": 0}, headers=admin_headers).status_code == 200
    stored = db[LEAVE_REQUESTS].find_one({"_id": request["id"]})
    assert stored["current_due_at"] is None and stored["approval_steps"][0]["due_at"] is None
    assert leave_service.escalate_overdue(db) == 0
    # Turned back on at 3 days: it has waited longer than that, so it moves on at the next run.
    assert client.patch(f"{HR}/settings", json={"escalation_days": 3}, headers=admin_headers).status_code == 200
    assert db[LEAVE_REQUESTS].find_one({"_id": request["id"]})["current_due_at"] is not None
    assert leave_service.escalate_overdue(db) == 1
    assert db[AUDIT_LOGS].find_one({"event": "leave_settings_updated", "after": {"escalation_days": 3}})["rescheduled_requests"] == 1


def test_people_with_no_part_in_a_request_are_not_told_about_it(client, org, hr_manager, db):
    from fastapi import HTTPException

    request = _apply(client, org["asha"])
    meera = db[USERS].find_one({"email": "meera@example.com"})  # Ravi's peer: no part in Asha's leave
    pending = _decide(client, org["meera"], request["id"])
    assert pending.status_code == 404 and pending.json()["detail"] == "Leave request not found."  # not "waiting for Ravi"
    assert _decide(client, org["ravi"], request["id"]).json()["status"] == "approved"
    decided = _decide(client, org["meera"], request["id"])
    assert decided.status_code == 404 and "approved" not in decided.json()["detail"]
    with pytest.raises(HTTPException) as caught:  # the assistant's view of a request follows the same rule
        leave_service.request_view(db, request["id"], meera)
    assert caught.value.status_code == 404
    # The applicant, the approver and HR still see it.
    for email in ("asha@example.com", "ravi@example.com", "hrm@example.com"):
        assert leave_service.request_view(db, request["id"], db[USERS].find_one({"email": email})).status == "approved"


def test_managers_hand_approvals_only_to_colleagues_near_their_team(client, admin_headers, org, db):
    zoya = _employee(client, admin_headers, "zoya@example.com", "Zoya Khan")  # another part of the company
    _account(client, "zoya@example.com")
    offered = {c["id"] for c in client.get(f"{ME}/delegates", headers=org["ravi"]).json()}
    assert org["ids"]["meera"] in offered and zoya["id"] not in offered
    far = client.post(f"{ME}/delegations", json={"delegate_employee_id": zoya["id"], "start_date": "2026-12-11",
                                                  "end_date": "2026-12-31"}, headers=org["ravi"])
    assert far.status_code == 422 and "colleague" in far.json()["detail"]
    assert db[LEAVE_DELEGATIONS].count_documents({}) == 0
    near = client.post(f"{ME}/delegations", json={"delegate_employee_id": org["ids"]["meera"], "start_date": "2026-12-11",
                                                   "end_date": "2026-12-31"}, headers=org["ravi"])
    assert near.status_code == 201


def test_the_hr_queue_shows_the_soonest_leave_first(client, org, hr_manager):
    later = _apply(client, org["vikram"], day="2026-12-28")  # Vikram has no manager: both go to HR
    sooner = _apply(client, org["vikram"], day="2026-12-15")
    queue = client.get(f"{HR}/requests", params={"waiting_for_hr": True}, headers=hr_manager).json()
    assert [item["id"] for item in queue["items"]] == [sooner["id"], later["id"]]
