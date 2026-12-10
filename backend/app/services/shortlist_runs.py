"""Shortlists, ranked in the background so nobody waits on one request per applicant.

Ranking a job re-assesses every open application (resume checks, embeddings, the AI evaluator), which takes seconds per
applicant. ``start`` stores a run (``queued``) and hands it to a small worker pool in this process; the person gets the
run at once and a notification when it is ``done`` or ``failed``. One run at a time per job (a unique partial index on
``active``); asking again while one is going returns that run. The scheduler's ``shortlist_runs_recovery`` restarts
runs left ``queued`` by a restart and marks ones stuck ``running`` as failed (never retried automatically: a run may
already have moved candidates).
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.core.config import settings
from app.models import APPLICATIONS, AUDIT_LOGS, CANDIDATES, JOBS, SHORTLIST_RUNS, USERS, new_id
from app.services import embedding_cache, screening, shortlisting
from app.services.notifications import notify

logger = logging.getLogger(__name__)

QUEUED_RESTART_AFTER = timedelta(minutes=2)
RUNNING_STUCK_AFTER = timedelta(minutes=30)
_executor: ThreadPoolExecutor | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Ranking (shared by the runs and nothing else) -----------------------------------------------

def shortlist_rows(db: Database, job_id: str) -> list[dict]:
    applications = list(db[APPLICATIONS].find({"job_id": job_id, "shortlist_status": {"$exists": True}}))
    candidates = {c["_id"]: c for c in db[CANDIDATES].find({"_id": {"$in": [a["candidate_id"] for a in applications]}})}
    rows = []
    for application in applications:
        candidate = candidates.get(application["candidate_id"]) or {}
        assessment = application.get("assessment") or {}
        # A candidate hired or rejected since the run is shown as such, not with the rank they had then.
        closed = application.get("stage") in ("hired", "rejected")
        rows.append({
            "application_id": application["_id"],
            "candidate_name": candidate.get("name"),
            "candidate_email": candidate.get("email"),
            "rank": None if closed else application.get("shortlist_rank"),
            "status": application["stage"] if closed else application.get("shortlist_status"),
            "score": assessment.get("overall"),
            "explanation": assessment.get("explanation"),
            "required_skills": assessment.get("required_skills", []),
            "evidence_gaps": assessment.get("evidence_gaps", []),
            "stage": application.get("stage"),
        })
    rows.sort(key=lambda row: (row["rank"] is None, row["rank"] or 0, -(row["score"] or 0)))
    return rows


def run_shortlisting(db: Database, job: dict, user: dict, limit: int | None, apply: bool, reassess: bool) -> dict:
    """Assess every application against the job description, rank the eligible ones and persist the result."""
    job_id = job["_id"]
    limit = limit or job.get("shortlist_limit") or settings.shortlist_default_limit
    applications = [a for a in db[APPLICATIONS].find({"job_id": job_id}) if a.get("stage") not in ("hired", "rejected")]
    if not applications:
        raise HTTPException(status_code=409, detail="This job has no applications to shortlist yet.")
    embedder, llm = shortlisting.default_services()
    embedder = embedding_cache.cached(db, embedder)  # resumes and this job's criteria embedded before are reused
    candidates = {c["_id"]: c for c in db[CANDIDATES].find({"_id": {"$in": [a["candidate_id"] for a in applications]}})}
    assessed = []
    for application in applications:
        assessment = application.get("assessment")
        if reassess or not assessment or assessment.get("version") != shortlisting.VERSION:
            candidate = candidates.get(application["candidate_id"]) or {}
            assessment = shortlisting.assess_resume_file(job, candidate, application, embedder, llm)
        assessed.append((application, assessment))
    rows = shortlisting.rank_and_status(assessed, limit)
    now = _now()
    moved = 0
    for row in rows:
        application = row["application"]
        update = {
            "assessment": row["assessment"], **screening.summary_fields(row["assessment"]),
            "shortlist_status": row["status"], "shortlist_rank": row["rank"],
            "shortlist_assessed_at": now, "updated_at": now,
        }
        if apply and row["status"] == "shortlisted" and application.get("stage") == "needs_review":
            update.update(stage="screening", pipeline_status="Shortlisted from resume screening")
            moved += 1
            db[AUDIT_LOGS].insert_one({
                "event": "application_shortlisted_from_resume", "application_id": application["_id"], "job_id": job_id,
                "rank": row["rank"], "score": row["assessment"]["overall"], "user_id": user["_id"], "created_at": now,
            })
        # The summary and questions described the old assessment: the background job writes new ones.
        db[APPLICATIONS].update_one({"_id": application["_id"]}, {"$set": update, "$unset": {"screening": ""}})
    db[JOBS].update_one({"_id": job_id}, {"$set": {"shortlist_limit": limit, "shortlist_run_at": now}})
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {
        "job_id": job_id, "limit": limit, "ran_at": now, "counts": counts, "moved_to_screening": moved,
        "semantic_used": any(row["assessment"].get("semantic_used") for row in rows),
        "llm_used": any(row["assessment"].get("llm_used") for row in rows),
        "results": shortlist_rows(db, job_id),
    }


# --- Runs ----------------------------------------------------------------------------------------

def serialize(run: dict) -> dict:
    return {
        "id": run["_id"], "job_id": run["job_id"], "job_title": run.get("job_title"), "status": run["status"],
        "applications": run.get("applications"), "limit": run.get("limit"), "apply": run.get("apply", False),
        "created_at": run["created_at"], "started_at": run.get("started_at"), "finished_at": run.get("finished_at"),
        "summary": run.get("summary"), "error": run.get("error"),
    }


def start(db: Database, user: dict, job: dict, limit: int | None, apply: bool, reassess: bool = True) -> dict:
    """Queue a shortlist for the job and start it; the run that is already going when there is one."""
    count = db[APPLICATIONS].count_documents({"job_id": job["_id"], "stage": {"$nin": ["hired", "rejected"]}})
    if not count:
        raise HTTPException(status_code=409, detail="This job has no applications to shortlist yet.")
    run = {
        "_id": new_id(), "job_id": job["_id"], "job_title": job.get("title"), "user_id": user["_id"], "limit": limit,
        "apply": apply, "reassess": reassess, "applications": count, "status": "queued", "active": True,
        "created_at": _now(),
    }
    try:
        db[SHORTLIST_RUNS].insert_one(run)
    except DuplicateKeyError:
        existing = db[SHORTLIST_RUNS].find_one({"job_id": job["_id"], "active": True})
        if existing:
            return {**serialize(existing), "already_running": True}
        raise HTTPException(status_code=409, detail="A shortlist for this job just finished. Ask again to run another.") from None
    db[AUDIT_LOGS].insert_one({"event": "shortlist_run_queued", "run_id": run["_id"], "job_id": job["_id"],
                               "user_id": user["_id"], "apply": apply, "created_at": run["created_at"]})
    _submit(db, run["_id"])
    return serialize(db[SHORTLIST_RUNS].find_one({"_id": run["_id"]}) or run)


def get(db: Database, run_id: str) -> dict:
    run = db[SHORTLIST_RUNS].find_one({"_id": run_id})
    if run is None:
        raise HTTPException(status_code=404, detail="Shortlist run not found.")
    return serialize(run)


def _submit(db: Database, run_id: str) -> None:
    """Hand the run to the worker pool (tests replace this to run it inline)."""
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(max_workers=settings.shortlist_workers, thread_name_prefix="shortlist")
    _executor.submit(execute, db, run_id)


def execute(db: Database, run_id: str) -> None:
    """Run a queued shortlist once. Never raises: the outcome is stored on the run and sent to the person."""
    run = db[SHORTLIST_RUNS].find_one_and_update(
        {"_id": run_id, "status": "queued"}, {"$set": {"status": "running", "started_at": _now()}},
        return_document=ReturnDocument.AFTER)
    if run is None:
        return  # already taken, finished or gone
    link = "/recruitment"
    try:
        user = db[USERS].find_one({"_id": run["user_id"]})
        if user is None or user.get("disabled"):
            raise HTTPException(status_code=403, detail="The person who asked for this shortlist no longer has access.")
        job = db[JOBS].find_one({"_id": run["job_id"]})
        if job is None:
            raise HTTPException(status_code=404, detail="The job was deleted before the shortlist ran.")
        result = run_shortlisting(db, job, user, run.get("limit"), bool(run.get("apply")), bool(run.get("reassess", True)))
    except Exception as error:
        message = error.detail if isinstance(error, HTTPException) else "The shortlist could not be completed. Try again."
        if not isinstance(error, HTTPException):
            logger.exception("Shortlist run %s failed", run_id)
        db[SHORTLIST_RUNS].update_one({"_id": run_id, "status": "running"},
                                      {"$set": {"status": "failed", "error": str(message), "finished_at": _now()},
                                       "$unset": {"active": ""}})
        notify(db, [run["user_id"]], "shortlist_failed", f"Shortlist for {run.get('job_title')} failed", str(message), link)
        return
    top = [{"rank": r["rank"], "application_id": r["application_id"], "candidate_name": r["candidate_name"],
            "status": r["status"], "score": r["score"]} for r in result["results"][:10]]
    summary = {"counts": result["counts"], "moved_to_screening": result["moved_to_screening"], "limit": result["limit"],
               "semantic_used": result["semantic_used"], "llm_used": result["llm_used"], "top": top}
    db[SHORTLIST_RUNS].update_one({"_id": run_id, "status": "running"},
                                  {"$set": {"status": "done", "summary": summary, "finished_at": _now()},
                                   "$unset": {"active": ""}})
    shortlisted = result["counts"].get("shortlisted", 0)
    body = f"{shortlisted} shortlisted out of {run.get('applications')}."
    if result["moved_to_screening"]:
        body += f" {result['moved_to_screening']} moved to Screening."
    notify(db, [run["user_id"]], "shortlist_ready", f"Shortlist ready for {run.get('job_title')}", body, link)


def recover(db: Database, now: datetime | None = None) -> dict:
    """Scheduler job: start runs a restart left queued; fail runs stuck running (outcome unknown, not retried)."""
    now = now or _now()
    restarted = 0
    for run in db[SHORTLIST_RUNS].find({"status": "queued", "created_at": {"$lte": now - QUEUED_RESTART_AFTER}}, {"_id": 1}):
        _submit(db, run["_id"])
        restarted += 1
    stuck = list(db[SHORTLIST_RUNS].find({"status": "running", "started_at": {"$lte": now - RUNNING_STUCK_AFTER}}))
    for run in stuck:
        updated = db[SHORTLIST_RUNS].update_one(
            {"_id": run["_id"], "status": "running"},
            {"$set": {"status": "failed", "finished_at": now,
                      "error": "The shortlist stopped before it finished. Check the candidates, then ask again."},
             "$unset": {"active": ""}})
        if updated.modified_count:
            notify(db, [run["user_id"]], "shortlist_failed", f"Shortlist for {run.get('job_title')} stopped",
                   "It stopped before it finished. Check the candidates, then ask again.", "/recruitment")
    return {"restarted": restarted, "stuck_failed": len(stuck)}
