"""Routing evaluation for the HR assistant (rules path, no LLM).

Run with a report:  python -m pytest tests/agent_eval -s -q -p no:cacheprovider
Each case in cases.py names the specialist that should answer and the first tool it should call (or None).
"""

import uuid
from collections import Counter
from datetime import datetime, timezone

import pytest

from app.api.v1 import interview_workflow
from app.core.database import get_database
from app.models import APPLICATIONS, USERS
from app.services import attendance as attendance_service
from app.services.agent import supervisor
from helpers import signup_employee
from agent_eval_cases import CASES

ROUTING_TARGET = 0.95
TOOL_TARGET = 0.90


class _Calendar:
    host_calendar_id = "host@example.com"

    def list_events(self, *_args):
        return []

    def is_available(self, *_args, **_kwargs):
        return True, None

    def create_event(self, **event):  # never reached: plans book nothing until HR confirms
        raise AssertionError("the evaluation must not book interviews")


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    # Wednesday 2 December 2026, 09:30 IST.
    monkeypatch.setattr(attendance_service, "_now", lambda: datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(interview_workflow, "GoogleCalendar", _Calendar)


def _employee(client, headers, email, name, **extra):
    response = client.post("/api/v1/employees", headers=headers,
                           json={"full_name": name, "email": email, "date_of_joining": "2025-06-01", **extra})
    assert response.status_code == 201, response.text
    return response.json()


def _job(client, headers, title):
    response = client.post("/api/v1/recruitment/jobs", headers=headers, json={"title": title, "description": f"{title} role."})
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    assert client.post(f"/api/v1/recruitment/jobs/{job_id}/publish", headers=headers).status_code == 200
    return job_id


def _application(client, title, email, name):
    import base64
    resume = base64.b64encode(f"{name}\n{email}\nPython SQL".encode()).decode()
    response = client.post("/api/v1/recruitment/google-forms/applications", headers={"X-Integration-Key": "test-integration-secret"},
                           json={"name": name, "email": email, "job_title": title, "resume_filename": "resume.txt",
                                 "resume_content_type": "text/plain", "resume_base64": resume})
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture
def company(client, admin_headers):
    db = next(client.app.dependency_overrides[get_database]())
    mira = _employee(client, admin_headers, "mira@example.com", "Mira Shah")
    _employee(client, admin_headers, "asha@example.com", "Asha Rao", manager_id=mira["id"])
    for email in ("mira@example.com", "asha@example.com"):
        assert signup_employee(client, email, "employee-password-123").status_code == 201
    workflow = _job(client, admin_headers, "Workflow Engineer")
    _job(client, admin_headers, "Data Analyst")
    rounds = [{"round_id": f"technical-{n}", "name": f"Technical Interview {n}", "order": n, "duration_minutes": 60,
               "interview_type": "technical", "required_interviewers": ["interviewer@example.com"],
               **({"prerequisite_round_ids": ["technical-1"]} if n == 2 else {})} for n in (1, 2)]
    assert client.put(f"/api/v1/interviews/jobs/{workflow}/rounds", headers=admin_headers, json={"rounds": rounds}).status_code == 200
    pallavi = _application(client, "Workflow Engineer", "pallavi@example.com", "Pallavi Ranamale")
    _application(client, "Workflow Engineer", "ravi@example.com", "Ravi Kumar")
    _application(client, "Data Analyst", "neha@example.com", "Neha Singh")
    users = {
        "employee": db[USERS].find_one({"email": "asha@example.com"}),
        "manager": db[USERS].find_one({"email": "mira@example.com"}),
        "recruiter": db[USERS].find_one({"email": "recruiter@example.com"}),
        "admin": db[USERS].find_one({"email": "admin@example.com"}),
        "hr_manager": {"_id": "hr-manager-id", "email": "hrm@example.com", "role": "hr_manager"},
    }
    db[USERS].insert_one(dict(users["hr_manager"]))
    assert db[APPLICATIONS].count_documents({}) == 3
    return db, users, {"app": pallavi, "leave": str(uuid.uuid4())}


def test_routing_accuracy(company):
    db, users, values = company
    routed = tooled = 0
    misses = []
    by_role = Counter()
    by_role_ok = Counter()
    for role, template, specialist, tool in CASES:
        message = template.format(**values)
        result = supervisor.chat(db, users[role], message)
        first = result["tool_calls"][0]["name"] if result["tool_calls"] else None
        route_ok = result["specialist"] == specialist
        tool_ok = first == tool
        routed += route_ok
        tooled += tool_ok
        by_role[role] += 1
        by_role_ok[role] += route_ok and tool_ok
        if not (route_ok and tool_ok):
            misses.append(f"  [{role}] {message!r}: got {result['specialist']}/{first}, expected {specialist}/{tool}")

    total = len(CASES)
    print(f"\nHR assistant routing evaluation: {total} cases (rules path)")
    print(f"  specialist routing: {routed}/{total} = {routed / total:.1%} (target {ROUTING_TARGET:.0%})")
    print(f"  first tool:         {tooled}/{total} = {tooled / total:.1%} (target {TOOL_TARGET:.0%})")
    for role in by_role:
        print(f"  {role:<9} {by_role_ok[role]}/{by_role[role]} fully correct")
    if misses:
        print("Misses:")
        print("\n".join(misses))
    assert routed / total >= ROUTING_TARGET
    assert tooled / total >= TOOL_TARGET
