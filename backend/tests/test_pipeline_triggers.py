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
    # Milestone 2: the trigger also prepares an offer draft (no pay, nothing sent), so Asha is listed under offers.
    assert waiting["ready_for_offer"] == []
    assert [(row["candidate_name"], row["status"], row["automatic"]) for row in waiting["offers"]] == [("Asha Patil", "draft", True)]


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


# --- Decision summary (one view for deciding about a candidate) -----------------------------------

def _summary(client, headers, application_id):
    response = client.get(f"/api/v1/recruitment/applications/{application_id}/decision-summary", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_decision_summary_before_any_interview(client, admin_headers, hiring):
    summary = _summary(client, admin_headers, hiring["asha"])
    assert summary["candidate_name"] == "Asha Patil" and summary["job_title"] == "Workflow Engineer"
    assert [(r["name"], r["status"]) for r in summary["rounds"]] == [("Technical Interview 1", "not_scheduled"), ("Technical Interview 2", "not_scheduled")]
    assert summary["verdict"] == "not_started" and summary["rounds_passed"] == 0 and summary["rounds_total"] == 2


def test_decision_summary_brings_every_round_together(client, admin_headers, hiring, db):
    record_round_one(client, admin_headers, hiring["asha"])
    assert _summary(client, admin_headers, hiring["asha"])["verdict"] == "in_progress"
    _record_round_two(client, admin_headers, hiring["asha"])
    db[INTERVIEWS].update_one({"application_id": hiring["asha"], "round_id": "technical-2"}, {"$set": {
        "evaluation_rating": 4, "evaluation_notes": "Clear system design answers.", "evaluation_source": "interviewer_link",
        "evaluation_history": [{"interviewer_email": "interviewer@example.com", "outcome": "passed", "rating": 4,
                                "feedback": "Clear system design answers."}]}})
    summary = _summary(client, admin_headers, hiring["asha"])
    assert summary["verdict"] == "ready_for_offer" and summary["next_step"].startswith("Every round is passed")
    assert summary["rounds_passed"] == 2 and summary["average_rating"] == 4
    second = summary["rounds"][1]
    assert second["outcome"] == "passed" and second["feedback"] == "Clear system design answers."
    assert second["evaluation_source"] == "interviewer" and second["evaluations"][0]["rating"] == 4
    assert db[APPLICATIONS].find_one({"_id": hiring["asha"]})["stage"] != "offer"  # describing never moves the stage


def test_decision_summary_says_not_selected_and_needs_a_sign_in(client, admin_headers, hiring):
    record_round_one(client, admin_headers, hiring["ravi"], "failed")
    assert _summary(client, admin_headers, hiring["ravi"])["verdict"] == "not_selected"
    assert client.get("/api/v1/recruitment/applications/missing/decision-summary", headers=admin_headers).status_code == 404
    assert client.get(f"/api/v1/recruitment/applications/{hiring['ravi']}/decision-summary").status_code == 401


# --- Openings -----------------------------------------------------------------------------------

def _hire(client, headers, application_id, name, email):
    response = client.patch(f"/api/v1/recruitment/applications/{application_id}", headers=headers,
                            json={"name": name, "email": email, "stage": "hired"})
    assert response.status_code == 200, response.text


def test_filling_every_opening_asks_hr_to_close_the_job(client, admin_headers, hiring, db):
    client.patch(f"/api/v1/recruitment/jobs/{hiring['job_id']}", headers=admin_headers, json={"openings": 2})
    _hire(client, admin_headers, hiring["asha"], "Asha Patil", "asha@example.com")
    assert _notifications(db, "pipeline_job_filled") == []  # 1 of 2
    assert client.get("/api/v1/recruitment/pipeline/waiting", headers=admin_headers).json()["jobs_filled"] == []

    _hire(client, admin_headers, hiring["ravi"], "Ravi Kumar", "ravi@example.com")
    note = _notifications(db, "pipeline_job_filled")
    assert len(note) == 1 and "2 of 2 openings filled" in note[0]["body"]
    filled = client.get("/api/v1/recruitment/pipeline/waiting", headers=admin_headers).json()["jobs_filled"]
    assert filled == [{"job_id": hiring["job_id"], "job_title": "Workflow Engineer", "openings": 2, "hired": 2, "still_open": 0}]
    assert db["jobs"].find_one({"_id": hiring["job_id"]})["status"] == "published"  # closing stays HR's click

    assert client.post(f"/api/v1/recruitment/jobs/{hiring['job_id']}/close", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/recruitment/pipeline/waiting", headers=admin_headers).json()["jobs_filled"] == []


def test_one_opening_is_the_default_and_open_applications_are_mentioned(client, admin_headers, hiring, db):
    _hire(client, admin_headers, hiring["asha"], "Asha Patil", "asha@example.com")
    note = _notifications(db, "pipeline_job_filled")
    assert len(note) == 1 and "1 other application is still open" in note[0]["body"]


# --- Known issues fixed with milestone 1 ----------------------------------------------------------

def _review(client, headers, application_id, **fields):
    current = client.get(f"/api/v1/recruitment/applications/{application_id}", headers=headers).json()
    body = {"name": current["candidate"]["name"], "email": current["candidate"]["email"], "phone": current["candidate"]["phone"],
            "skills": current["candidate"]["skills"], "experience_years": current["candidate"]["experience_years"],
            "education": current["candidate"]["education"] or "", "stage": current["stage"], "hr_notes": ""}
    body.update(fields)
    response = client.patch(f"/api/v1/recruitment/applications/{application_id}", headers=headers, json=body)
    assert response.status_code == 200, response.text


def test_rematching_keeps_the_details_hr_corrected(client, admin_headers, hiring, db):
    from app.services.application_processing import _process_application

    _review(client, admin_headers, hiring["asha"])  # saving untouched marks nothing as HR's
    assert not db["candidates"].find_one({"email": "asha@example.com"}).get("hr_reviewed_fields")
    _review(client, admin_headers, hiring["asha"], skills=["Python", "Kubernetes"], experience_years=6)
    _process_application(db, hiring["asha"])  # re-parses the resume, which only says "Python"
    candidate = db["candidates"].find_one({"email": "asha@example.com"})
    assert candidate["skills"] == ["Python", "Kubernetes"] and candidate["experience_years"] == 6
    assert set(candidate["hr_reviewed_fields"]) == {"skills", "experience_years"}


def test_shortlist_rows_show_hired_and_rejected_candidates_as_closed(client, admin_headers, hiring, db):
    from app.services.shortlist_runs import shortlist_rows

    db[APPLICATIONS].update_many({"job_id": hiring["job_id"]}, {"$set": {"shortlist_status": "shortlisted"}})
    db[APPLICATIONS].update_one({"_id": hiring["asha"]}, {"$set": {"shortlist_rank": 1, "stage": "rejected"}})
    db[APPLICATIONS].update_one({"_id": hiring["ravi"]}, {"$set": {"shortlist_rank": 2}})
    rows = shortlist_rows(db, hiring["job_id"])
    assert [(row["candidate_name"], row["status"], row["rank"]) for row in rows] == [
        ("Ravi Kumar", "shortlisted", 2), ("Asha Patil", "rejected", None)]


def _ask(client, headers, message):
    response = client.post("/api/v1/agent/chat", headers=headers, json={"message": message})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_assistant_answers_whether_a_candidate_is_ready_for_an_offer(client, admin_headers, hiring):
    record_round_one(client, admin_headers, hiring["asha"])
    _record_round_two(client, admin_headers, hiring["asha"])
    reply = _ask(client, admin_headers, "is Asha ready for an offer?")
    assert reply["specialist"] == "recruitment" and reply["tool_calls"][0]["name"] == "candidate_decision"
    assert reply["actions"] == []  # a question never proposes a change
    assert "Asha Patil (Workflow Engineer) passed every round and is ready for an offer decision: 2 of 2 rounds passed" in reply["reply"]

    waiting = _ask(client, admin_headers, "where does Ravi stand")
    assert "Ravi Kumar (Workflow Engineer) hasn't been interviewed yet" in waiting["reply"]


def test_employees_cannot_ask_about_candidates(client, admin_headers, hiring):
    from helpers import signup_employee

    client.post("/api/v1/employees", headers=admin_headers,
                json={"full_name": "Meera Iyer", "email": "meera@example.com", "date_of_joining": "2025-06-01"})
    token = signup_employee(client, "meera@example.com", "employee-password-123").json()["access_token"]
    reply = _ask(client, {"Authorization": f"Bearer {token}"}, "where does Asha stand")
    assert reply["specialist"] != "recruitment" and all(c["name"] != "candidate_decision" for c in reply["tool_calls"])
    assert "Workflow Engineer" not in reply["reply"]
