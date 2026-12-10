"""A small in-process job scheduler (no extra dependency).

The app lifespan starts ``run_scheduler`` as an asyncio task. Every tick it runs the jobs that are due, each in a
worker thread so the event loop never blocks on MongoDB. A job is claimed atomically in the ``scheduler_jobs``
collection (``next_run_at``), so with several API workers only one of them runs a job each period. Jobs are written
to be idempotent: running one twice changes nothing.

Tests never start the loop (``conftest`` replaces the lifespan); they call the job functions directly.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.models import AUDIT_LOGS, EMAIL_LOGS, EMPLOYEE_DOCUMENTS, EMPLOYEES, INTERVIEW_PLANS, SCHEDULER_JOBS
from app.schemas.documents import DOCUMENT_TYPES
from app.services import notifications
from app.services.attendance import today_ist
from app.services.employees import CURRENT_STATUSES

logger = logging.getLogger(__name__)

STUCK_AFTER = timedelta(minutes=15)  # emails: a send never takes this long (SMTP timeout is 15 s)
# A plan confirmation books candidates one by one (calendar, meeting and email calls each), and its start time is
# not refreshed while it runs, so allow far longer than any real confirmation before calling it interrupted.
PLAN_STUCK_AFTER = timedelta(hours=2)
EXPIRY_NOTICE_DAYS = 30
TICK_SECONDS = 60


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Job: reset records left half-done by a crashed or restarted process ------------------------

def reset_stuck_records(db: Database, now: datetime | None = None) -> dict[str, int]:
    """Emails stuck in "sending" become "unknown"; plan confirmations stuck in "confirming" become "failed".

    "unknown" is what an ambiguous SMTP failure already records: it is never shown as sent and never retried
    automatically, so HR checks it. A plan becomes "failed" (not reopened), because some interviews may already be
    booked; HR prepares the plan again and only the people still eligible are scheduled.
    """
    now = now or _now()
    cutoff = now - STUCK_AFTER
    # Every timestamp the record has must be older than the cutoff. (Approving a draft sets approved_at but not
    # updated_at, so a draft edited long ago and approved a minute ago must not count as stuck.)
    old_enough = [
        {"$or": [{field: {"$exists": False}}, {field: None}, {field: {"$lt": cutoff}}]}
        for field in ("updated_at", "approved_at", "created_at")
    ]
    emails = 0
    for log in db[EMAIL_LOGS].find({"delivery_status": "sending", "$and": old_enough}, {"_id": 1, "application_id": 1}):
        result = db[EMAIL_LOGS].update_one(
            {"_id": log["_id"], "delivery_status": "sending"},  # a late finisher wins
            {"$set": {
                "delivery_status": "unknown",
                "delivery_failure_type": "unknown",
                "error_message": "Sending was interrupted, so delivery could not be confirmed. Check before retrying.",
                "updated_at": now,
            }},
        )
        if result.modified_count:
            emails += 1
            db[AUDIT_LOGS].insert_one({
                "event": "email_stuck_reset", "email_log_id": log["_id"], "application_id": log.get("application_id"),
                "actor": "scheduler", "created_at": now,
            })
    plans = 0
    plan_cutoff = now - PLAN_STUCK_AFTER
    for plan in db[INTERVIEW_PLANS].find({"status": "confirming", "confirmed_at": {"$lt": plan_cutoff}}, {"_id": 1, "job_id": 1, "confirmed_by": 1}):
        result = db[INTERVIEW_PLANS].update_one(
            {"_id": plan["_id"], "status": "confirming"},
            {"$set": {
                "status": "failed",
                "failure_reason": "Confirmation was interrupted. Prepare the plan again; people already booked are skipped.",
                "reset_at": now,
            }},
        )
        if result.modified_count:
            plans += 1
            db[AUDIT_LOGS].insert_one({
                "event": "plan_confirmation_reset", "plan_id": plan["_id"], "job_id": plan.get("job_id"),
                "actor": "scheduler", "created_at": now,
            })
            notifications.notify(
                db, [plan.get("confirmed_by")], "plan_confirmation_interrupted",
                "An interview plan didn't finish confirming",
                "Some interviews may already be booked. Prepare the plan again to schedule the rest.", "/interviews",
            )
    if emails or plans:
        logger.warning("Reset %s stuck email(s) and %s stuck interview plan(s)", emails, plans)
    return {"emails": emails, "plans": plans}


# --- Job: document expiry reminders --------------------------------------------------------------

def send_document_expiry_reminders(db: Database, today: date | None = None) -> int:
    """Remind the employee and HR once per document version that expires within the next 30 days.

    Identity and bank documents only reach administrators on the HR side, as everywhere else. The employee and HR
    are two audiences: if one of them couldn't be told (a database hiccup), only that audience is retried on the next
    run (``expiry_reminder_retry``), so nobody is reminded twice and nobody is skipped.
    """
    today = today or today_ist()
    soon = (today + timedelta(days=EXPIRY_NOTICE_DAYS)).isoformat()
    documents = list(db[EMPLOYEE_DOCUMENTS].find(
        {"status": {"$in": ["pending", "verified"]}, "expires_on": {"$ne": None, "$gte": today.isoformat(), "$lte": soon}},
        {"_id": 1, "employee_id": 1, "type": 1, "title": 1, "expires_on": 1, "expiry_reminder_for": 1, "expiry_reminder_retry": 1},
    ))
    documents = [
        d for d in documents
        if d.get("expiry_reminder_for") != d["expires_on"] or d.get("expiry_reminder_retry")
    ]
    if not documents:
        return 0
    employees = {
        e["_id"]: e for e in db[EMPLOYEES].find(
            {"_id": {"$in": list({d["employee_id"] for d in documents})}}, {"full_name": 1, "status": 1, "user_id": 1}
        )
    }
    admins = notifications.hr_user_ids(db, roles=("admin",))
    hr = notifications.hr_user_ids(db)
    sent = 0
    for doc in documents:
        employee = employees.get(doc["employee_id"])
        if employee is None or employee.get("status") not in CURRENT_STATUSES:
            continue
        # Claim first, so two workers (or a rerun) never send the same reminder twice.
        if doc.get("expiry_reminder_for") != doc["expires_on"]:
            audiences = ["employee", "hr"]
            claimed = db[EMPLOYEE_DOCUMENTS].update_one(
                {"_id": doc["_id"], "expiry_reminder_for": {"$ne": doc["expires_on"]}},
                {"$set": {"expiry_reminder_for": doc["expires_on"], "expiry_reminder_retry": []}},
            )
        else:
            audiences = list(doc["expiry_reminder_retry"])
            claimed = db[EMPLOYEE_DOCUMENTS].update_one(
                {"_id": doc["_id"], "expiry_reminder_for": doc["expires_on"], "expiry_reminder_retry": doc["expiry_reminder_retry"]},
                {"$set": {"expiry_reminder_retry": []}},
            )
        if not claimed.modified_count:
            continue
        doc_type = DOCUMENT_TYPES.get(doc.get("type"))
        label = doc_type.name if doc_type else (doc.get("title") or "A document")
        sensitive = bool(doc_type and doc_type.sensitive)
        failed, delivered = [], 0
        if "employee" in audiences and employee.get("user_id"):  # no account: nobody to tell, not a failure
            stored = notifications.notify(
                db, [employee["user_id"]], "document_expiring", "One of your documents expires soon",
                f"{label} expires on {doc['expires_on']}. Upload a renewed copy before then.", "/",
            )
            delivered += stored
            if not stored:
                failed.append("employee")
        hr_recipients = admins if sensitive else hr
        if "hr" in audiences and hr_recipients:
            stored = notifications.notify(
                db, hr_recipients, "document_expiring",
                f"{employee.get('full_name', 'An employee')}'s document expires soon",
                f"{label} expires on {doc['expires_on']}.", "/documents?view=expiring",
            )
            delivered += stored
            if not stored:
                failed.append("hr")
        if failed:  # nothing was stored for these people: the next run tries them again
            db[EMPLOYEE_DOCUMENTS].update_one(
                {"_id": doc["_id"], "expiry_reminder_for": doc["expires_on"]}, {"$set": {"expiry_reminder_retry": failed}},
            )
        if delivered:
            sent += 1
    return sent


# --- Job: retire expired meeting links -----------------------------------------------------------

def expire_meetings(db: Database) -> int:
    """Meeting links have a lifetime; retire expired ones (calls the meeting provider, so it runs here rather than
    while HR waits for the interview list)."""
    from app.services.meetings import expire_overdue_meetings  # imported lazily: pulls in the meeting providers

    return expire_overdue_meetings(db)


# --- Scheduling ----------------------------------------------------------------------------------

FAILED_JOB_RETRY = timedelta(minutes=5)


@dataclass(frozen=True)
class Job:
    name: str
    every: timedelta
    run: Callable[[Database], object]


JOBS = (
    Job("reset_stuck_records", timedelta(minutes=5), reset_stuck_records),
    Job("document_expiry_reminders", timedelta(hours=6), send_document_expiry_reminders),
    Job("expire_meetings", timedelta(minutes=5), expire_meetings),
    Job("agent_actions_sweep", timedelta(minutes=5), lambda db: _sweep_agent_actions(db)),
    Job("rescreen_applications", timedelta(minutes=5), lambda db: _rescreen_applications(db)),
    Job("leave_escalations", timedelta(minutes=30), lambda db: _escalate_leave(db)),
    Job("shortlist_runs_recovery", timedelta(minutes=5), lambda db: _recover_shortlist_runs(db)),
    Job("pipeline_tasks", timedelta(minutes=1), lambda db: _run_pipeline_tasks(db)),
    Job("feedback_reminders", timedelta(minutes=30), lambda db: _feedback_reminders(db)),
    Job("offer_expiry", timedelta(minutes=30), lambda db: _expire_offers(db)),
    Job("onboarding_reminders", timedelta(hours=6), lambda db: _onboarding_reminders(db)),
)


def _recover_shortlist_runs(db: Database) -> dict[str, int]:
    from app.services.shortlist_runs import recover

    return recover(db)


def _expire_offers(db: Database) -> int:
    from app.services.offers import expire_offers

    return expire_offers(db)


def _onboarding_reminders(db: Database) -> int:
    from app.services.onboarding import send_reminders

    return send_reminders(db)


def _feedback_reminders(db: Database) -> int:
    from app.services.interview_notifications import send_feedback_reminders

    return send_feedback_reminders(db)


def _run_pipeline_tasks(db: Database) -> dict[str, int]:
    from app.services import pipeline_triggers

    return pipeline_triggers.recover(db)


def _escalate_leave(db: Database) -> int:
    from app.services import leave  # imported late: leave imports attendance and employees

    return leave.escalate_overdue(db)


def _rescreen_applications(db: Database) -> int:
    from app.services import screening  # imported late: it loads the resume parser and the AI clients

    return screening.rescreen_stale(db)


def _sweep_agent_actions(db: Database) -> dict[str, int]:
    from app.services.agent.actions import sweep_actions  # imported lazily: the agent package pulls in many services

    return sweep_actions(db)


def claim(db: Database, job: Job, now: datetime | None = None) -> bool:
    """Atomically mark the job as started if it is due. False if not due or another worker took it.

    The next run time is set when the job starts, so if the process dies mid-job the job waits one period before
    it runs again. That is fine because every job is idempotent.
    """
    now = now or _now()
    try:
        db[SCHEDULER_JOBS].find_one_and_update(
            {"_id": job.name, "$or": [{"next_run_at": {"$lte": now}}, {"next_run_at": {"$exists": False}}]},
            {"$set": {"next_run_at": now + job.every, "last_started_at": now}},
            upsert=True,
        )
    except DuplicateKeyError:  # the job exists and is not due yet
        return False
    return True


def run_due_jobs(db: Database, jobs: tuple[Job, ...] = JOBS) -> list[str]:
    ran = []
    for job in jobs:
        if not claim(db, job):
            continue
        try:
            result = job.run(db)
            db[SCHEDULER_JOBS].update_one({"_id": job.name}, {"$set": {"last_status": "ok", "last_result": str(result)[:200], "last_finished_at": _now()}})
        except Exception as exc:  # noqa: BLE001 - one failing job must not stop the others or the loop
            logger.exception("Scheduled job %s failed", job.name)
            finished = _now()
            try:
                # Record why, and try again sooner than a full period (jobs are idempotent).
                db[SCHEDULER_JOBS].update_one({"_id": job.name}, {"$set": {
                    "last_status": "failed", "last_error": f"{type(exc).__name__}: {exc}"[:300], "last_finished_at": finished,
                    "next_run_at": finished + min(job.every, FAILED_JOB_RETRY),
                }})
            except Exception:  # noqa: BLE001 - the database itself may be down; the next tick tries again
                logger.exception("Could not record the failure of scheduled job %s", job.name)
        ran.append(job.name)
    return ran


async def run_scheduler(db: Database, stop: asyncio.Event) -> None:
    logger.info("Background jobs started: %s", ", ".join(job.name for job in JOBS))
    while not stop.is_set():
        try:
            await asyncio.to_thread(run_due_jobs, db)
        except Exception:  # noqa: BLE001 - e.g. MongoDB briefly unavailable; try again next tick
            logger.exception("Background job tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=TICK_SECONDS)
        except asyncio.TimeoutError:
            pass
