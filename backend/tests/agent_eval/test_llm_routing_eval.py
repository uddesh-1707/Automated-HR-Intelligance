"""Live evaluation of the supervisor's model routing (opt-in: it calls the configured LLM and costs tokens).

    RUN_LLM_ROUTING_EVAL=1 ./.venv/Scripts/python.exe -m pytest tests/agent_eval/test_llm_routing_eval.py -s -p no:cacheprovider

It runs ``supervisor.choose_domain`` (the same decision the chat makes) with the real model on:
- a sample of the rules evaluation set (``LLM_EVAL_LIMIT``, default 60; 0 = all), one message per text;
- ``CONTEXT_CASES``: follow-ups that only the conversation explains (the keyword rules can't answer these);
- ``SPLIT_CASES``: messages asking for separate things (several specialists) and ones that need help from other areas
  but stay one task (the specialist asks the others itself).
``test_llm_agents_work_together`` then runs two whole replies with the model: a split request and a consultation.
Skipped without the flag or without a configured LLM. Fails below 90% on any part.
"""

import os
import time

import pytest

from app.services.agent import supervisor
from app.services.agent.specialists import DOMAIN_SPECIALIST
from app.services.llm import LLMProviderError, get_llm_client
from agent_eval_cases import CASES
from test_routing_eval import company, fixed_clock  # noqa: F401 (fixtures)

LIVE_CLIENT = None
if os.environ.get("RUN_LLM_ROUTING_EVAL") == "1":
    try:  # read before the test fixtures blank the LLM settings
        LIVE_CLIENT = get_llm_client()
    except Exception:  # noqa: BLE001 - not configured: the test is skipped
        LIVE_CLIENT = None

pytestmark = pytest.mark.skipif(LIVE_CLIENT is None, reason="set RUN_LLM_ROUTING_EVAL=1 with an LLM configured in .env")
TARGET = 0.90

APPLICANTS = [{"role": "user", "content": "show all applicants for QA Lead with their match"},
              {"role": "assistant", "content": "QA Lead applicants: Ravi Kumar (Screening, 85.5%), Pallavi Ranamale (Needs review, 32.3%)."}]
TEAM_LEAVE = [{"role": "user", "content": "show my team's pending leave"},
              {"role": "assistant", "content": "Asha Rao asked for CL on 14 Dec, waiting for you. Say approve or reject."}]

# (role, history, message, expected specialist)
CONTEXT_CASES = [
    ("admin", APPLICANTS, "reject prathmesh Santosh Bavge", "recruitment"),
    ("admin", APPLICANTS, "reject him", "recruitment"),
    ("admin", APPLICANTS, "but you earlier rejected it", "recruitment"),
    ("admin", APPLICANTS, "move the second one forward", "recruitment"),
    ("recruiter", APPLICANTS, "send her a rejection", "recruitment"),
    ("hr_manager", APPLICANTS, "decline the lower one", "recruitment"),
    ("admin", APPLICANTS, "ok and how many leaves do I have left?", "time"),
    ("manager", TEAM_LEAVE, "reject it, we have a release that week", "time"),
    ("manager", TEAM_LEAVE, "approve", "time"),
    ("manager", TEAM_LEAVE, "who else is off that week?", "time"),
    ("employee", [], "I can't come in tomorrow, I'm not feeling well", "time"),
    ("employee", [], "when will I get my salary slip", "payroll"),
    ("employee", [], "my passport is about to expire, what do I do", "documents"),
    ("admin", [], "who does Arjun report to", "people"),
    ("employee", [], "thanks, that's all", "general"),
]


# (role, message, expected specialists in order)
SPLIT_CASES = [
    ("admin", "reject Ravi Kumar and tell me who is on leave today", ["recruitment", "time"]),
    ("hr_manager", "show the pending leave queue, and list open jobs", ["time", "recruitment"]),
    ("employee", "check me in and show my last payslip", ["time", "payroll"]),
    ("employee", "how many CL do I have? also any documents expiring?", ["time", "documents"]),
    ("admin", "schedule Ravi's interview with someone from engineering who isn't on leave next week", ["recruitment"]),
    ("admin", "find interviewers from the Engineering department for the Workflow Engineer job", ["recruitment"]),
    ("employee", "apply sick leave tomorrow", ["time"]),
    ("recruiter", "list open jobs and show screening results for Workflow Engineer", ["recruitment"]),
]


def _plan(db, user, message):
    for attempt in range(4):
        try:
            tasks, _ = supervisor.choose_tasks(db, user, message, None, [], LIVE_CLIENT)
            return [DOMAIN_SPECIALIST.get(domain, "general") for domain, _ in tasks]
        except LLMProviderError:
            time.sleep(5 * 2 ** attempt)
    return ["error"]


def _choose(db, user, message, history):
    for attempt in range(4):  # free tiers rate-limit: back off and try again
        try:
            domain, _ = supervisor.choose_domain(db, user, message, None, history, LIVE_CLIENT)
            return DOMAIN_SPECIALIST.get(domain, "general")
        except LLMProviderError:
            time.sleep(5 * 2 ** attempt)
    return "error"


def test_llm_routing_accuracy(company):  # noqa: F811
    db, users, values = company
    limit = int(os.environ.get("LLM_EVAL_LIMIT", "60"))
    unique, seen = [], set()
    for role, template, specialist, _tool in CASES:
        if template not in seen:
            seen.add(template)
            unique.append((role, template.format(**values), specialist))
    sample = unique if limit <= 0 else unique[:: max(1, len(unique) // limit)][:limit]

    def score(rows):
        ok, misses = 0, []
        for role, history, message, expected in rows:
            got = _choose(db, users[role], message, history)
            ok += got == expected
            if got != expected:
                misses.append(f"  [{role}] {message!r}: got {got}, expected {expected}")
        return ok, misses

    set_ok, set_misses = score([(role, [], message, expected) for role, message, expected in sample])
    ctx_ok, ctx_misses = score(CONTEXT_CASES)
    split_ok, split_misses = 0, []
    for role, message, expected in SPLIT_CASES:
        got = _plan(db, users[role], message)
        split_ok += got == expected
        if got != expected:
            split_misses.append(f"  [{role}] {message!r}: got {got}, expected {expected}")
    print(f"\nLLM routing evaluation ({getattr(LIVE_CLIENT, 'model', '?')})")
    print(f"  evaluation set sample: {set_ok}/{len(sample)} = {set_ok / len(sample):.1%}")
    print(f"  conversation follow-ups: {ctx_ok}/{len(CONTEXT_CASES)} = {ctx_ok / len(CONTEXT_CASES):.1%}")
    print(f"  split or not: {split_ok}/{len(SPLIT_CASES)} = {split_ok / len(SPLIT_CASES):.1%}")
    if set_misses or ctx_misses or split_misses:
        print("Misses:\n" + "\n".join(set_misses + ctx_misses + split_misses))
    assert set_ok / len(sample) >= TARGET and ctx_ok / len(CONTEXT_CASES) >= TARGET
    assert split_ok / len(SPLIT_CASES) >= TARGET


def test_llm_agents_work_together(company, client, admin_headers, monkeypatch):  # noqa: F811
    """Two whole replies with the real model: one message split across specialists, and one consultation."""
    from app.api.v1 import interview_workflow
    from app.core.config import settings
    db, users, _values = company
    monkeypatch.setattr(interview_workflow, "GoogleCalendar", lambda: _FreeCalendar())
    engineering = client.post("/api/v1/employees/departments", json={"name": "Engineering"}, headers=admin_headers).json()
    for name, email in (("Dev Patel", "dev@example.com"), ("Rina Shah", "rina@example.com")):
        created = client.post("/api/v1/employees", headers=admin_headers, json={
            "full_name": name, "email": email, "date_of_joining": "2025-06-01", "department_id": engineering["id"]})
        assert created.status_code == 201, created.text
    rina = db["employees"].find_one({"email": "rina@example.com"})
    week = [f"2026-12-{day:02d}" for day in range(3, 32)]  # "next week" by the fixed clock or the real date: Rina is away
    db["leave_requests"].insert_one({"_id": "rina-leave", "employee_id": rina["_id"], "status": "approved",
                                     "start_date": week[0], "end_date": week[-1], "covered": [{"date": d, "portion": 1.0} for d in week]})
    monkeypatch.setattr(settings, "agent_llm_routing", True)
    monkeypatch.setattr(supervisor, "get_llm_client", lambda: LIVE_CLIENT)
    split = supervisor.chat(db, users["admin"], "reject Ravi Kumar and tell me who is on leave today")
    print(f"\nsplit: {split['specialists']} actions={[a['tool'] for a in split['actions']]}\n{split['reply']}")
    together = supervisor.chat(db, users["admin"], "schedule Ravi Kumar's interview for Workflow Engineer with someone "
                                                   "from Engineering who isn't on leave next week")
    print(f"\nconsult: {together['specialist']} consulted={together['consulted']} "
          f"tools={[c['name'] for c in together['tool_calls']]}\n{together['reply']}")
    assert split["specialists"] == ["recruitment", "time"]
    assert [a["tool"] for a in split["actions"]] == ["set_application_stage"]
    plans = list(db["interview_plans"].find({}, {"round.required_interviewers": 1}))
    print(f"plan interviewers: {[p['round']['required_interviewers'] for p in plans]}")
    assert together["specialist"] == "recruitment" and together["consulted"]
    assert plans and plans[-1]["round"]["required_interviewers"] == ["dev@example.com"]  # Engineering, not on leave


class _FreeCalendar:
    host_calendar_id = "host@example.com"

    def list_events(self, *_args):
        return []

    def is_available(self, *_args, **_kwargs):
        return True, None


def test_llm_publishes_the_job_drafted_earlier(company, client, admin_headers, monkeypatch):  # noqa: F811
    """The user's chat: a draft saved through its card, then "publish it with 60% matching criteria"."""
    from app.core.config import settings
    from app.models import AGENT_ACTIONS
    db, users, _values = company
    monkeypatch.setattr(settings, "agent_llm_routing", True)
    monkeypatch.setattr(supervisor, "get_llm_client", lambda: None)  # the draft turn runs on the rules path
    first = supervisor.chat(db, users["admin"], "create a job for DevOps Engineer with description: Run our cloud platform.")
    draft = next(a for a in first["actions"] if a["tool"] == "create_job_draft")
    db[AGENT_ACTIONS].update_one({"_id": draft["id"]}, {"$set": {"awaiting": None, "status": "executed"}})
    created = client.post("/api/v1/recruitment/jobs", headers=admin_headers,
                          json={"title": "DevOps Engineer", "description": "Run our cloud platform."})
    assert created.status_code == 201, created.text
    monkeypatch.setattr(supervisor, "get_llm_client", lambda: LIVE_CLIENT)
    reply = supervisor.chat(db, users["admin"], "publish it with 60% matching criteria", first["conversation_id"])
    print(f"\npublish: {[a['tool'] for a in reply['actions']]} {[a['summary'] for a in reply['actions']]}\n{reply['reply']}")
    assert [a["tool"] for a in reply["actions"]] == ["publish_job"]
    assert "60% match" in reply["actions"][0]["summary"]


def test_llm_drafts_and_publishes_in_one_message(company, monkeypatch):  # noqa: F811
    """The user's chat ("where is confirm option?"): the model answered with its own questions and no card."""
    from app.core.config import settings
    db, users, _values = company
    monkeypatch.setattr(settings, "agent_llm_routing", True)
    monkeypatch.setattr(supervisor, "get_llm_client", lambda: LIVE_CLIENT)
    reply = supervisor.chat(db, users["admin"], "create a job post for DevOps Engineer, publish it with 60% matching criteria")
    print(f"\ndraft+publish: {[(a['tool'], a['args']) for a in reply['actions']]}\n{reply['reply']}")
    assert [a["tool"] for a in reply["actions"]] == ["create_job_draft"]
    args = reply["actions"][0]["args"]
    assert args.get("publish") is True and args.get("auto_screen_min_match") == 60


def test_llm_sets_up_rounds_when_a_job_has_none(company, monkeypatch):  # noqa: F811
    """Scheduling a job with no rounds: the model proposes the rounds card (to schedule after Accept)."""
    from app.core.config import settings
    db, users, _values = company
    monkeypatch.setattr(settings, "agent_llm_routing", True)
    monkeypatch.setattr(supervisor, "get_llm_client", lambda: LIVE_CLIENT)
    reply = supervisor.chat(db, users["admin"], "schedule interviews for the Data Analyst candidates next week")
    print(f"\nrounds: {[(a['tool'], a['summary']) for a in reply['actions']]} consulted={reply['consulted']}\n{reply['reply']}")
    assert reply["mode"] == "llm", "the model did not answer (rate limited?): the rules fallback does not count"
    assert [a["tool"] for a in reply["actions"]] == ["set_interview_rounds"]
    assert reply["actions"][0]["args"]["schedule_after"] is True


def test_llm_records_an_interview_outcome(company, monkeypatch):  # noqa: F811
    from datetime import datetime, timedelta, timezone
    from app.core.config import settings
    from app.models import APPLICATIONS, INTERVIEWS
    db, users, values = company
    application = db[APPLICATIONS].find_one({"_id": values["app"]})
    db[INTERVIEWS].insert_one({
        "_id": "live-interview", "application_id": application["_id"], "candidate_id": application["candidate_id"],
        "job_id": application["job_id"], "round_id": "technical-1", "round_name": "Technical Interview 1",
        "starts_at": datetime.now(timezone.utc) - timedelta(hours=4), "duration_minutes": 60, "timezone": "UTC",
        "interview_type": "technical", "interviewers": ["Interviewer"], "interviewer_emails": ["interviewer@example.com"],
        "status": "scheduled", "outcome": "pending_evaluation", "evaluation_notes": ""})
    monkeypatch.setattr(settings, "agent_llm_routing", True)
    monkeypatch.setattr(supervisor, "get_llm_client", lambda: LIVE_CLIENT)
    reply = supervisor.chat(db, users["admin"], "Pallavi cleared her first technical interview, strong on system design")
    print(f"\noutcome: {[(a['tool'], a['summary']) for a in reply['actions']]}\n{reply['reply']}")
    assert reply["mode"] == "llm", "the model did not answer (rate limited?): the rules fallback does not count"
    assert [a["tool"] for a in reply["actions"]] == ["record_interview_outcome"]
    assert "as passed" in reply["actions"][0]["summary"]
