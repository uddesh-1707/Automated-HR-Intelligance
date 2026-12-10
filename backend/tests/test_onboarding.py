"""Hire → employee → onboarding checklist (recruitment pipeline milestone 3)."""

from datetime import date, timedelta

import pytest

from app.models import APPLICATIONS, AUDIT_LOGS, EMPLOYEE_DOCUMENTS, EMPLOYEES, NOTIFICATIONS, OFFERS, ONBOARDINGS
from app.services import onboarding
from helpers import signup_employee
from test_offers import LINK, _approved, _post, _sent, application_id, db, job_id, mails, recruiter_headers  # noqa: F401

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
PASSWORD = "employee-password-123"


def _accepted(client, admin_headers, recruiter_headers, application_id, mails):
    sent, token = _sent(client, admin_headers, recruiter_headers, application_id, mails)
    answer = client.post("/api/v1/public/offers/respond", json={"token": token, "decision": "accept", "signed_name": "Asha Patil"})
    assert answer.status_code == 200, answer.text
    return sent["id"]


def _hire(client, headers, offer_id, status=201, **body):
    response = client.post(f"/api/v1/offers/{offer_id}/hire", headers=headers, json=body)
    assert response.status_code == status, response.text
    return response.json()


def _auth(response):
    assert response.status_code == 201, response.text
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def _employee(client, admin_headers, email, name, **fields):
    response = client.post("/api/v1/employees", headers=admin_headers,
                           json={"full_name": name, "email": email, "date_of_joining": date.today().isoformat(), **fields})
    assert response.status_code == 201, response.text
    return response.json()


def _start(client, headers, employee_id, **body):
    response = client.post("/api/v1/onboarding", headers=headers, json={"employee_id": employee_id, **body})
    assert response.status_code == 201, response.text
    return response.json()


def _task(checklist, *, owner=None, kind=None, document_type=None):
    return next(t for t in checklist["tasks"] if (owner is None or t["owner"] == owner) and (kind is None or t["kind"] == kind)
                and (document_type is None or t["document_type"] == document_type))


def test_confirming_a_hire_creates_the_employee_files_the_letter_and_starts_onboarding(
        client, admin_headers, recruiter_headers, application_id, db, mails):
    engineering = client.post("/api/v1/employees/departments", json={"name": "Engineering"}, headers=admin_headers).json()
    offer_id = _accepted(client, admin_headers, recruiter_headers, application_id, mails)
    waiting = client.get("/api/v1/recruitment/pipeline/waiting", headers=recruiter_headers).json()
    assert [o["status_text"] for o in waiting["offers"] if o["offer_id"] == offer_id] == ["Accepted: confirm the hire"]

    hired = _hire(client, recruiter_headers, offer_id, department_id=engineering["id"])
    assert hired["employee_code"].startswith("EMP-") and hired["onboarding_id"] and hired["document_id"]
    assert hired["warnings"] == [] and hired["invite"]["signup_url"]
    assert "annual_ctc" not in str(hired) and "1200000" not in str(hired)  # a recruiter confirmed it: no pay back

    employee = db[EMPLOYEES].find_one({"_id": hired["employee_id"]})
    assert employee["full_name"] == "Asha Patil" and employee["email"] == "asha@example.com"
    assert employee["designation"] == "Workflow Engineer" and employee["department_id"] == engineering["id"]
    assert employee["compensation"]["annual_ctc"] == 1_200_000  # the pay the administrator approved, not retyped
    assert employee["offer_id"] == offer_id and employee["application_id"] == application_id
    offer = db[OFFERS].find_one({"_id": offer_id})
    assert str(employee["date_of_joining"])[:10] == offer["joining_date"]
    as_recruiter = client.get(f"/api/v1/employees/{hired['employee_id']}", headers=recruiter_headers).json()
    assert not as_recruiter.get("compensation")
    as_admin = client.get(f"/api/v1/employees/{hired['employee_id']}", headers=admin_headers).json()
    assert as_admin["compensation"]["annual_ctc"] == 1_200_000

    assert offer["employee_id"] == hired["employee_id"] and offer["history"][-1]["action"] == "hired"
    application = db[APPLICATIONS].find_one({"_id": application_id})
    assert application["stage"] == "hired" and application["employee_id"] == hired["employee_id"]
    letter = db[EMPLOYEE_DOCUMENTS].find_one({"_id": hired["document_id"]})
    assert letter["type"] == "OFFER_LETTER" and letter["status"] == "verified" and letter["source"] == "offer"
    checklist = client.get(f"/api/v1/onboarding/{hired['onboarding_id']}", headers=recruiter_headers).json()
    assert checklist["employee_name"] == "Asha Patil" and checklist["progress"]["total"] == len(onboarding.DEFAULT_TASKS)
    assert _task(checklist, document_type="PAN")["state"] == "pending"
    audit = db[AUDIT_LOGS].find_one({"event": "hire_confirmed"})
    assert audit["fields"] == ["compensation"] and "1200000" not in str(audit)

    assert _hire(client, recruiter_headers, offer_id, status=409)["detail"] == "This hire is already confirmed."
    waiting = client.get("/api/v1/recruitment/pipeline/waiting", headers=recruiter_headers).json()
    assert offer_id not in [o["offer_id"] for o in waiting["offers"]]


def test_only_an_accepted_offer_can_be_hired(client, admin_headers, recruiter_headers, application_id, mails):
    offer = _approved(client, admin_headers, recruiter_headers, application_id)
    assert "accepted" in _hire(client, recruiter_headers, offer["id"], status=409)["detail"]
    assert client.post(f"/api/v1/offers/{offer['id']}/hire", json={}).status_code == 401


def test_document_and_account_tasks_tick_themselves_and_the_checklist_completes(client, admin_headers, db):
    new_joiner = _employee(client, admin_headers, "ravi@example.com", "Ravi Kumar")
    checklist = _start(client, admin_headers, new_joiner["id"])
    assert _task(checklist, kind="account")["state"] == "pending" and not _task(checklist, kind="account")["can_tick"]
    me = _auth(signup_employee(client, "ravi@example.com", PASSWORD))

    mine = client.get("/api/v1/me/onboarding", headers=me).json()["onboarding"]
    assert _task(mine, kind="account")["state"] == "done"
    upload = client.post("/api/v1/me/documents", headers=me, data={"type": "PAN"}, files={"file": ("pan.pdf", PDF, "application/pdf")})
    assert upload.status_code == 201, upload.text
    mine = client.get("/api/v1/me/onboarding", headers=me).json()["onboarding"]
    assert _task(mine, document_type="PAN")["state"] == "submitted"
    missing = {d["document_type"]: d["state"] for d in onboarding.missing_documents(db, new_joiner["id"])}
    assert missing["PAN"] == "submitted" and missing["BANK"] == "pending"
    review = client.post(f"/api/v1/documents/{upload.json()['id']}/review", json={"decision": "verify"}, headers=admin_headers)
    assert review.status_code == 200
    mine = client.get("/api/v1/me/onboarding", headers=me).json()["onboarding"]
    assert _task(mine, document_type="PAN")["state"] == "done"

    # The new joiner ticks their own tasks only; document tasks can't be ticked by hand.
    own = next(t for t in mine["tasks"] if t["owner"] == "new_joiner" and t["kind"] == "task")
    hr_task = _task(mine, owner="hr")
    assert own["can_tick"] and not hr_task["can_tick"]
    url = f"/api/v1/me/onboarding/{mine['id']}/tasks"
    assert client.post(f"{url}/{hr_task['task_id']}/complete", headers=me, json={}).status_code == 403
    assert client.post(f"{url}/{_task(mine, document_type='BANK')['task_id']}/complete", headers=me, json={}).status_code == 409
    assert client.post(f"{url}/{own['task_id']}/complete", headers=me, json={"note": "Read it"}).status_code == 200

    # HR finishes the rest (skipping with a reason); the checklist completes and HR is told.
    current = client.get(f"/api/v1/onboarding/{mine['id']}", headers=admin_headers).json()
    for task in current["tasks"]:
        if task["state"] not in ("done", "skipped"):
            response = client.post(f"/api/v1/onboarding/{mine['id']}/tasks/{task['task_id']}/skip", headers=admin_headers,
                                   json={"reason": "Not needed for this role"})
            assert response.status_code == 200, response.text
    done = client.get(f"/api/v1/onboarding/{mine['id']}", headers=admin_headers).json()
    assert done["status"] == "completed" and done["progress"]["done"] == done["progress"]["total"], [(t["title"], t["state"]) for t in done["tasks"]]
    assert db[NOTIFICATIONS].find_one({"type": "onboarding_completed"})
    assert db[AUDIT_LOGS].count_documents({"event": "onboarding_completed"}) == 1

    reopened = client.post(f"/api/v1/onboarding/{mine['id']}/tasks/{hr_task['task_id']}/reopen", headers=admin_headers).json()
    assert reopened["status"] == "in_progress" and _task(reopened, owner="hr")["state"] == "pending"


def test_managers_tick_their_tasks_and_nobody_else_sees_the_checklist(client, admin_headers, recruiter_headers):
    manager = _employee(client, admin_headers, "meera@example.com", "Meera Shah")
    _employee(client, admin_headers, "omar@example.com", "Omar Khan")
    new_joiner = _employee(client, admin_headers, "ravi@example.com", "Ravi Kumar", manager_id=manager["id"])
    manager_auth = _auth(signup_employee(client, "meera@example.com", PASSWORD))
    stranger = _auth(signup_employee(client, "omar@example.com", PASSWORD))
    checklist = _start(client, recruiter_headers, new_joiner["id"])

    team = client.get("/api/v1/me/onboarding", headers=manager_auth).json()
    assert team["onboarding"] is None and [o["employee_name"] for o in team["team"]] == ["Ravi Kumar"]
    url = f"/api/v1/me/onboarding/{checklist['id']}/tasks"
    manager_task, hr_task = _task(checklist, owner="manager"), _task(checklist, owner="hr")
    assert client.post(f"{url}/{hr_task['task_id']}/complete", headers=manager_auth, json={}).status_code == 403
    ticked = client.post(f"{url}/{manager_task['task_id']}/complete", headers=manager_auth, json={})
    assert ticked.status_code == 200 and _task(ticked.json(), owner="manager")["done_by_name"]
    assert client.post(f"{url}/{manager_task['task_id']}/complete", headers=stranger, json={}).status_code == 404
    assert client.get("/api/v1/me/onboarding", headers=stranger).json() == {"onboarding": None, "team": []}
    # Employees can't use the HR routes, and only HR can skip.
    assert client.get("/api/v1/onboarding", headers=manager_auth).status_code == 403
    assert client.post(f"/api/v1/onboarding/{checklist['id']}/tasks/{hr_task['task_id']}/skip", headers=manager_auth,
                       json={"reason": "nope"}).status_code == 403
    assert client.post("/api/v1/onboarding", headers=recruiter_headers, json={"employee_id": new_joiner["id"]}).status_code == 409


def test_department_templates_are_admin_only_and_used_for_that_department(client, admin_headers, recruiter_headers):
    finance = client.post("/api/v1/employees/departments", json={"name": "Finance"}, headers=admin_headers).json()
    template = {"name": "Finance joiners", "department_id": finance["id"], "tasks": [
        {"title": "Upload PAN", "owner": "new_joiner", "document_type": "PAN", "due_days": -2},
        {"title": "Tally access", "owner": "it", "due_days": 0},
    ]}
    assert client.post("/api/v1/onboarding/templates", headers=recruiter_headers, json=template).status_code == 403
    bad = {**template, "tasks": [{"title": "Offer letter", "owner": "new_joiner", "document_type": "OFFER_LETTER"}]}
    assert client.post("/api/v1/onboarding/templates", headers=admin_headers, json=bad).status_code == 422
    hr_document = {**template, "tasks": [{"title": "PAN", "owner": "hr", "document_type": "PAN"}]}
    assert client.post("/api/v1/onboarding/templates", headers=admin_headers, json=hr_document).status_code == 422
    created = client.post("/api/v1/onboarding/templates", headers=admin_headers, json=template)
    assert created.status_code == 201, created.text
    assert client.post("/api/v1/onboarding/templates", headers=admin_headers, json=template).status_code == 409
    assert client.delete("/api/v1/onboarding/templates/default", headers=admin_headers).status_code == 409

    accountant = _employee(client, admin_headers, "anu@example.com", "Anu Das", department_id=finance["id"])
    checklist = _start(client, recruiter_headers, accountant["id"])
    assert checklist["template_name"] == "Finance joiners" and [t["title"] for t in checklist["tasks"]] == ["Upload PAN", "Tally access"]
    assert checklist["tasks"][0]["due_date"] == (date.today() - timedelta(days=2)).isoformat()
    names = [t["name"] for t in client.get("/api/v1/onboarding/templates", headers=recruiter_headers).json()]
    assert names[0] == "Default checklist" and "Finance joiners" in names


def test_overdue_tasks_are_reminded_once_grouped_per_person(client, admin_headers, db):
    new_joiner = _employee(client, admin_headers, "ravi@example.com", "Ravi Kumar")
    _start(client, admin_headers, new_joiner["id"], joining_date=(date.today() - timedelta(days=10)).isoformat())
    reminded = onboarding.send_reminders(db)
    assert reminded > 0
    notes = list(db[NOTIFICATIONS].find({"type": "onboarding_overdue"}))
    assert len(notes) == 1 and "more" in notes[0]["body"]  # the admin who started it; every task grouped into one
    assert onboarding.send_reminders(db) == 0
    stored = db[ONBOARDINGS].find_one({"employee_id": new_joiner["id"]})
    assert stored["overdue"] == reminded


@pytest.mark.parametrize("text, expected", [("Full-time", "full_time"), ("Internship", "intern"), ("Contract (6 months)", "contract"),
                                            ("part time", "part_time"), (None, "full_time"), ("Permanent", "full_time")])
def test_employment_type_from_the_offer(text, expected):
    from app.services.hiring import employment_type

    assert employment_type(text) == expected


# --- The assistant (rules path: no LLM in tests) ------------------------------------------------------------------------

CHAT = "/api/v1/agent/chat"


def _chat(client, headers, message):
    response = client.post(CHAT, json={"message": message}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_assistant_confirms_a_hire_without_showing_pay(client, admin_headers, recruiter_headers, application_id, db, mails):
    offer_id = _accepted(client, admin_headers, recruiter_headers, application_id, mails)
    reply = _chat(client, recruiter_headers, "confirm the hire of Asha Patil")
    assert reply["specialist"] == "recruitment" and len(reply["actions"]) == 1, reply
    assert "Asha Patil" in reply["reply"] and "1,200,000" not in reply["reply"] and "12,00,000" not in reply["reply"]
    confirmed = client.post(f"/api/v1/agent/actions/{reply['actions'][0]['id']}/confirm", headers=recruiter_headers)
    assert confirmed.status_code == 200, confirmed.text
    note = confirmed.json()["result"]["note"]
    assert "Asha Patil is in the directory as EMP-" in note and "Onboarding checklist started." in note and "1200000" not in note
    assert db[OFFERS].find_one({"_id": offer_id})["employee_id"]
    # A stage change to "hired" can't skip the hire once an offer was accepted (checked before the hire above).
    again = _chat(client, recruiter_headers, "confirm the hire of Asha Patil")
    assert "already confirmed" in again["reply"] and not again["actions"]


def test_assistant_tells_a_new_joiner_what_to_submit_and_keeps_others_out(client, admin_headers):
    new_joiner = _employee(client, admin_headers, "ravi@example.com", "Ravi Kumar")
    _employee(client, admin_headers, "omar@example.com", "Omar Khan")
    _start(client, admin_headers, new_joiner["id"])
    ravi = _auth(signup_employee(client, "ravi@example.com", PASSWORD))
    omar = _auth(signup_employee(client, "omar@example.com", PASSWORD))

    reply = _chat(client, ravi, "what do I still need to submit?")
    assert reply["specialist"] == "onboarding" and "PAN card" in reply["reply"] and "Bank proof" in reply["reply"]
    proposal = _chat(client, ravi, "mark the handbook task as done")
    assert proposal["actions"] and "handbook" in proposal["actions"][0]["summary"]
    done = client.post(f"/api/v1/agent/actions/{proposal['actions'][0]['id']}/confirm", headers=ravi)
    assert done.status_code == 200 and "(2 of 15 tasks done)" in done.json()["result"]["note"]  # the account task and this one

    nosy = _chat(client, omar, "onboarding status for Ravi Kumar")
    assert "No onboarding checklist for Ravi Kumar" in nosy["reply"] and "PAN" not in nosy["reply"]
    assert _chat(client, omar, "show my onboarding checklist")["reply"] == "You have no onboarding checklist."
