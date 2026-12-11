"""Hiring funnel analytics: furthest stage reached, conversion, drop-off, time to hire, offers, sources, jobs."""

from datetime import datetime, timedelta, timezone

from app.models import APPLICATIONS, AUDIT_LOGS, INTERVIEWS, new_id
from app.services.attendance import IST
from test_interview_workflow import create_application
from test_offers import application_id, db, job_id, mails, recruiter_headers  # noqa: F401
from test_onboarding import _accepted, _hire


def _analytics(client, headers, status=200, **params):
    response = client.get("/api/v1/recruitment/analytics", headers=headers, params=params)
    assert response.status_code == status, response.text
    return response.json()


def _interview(db, application_id, days_after_applying=2):
    applied = db[APPLICATIONS].find_one({"_id": application_id})["applied_at"]
    db[INTERVIEWS].insert_one({"_id": new_id(), "application_id": application_id, "status": "completed",
                               "starts_at": applied + timedelta(days=days_after_applying), "round_name": "Technical"})


def test_the_funnel_counts_the_furthest_stage_each_application_reached(
        client, admin_headers, recruiter_headers, application_id, job_id, db, mails):
    # Asha: offer accepted and hired. Ravi: interviewed, then rejected. Meera: moved to screening. Kiran: new.
    hired = _hire(client, recruiter_headers, _accepted(client, admin_headers, recruiter_headers, application_id, mails))
    assert hired["employee_id"]
    ravi = create_application(client, job_id, "ravi@example.com", "Ravi Kumar")
    _interview(db, ravi)
    db[APPLICATIONS].update_one({"_id": ravi}, {"$set": {"stage": "rejected"}})
    meera = create_application(client, job_id, "meera@example.com", "Meera Iyer")
    db[APPLICATIONS].update_one({"_id": meera}, {"$set": {"stage": "screening", "source": "careers_page"}})
    create_application(client, job_id, "kiran@example.com", "Kiran Rao")

    report = _analytics(client, recruiter_headers)
    assert report["applications"] == 4 and report["hired"] == 1 and report["rejected"] == 1 and report["open"] == 2
    assert [(s["key"], s["count"]) for s in report["stages"]] == [
        ("applied", 4), ("screening", 3), ("interview", 2), ("offer", 1), ("hired", 1)]
    assert report["stages"][2]["from_previous"] == 66.7 and report["stages"][4]["of_applied"] == 25.0
    assert {d["key"]: d["rejected"] for d in report["drop_off"]}["interview"] == 1  # Ravi dropped after interviewing
    assert report["offers"] == {"sent": 1, "accepted": 1, "declined": 0, "expired": 0, "waiting": 0, "withdrawn": 0,
                                "acceptance_rate": 100.0}
    assert report["time_to_hire"]["count"] == 1 and report["time_to_hire"]["median_days"] is not None
    assert report["time_to_first_interview"] == {"count": 1, "median_days": 2.0, "average_days": 2.0}
    assert {s["key"]: (s["applications"], s["hired"]) for s in report["sources"]} == {
        "google_forms": (3, 1), "careers_page": (1, 0)}
    [row] = report["jobs"]
    assert (row["title"], row["applications"], row["interviewed"], row["offers"], row["hired"]) == ("Workflow Engineer", 4, 2, 1, 1)
    assert row["time_to_fill_days"] is not None
    for private in ("Asha", "Ravi", "1200000", "ctc"):
        assert private not in str(report), private


def test_stage_changes_in_the_audit_log_count_for_rejected_applications(client, recruiter_headers, job_id, db):
    rejected = create_application(client, job_id, "ravi@example.com", "Ravi Kumar")
    db[APPLICATIONS].update_one({"_id": rejected}, {"$set": {"stage": "rejected"}})
    db[AUDIT_LOGS].insert_one({"event": "application_review_updated", "application_id": rejected,
                               "previous_stage": "offer", "new_stage": "rejected", "created_at": datetime.now(timezone.utc)})
    report = _analytics(client, recruiter_headers)
    assert [s["count"] for s in report["stages"]] == [1, 1, 1, 1, 0]
    assert {d["key"]: d["rejected"] for d in report["drop_off"]}["offer"] == 1


def test_range_and_job_filters(client, admin_headers, recruiter_headers, job_id, db):
    old = create_application(client, job_id, "old@example.com", "Old Applicant")
    db[APPLICATIONS].update_one({"_id": old}, {"$set": {"applied_at": datetime.now(timezone.utc) - timedelta(days=200)}})
    create_application(client, job_id, "new@example.com", "New Applicant")
    assert _analytics(client, recruiter_headers)["applications"] == 1  # the last 90 days by default
    today = datetime.now(timezone.utc).astimezone(IST).date()
    wide = _analytics(client, recruiter_headers, date_from=(today - timedelta(days=365)).isoformat(), date_to=today.isoformat())
    assert wide["applications"] == 2 and wide["date_from"] == (today - timedelta(days=365)).isoformat()
    one_job = _analytics(client, recruiter_headers, job_id=job_id)
    assert one_job["job"]["title"] == "Workflow Engineer" and one_job["jobs"] == []

    _analytics(client, recruiter_headers, status=404, job_id="missing")
    _analytics(client, recruiter_headers, status=422, date_from="15/01/2026")
    _analytics(client, recruiter_headers, status=422, date_from="2026-02-01", date_to="2026-01-01")
    _analytics(client, recruiter_headers, status=422, date_from="2020-01-01", date_to="2026-01-01")
    assert client.get("/api/v1/recruitment/analytics").status_code == 401


def test_an_empty_range_has_no_rates(client, recruiter_headers):
    report = _analytics(client, recruiter_headers)
    assert report["applications"] == 0 and report["stages"][1]["from_previous"] is None
    assert report["offers"]["acceptance_rate"] is None and report["time_to_hire"]["median_days"] is None


def test_the_assistant_answers_funnel_questions_with_counts_only(
        client, admin_headers, recruiter_headers, application_id, job_id, db, mails):
    from test_onboarding import _chat

    _hire(client, recruiter_headers, _accepted(client, admin_headers, recruiter_headers, application_id, mails))
    create_application(client, job_id, "ravi@example.com", "Ravi Kumar")
    reply = _chat(client, recruiter_headers, "hiring funnel for Workflow Engineer in the last 30 days")
    assert reply["specialist"] == "recruitment" and not reply["actions"], reply
    text = reply["reply"]
    assert "for Workflow Engineer" in text and "Applied 2 → Screening 1 (50%)" in text and "Hired 1" in text
    assert "acceptance rate 100%" in text and "Time to hire: median" in text
    assert "Asha" not in text and "Ravi" not in text

    from helpers import signup_employee

    client.post("/api/v1/employees", headers=admin_headers, json={"full_name": "Neha Shah", "email": "neha@example.com",
                                                                  "date_of_joining": "2026-01-05"})
    employee = signup_employee(client, "neha@example.com", "employee-password-123")
    employee_headers = {"Authorization": "Bearer " + employee.json()["access_token"]}
    refused = _chat(client, employee_headers, "what's our time to hire?")
    assert refused["specialist"] == "general" and "can't help with recruitment" in refused["reply"]
    assert client.get("/api/v1/recruitment/analytics", headers=employee_headers).status_code == 403
