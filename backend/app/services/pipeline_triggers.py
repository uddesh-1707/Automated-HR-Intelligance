"""Pipeline triggers: each hiring event prepares the next step and waits for a person to approve it.

Events and what they prepare (nothing here books, sends or rejects anything):

- a round is **passed** and the job has a later round -> a scheduling plan for that round (HR confirms it to book);
- the **last** round is passed -> HR is told the candidate is ready for an offer decision, and an offer draft is
  prepared from the job (no pay, nothing sent: an administrator sets the pay and approves; see services/offers.py);
- a round is **failed** -> HR is told, and decides whether to reject (rejecting stays a person's decision);
- an application is **rejected** -> a rejection email draft (HR approves it before it is sent);
- a hire fills every **opening** of a published job -> HR is asked to close the job (closing stays HR's click).

An event only queues a task (``pipeline_tasks``, unique ``key``, so the same event never prepares twice); a worker
thread does the work so the person's request isn't slowed by calendar lookups. Tasks a restart left queued are picked
up by the ``pipeline_tasks`` scheduler job. Hooks never raise: a failed trigger must not undo the person's action.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.models import (
    APPLICATIONS, AUDIT_LOGS, CANDIDATES, INTERVIEW_PLANS, INTERVIEWS, JOBS, PIPELINE_TASKS, USERS, new_id,
)
from app.services import email_drafts
from app.services.notifications import HR_ROLES, hr_user_ids, notify

logger = logging.getLogger(__name__)

TERMINAL_STAGES = {"hired", "rejected"}
QUEUED_RESTART_AFTER = timedelta(minutes=1)
RUNNING_STUCK_AFTER = timedelta(minutes=10)
_executor: ThreadPoolExecutor | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Events -------------------------------------------------------------------------------------

def enqueue(db: Database, kind: str, key: str, payload: dict) -> str | None:
    """Queue one task; the same key is queued only once. Returns the task id, or None (duplicate or error)."""
    task = {"_id": new_id(), "key": key, "kind": kind, "payload": payload, "status": "queued", "created_at": _now()}
    try:
        db[PIPELINE_TASKS].insert_one(task)
    except DuplicateKeyError:
        return None
    except Exception:  # noqa: BLE001 - a trigger must never break the action that caused it
        logger.exception("Could not queue pipeline task %s", kind)
        return None
    try:
        _submit(db, task["_id"])
    except Exception:  # noqa: BLE001 - the scheduler job picks queued tasks up
        logger.exception("Could not start pipeline task %s", task["_id"])
    return task["_id"]


def on_interview_outcome(db: Database, interview: dict | None, user_id: str | None = None) -> None:
    """Called whenever an interview's pipeline status is synced; acts only on a recorded Passed or Failed."""
    try:
        if not interview or interview.get("status") != "completed" or interview.get("outcome") not in ("passed", "failed"):
            return
        job = db[JOBS].find_one({"_id": interview.get("job_id")}, {"interview_rounds": 1}) or {}
        rounds = sorted(job.get("interview_rounds", []), key=lambda item: item.get("order", 0))
        current = next((item for item in rounds if item.get("round_id") == interview.get("round_id")), None)
        if current is None:
            return
        following = [item for item in rounds if item.get("order", 0) > current.get("order", 0)]
        payload = {
            "application_id": interview["application_id"], "job_id": interview.get("job_id"),
            "interview_id": interview["_id"], "round_id": current["round_id"], "round_name": current.get("name"),
            "user_id": user_id,
        }
        if interview["outcome"] == "failed":
            kind = "not_selected"
        elif following:
            kind = "next_round_plan"
            payload.update(next_round_id=following[0]["round_id"], next_round_name=following[0].get("name"))
        else:
            kind = "ready_for_offer"
        evaluated = interview.get("evaluated_at")
        stamp = evaluated.isoformat() if isinstance(evaluated, datetime) else ""
        enqueue(db, kind, f"outcome:{interview['_id']}:{interview['outcome']}:{stamp}", payload)
    except Exception:  # noqa: BLE001
        logger.exception("Pipeline trigger for an interview outcome failed")


def on_stage_changed(db: Database, application_id: str, previous: str | None, new: str | None, user_id: str | None) -> None:
    """Called after a person changes an application's stage."""
    try:
        if new == "rejected" and previous != "rejected":
            enqueue(db, "rejection_email", f"rejected:{application_id}:{_now().isoformat()}",
                    {"application_id": application_id, "user_id": user_id})
        if new == "hired" and previous != "hired":
            enqueue(db, "openings_check", f"hired:{application_id}:{_now().isoformat()}",
                    {"application_id": application_id, "user_id": user_id})
    except Exception:  # noqa: BLE001
        logger.exception("Pipeline trigger for a stage change failed")


# --- Running tasks ------------------------------------------------------------------------------

def _submit(db: Database, task_id: str) -> None:
    """Hand the task to a worker thread (tests replace this to run it inline)."""
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pipeline")
    _executor.submit(process, db, task_id)


def process(db: Database, task_id: str) -> dict | None:
    """Run one queued task once. Never raises: the outcome is stored on the task."""
    task = db[PIPELINE_TASKS].find_one_and_update(
        {"_id": task_id, "status": "queued"}, {"$set": {"status": "running", "started_at": _now()}},
        return_document=ReturnDocument.AFTER)
    if task is None:
        return None
    handler = HANDLERS.get(task["kind"])
    try:
        if handler is None:
            raise ValueError(f"Unknown pipeline task {task['kind']}")
        outcome = handler(db, task)
        update = {"status": outcome.pop("status", "done"), "result": outcome, "finished_at": _now()}
    except Exception as exc:  # noqa: BLE001 - recorded on the task; never retried (it may have half-run)
        logger.exception("Pipeline task %s (%s) failed", task_id, task.get("kind"))
        update = {"status": "failed", "error": str(exc)[:500], "finished_at": _now()}
    db[PIPELINE_TASKS].update_one({"_id": task_id}, {"$set": update})
    return {**task, **update}


def recover(db: Database, now: datetime | None = None) -> dict[str, int]:
    """Scheduler job: run tasks a restart left queued; fail tasks stuck running (never retried)."""
    now = now or _now()
    stuck = db[PIPELINE_TASKS].update_many(
        {"status": "running", "started_at": {"$lt": now - RUNNING_STUCK_AFTER}},
        {"$set": {"status": "failed", "error": "Stopped before it finished.", "finished_at": now}})
    restarted = 0
    for task in db[PIPELINE_TASKS].find({"status": "queued", "created_at": {"$lt": now - QUEUED_RESTART_AFTER}}, {"_id": 1}).limit(50):
        if process(db, task["_id"]) is not None:
            restarted += 1
    return {"restarted": restarted, "failed": stuck.modified_count}


# --- Handlers -----------------------------------------------------------------------------------

def _recipients(db: Database, task: dict, job: dict | None) -> list[str]:
    """Who hears about it: the HR person whose action caused it, else whoever created the job, else HR."""
    for user_id in (task["payload"].get("user_id"), (job or {}).get("created_by")):
        if not user_id:
            continue
        user = db[USERS].find_one({"_id": user_id, "disabled": {"$ne": True}}, {"role": 1})
        if user and user.get("role") in HR_ROLES:
            return [user_id]
    return hr_user_ids(db)


def _context(db: Database, task: dict) -> tuple[dict | None, dict, dict | None]:
    application = db[APPLICATIONS].find_one({"_id": task["payload"]["application_id"]})
    candidate = db[CANDIDATES].find_one({"_id": application["candidate_id"]}, {"name": 1}) if application else None
    job = db[JOBS].find_one({"_id": application["job_id"]}) if application else None
    return application, candidate or {}, job


def _audit(db: Database, event: str, task: dict, **extra) -> None:
    db[AUDIT_LOGS].insert_one({"event": event, "application_id": task["payload"].get("application_id"),
                               "pipeline_task_id": task["_id"], "source": "pipeline", "created_at": _now(), **extra})


def _next_round_plan(db: Database, task: dict) -> dict:
    payload = task["payload"]
    application, candidate, job = _context(db, task)
    if application is None or job is None or application.get("stage") in TERMINAL_STAGES:
        return {"status": "skipped", "reason": "The application is closed or no longer exists."}
    next_round = next((item for item in job.get("interview_rounds", []) if item.get("round_id") == payload["next_round_id"]), None)
    if next_round is None:
        return {"status": "skipped", "reason": "The next round is no longer configured."}
    name, job_title = candidate.get("name", "The candidate"), job.get("title", "the job")
    existing = db[INTERVIEWS].find_one({"application_id": application["_id"], "round_id": next_round["round_id"],
                                        "status": {"$in": ["scheduled", "completed"]}})
    if existing:
        return {"status": "skipped", "reason": f"{next_round['name']} is already scheduled or done."}
    recipients = _recipients(db, task, job)
    open_plan = db[INTERVIEW_PLANS].find_one({"job_id": job["_id"], "round.round_id": next_round["round_id"],
                                              "status": "awaiting_confirmation"})
    if open_plan and not open_plan.get("automatic"):
        # A plan HR prepared themselves is never replaced behind their back.
        notify(db, recipients, "pipeline_next_round", f"{name} passed {payload['round_name']}",
               f"{name} is now eligible for {next_round['name']} ({job_title}). An open {next_round['name']} plan already "
               "exists, so a new one wasn't prepared: prepare it again to include them.", "/interviews")
        return {"status": "skipped", "reason": "HR's own plan for that round is still open."}
    if open_plan and any(item.get("application_id") == application["_id"] and item.get("status") == "awaiting_confirmation"
                         for item in open_plan.get("items", [])):
        return {"status": "skipped", "reason": "Already in the open plan.", "plan_id": open_plan["_id"]}

    # Plan building still lives in the interview router (known layering issue, CLAUDE.md).
    from app.api.v1.interview_workflow import _create_plan
    from app.schemas import InterviewSchedulePlanRequest

    request = InterviewSchedulePlanRequest(instruction=f"Schedule {next_round['name']} for {job_title}",
                                           job_id=job["_id"], round_id=next_round["round_id"])
    creator = recipients[0] if recipients else (payload.get("user_id") or job.get("created_by") or "system")
    result = _create_plan(db, request, {"_id": creator})
    plan_id = result.get("plan_id")
    if not plan_id:
        return {"status": "skipped", "reason": result.get("clarifying_question") or "No plan could be prepared."}
    db[INTERVIEW_PLANS].update_one({"_id": plan_id}, {"$set": {
        "automatic": True, "trigger": "round_passed", "trigger_application_id": application["_id"]}})
    item = next((row for row in result.get("items", []) if row.get("application_id") == application["_id"]), None)
    if item and item.get("status") == "awaiting_confirmation":
        detail = "A slot is proposed; confirm the plan to book it."
    else:
        detail = (item or {}).get("reason") or "No slot was found in the next 7 days; open the plan to see why."
    others = (result.get("counts") or {}).get("awaiting_confirmation", 0) - (1 if item and item.get("status") == "awaiting_confirmation" else 0)
    if others > 0:
        detail += f" The plan also includes {others} other eligible candidate{'s' if others != 1 else ''}."
    notify(db, recipients, "pipeline_next_round", f"{next_round['name']} plan ready: {name}",
           f"{name} passed {payload['round_name']} for {job_title}. {detail}", f"/interviews?plan={plan_id}")
    _audit(db, "pipeline_plan_prepared", task, job_id=job["_id"], plan_id=plan_id, round_id=next_round["round_id"])
    return {"status": "done", "plan_id": plan_id}


def _ready_for_offer(db: Database, task: dict) -> dict:
    application, candidate, job = _context(db, task)
    if application is None or application.get("stage") in TERMINAL_STAGES | {"offer"}:
        return {"status": "skipped", "reason": "The application is closed or already at the offer stage."}
    from app.services import offers  # offers imports the email helpers, which load slowly; only needed here

    name = candidate.get("name", "The candidate")
    recipients = _recipients(db, task, job)
    # A draft from the job for HR to complete: no pay (an administrator sets it and approves), nothing sent.
    offer_id = offers.prepare_automatic(db, application["_id"], recipients[0] if recipients else task["payload"].get("user_id"))
    detail = (" An offer draft is ready: check the joining date and send it for approval (an administrator sets the pay)."
              if offer_id else "")
    notify(db, recipients, "pipeline_ready_for_offer", f"{name} passed every round",
           f"{name} passed all interview rounds for {(job or {}).get('title', 'the job')} and is ready for an offer decision.{detail}",
           f"/recruitment/{application['_id']}")
    _audit(db, "pipeline_ready_for_offer", task, job_id=application.get("job_id"), offer_id=offer_id)
    return {"status": "done", "offer_id": offer_id}


def _not_selected(db: Database, task: dict) -> dict:
    application, candidate, job = _context(db, task)
    if application is None or application.get("stage") in TERMINAL_STAGES:
        return {"status": "skipped", "reason": "The application is already closed."}
    name = candidate.get("name", "The candidate")
    notify(db, _recipients(db, task, job), "pipeline_not_selected", f"{name} was not selected after {task['payload'].get('round_name')}",
           f"Reject the application to prepare the rejection email for {name}, or keep it open.",
           f"/recruitment/{application['_id']}")
    _audit(db, "pipeline_not_selected", task, job_id=application.get("job_id"))
    return {"status": "done"}


def _rejection_email(db: Database, task: dict) -> dict:
    from fastapi import HTTPException

    application, candidate, job = _context(db, task)
    if application is None or application.get("stage") != "rejected":
        return {"status": "skipped", "reason": "The application is no longer rejected."}
    try:
        draft = email_drafts.save_draft(db, application["_id"], "rejection", "", task["payload"].get("user_id") or "system",
                                        automatic=True)
    except HTTPException as exc:
        return {"status": "skipped", "reason": str(exc.detail)}
    name = candidate.get("name", "the candidate")
    notify(db, _recipients(db, task, job), "pipeline_rejection_email", f"Rejection email ready for {name}",
           f"Review and approve it before it is sent to {name}.", f"/recruitment/{application['_id']}")
    _audit(db, "pipeline_rejection_draft_prepared", task, email_log_id=draft["_id"])
    return {"status": "done", "email_log_id": draft["_id"]}


def _hired_counts(db: Database, job_ids: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in db[APPLICATIONS].find({"job_id": {"$in": job_ids}, "stage": "hired"}, {"job_id": 1}):
        counts[row["job_id"]] = counts.get(row["job_id"], 0) + 1
    return counts


def _openings_check(db: Database, task: dict) -> dict:
    """After a hire: when every opening of a published job is filled, ask HR to close it (closing stays HR's click)."""
    application, candidate, job = _context(db, task)
    if application is None or job is None or job.get("status") != "published":
        return {"status": "skipped", "reason": "The job isn't open."}
    openings = job.get("openings") or 1
    hired = _hired_counts(db, [job["_id"]]).get(job["_id"], 0)
    if hired < openings:
        return {"status": "skipped", "reason": f"{hired} of {openings} openings filled."}
    still_open = db[APPLICATIONS].count_documents({"job_id": job["_id"], "stage": {"$nin": ["hired", "rejected"]}})
    body = f"{hired} of {openings} opening{'s' if openings != 1 else ''} filled. Close the job to stop new applications."
    if still_open:
        body += f" {still_open} other application{'s are' if still_open != 1 else ' is'} still open: rejecting them prepares their emails."
    notify(db, _recipients(db, task, job), "pipeline_job_filled", f"Every opening filled: {job.get('title')}", body, "/interviews")
    _audit(db, "pipeline_job_filled", task, job_id=job["_id"], hired=hired, openings=openings)
    return {"status": "done"}


HANDLERS = {
    "openings_check": _openings_check,
    "next_round_plan": _next_round_plan,
    "ready_for_offer": _ready_for_offer,
    "not_selected": _not_selected,
    "rejection_email": _rejection_email,
}


# --- What is waiting for HR ---------------------------------------------------------------------

def waiting_for_hr(db: Database, limit: int = 50) -> dict:
    """Everything the pipeline prepared that still needs a person: plans to confirm, emails to approve, decisions."""
    plans = [
        {"plan_id": plan["_id"], "job_title": plan.get("job_title"), "round_name": (plan.get("round") or {}).get("name"),
         "created_at": plan.get("created_at"), "awaiting_confirmation": plan.get("awaiting_confirmation_count", 0)}
        for plan in db[INTERVIEW_PLANS].find({"automatic": True, "status": "awaiting_confirmation"}).sort("created_at", -1).limit(limit)
    ]
    drafts = list(db[email_drafts.EMAIL_LOGS].find(
        {"automatic": True, "approval_status": "draft", "delivery_status": "not_sent"},
        {"application_id": 1, "job_id": 1, "email_type": 1, "subject": 1, "created_at": 1}).sort("created_at", -1).limit(limit))
    decisions = list(db[APPLICATIONS].find(
        {"stage": {"$nin": ["hired", "rejected", "offer"]},
         "pipeline_status": {"$regex": r"(all configured rounds passed$|^Not selected after )"}},
        {"candidate_id": 1, "job_id": 1, "pipeline_status": 1, "pipeline_updated_at": 1}).sort("pipeline_updated_at", -1).limit(limit))
    application_ids = {d["application_id"] for d in drafts}
    applications = {a["_id"]: a for a in db[APPLICATIONS].find({"_id": {"$in": list(application_ids)}}, {"candidate_id": 1, "job_id": 1})}
    applications.update({a["_id"]: a for a in decisions})
    candidates = {c["_id"]: c.get("name") for c in db[CANDIDATES].find(
        {"_id": {"$in": list({a["candidate_id"] for a in applications.values()})}}, {"name": 1})}
    jobs = {j["_id"]: j.get("title") for j in db[JOBS].find(
        {"_id": {"$in": list({a["job_id"] for a in applications.values()})}}, {"title": 1})}

    from app.services import offers

    with_offer = offers.open_offer_application_ids(db)

    def person(application_id: str) -> dict:
        application = applications.get(application_id) or {}
        return {"application_id": application_id, "candidate_name": candidates.get(application.get("candidate_id")),
                "job_title": jobs.get(application.get("job_id"))}

    published = list(db[JOBS].find({"status": "published"}, {"title": 1, "openings": 1}))
    hired = _hired_counts(db, [job["_id"] for job in published])
    filled = [{"job_id": job["_id"], "job_title": job.get("title"), "openings": job.get("openings") or 1,
               "hired": hired.get(job["_id"], 0),
               "still_open": db[APPLICATIONS].count_documents({"job_id": job["_id"], "stage": {"$nin": ["hired", "rejected"]}})}
              for job in published if hired.get(job["_id"], 0) >= (job.get("openings") or 1)]
    return {
        "jobs_filled": filled,
        "plans": plans,
        "email_drafts": [{**person(d["application_id"]), "email_log_id": d["_id"], "email_type": d.get("email_type"),
                          "subject": d.get("subject"), "created_at": d.get("created_at")} for d in drafts],
        "ready_for_offer": [{**person(a["_id"]), "status": a.get("pipeline_status")} for a in decisions
                            if a.get("pipeline_status", "").endswith("all configured rounds passed") and a["_id"] not in with_offer],
        "offers": offers.waiting(db, limit),
        "not_selected": [{**person(a["_id"]), "status": a.get("pipeline_status")} for a in decisions
                         if a.get("pipeline_status", "").startswith("Not selected after ")],
    }
