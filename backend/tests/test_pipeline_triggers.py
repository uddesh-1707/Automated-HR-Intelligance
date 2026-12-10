"""Pipeline triggers: each hiring event prepares the next step, and nothing is booked, sent or rejected without HR."""

from datetime import datetime, timedelta, timezone

import pytest

from app.api.v1 import interview_workflow
from app.core.database import get_database
from app.models import APPLICATIONS, INTERVIEW_PLANS, INTERVIEWS, NOTIFICATIONS, PIPELINE_TASKS, USERS
from app.services import pipeline_triggers
from test_interview_workflow import AvailableCalendar, configure_rounds, create_application, create_job, record_round_one


@pytest.fixture
def db(client):
    return next(client.app.dependency_overrides[get_database]())


@pytest.fixture
def hiring(client, admin_headers, monkeypatch):
    monkeypatch.setattr(interview_workflow, "GoogleCalendar", lambda: AvailableCalendar())
    job_id = create_job(client, admin_headers)
    configure_rounds(client, admin_headers, job_id)
    return {
        "job_id": job_id,
        "asha": create_application(client, job_id, "asha@example.com", "Asha Patil"),
        "ravi": create_application(client, job_id, "ravi@example.com", "Ravi Kumar"),
    }


def _admin_id(db):
    return db[USERS].find_one({"role": "admin"})["_id"]


def _notifications(db, type_):
    return list(db[NOTIFICATIONS].find({"type": type_}))


def _record_round_two(client, headers, application_id, outcome="passed"):
    response = client.post("/api/v1/interviews", headers=headers, json={
        "application_id": application_id, "starts_at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        "timezone": "UTC", "interview_type": "technical", "interviewers": ["Interviewer"],
        "interviewer_emails": ["interviewer@example.com"], "round_id": "technical-2",
        "round_name": "Technical Interview 2", "status": "completed", "outcome": outcome,
    })
    assert response.status_code == 201, response.text


def _reject(client, headers, application_id, name, email):
    response = client.patch(f"/api/v1/recruitment/applications/{application_id}", headers=headers,
                            json={"name": name, "email": email, "stage": "rejected"})
    assert response.status_code == 200, response.text


def test_passing_a_round_prepares_the_next_round_plan_and_books_nothing(client, admin_headers, hiring, db):
    record_round_one(client, admin_headers, hiring["asha"])

    plan = db[INTERVIEW_PLANS].find_one({"automatic": True})
    assert plan["status"] == "awaiting_confirmation" and plan["round"]["round_id"] == "technical-2"
    item = next(row for row in plan["items"] if row["application_id"] == hiring["asha"])
    assert item["status"] == "awaiting_confirmation" and item["starts_at"]
    assert db[INTERVIEWS].count_documents({"round_id": "technical-2"}) == 0  # proposed, not booked
    note = _notifications(db, "pipeline_next_round")
    assert len(note) == 1 and note[0]["user_id"] == _admin_id(db)
    assert note[0]["link"] == f"/interviews?plan={plan['_id']}" and "Asha Patil" in note[0]["title"]
    waiting = client.get("/api/v1/recruitment/pipeline/waiting", headers=admin_headers).json()
    assert [p["plan_id"] for p in waiting["plans"]] == [plan["_id"]]

    confirmed = client.post(f"/api/v1/interviews/scheduling-plans/{plan['_id']}/confirm", headers=admin_headers)
    assert confirmed.status_code == 200, confirmed.text
    assert db[INTERVIEWS].count_documents({"round_id": "technical-2", "status": "scheduled"}) == 1
    assert client.get("/api/v1/recruitment/pipeline/waiting", headers=admin_headers).json()["plans"] == []


def test_the_same_outcome_prepares_only_once(client, admin_headers, hiring, db):
    record_round_one(client, admin_headers, hiring["asha"])
    interview = db[INTERVIEWS].find_one({"application_id": hiring["asha"], "round_id": "technical-1"})
    pipeline_triggers.on_interview_outcome(db, interview)
    pipeline_triggers.on_interview_outcome(db, interview)
    assert db[PIPELINE_TASKS].count_documents({"kind": "next_round_plan"}) == 1
    assert db[INTERVIEW_PLANS].count_documents({"automatic": True}) == 1


def test_a_second_candidate_passing_refreshes_the_automatic_plan_with_both(client, admin_headers, hiring, db):
    record_round_one(client, admin_headers, hiring["asha"])
    record_round_one(client, admin_headers, hiring["ravi"])
    open_plans = list(db[INTERVIEW_PLANS].find({"status": "awaiting_confirmation"}))
    assert len(open_plans) == 1 and open_plans[0]["automatic"]
    proposed = {row["application_id"] for row in open_plans[0]["items"] if row["status"] == "awaiting_confirmation"}
    assert proposed == {hiring["asha"], hiring["ravi"]}


def test_an_open_plan_hr_prepared_is_never_replaced(client, admin_headers, hiring, db):
    record_round_one(client, admin_headers, hiring["asha"])
    db[INTERVIEW_PLANS].delete_many({})
    own = client.post("/api/v1/interviews/scheduling-plans", headers=admin_headers, json={
        "instruction": "Schedule Technical Interview 2 for Workflow Engineer", "job_id": hiring["job_id"],
        "round_id": "technical-2"})
    assert own.status_code == 201, own.text

    record_round_one(client, admin_headers, hiring["ravi"])
    assert db[INTERVIEW_PLANS].find_one({"_id": own.json()["plan_id"]})["status"] == "awaiting_confirmation"
    assert db[INTERVIEW_PLANS].count_documents({"automatic": True}) == 0
    note = [n for n in _notifications(db, "pipeline_next_round") if "Ravi Kumar" in n["title"]]
    assert note and "prepare it again" in note[0]["body"]


def test_passing_the_last_round_says_ready_for_an_offer_without_moving_the_stage(client, admin_headers, hiring, db):
    record_round_one(client, admin_headers, hiring["asha"])
    _record_round_two(client, admin_headers, hiring["asha"])
    note = _notifications(db, "pipeline_ready_for_offer")
    assert len(note) == 1 and note[0]["link"] == f"/recruitment/{hiring['asha']}"
    assert db[APPLICATIONS].find_one({"_id": hiring["asha"]})["stage"] != "offer"
    waiting = client.get("/api/v1/recruitment/pipeline/waiting", headers=admin_headers).json()
    assert [row["candidate_name"] for row in waiting["ready_for_offer"]] == ["Asha Patil"]


def test_failing_a_round_asks_hr_and_never_rejects(client, admin_headers, hiring, db):
    record_round_one(client, admin_headers, hiring["asha"], "failed")
    assert len(_notifications(db, "pipeline_not_selected")) == 1
    assert db[APPLICATIONS].find_one({"_id": hiring["asha"]})["stage"] != "rejected"
    assert db[INTERVIEW_PLANS].count_documents({}) == 0 and db["email_logs"].count_documents({}) == 0
    waiting = client.get("/api/v1/recruitment/pipeline/waiting", headers=admin_headers).json()
    assert [row["candidate_name"] for row in waiting["not_selected"]] == ["Asha Patil"]


def test_rejecting_prepares_a_rejection_email_that_waits_for_approval(client, admin_headers, hiring, db):
    _reject(client, admin_headers, hiring["asha"], "Asha Patil", "asha@example.com")
    draft = db["email_logs"].find_one({"application_id": hiring["asha"]})
    assert draft["email_type"] == "rejection" and draft["automatic"] is True
    assert draft["approval_status"] == "draft" and draft["delivery_status"] == "not_sent"
    assert len(_notifications(db, "pipeline_rejection_email")) == 1
    waiting = client.get("/api/v1/recruitment/pipeline/waiting", headers=admin_headers).json()
    assert [(row["candidate_name"], row["email_type"]) for row in waiting["email_drafts"]] == [("Asha Patil", "rejection")]
    # Saving the candidate again while still rejected (notes, details) does not prepare a second draft.
    _reject(client, admin_headers, hiring["asha"], "Asha Patil", "asha@example.com")
    assert db["email_logs"].count_documents({"application_id": hiring["asha"]}) == 1


def test_rejecting_through_the_assistant_also_prepares_the_email(client, admin_headers, hiring, db):
    from app.services import agent_tools

    application, problem = agent_tools.check_stage_change(db, hiring["ravi"], "rejected")
    assert problem is None
    agent_tools.apply_stage_change(db, {"_id": _admin_id(db)}, application, "rejected")
    assert db["email_logs"].find_one({"application_id": hiring["ravi"], "email_type": "rejection", "automatic": True})


def test_a_failing_trigger_never_breaks_the_action_and_is_recorded(client, admin_headers, hiring, db, monkeypatch):
    def broken(_db, _task):
        raise RuntimeError("calendar exploded")

    monkeypatch.setitem(pipeline_triggers.HANDLERS, "next_round_plan", broken)
    record_round_one(client, admin_headers, hiring["asha"])  # asserts 201 itself
    task = db[PIPELINE_TASKS].find_one({"kind": "next_round_plan"})
    assert task["status"] == "failed" and "calendar exploded" in task["error"]


def test_recovery_runs_tasks_a_restart_left_queued(client, hiring, db, monkeypatch):
    monkeypatch.setattr(pipeline_triggers, "_submit", lambda _db, _task_id: None)  # the worker never got it
    db[APPLICATIONS].update_one({"_id": hiring["asha"]}, {"$set": {"stage": "rejected"}})
    pipeline_triggers.on_stage_changed(db, hiring["asha"], "screening", "rejected", None)
    task = db[PIPELINE_TASKS].find_one({"kind": "rejection_email"})
    assert task["status"] == "queued"
    later = datetime.now(timezone.utc) + timedelta(minutes=2)
    assert pipeline_triggers.recover(db, later)["restarted"] == 1
    assert db[PIPELINE_TASKS].find_one({"_id": task["_id"]})["status"] == "done"
    assert db["email_logs"].count_documents({"application_id": hiring["asha"]}) == 1


def test_only_hr_sees_what_is_waiting(client, admin_headers, hiring):
    from helpers import signup_employee

    client.post("/api/v1/employees", headers=admin_headers,
                json={"full_name": "Meera Iyer", "email": "meera@example.com", "date_of_joining": "2025-06-01"})
    employee = signup_employee(client, "meera@example.com", "employee-password-123").json()["access_token"]
    response = client.get("/api/v1/recruitment/pipeline/waiting", headers={"Authorization": f"Bearer {employee}"})
    assert response.status_code == 403
