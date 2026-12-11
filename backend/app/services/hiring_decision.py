"""One view for deciding about a candidate: screening, every round's outcome and feedback, and a verdict.

Read-only. Used by ``GET /recruitment/applications/{id}/decision-summary`` (Candidate page). The verdict only
describes where the candidate stands; it never changes the stage (moving to an offer stays HR's decision).
"""

from fastapi import HTTPException
from pymongo.database import Database

from app.models import APPLICATIONS, CANDIDATES, INTERVIEWS, JOBS
from app.services import screening

NEXT_STEPS = {
    "hired": "Hired.",
    "rejected": "Rejected.",
    "offer": "At the offer stage.",
    "ready_for_offer": "Every round is passed: decide on an offer.",
    "not_selected": "Not selected in a round: reject the application, or keep it open.",
    "on_hold": "On hold after a round: record a final outcome when you decide.",
    "awaiting_feedback": "Waiting for interview feedback.",
    "scheduled": "The next interview is booked.",
    "in_progress": "Schedule the next round.",
    "not_started": "No interview yet: schedule the first round.",
    "no_rounds": "The job has no interview rounds yet.",
}


def _round_row(round_config: dict, interview: dict | None) -> dict:
    row = {"round_id": round_config["round_id"], "name": round_config.get("name"), "order": round_config.get("order"),
           "status": "not_scheduled", "outcome": None}
    if interview is None:
        return row
    history = [
        {"interviewer_email": entry.get("interviewer_email"), "outcome": entry.get("outcome"), "rating": entry.get("rating"),
         "feedback": entry.get("feedback"), "submitted_at": entry.get("submitted_at")}
        for entry in interview.get("evaluation_history", [])
    ]
    return {
        **row,
        "interview_id": interview["_id"],
        "status": interview.get("status"),
        "outcome": interview.get("outcome", "pending_evaluation") if interview.get("status") == "completed" else None,
        "starts_at": interview.get("starts_at"),
        "timezone": interview.get("timezone"),
        "interviewers": interview.get("interviewers", []),
        "rating": interview.get("evaluation_rating"),
        "feedback": interview.get("evaluation_notes") or None,
        "evaluated_at": interview.get("evaluated_at"),
        "evaluation_source": "interviewer" if interview.get("evaluation_source") == "interviewer_link" else ("hr" if interview.get("evaluated_by") else None),
        "evaluations": history,
    }


def _verdict(stage: str | None, rows: list[dict]) -> str:
    if stage in ("hired", "rejected", "offer"):
        return stage
    if not rows:
        return "no_rounds"
    outcomes = [row["outcome"] for row in rows]
    if "failed" in outcomes:
        return "not_selected"
    if "on_hold" in outcomes:
        return "on_hold"
    if all(outcome == "passed" for outcome in outcomes):
        return "ready_for_offer"
    if "pending_evaluation" in outcomes:
        return "awaiting_feedback"
    if any(row["status"] == "scheduled" for row in rows):
        return "scheduled"
    return "in_progress" if "passed" in outcomes else "not_started"


def summary(db: Database, application_id: str) -> dict:
    application = db[APPLICATIONS].find_one({"_id": application_id})
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    candidate = db[CANDIDATES].find_one({"_id": application["candidate_id"]}, {"name": 1, "email": 1}) or {}
    job = db[JOBS].find_one({"_id": application["job_id"]}, {"title": 1, "interview_rounds": 1}) or {}
    rounds = sorted(job.get("interview_rounds", []), key=lambda item: item.get("order", 0))
    latest: dict[str, dict] = {}
    for interview in db[INTERVIEWS].find({"application_id": application_id, "status": {"$ne": "cancelled"}}).sort("starts_at", 1):
        latest[interview.get("round_id")] = interview  # the most recent interview per round wins
    rows = [_round_row(item, latest.get(item["round_id"])) for item in rounds]
    verdict = _verdict(application.get("stage"), rows)
    ratings = [row["rating"] for row in rows if row.get("rating") is not None]
    return {
        "application_id": application_id,
        "candidate_name": candidate.get("name"),
        "candidate_email": candidate.get("email"),
        "job_title": job.get("title"),
        "stage": application.get("stage"),
        "pipeline_status": application.get("pipeline_status"),
        "screening": screening.view(application),
        "rounds": rows,
        "rounds_passed": sum(1 for row in rows if row["outcome"] == "passed"),
        "rounds_total": len(rows),
        "average_rating": round(sum(ratings) / len(ratings), 1) if ratings else None,
        "verdict": verdict,
        "next_step": NEXT_STEPS[verdict],
    }
