"""Automatic screening: match %, recommendation, AI summary and interview questions, HR's auto-screen rule, bulk accept,
re-screening after the job changes, and the HR assistant's screening tools."""
import base64
import json

import pytest

from app.core.database import get_database
from app.models import APPLICATIONS, AUDIT_LOGS
from app.services import screening, shortlisting
from app.services.llm import LLMResponse
from helpers import signup_employee

API = "/api/v1/recruitment"
STRONG = "Asha Rao\nasha@example.com\nSkills: Python, SQL, Excel, Power BI\nExperience\nData analyst at Acme: SQL reports and Excel models."
WEAK = "Ravi Kumar\nravi@example.com\nSkills: Photoshop, Illustrator\nExperience\nGraphic designer."


@pytest.fixture
def recruiter_headers(client):
    response = client.post("/api/v1/auth/login", json={"email": "recruiter@example.com", "password": "test-password-123"})
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def employee_headers(client, admin_headers):
    response = client.post("/api/v1/employees", headers=admin_headers,
                           json={"full_name": "Meera Iyer", "email": "meera@example.com", "date_of_joining": "2025-06-01"})
    assert response.status_code == 201
    return {"Authorization": f"Bearer {signup_employee(client, 'meera@example.com', 'employee-password-123').json()['access_token']}"}


def _db(client):
    return next(client.app.dependency_overrides[get_database]())


def _job(client, headers, title="Data Analyst", **extra):
    body = {"title": title, "description": "Analyse sales data and build reports.", "required_skills": ["Python", "SQL", "Excel"],
            **extra}
    response = client.post(f"{API}/jobs", headers=headers, json=body)
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    assert client.post(f"{API}/jobs/{job_id}/publish", headers=headers).status_code == 200
    return job_id


def _apply(client, title, name, email, text):
    response = client.post(f"{API}/google-forms/applications", headers={"X-Integration-Key": "test-integration-secret"},
                           json={"name": name, "email": email, "job_title": title, "resume_filename": "resume.txt",
                                 "resume_content_type": "text/plain", "resume_base64": base64.b64encode(text.encode()).decode()})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _get(client, headers, application_id):
    response = client.get(f"{API}/applications/{application_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_every_new_application_gets_a_match_a_recommendation_and_interview_questions(client, admin_headers):
    _job(client, admin_headers)
    strong = _get(client, admin_headers, _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG))["screening"]
    weak = _get(client, admin_headers, _apply(client, "Data Analyst", "Ravi Kumar", "ravi@example.com", WEAK))["screening"]
    assert strong["recommendation"] == "shortlist" and strong["match"] > weak["match"]
    assert weak["recommendation"] == "review"  # never "not a fit" from wording alone (no AI check ran)
    # Without an AI model the summary and questions come from the evidence, and say which skills are missing.
    assert strong["source"] == "rules" and "3 of 3 required skills" in strong["summary"]
    assert "Not shown: Python, SQL, Excel" in weak["summary"]
    assert any("Excel" in question for question in weak["interview_questions"])
    assert weak["gaps"] and not weak["stale"] and strong["auto_screened_at"] is None


def test_the_jobs_rule_moves_strong_matches_to_screening_once_and_never_rejects(client, admin_headers):
    db = _db(client)
    job_id = _job(client, admin_headers)
    waiting = _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG)
    assert _get(client, admin_headers, waiting)["stage"] == "needs_review"  # the rule is off by default
    # Turning the rule on applies it to strong matches already waiting.
    updated = client.patch(f"{API}/jobs/{job_id}", headers=admin_headers, json={"auto_screen": True, "auto_screen_min_match": 60})
    assert updated.status_code == 200 and updated.json()["auto_screen"] is True and updated.json()["auto_screen_min_match"] == 60
    moved = _get(client, admin_headers, waiting)
    assert moved["stage"] == "screening" and moved["pipeline_status"].startswith("Moved to screening automatically")
    assert moved["screening"]["auto_screened_at"]
    # New applications: strong ones move, weak ones wait for HR. Nobody is rejected.
    strong = _apply(client, "Data Analyst", "Neha Singh", "neha@example.com", STRONG.replace("Asha Rao", "Neha Singh"))
    weak = _apply(client, "Data Analyst", "Ravi Kumar", "ravi@example.com", WEAK)
    assert _get(client, admin_headers, strong)["stage"] == "screening"
    assert _get(client, admin_headers, weak)["stage"] == "needs_review"
    assert db[AUDIT_LOGS].count_documents({"event": "application_auto_screened"}) == 2
    # HR moves one back: screening it again does not move it a second time.
    db[APPLICATIONS].update_one({"_id": strong}, {"$set": {"stage": "needs_review"}})
    assert client.post(f"{API}/applications/{strong}/screen", headers=admin_headers).json()["stage"] == "needs_review"
    # The minimum is checked: 50-100.
    assert client.patch(f"{API}/jobs/{job_id}", headers=admin_headers, json={"auto_screen_min_match": 30}).status_code == 422


def test_ranked_list_and_accepting_recommendations_in_bulk(client, admin_headers, recruiter_headers):
    db = _db(client)
    job_id = _job(client, admin_headers)
    strong = _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG)
    weak = _apply(client, "Data Analyst", "Ravi Kumar", "ravi@example.com", WEAK)
    misfit = _apply(client, "Data Analyst", "Kiran Patil", "kiran@example.com", WEAK.replace("Ravi Kumar", "Kiran Patil"))
    # An AI-checked assessment can say "not a fit" (simulated: no model in tests).
    db[APPLICATIONS].update_one({"_id": misfit}, {"$set": {"assessment.eligibility": "not_eligible", "assessment.overall": 5.0,
                                                           "screening_match": 5.0, "screening_recommendation": "not_a_fit"}})
    ranked = client.get(f"{API}/jobs/{job_id}/screening", headers=recruiter_headers).json()
    assert [row["application_id"] for row in ranked["items"]][0] == strong  # best match first
    assert ranked["counts"] == {"shortlist": 1, "review": 1, "not_a_fit": 1, "pending": 0}
    assert ranked["waiting_to_accept"] == {"shortlist": 1, "not_a_fit": 1} and ranked["auto_screen"] is False

    result = client.post(f"{API}/jobs/{job_id}/screening/accept", headers=recruiter_headers,
                         json={"application_ids": [strong, weak, misfit, "no-such-id"]}).json()
    assert result["moved_to_screening"] == 1 and result["rejected"] == 1 and result["skipped"] == 2  # "review" is HR's call
    assert _get(client, admin_headers, strong)["stage"] == "screening"
    assert _get(client, admin_headers, misfit)["stage"] == "rejected"
    assert _get(client, admin_headers, weak)["stage"] == "needs_review"
    assert db[AUDIT_LOGS].count_documents({"event": "screening_recommendation_accepted", "user_id": "recruiter-id"}) == 2
    # Accepting again changes nothing; another job's applications are never touched.
    again = client.post(f"{API}/jobs/{job_id}/screening/accept", headers=admin_headers, json={"application_ids": [strong]}).json()
    assert again["moved_to_screening"] == 0 and again["skipped"] == 1
    other = _job(client, admin_headers, "Backend Engineer")
    assert client.post(f"{API}/jobs/{other}/screening/accept", headers=admin_headers,
                       json={"application_ids": [weak]}).json()["skipped"] == 1
    assert client.get(f"{API}/jobs/missing/screening", headers=admin_headers).status_code == 404


def test_employees_cannot_see_or_accept_screening(client, admin_headers, employee_headers):
    job_id = _job(client, admin_headers)
    assert client.get(f"{API}/jobs/{job_id}/screening", headers=employee_headers).status_code == 403
    assert client.post(f"{API}/jobs/{job_id}/screening/accept", headers=employee_headers,
                       json={"application_ids": ["x"]}).status_code == 403


def test_changing_the_job_criteria_screens_open_applications_again(client, admin_headers):
    db = _db(client)
    job_id = _job(client, admin_headers)
    application = _apply(client, "Data Analyst", "Ravi Kumar", "ravi@example.com", WEAK)
    before = _get(client, admin_headers, application)["screening"]["match"]
    # A change that isn't a criterion (deadline wording, the rule) leaves screening as it is.
    client.patch(f"{API}/jobs/{job_id}", headers=admin_headers, json={"auto_screen": True, "auto_screen_min_match": 50})
    assert db[APPLICATIONS].find_one({"_id": application}).get("screening_stale") is None
    client.patch(f"{API}/jobs/{job_id}", headers=admin_headers, json={"required_skills": ["Photoshop", "Illustrator"]})
    assert _get(client, admin_headers, application)["screening"]["stale"] is True
    assert screening.rescreen_stale(db) == 1  # the background job
    after = _get(client, admin_headers, application)
    assert after["screening"]["stale"] is False and after["screening"]["match"] > before
    # The job's rule applies to the new result as well.
    assert after["stage"] == "screening"


def test_applications_from_before_screening_get_their_summary_in_the_background(client, admin_headers):
    db = _db(client)
    _job(client, admin_headers)
    older = _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG)
    assessed = db[APPLICATIONS].find_one({"_id": older})["assessment"]["assessed_at"]
    db[APPLICATIONS].update_one({"_id": older}, {"$unset": {"screening": "", "screening_match": "", "screening_recommendation": ""}})
    # The list still shows its match and recommendation (from the assessment) before the job runs.
    assert _get(client, admin_headers, older)["screening"]["summary"] is None
    assert screening.rescreen_stale(db) == 1
    result = db[APPLICATIONS].find_one({"_id": older})
    assert result["screening"]["summary"] and result["screening_recommendation"] == "shortlist"
    assert result["assessment"]["assessed_at"] == assessed  # the assessment itself was kept, not redone
    assert screening.rescreen_stale(db) == 0  # nothing left to do


class InsightsLLM:
    """Answers the screening prompt with insights; the evidence check's own LLM call gets an empty answer."""
    model = "fake"

    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def chat(self, messages, tools=None):
        if messages[0]["content"] == screening.SYSTEM_PROMPT:
            self.prompts.append(messages)
            return LLMResponse(content=self.reply, tool_calls=[])
        return LLMResponse(content="{}", tool_calls=[])


INSIGHTS = {
    "summary": "A data analyst whose resume shows SQL reporting and Excel modelling, close to what this role needs.",
    "strengths": ["SQL reports at Acme", "Excel models"], "gaps": ["No Python project shown"],
    "experience_note": "Works as a data analyst at Acme.",
    "interview_questions": ["Which Python libraries have you used for analysis?", "See https://example.com"],
}


@pytest.mark.parametrize("reply", [json.dumps(INSIGHTS), "not json", json.dumps({"summary": "short"})])
def test_ai_insights_are_validated_and_fall_back_to_the_evidence(client, admin_headers, monkeypatch, reply):
    fake = InsightsLLM(reply)
    monkeypatch.setattr(shortlisting, "default_services", lambda: (None, fake))
    _job(client, admin_headers)
    result = _get(client, admin_headers, _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG))["screening"]
    if reply == json.dumps(INSIGHTS):
        assert result["source"] == "ai" and result["summary"] == INSIGHTS["summary"]
        assert result["experience_note"] == "Works as a data analyst at Acme."
        assert result["interview_questions"] == ["Which Python libraries have you used for analysis?"]  # links dropped
        # The model got the resume with contact details removed, as data.
        sent = json.loads(fake.prompts[0][1]["content"])
        assert "asha@example.com" not in sent["resume"] and sent["job"]["title"] == "Data Analyst"
    else:
        assert result["source"] == "rules" and result["summary"].endswith("required skills.")
    # The match and the recommendation never come from these insights.
    assert result["recommendation"] == "shortlist"


def test_the_assistant_lists_the_screening_and_proposes_accepting_it(client, admin_headers):
    db = _db(client)
    job_id = _job(client, admin_headers)
    strong = _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG)
    _apply(client, "Data Analyst", "Ravi Kumar", "ravi@example.com", WEAK)

    def chat(message):
        response = client.post("/api/v1/agent/chat", headers=admin_headers, json={"message": message})
        assert response.status_code == 200, response.text
        return response.json()

    reply = chat("who should I shortlist for Data Analyst?")
    assert reply["specialist"] == "recruitment" and [t["name"] for t in reply["tool_calls"]] == ["screening_results"]
    assert "1 to shortlist, 1 to review" in reply["reply"] and "Asha Rao: " in reply["reply"]
    assert "accept the recommendations for Data Analyst" in reply["reply"]

    proposal = chat("accept the recommendations for Data Analyst")["actions"][0]
    assert proposal["tool"] == "accept_screening" and "move 1 to Screening (Asha Rao" in proposal["summary"]
    assert db[APPLICATIONS].find_one({"_id": strong})["stage"] == "needs_review"  # nothing changes before Confirm
    confirmed = client.post(f"/api/v1/agent/actions/{proposal['id']}/confirm", headers=admin_headers)
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "executed"
    assert db[APPLICATIONS].find_one({"_id": strong})["stage"] == "screening"
    # Nothing left to accept: said plainly, no proposal.
    again = chat("accept the recommendations for Data Analyst")
    assert not again["actions"] and "No applications" in again["reply"]
    assert client.get(f"{API}/jobs/{job_id}/screening", headers=admin_headers).json()["waiting_to_accept"]["shortlist"] == 0


def test_with_the_ai_a_question_reads_the_screening_instead_of_ranking_again(client, admin_headers, monkeypatch):
    from app.services.agent import supervisor
    from app.services.llm import ToolCall

    _job(client, admin_headers)
    _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG)

    class ScriptedLLM:
        """Found in a smoke test: the model answered "who should I shortlist?" by proposing to rank again."""
        model = "fake"

        def __init__(self):
            self.script = [
                LLMResponse(content="", tool_calls=[ToolCall(id="1", name="shortlist_candidates", arguments=json.dumps({"job": "Data Analyst"}))]),
                LLMResponse(content="", tool_calls=[ToolCall(id="2", name="screening_results", arguments=json.dumps({"job": "Data Analyst"}))]),
                LLMResponse(content="Asha Rao is the one to shortlist.", tool_calls=[]),
            ]
            self.tool_messages = []

        def chat(self, messages, tools=None):
            self.tool_messages = [m["content"] for m in messages if m.get("role") == "tool"]
            return self.script.pop(0)

    fake = ScriptedLLM()
    monkeypatch.setattr(supervisor, "get_llm_client", lambda: fake)
    reply = client.post("/api/v1/agent/chat", headers=admin_headers, json={"message": "who should I shortlist for Data Analyst?"}).json()
    assert reply["mode"] == "llm" and not reply["actions"]  # no proposal to rank again
    assert "That's a question" in fake.tool_messages[0]
    assert [t["name"] for t in reply["tool_calls"]][-1] == "screening_results"


def test_the_assistant_rejects_only_when_hr_says_so(client, admin_headers):
    db = _db(client)
    _job(client, admin_headers)
    misfit = _apply(client, "Data Analyst", "Kiran Patil", "kiran@example.com", WEAK.replace("Ravi Kumar", "Kiran Patil"))
    db[APPLICATIONS].update_one({"_id": misfit}, {"$set": {"screening_recommendation": "not_a_fit", "screening_match": 5.0,
                                                           "assessment.eligibility": "not_eligible"}})
    reply = client.post("/api/v1/agent/chat", headers=admin_headers,
                        json={"message": "accept the recommendations for Data Analyst"}).json()
    assert not reply["actions"]  # only a not-a-fit waiting, and rejecting wasn't asked for
    reply = client.post("/api/v1/agent/chat", headers=admin_headers,
                        json={"message": "accept the recommendations for Data Analyst and reject the rest"}).json()
    assert "reject 1 (Kiran Patil" in reply["actions"][0]["summary"]


def test_a_recommendation_that_changed_after_hr_saw_it_is_not_applied(client, admin_headers):
    """Found in review: accepting from an old page or card applied whatever the recommendation had become."""
    db = _db(client)
    job_id = _job(client, admin_headers)
    strong = _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG)
    # HR saw "shortlist"; a re-screen meanwhile says "not a fit". Accepting must not reject on HR's behalf.
    db[APPLICATIONS].update_one({"_id": strong}, {"$set": {"screening_recommendation": "not_a_fit", "assessment.eligibility": "not_eligible"}})
    result = client.post(f"{API}/jobs/{job_id}/screening/accept", headers=admin_headers,
                         json={"application_ids": [strong], "expected": {strong: "shortlist"}}).json()
    assert result["rejected"] == 0 and result["skipped"] == 1
    assert _get(client, admin_headers, strong)["stage"] == "needs_review"

    # The same through the assistant: the card named a move to Screening, so confirming never rejects.
    db[APPLICATIONS].update_one({"_id": strong}, {"$set": {"screening_recommendation": "shortlist", "assessment.eligibility": "eligible"}})
    proposal = client.post("/api/v1/agent/chat", headers=admin_headers,
                           json={"message": "accept the recommendations for Data Analyst and reject the rest"}).json()["actions"][0]
    db[APPLICATIONS].update_one({"_id": strong}, {"$set": {"screening_recommendation": "not_a_fit", "assessment.eligibility": "not_eligible"}})
    assert client.post(f"/api/v1/agent/actions/{proposal['id']}/confirm", headers=admin_headers).status_code == 200
    assert db[APPLICATIONS].find_one({"_id": strong})["stage"] == "needs_review"


def test_re_screening_keeps_the_assessment_when_the_resume_file_is_gone(client, admin_headers):
    """Found in review: a missing file replaced a good assessment with a failed one."""
    import os

    db = _db(client)
    _job(client, admin_headers)
    application_id = _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG)
    before = _get(client, admin_headers, application_id)["screening"]
    os.remove(db[APPLICATIONS].find_one({"_id": application_id})["resume_path"])
    response = client.post(f"{API}/applications/{application_id}/screen", headers=admin_headers)
    assert response.status_code == 409 and "resume" in response.json()["detail"].lower()
    after = _get(client, admin_headers, application_id)["screening"]
    assert after["match"] == before["match"] and after["recommendation"] == "shortlist"


def test_an_application_whose_processing_failed_is_still_screened(client, admin_headers, monkeypatch):
    """Found in review: when background parsing failed the page said screening would happen, and it never did."""
    from app.services import application_processing

    def unreadable(filename, content):
        raise ValueError("The resume is unreadable or damaged.")

    monkeypatch.setattr(application_processing, "extract_text", unreadable)
    _job(client, admin_headers)
    application = _get(client, admin_headers, _apply(client, "Data Analyst", "Asha Rao", "asha@example.com", STRONG))
    assert application["processing_status"] == "failed" and application["processing_error"]
    assert application["screening"] and application["screening"]["recommendation"] in {"shortlist", "review"}


def test_rerunning_the_shortlist_is_still_allowed_when_hr_asks_with_a_question_mark():
    from app.services.agent.recruitment_tools import ShortlistArgs, guard_shortlist

    assert guard_shortlist(ShortlistArgs(job="Data Analyst"), "Can you re-run the shortlist for Data Analyst?") is None
    assert "question" in guard_shortlist(ShortlistArgs(job="Data Analyst"), "who should I shortlist for Data Analyst?")


def test_screening_in_a_leave_request_is_not_recruitment():
    from app.services.agent.supervisor import route

    hr = {"_id": "recruiter-id", "role": "recruiter"}
    assert route("apply sick leave tomorrow for my medical screening", hr) == "leave"
    assert route("screening results for Data Analyst", hr) == "recruitment"
