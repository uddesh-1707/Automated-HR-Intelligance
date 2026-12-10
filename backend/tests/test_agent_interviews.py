"""The HR assistant's interview steps: rounds (asking People and Time), scheduling, outcomes."""

import dataclasses
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.core.database import get_database
from app.models import AUDIT_LOGS, INTERVIEW_PLANS, INTERVIEWS, JOBS
from app.services.agent import interview_setup
from app.services.agent import supervisor
from app.services.agent.tools import TOOLS
from app.services.llm import LLMResponse, ToolCall
from test_interview_workflow import AvailableCalendar, configure_rounds, create_application, create_job

CHAT = "/api/v1/agent/chat"


@pytest.fixture(autouse=True)
def fresh_rate_limit():
    from app.api.v1 import agent as agent_api
    agent_api._recent.clear()
    yield
    agent_api._recent.clear()


@pytest.fixture
def db(client):
    return next(client.app.dependency_overrides[get_database]())


@pytest.fixture
def recruiter_headers(client):
    response = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def calendar(monkeypatch):
    from app.api.v1 import interview_workflow
    available = AvailableCalendar()
    monkeypatch.setattr(interview_workflow, "GoogleCalendar", lambda: available)
    return available


@pytest.fixture
def on_leave(monkeypatch):
    """Time's answer to "who is on leave": Kiran Rao next week (the real tool needs a whole leave workflow)."""
    def fake(db, user, args):
        return {"start_date": args.start_date.isoformat(), "end_date": args.end_date.isoformat(), "total": 1,
                "requests": [{"employee": "Kiran Rao", "start_date": "2026-12-14", "end_date": "2026-12-16"}]}
    monkeypatch.setitem(TOOLS, "on_leave_between", dataclasses.replace(TOOLS["on_leave_between"], handler=fake))


@pytest.fixture
def team(client, admin_headers):
    """Workflow Engineer (Engineering) with two applicants; Engineering has a lead (Kiran) and a developer (Meena)."""
    department = client.post("/api/v1/employees/departments", headers=admin_headers, json={"name": "Engineering"})
    assert department.status_code == 201, department.text
    for name, email, title in (("Kiran Rao", "kiran@example.com", "Engineering Lead"), ("Meena Iyer", "meena@example.com", "Developer")):
        response = client.post("/api/v1/employees", headers=admin_headers, json={
            "full_name": name, "email": email, "date_of_joining": "2025-06-01", "designation": title,
            "department_id": department.json()["id"]})
        assert response.status_code == 201, response.text
    job_id = create_job(client, admin_headers)
    assert client.patch(f"/api/v1/recruitment/jobs/{job_id}", headers=admin_headers, json={"department": "Engineering"}).status_code == 200
    ravi = create_application(client, job_id, "ravi@example.com", "Ravi Kumar")
    create_application(client, job_id, "pallavi@example.com", "Pallavi Ranamale")
    return {"job_id": job_id, "ravi": ravi}


def _chat(client, headers, message):
    response = client.post(CHAT, json={"message": message}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _confirm(client, headers, action):
    response = client.post(f"/api/v1/agent/actions/{action['id']}/confirm", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


# --- Rounds --------------------------------------------------------------------------------------

def test_recruitment_asks_people_and_time_before_proposing_rounds(client, admin_headers, team, on_leave, db):
    reply = _chat(client, admin_headers, "set up interview rounds for Workflow Engineer")
    assert reply["specialist"] == "recruitment" and [a["tool"] for a in reply["actions"]] == ["set_interview_rounds"]
    assert reply["consulted"] == ["people", "time"]  # Recruitment asked them, in code, on the rules path
    names = [call["name"] for call in reply["tool_calls"]]
    assert "on_leave_between" in names and "search_people" in names
    args = reply["actions"][0]["args"]
    rounds = args["rounds"]
    assert [r["name"] for r in rounds] == ["Technical round", "HR round"]
    assert rounds[0]["interviewers"] == ["meena@example.com"]  # the lead is on leave next week
    assert rounds[1]["interviewers"] == ["admin@example.com"] and rounds[1]["requires_hr"]
    assert "Kiran Rao (2026-12-14 to 2026-12-16)" in " ".join(args["notes"])
    assert {"rounds", "interviewers:0", "interviewers:1"} <= set(args["assumed"])
    assert reply["actions"][0]["editable"] and "Each round needs a pass in the one before it" in reply["actions"][0]["summary"]
    assert not db[JOBS].find_one({"_id": team["job_id"]}).get("interview_rounds")  # nothing before Accept

    result = _confirm(client, admin_headers, reply["actions"][0])
    assert result["status"] == "executed" and result["result"]["rounds"] == 2
    saved = db[JOBS].find_one({"_id": team["job_id"]})["interview_rounds"]
    assert [r["order"] for r in saved] == [1, 2] and saved[1]["prerequisite_round_ids"] == [saved[0]["round_id"]]
    assert db[AUDIT_LOGS].find_one({"event": "interview_rounds_configured", "job_id": team["job_id"]})


def test_rounds_hr_describes_and_people_hr_names(client, admin_headers, team, on_leave):
    reply = _chat(client, admin_headers,
                  "set up interviews for Workflow Engineer: a 45 minute coding round with Kiran, then an HR round")
    rounds = reply["actions"][0]["args"]["rounds"]
    assert [(r["name"], r["duration_minutes"], r["interviewers"]) for r in rounds] == [
        ("Coding round", 45, ["kiran@example.com"]), ("HR round", 30, ["admin@example.com"])]
    assert "Kiran Rao has approved leave" in " ".join(reply["actions"][0]["args"]["notes"])  # named, so kept, but HR is told
    unknown = _chat(client, admin_headers, "set up interviews for Workflow Engineer: a technical round with Zed")
    assert unknown["actions"] == [] and "No current employee called Zed" in unknown["reply"]


def test_a_recruiter_cannot_see_leave_so_only_people_is_asked(client, recruiter_headers, team):
    reply = _chat(client, recruiter_headers, "set up interview rounds for Workflow Engineer")
    assert reply["consulted"] == ["people"]
    assert "Leave wasn't checked" in " ".join(reply["actions"][0]["args"]["notes"])
    assert reply["actions"][0]["args"]["rounds"][0]["interviewers"] == ["kiran@example.com"]  # senior title first


def test_scheduling_a_job_without_rounds_sets_them_up_then_prepares_the_plan(client, admin_headers, team, on_leave, calendar, db):
    reply = _chat(client, admin_headers, "schedule interviews for the Workflow Engineer candidates next week")
    assert [a["tool"] for a in reply["actions"]] == ["set_interview_rounds"] and reply["plans"] == []
    assert reply["actions"][0]["args"]["schedule_after"] is True
    assert "no interview rounds yet" in reply["reply"] and "prepares the schedule" in reply["reply"]
    booked = db[INTERVIEWS].count_documents({})
    result = _confirm(client, admin_headers, reply["actions"][0])
    plan_id = result["result"]["plan_id"]
    plan = client.get(f"/api/v1/interviews/scheduling-plans/{plan_id}", headers=admin_headers).json()
    assert plan["round"]["name"] == "Technical round" and plan["counts"]["eligible"] == 2
    assert db[INTERVIEW_PLANS].count_documents({}) == 1
    assert db[INTERVIEWS].count_documents({}) == booked and calendar.events == []  # still nothing booked


def test_editing_the_rounds_card(client, admin_headers, team, on_leave, db):
    action = _chat(client, admin_headers, "set up interview rounds for Workflow Engineer")["actions"][0]
    rounds = action["args"]["rounds"]
    rounds[0]["interviewers"] = ["kiran@example.com"]
    edited = client.patch(f"/api/v1/agent/actions/{action['id']}", headers=admin_headers, json={"args": {"rounds": rounds}})
    assert edited.status_code == 200, edited.text
    assert "interviewers:0" not in edited.json()["args"]["assumed"] and "kiran@example.com" in edited.json()["summary"]
    other = client.patch(f"/api/v1/agent/actions/{action['id']}", headers=admin_headers, json={"args": {"job": "other"}})
    assert other.status_code == 422
    rounds[1]["interviewers"] = []
    client.patch(f"/api/v1/agent/actions/{action['id']}", headers=admin_headers, json={"args": {"rounds": rounds}})
    failed = client.post(f"/api/v1/agent/actions/{action['id']}/confirm", headers=admin_headers)
    assert failed.status_code == 422 and "HR round needs an interviewer" in failed.json()["detail"]


def test_rounds_and_outcomes_need_the_persons_own_words():
    rounds = interview_setup.RoundsArgs(job="Workflow Engineer")
    assert interview_setup.guard_rounds(rounds, "what about Workflow Engineer")
    assert interview_setup.guard_rounds(rounds.model_copy(update={"schedule_after": True}), "set up interview rounds for X")
    assert interview_setup.guard_rounds(rounds, "set up interview rounds for X") is None
    passed = interview_setup.InterviewResultArgs(candidate="Ravi", outcome="passed")
    assert interview_setup.guard_outcome(passed, "Ravi failed the technical round")
    assert interview_setup.guard_outcome(passed, "Ravi cleared the technical round") is None


def test_parse_rounds_reads_hrs_description():
    parsed = interview_setup.parse_rounds("set up interviews for QA Lead: phone screen 20 min, then a technical round with "
                                          "Asha and Ravi Kumar, then final round", "QA Lead")
    assert [(r["name"], r["duration_minutes"], r["interviewer_names"]) for r in parsed] == [
        ("Phone screen", 20, []), ("Technical round", 60, ["Asha", "Ravi Kumar"]), ("Final round", 45, [])]
    assert interview_setup.parse_rounds("set up interview rounds for DevOps Engineer", "DevOps Engineer") == []


# --- Outcomes ------------------------------------------------------------------------------------

def _interview(db, team, starts_at, round_id="technical-1", name="Technical Interview 1"):
    application = db["applications"].find_one({"_id": team["ravi"]})
    db[INTERVIEWS].insert_one({
        "_id": f"interview-{round_id}", "application_id": team["ravi"], "candidate_id": application["candidate_id"],
        "job_id": team["job_id"], "round_id": round_id, "round_name": name, "starts_at": starts_at, "duration_minutes": 60,
        "timezone": "UTC", "interview_type": "technical", "interviewers": ["Interviewer"],
        "interviewer_emails": ["interviewer@example.com"], "status": "scheduled", "outcome": "pending_evaluation",
        "evaluation_notes": ""})
    return f"interview-{round_id}"


def test_record_an_interview_outcome(client, admin_headers, team, db):
    configure_rounds(client, admin_headers, team["job_id"])
    interview_id = _interview(db, team, datetime.now(timezone.utc) - timedelta(hours=3))
    reply = _chat(client, admin_headers, "Ravi passed Technical Interview 1 because his Kubernetes answers were strong")
    assert reply["specialist"] == "recruitment" and [a["tool"] for a in reply["actions"]] == ["record_interview_outcome"]
    summary = reply["actions"][0]["summary"]
    assert "Ravi Kumar's Technical Interview 1" in summary and "as passed and mark the interview completed" in summary
    assert "scheduled for Technical Interview 2" in summary
    assert db[INTERVIEWS].find_one({"_id": interview_id})["status"] == "scheduled"  # nothing before Confirm
    _confirm(client, admin_headers, reply["actions"][0])
    saved = db[INTERVIEWS].find_one({"_id": interview_id})
    assert saved["status"] == "completed" and saved["outcome"] == "passed"
    assert saved["evaluation_notes"] == "his Kubernetes answers were strong"
    assert db[AUDIT_LOGS].find_one({"event": "interview_outcome_recorded", "interview_id": interview_id})


def test_an_interview_that_has_not_happened_gets_no_outcome(client, admin_headers, team, db):
    configure_rounds(client, admin_headers, team["job_id"])
    _interview(db, team, datetime.now(timezone.utc) + timedelta(days=2))
    reply = _chat(client, admin_headers, "Ravi failed Technical Interview 1")
    assert reply["actions"] == [] and "hasn't happened yet" in reply["reply"]


# --- With the AI model ---------------------------------------------------------------------------

class FakeLLM:
    model = "fake-model"

    def __init__(self, script):
        self.script = list(script)
        self.tool_messages: list[str] = []

    def chat(self, messages, tools=None):
        self.tool_messages += [m["content"] for m in messages if m.get("role") == "tool"]
        return self.script.pop(0)


def _call(name, **args):
    return LLMResponse(content="", tool_calls=[ToolCall(id=f"call-{name}", name=name, arguments=json.dumps(args))])


def test_with_the_model_the_rounds_card_still_asks_people_and_time(client, admin_headers, team, on_leave, monkeypatch):
    fake = FakeLLM([_call("prepare_interview_schedule", instruction="x"),
                    _call("set_interview_rounds", job="Workflow Engineer", schedule_after=True),
                    LLMResponse(content="Review the rounds card.", tool_calls=[])])
    monkeypatch.setattr(supervisor, "get_llm_client", lambda: fake)
    reply = _chat(client, admin_headers, "schedule interviews for Workflow Engineer next week")
    assert "Propose them with set_interview_rounds" in fake.tool_messages[0]  # the scheduling error says what to do
    assert [a["tool"] for a in reply["actions"]] == ["set_interview_rounds"]
    assert set(reply["consulted"]) == {"people", "time"}
    assert reply["actions"][0]["args"]["rounds"][0]["interviewers"] == ["meena@example.com"]


# --- Review findings (2026-12-10) ----------------------------------------------------------------

@pytest.mark.parametrize("message", [
    "Create a schedule for the technical round of Workflow Engineer next week",
    "Arrange interviews for the shortlisted Workflow Engineer candidates tomorrow",
])
def test_scheduling_a_job_that_has_rounds_never_offers_to_replace_them(client, admin_headers, team, calendar, message):
    configure_rounds(client, admin_headers, team["job_id"])
    reply = _chat(client, admin_headers, message)
    assert "set_interview_rounds" not in [a["tool"] for a in reply["actions"]]


def test_asking_who_passed_lists_outcomes_instead_of_recording_one(client, admin_headers, team, db):
    configure_rounds(client, admin_headers, team["job_id"])
    _interview(db, team, datetime.now(timezone.utc) - timedelta(hours=3))
    for message in ("show candidates who passed the technical round for Workflow Engineer", "list who failed the HR round"):
        reply = _chat(client, admin_headers, message)
        assert reply["actions"] == [] and "couldn't find an interview" not in reply["reply"], (message, reply["reply"])


def test_publish_words_about_other_areas_are_not_recruitment():
    admin = {"role": "admin"}
    assert supervisor.route("publish payslips for November", admin) == "payroll"
    assert supervisor.route("publish the holiday list for 2027", admin) == "leave"
    assert supervisor.route("publish the DevOps Engineer job", admin) == "recruitment"


def test_a_full_name_picks_one_candidate_among_shared_first_names(client, admin_headers, team, db):
    configure_rounds(client, admin_headers, team["job_id"])
    _interview(db, team, datetime.now(timezone.utc) - timedelta(hours=3))
    shah = create_application(client, team["job_id"], "ravi.shah@example.com", "Ravi Shah")
    application = db["applications"].find_one({"_id": shah})
    db[INTERVIEWS].insert_one({
        "_id": "interview-shah", "application_id": shah, "candidate_id": application["candidate_id"],
        "job_id": team["job_id"], "round_id": "technical-1", "round_name": "Technical Interview 1",
        "starts_at": datetime.now(timezone.utc) - timedelta(hours=2), "duration_minutes": 60, "timezone": "UTC",
        "interview_type": "technical", "interviewers": ["Interviewer"], "interviewer_emails": ["interviewer@example.com"],
        "status": "scheduled", "outcome": "pending_evaluation", "evaluation_notes": ""})
    assert interview_setup.find_interview(db, "Ravi Kumar passed Technical Interview 1")["application_id"] == team["ravi"]
    assert interview_setup.find_interview(db, "Ravi Shah passed Technical Interview 1")["application_id"] == shah
    with pytest.raises(Exception, match="Several candidates match"):
        interview_setup.find_interview(db, "Ravi passed Technical Interview 1")


def test_parse_rounds_joined_by_and_and_names_before_other_words():
    rounds = interview_setup.parse_rounds("set up interviews for Data Analyst: a technical round and an HR round", "Data Analyst")
    assert [r["name"] for r in rounds] == ["Technical round", "HR round"]
    rounds = interview_setup.parse_rounds("Set up a technical round with Ravi for Data Analyst next week", "Data Analyst")
    assert rounds[0]["interviewer_names"] == ["Ravi"]
    rounds = interview_setup.parse_rounds("a technical round with Asha and Ravi Kumar", "")
    assert rounds[0]["interviewer_names"] == ["Asha", "Ravi Kumar"]
