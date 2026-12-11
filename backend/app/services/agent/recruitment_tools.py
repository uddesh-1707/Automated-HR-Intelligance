"""Recruitment tools for the HR assistant's Recruitment specialist (HR roles only).

They wrap the same functions as the Recruitment assistant (``services/recruitment_agent.py`` and
``services/agent_tools.py``), on the shared ``Tool`` contract:
- reads run straight away;
- changes (stage, job draft, email draft, shortlist) are proposals the person confirms, like every other change;
- ``prepare_interview_schedule`` saves a scheduling *plan*. Nothing is booked or emailed until HR presses
  "Confirm plan and book", exactly as on the Interviews page.

Candidate and resume text in results is untrusted data written by applicants.
"""

import re
from datetime import date, datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema
from pymongo.database import Database

from app.models import APPLICATIONS, CANDIDATES, EMPLOYEES, JOBS, OFFERS
from app.services import agent_tools, job_suggestions, recruitment_agent, recruitment_analytics, screening
from app.services import offers as offers_service
from app.services.agent.base import HR, Tool
from app.services.attendance import IST

Stage = Literal["needs_review", "screening", "interview", "offer", "hired", "rejected"]
JOB_HINT = "Job title (or part of it) or job id. Leave out when there is only one job or the question covers all jobs."


class JobListArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["draft", "published", "closed", "archived"] | None = None


class JobArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: str | None = Field(default=None, max_length=200, description=JOB_HINT)


class FunnelArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: str | None = Field(default=None, max_length=200, description=JOB_HINT)
    days: int = Field(default=recruitment_analytics.DEFAULT_DAYS, ge=7, le=730,
                      description="Look back this many days of applications (default 90).")


class SearchApplicationsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str | None = Field(default=None, max_length=200, description="Candidate name, email or job title words.")
    job: str | None = Field(default=None, max_length=200, description=JOB_HINT)
    stage: Stage | None = None
    limit: int = Field(default=10, ge=1, le=20)


class ApplicationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: str = Field(min_length=1, max_length=64)


class CandidateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate: str = Field(min_length=1, max_length=120, description="The candidate's name as HR said it, or an application id.")


class OutcomeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: str | None = Field(default=None, max_length=200, description=JOB_HINT)
    round_name: str | None = Field(default=None, max_length=100)
    outcome: Literal["pending_evaluation", "passed", "failed", "on_hold"] | None = None


class EvidenceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: str = Field(min_length=1, max_length=200, description=JOB_HINT)
    query: str = Field(min_length=3, max_length=1000, description="The skill or experience to look for in resumes.")
    limit: int = Field(default=5, ge=1, le=10)


class ScheduleArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str = Field(min_length=5, max_length=1000,
                             description="HR's scheduling request in their own words, e.g. 'Schedule Round 1 for the Backend Engineer candidates next week'.")
    interviewer_emails: list[str] | None = Field(
        default=None, min_length=1, max_length=5,
        description="Only when HR asked for particular interviewers or a kind of interviewer (\"someone from Engineering who "
                    "isn't on leave\"): the work emails of the employees to use instead of the round's configured "
                    "interviewers. Find them first: ask People (department) and Time (who is on leave).")


class StageArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: str = Field(min_length=1, max_length=64)
    stage: Stage


class JobDraftArgs(BaseModel):
    """A job posting to save as a draft. Fields left out are suggested before HR sees the card (``prepare_job_draft``)."""
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=2, max_length=180)
    department: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=10000)
    required_skills: list[str] = Field(default_factory=list, max_length=40)
    preferred_skills: list[str] = Field(default_factory=list, max_length=40)
    responsibilities: list[str] = Field(default_factory=list, max_length=40)
    minimum_experience: float | None = Field(default=None, ge=0, le=80, description="Years.")
    deadline: datetime | None = Field(default=None, description="Application deadline (ISO date-time).")
    openings: int | None = Field(default=None, ge=1, le=1000, description="How many people to hire, only when HR said.")
    timezone: str | None = Field(default=None, max_length=80, description="IANA time zone, e.g. Asia/Kolkata.")
    publish: bool = Field(default=False, description="Only when HR asked to publish it too (\"... and publish it\"): "
                                                    "confirming saves the job and publishes it.")
    auto_screen_min_match: float | None = Field(
        default=None, ge=50, le=100,
        description="Only when HR gave a match threshold (\"with 60% matching\"): turn on automatic screening at it.")
    # Fields the assistant suggested rather than HR: marked "suggested" on the card. Not offered to the model.
    assumed: SkipJsonSchema[list[str]] = Field(default_factory=list, max_length=20)

    @field_validator("title", "department", "description", mode="before")
    @classmethod
    def _strip(cls, value):
        return (" ".join(value.split()) if value.strip() else None) if isinstance(value, str) else value

    @field_validator("required_skills", "preferred_skills", "responsibilities")
    @classmethod
    def _clean_items(cls, values: list[str]) -> list[str]:
        seen, items = set(), []
        for value in values:
            text = " ".join(str(value).split())[:200]
            if text and text.casefold() not in seen:
                seen.add(text.casefold())
                items.append(text)
        return items

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("Enter a valid time zone, for example Asia/Kolkata.") from None
        return value

    @model_validator(mode="after")
    def _ranges(self) -> "JobDraftArgs":
        required = {skill.casefold() for skill in self.required_skills}
        self.preferred_skills = [skill for skill in self.preferred_skills if skill.casefold() not in required]
        if self.deadline is not None:
            if self.deadline.tzinfo is None:
                self.deadline = self.deadline.replace(tzinfo=timezone.utc)
            if self.deadline <= datetime.now(timezone.utc):
                raise ValueError("The application deadline must be in the future.")
        return self


class EmailDraftArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: str = Field(min_length=1, max_length=64)
    email_type: Literal["shortlist", "rejection", "follow_up"]
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10000)


class ShortlistArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: str | None = Field(default=None, max_length=200, description=JOB_HINT)
    limit: int | None = Field(default=None, ge=1, le=500, description="How many to shortlist; defaults to the job's setting.")
    move_to_screening: bool = False


class PublishArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: str = Field(min_length=1, max_length=200, description=JOB_HINT)
    auto_screen_min_match: float | None = Field(
        default=None, ge=50, le=100,
        description="Only when HR gives a match threshold (\"with 60% matching\"): turn on the job's automatic screening "
                    "so applicants with at least this match % move to Screening by themselves.")


class ScreeningArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: str | None = Field(default=None, max_length=200, description=JOB_HINT)
    recommendation: Literal["shortlist", "review", "not_a_fit"] | None = Field(
        default=None, description="Only candidates with this recommendation.")
    limit: int = Field(default=15, ge=1, le=50)


class AcceptScreeningArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: str | None = Field(default=None, max_length=200, description=JOB_HINT)
    include_not_a_fit: bool = Field(default=False, description="Also reject the ones recommended as not a fit. Only when HR "
                                                               "asked to reject them.")
    # The waiting applications the summary named, so confirming changes exactly those. Not offered to the model.
    application_ids: SkipJsonSchema[list[str]] = Field(default_factory=list, max_length=100)
    # The recommendation each one had then: one that changed before confirming is skipped.
    expected: SkipJsonSchema[dict[str, str]] = Field(default_factory=dict, max_length=100)


# --- Helpers -------------------------------------------------------------------------------------

def _ok(result: dict) -> dict:
    """Turn the recruitment helpers' {"error": ...} results into errors the assistant explains."""
    if isinstance(result, dict) and result.get("error"):
        status = 404 if "not found" in str(result["error"]).lower() else 422
        raise HTTPException(status_code=status, detail=str(result["error"]))
    return result


# Words that name no particular job ("for the job", "for this role").
NON_TITLE_WORDS = frozenset({"the", "this", "that", "our", "a", "an", "job", "jobs", "role", "roles", "position", "positions", "opening",
                             "openings", "posting", "postings", "vacancy", "all", "candidates", "candidate", "applicants", "it"})


def _names_job(job: dict, hint: str) -> bool:
    """Whether a hint actually names this job. The resolver returns the only job for any hint, which isn't enough."""
    from app.api.v1.interview_workflow import GENERIC_ROLE_WORDS, _normalized_words, _token_match

    hint_words = [w for w in _normalized_words(hint, job_title=True) if w not in NON_TITLE_WORDS]
    if not hint_words:
        return True  # "for the job": the only job is the one meant
    title_words = _normalized_words(job.get("title", ""), job_title=True)
    if "".join(title_words) and "".join(title_words) in "".join(hint_words):
        return True
    distinctive = [w for w in title_words if w not in GENERIC_ROLE_WORDS and not w.isdigit()] or title_words
    return any(_token_match(word, hint_words) >= 0.82 for word in distinctive)


def _job(db: Database, hint: str | None, required: bool = True) -> dict | None:
    """The job a hint refers to (id or title words). Ambiguity becomes a question for the person.

    Not required (summaries): a hint that names no job means all jobs.
    """
    from app.api.v1.interview_workflow import _resolve_job_candidates

    hint = (hint or "").strip()
    if hint:
        by_id = db[JOBS].find_one({"_id": hint})
        if by_id:
            return by_id
    job, matches = _resolve_job_candidates(db, hint, None)
    if job is not None and hint and not _names_job(job, hint):
        if not required:
            return None
        titles = "; ".join(item.get("title") or "Untitled" for item in db[JOBS].find({"status": {"$ne": "archived"}}, {"title": 1}).limit(8))
        raise HTTPException(status_code=422, detail=f"No job matches \"{hint[:80]}\". Jobs: {titles}.")
    if job is not None and (hint or len(matches) == 1):
        return job
    if not required and (not hint or not matches):  # "hiring summary for this week": no job named, so all jobs
        return None
    if len(matches) > 1:
        titles = "; ".join(item.get("title") or "Untitled" for item in matches[:8])
        raise HTTPException(status_code=422, detail=f"Several jobs match: {titles}. Which one do you mean?")
    if not db[JOBS].count_documents({}):
        raise HTTPException(status_code=422, detail="There are no job postings yet. Ask me to create one, for example \"create a job for Data Analyst\".")
    raise HTTPException(status_code=422, detail="Which job do you mean? Give its title, for example \"for Backend Engineer\".")


def _application_label(db: Database, application: dict) -> str:
    candidate = db[CANDIDATES].find_one({"_id": application.get("candidate_id")}, {"name": 1}) or {}
    job = db[JOBS].find_one({"_id": application.get("job_id")}, {"title": 1}) or {}
    return f"{candidate.get('name', 'this candidate')} ({job.get('title', 'unknown job')})"


# --- Reads ---------------------------------------------------------------------------------------

def list_jobs(db: Database, user: dict, args: JobListArgs) -> dict:
    return agent_tools.list_jobs(db, args.model_dump(exclude_none=True))


def hiring_funnel(db: Database, user: dict, args: FunnelArgs) -> dict:
    """Counts, rates and days only: no candidate names, notes or pay."""
    job = _job(db, args.job, required=False) if args.job else None
    end = datetime.now(timezone.utc).astimezone(IST).date()
    report = recruitment_analytics.funnel(db, job_id=job["_id"] if job else None,
                                          date_from=date.fromordinal(end.toordinal() - args.days + 1).isoformat(),
                                          date_to=end.isoformat())
    report["jobs"] = report["jobs"][:5]
    return report


def hiring_summary(db: Database, user: dict, args: JobArgs) -> dict:
    job = _job(db, args.job, required=False) if args.job else None
    summary = agent_tools.hiring_summary(db, {"job_id": job["_id"]} if job else {}, None)
    if job:
        jobs_by_status = {job.get("status") or "draft": 1}
    else:
        jobs_by_status = {row["_id"] or "draft": row["count"]
                          for row in db[JOBS].aggregate([{"$group": {"_id": "$status", "count": {"$sum": 1}}}])}
    return {**summary, "job_title": job["title"] if job else None, "jobs_by_status": jobs_by_status}


def search_applications(db: Database, user: dict, args: SearchApplicationsArgs) -> dict:
    job = _job(db, args.job) if args.job else None
    payload = {"query": args.query or "", "stage": args.stage, "limit": args.limit}
    return _ok(recruitment_agent._search_applications(db, {k: v for k, v in payload.items() if v not in (None, "")},
                                                      job["_id"] if job else None))


def application_details(db: Database, user: dict, args: ApplicationArgs) -> dict:
    return _ok(recruitment_agent._application_details(db, args.application_id))


APPLICATION_REF = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)


def _find_application(db: Database, text: str, *, open_only: bool = False) -> tuple[str | None, dict | None]:
    """An application by id or by candidate name: (id, None), or (None, {"matches", "question"}) when several match."""
    ref = APPLICATION_REF.search(text)
    if ref:
        return ref.group(0), None
    name = text.strip()
    found = [row for row in _ok(recruitment_agent._search_applications(db, {"query": name, "limit": 10}, None)).get("results", [])
             if name.casefold() in str(row.get("candidate_name") or "").casefold()]
    if open_only:
        found = [row for row in found if row.get("stage") not in ("hired", "rejected")] or found
    if not found:
        raise HTTPException(status_code=404, detail=f"No candidate named {name} was found.")
    if len(found) > 1:
        return None, {"matches": [{"application_id": row["application_id"], "candidate_name": row["candidate_name"],
                                   "job_title": row.get("job_title"), "stage": row.get("stage")} for row in found],
                      "question": f"{name} matches several applications. Which one?"}
    return found[0]["application_id"], None


def _one_application(db: Database, text: str) -> str:
    """For proposals: exactly one open application, or an error that lists the matches to choose from."""
    application_id, several = _find_application(db, text, open_only=True)
    if several:
        listed = "; ".join(f"{row['candidate_name']} ({row.get('job_title')}, ref {row['application_id']})" for row in several["matches"])
        raise HTTPException(status_code=409, detail=f"{several['question']} {listed}. Say the application ref.")
    if db[APPLICATIONS].find_one({"_id": application_id}, {"_id": 1}) is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    return application_id


def candidate_decision(db: Database, user: dict, args: CandidateArgs) -> dict:
    """Where one candidate stands: screening, every round's outcome and rating, and the next step. Describes only."""
    from app.services import hiring_decision

    application_id, several = _find_application(db, args.candidate)
    if several:
        return several
    summary = hiring_decision.summary(db, application_id)
    summary.pop("candidate_email", None)
    return summary


# --- Offers (pay is never part of a tool result: replies can reach an external model) --------------------------------

class PrepareOfferArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate: str = Field(min_length=1, max_length=120, description="The candidate's name as HR said it, or an application id.")
    joining_date: date | None = Field(default=None, description="Only if HR gave a joining date (YYYY-MM-DD).")
    position_title: str | None = Field(default=None, min_length=2, max_length=180, description="Only if HR named a different title.")


def _offer_summary(db: Database, offer: dict | None) -> dict | None:
    if offer is None:
        return None
    return {"code": offer["code"], "status": offer["status"], "status_text": offers_service.STATUS_TEXT[offer["status"]],
            "version": offer["version"], "position_title": offer.get("position_title"), "joining_date": offer.get("joining_date"),
            "pay_set": bool(offer.get("annual_ctc")), "automatic": bool(offer.get("automatic")),
            "expires_at": offer.get("expires_at"), "candidate_viewed": bool(offer.get("first_viewed_at")),
            "last_step": (offer.get("history") or [{}])[-1].get("action")}


def offer_status(db: Database, user: dict, args: CandidateArgs) -> dict:
    """One candidate's offer: status, version, joining date, deadline and whether pay is set (never the amount)."""
    application_id, several = _find_application(db, args.candidate)
    if several:
        return several
    application = db[APPLICATIONS].find_one({"_id": application_id})
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    offer = db[OFFERS].find_one({"application_id": application_id}, sort=[("created_at", -1)])
    return {"candidate": _application_label(db, application), "application_id": application_id,
            "stage": application.get("stage"), "offer": _offer_summary(db, offer),
            "next_step": NEXT_OFFER_STEP.get(offer["status"] if offer else None)}


NEXT_OFFER_STEP = {
    None: "No offer yet: prepare one (an administrator sets the pay and approves it).",
    "draft": "Check the joining date and terms, then send it for approval.",
    "pending_approval": "An administrator sets the pay and approves it.",
    "approved": "Send it to the candidate.",
    "sent": "Waiting for the candidate to accept or decline.",
    "accepted": "Accepted: confirm the hire.",
    "declined": "Declined: revise it or close the application.",
    "expired": "Expired: revise and send it again, or withdraw it.",
    "withdrawn": "Withdrawn: a new offer can be prepared.",
}


def prepare_offer_args(db: Database, user: dict, args: PrepareOfferArgs) -> PrepareOfferArgs:
    """Store the application's id, so Confirm prepares the offer for the candidate the summary named."""
    return args.model_copy(update={"candidate": _one_application(db, args.candidate)})


def summarize_prepare_offer(db: Database, user: dict, args: PrepareOfferArgs) -> str:
    application = db[APPLICATIONS].find_one({"_id": _one_application(db, args.candidate)})
    if application.get("stage") in ("hired", "rejected"):
        raise HTTPException(status_code=409, detail="That application is closed (hired or rejected), so no offer can be made.")
    if db[OFFERS].find_one({"application_id": application["_id"], "open": True}, {"_id": 1}):
        raise HTTPException(status_code=409, detail=f"{_application_label(db, application)} already has an offer. Open it on their page.")
    joining = f", joining {args.joining_date.strftime('%d %b %Y')}" if args.joining_date else ""
    return (f"Prepare an offer draft for {_application_label(db, application)}{joining}. No pay is set and nothing is sent: "
            "an administrator sets the pay and approves it, then you send it from the candidate's page.")


def prepare_offer(db: Database, user: dict, args: PrepareOfferArgs) -> dict:
    from app.schemas.offers import OfferCreate

    fields = {key: value for key, value in {"joining_date": args.joining_date, "position_title": args.position_title}.items() if value}
    offer = offers_service.create(db, OfferCreate(application_id=_one_application(db, args.candidate), **fields), user)
    return {"offer_id": offer["id"], "code": offer["code"], "status": offer["status"], "joining_date": offer["joining_date"],
            "application_id": offer["application_id"], "next_step": NEXT_OFFER_STEP["draft"]}


def _approved_offer(db: Database, text: str) -> dict:
    application_id = _one_application(db, text)
    offer = db[OFFERS].find_one({"application_id": application_id, "open": True})
    if offer is None:
        raise HTTPException(status_code=404, detail="That candidate has no offer yet. Prepare one first.")
    if offer["status"] not in ("approved", "sent"):
        raise HTTPException(status_code=409, detail=f"The offer can't be sent: it is {offers_service.STATUS_TEXT[offer['status']].lower()}.")
    return offer


def prepare_send_offer(db: Database, user: dict, args: CandidateArgs) -> CandidateArgs:
    return args.model_copy(update={"candidate": _approved_offer(db, args.candidate)["application_id"]})


def summarize_send_offer(db: Database, user: dict, args: CandidateArgs) -> str:
    offer = _approved_offer(db, args.candidate)
    application = db[APPLICATIONS].find_one({"_id": offer["application_id"]})
    again = "again with a new link (the earlier link stops working)" if offer["status"] == "sent" else "with a one-time link"
    return (f"Email the approved offer {offer['code']} (version {offer['version']}, {offer['position_title']}) to "
            f"{_application_label(db, application)} {again} to read it and accept or decline.")


def send_offer(db: Database, user: dict, args: CandidateArgs) -> dict:
    offer = _approved_offer(db, args.candidate)
    sent = offers_service.send(db, offer["_id"], user)
    return {"code": sent["code"], "status": sent["status"], "email_status": sent.get("email_status"),
            "expires_at": sent.get("expires_at"), "note": sent.get("email_note")}


def _accepted_offer(db: Database, text: str) -> dict:
    application_id, several = _find_application(db, text)
    if several:
        listed = "; ".join(f"{row['candidate_name']} ({row.get('job_title')}, ref {row['application_id']})" for row in several["matches"])
        raise HTTPException(status_code=409, detail=f"{several['question']} {listed}. Say the application ref.")
    offer = db[OFFERS].find_one({"application_id": application_id}, sort=[("created_at", -1)])
    if offer is None:
        raise HTTPException(status_code=404, detail="That candidate has no offer. Prepare and send one first.")
    if offer.get("employee_id"):
        raise HTTPException(status_code=409, detail="This hire is already confirmed: they are in the employee directory.")
    if offer["status"] != "accepted":
        raise HTTPException(status_code=409, detail=f"The hire can't be confirmed yet: the offer is {offers_service.STATUS_TEXT[offer['status']].lower()}.")
    return offer


def prepare_confirm_hire(db: Database, user: dict, args: CandidateArgs) -> CandidateArgs:
    return args.model_copy(update={"candidate": _accepted_offer(db, args.candidate)["application_id"]})


def summarize_confirm_hire(db: Database, user: dict, args: CandidateArgs) -> str:
    offer = _accepted_offer(db, args.candidate)
    application = db[APPLICATIONS].find_one({"_id": offer["application_id"]})
    joining = date.fromisoformat(offer["joining_date"]).strftime("%d %b %Y")
    return (f"Confirm the hire of {_application_label(db, application)}: add them to the employee directory as "
            f"{offer['position_title']} joining {joining}, with the pay the administrator approved, file the signed offer letter, "
            "start their onboarding checklist and email them a link to set up their account.")


def confirm_hire(db: Database, user: dict, args: CandidateArgs) -> dict:
    from app.schemas.onboarding import HireRequest
    from app.services import hiring

    result = hiring.confirm_hire(db, _accepted_offer(db, args.candidate)["_id"], HireRequest(), user)
    emailed = bool((result.get("invite") or {}).get("emailed"))
    note = (f"{result['employee_name']} is in the directory as {result['employee_code']}."
            + (" Onboarding checklist started." if result["onboarding_id"] else "")
            + (" Sign-up link emailed." if emailed else " Share the sign-up link from their employee page." if result.get("invite") else "")
            + "".join(f" {warning}" for warning in result["warnings"]))
    return {"employee_code": result["employee_code"], "employee_name": result["employee_name"],
            "onboarding_started": bool(result["onboarding_id"]), "invitation_emailed": emailed, "warnings": result["warnings"],
            "note": note}


def interview_outcomes(db: Database, user: dict, args: OutcomeArgs) -> dict:
    job = _job(db, args.job)
    payload = {"job_id": job["_id"], "round_name": args.round_name, "outcome": args.outcome}
    return _ok(agent_tools.list_interview_outcomes(db, {k: v for k, v in payload.items() if v}, None, args.round_name or ""))


def resume_evidence(db: Database, user: dict, args: EvidenceArgs) -> dict:
    job = _job(db, args.job)
    return _ok(recruitment_agent._semantic_search(db, job["_id"], args.query, args.limit))


def _directory_interviewers(db: Database, emails: list[str]) -> list[str]:
    """Interviewers named by the assistant must be current employees: a model's guess never becomes an invitation."""
    wanted = list(dict.fromkeys(email.strip().lower() for email in emails if email and email.strip()))
    found = {row["email"].lower() for row in db[EMPLOYEES].find(
        {"email": {"$in": wanted}, "status": {"$in": ["active", "on_notice"]}}, {"email": 1})}
    missing = [email for email in wanted if email not in found]
    if missing:
        raise HTTPException(status_code=422, detail=f"Not current employees in the directory: {', '.join(missing)}. "
                                                    "Choose interviewers from the directory.")
    return wanted


def prepare_interview_schedule(db: Database, user: dict, args: ScheduleArgs) -> dict:
    """Saves a scheduling plan for HR to confirm; books nothing."""
    interviewers = _directory_interviewers(db, args.interviewer_emails) if args.interviewer_emails else None
    result = recruitment_agent._schedule_plan(db, {}, user, args.instruction, None, None, interviewers=interviewers)
    if result.get("status") == "clarification_required":
        question = result["clarifying_question"]
        if question.startswith("No interview rounds are configured"):
            question += " Propose them with set_interview_rounds (schedule_after: true); HR accepts them on a card."
        raise HTTPException(status_code=422, detail=question)
    return _ok(result)


# --- Changes (proposals) -------------------------------------------------------------------------

def summarize_stage(db: Database, user: dict, args: StageArgs) -> str:
    application, problem = agent_tools.check_stage_change(db, args.application_id, args.stage)
    _ok(problem or {})
    return (f"Move {_application_label(db, application)} from {application.get('stage', 'unknown').replace('_', ' ')} "
            f"to {args.stage.replace('_', ' ')}.")


def set_application_stage(db: Database, user: dict, args: StageArgs) -> dict:
    application, problem = agent_tools.check_stage_change(db, args.application_id, args.stage)  # it may have moved since
    _ok(problem or {})
    return agent_tools.apply_stage_change(db, user, application, args.stage)


def _check_title_free(db: Database, title: str) -> None:
    if db[JOBS].find_one({"title_normalized": title.strip().lower()}, {"_id": 1}):
        raise HTTPException(status_code=409, detail=f"A job called \"{title}\" already exists. Choose another title.")


def prepare_job_draft(db: Database, user: dict, args: JobDraftArgs) -> JobDraftArgs:
    """Fill every field HR left empty with a suggestion (AI when set up), so HR reviews one complete posting."""
    _check_title_free(db, args.title)
    given = args.model_dump(exclude={"assumed"})
    suggested, assumed = job_suggestions.suggest_job_fields(db, args.title, given, job_suggestions.get_suggestion_llm())
    return JobDraftArgs.model_validate({**given, **suggested, "assumed": assumed})


def edit_job_draft(db: Database, user: dict, before: JobDraftArgs, after: JobDraftArgs) -> JobDraftArgs:
    """HR edited the card: what they changed is theirs now, no longer a suggestion. Never calls the model."""
    if after.title.strip().lower() != before.title.strip().lower():
        _check_title_free(db, after.title)
    old, new = before.model_dump(exclude={"assumed"}), after.model_dump(exclude={"assumed"})
    changed = {key for key in new if new[key] != old[key]}
    return after.model_copy(update={"assumed": [key for key in before.assumed if key not in changed]})


def _deadline_text(value: datetime | None) -> str:
    return value.astimezone(IST).strftime("%d %b %Y") if value else "none"


def _experience_text(low: float | None) -> str | None:
    return f"{low:g}+ years" if low else ("open to freshers" if low == 0 else None)


def summarize_job_draft(db: Database, user: dict, args: JobDraftArgs) -> str:
    where = f" ({args.department})" if args.department else ""
    parts = [f"Save the job posting \"{args.title}\"{where} as a draft."]
    experience = _experience_text(args.minimum_experience)
    if experience:
        parts.append(f"Experience: {experience}.")
    if args.required_skills:
        parts.append(f"Required skills: {', '.join(args.required_skills[:8])}.")
    parts.append(f"Deadline: {_deadline_text(args.deadline)}.")
    screening = (f" Automatic screening on: applicants with {args.auto_screen_min_match:g}% match or more move to Screening."
                 if args.auto_screen_min_match is not None else "")
    if args.publish and not (args.description or args.responsibilities):
        parts.append("It has no description yet: add one, then accepting saves and publishes it." + screening)
    elif args.publish:
        parts.append("Then publish it (it opens for applications)." + screening)
    elif not (args.description or args.responsibilities):
        parts.append("It has no description yet: add one before publishing." + screening)
    else:
        parts.append("Publish it from Recruitment once it is saved." + screening)
    return " ".join(parts)


def create_job_draft(db: Database, user: dict, args: JobDraftArgs) -> dict:
    """Save the draft; when HR asked for it, publish it and turn on automatic screening (same checks as on its own)."""
    saved = _ok(agent_tools.save_job_draft(db, user, args.model_dump(exclude_none=True,
                                                                      exclude={"assumed", "publish", "auto_screen_min_match"})))
    if not (args.publish or args.auto_screen_min_match is not None):
        return saved
    try:
        result = publish_job(db, user, PublishArgs(job=saved["job_id"], auto_screen_min_match=args.auto_screen_min_match)) \
            if args.publish else _screen_only(db, user, saved["job_id"], args.auto_screen_min_match)
    except HTTPException as error:  # the draft is saved either way; say what didn't happen
        return {**saved, "note": f"Saved as a draft, but not published: {error.detail}"}
    return {**saved, **result, "note": "Saved and published." if args.publish else "Saved as a draft with automatic screening on."}


def _screen_only(db: Database, user: dict, job_id: str, threshold: float) -> dict:
    from app.api.v1 import recruitment as recruitment_api
    recruitment_api.update_job(job_id, db, user, {"auto_screen": True, "auto_screen_min_match": threshold})
    return {"auto_screen": True, "auto_screen_min_match": threshold}


def summarize_email_draft(db: Database, user: dict, args: EmailDraftArgs) -> str:
    _ok(recruitment_agent.check_email_draft(db, args.model_dump()) or {})
    application = db[APPLICATIONS].find_one({"_id": args.application_id})
    kind = args.email_type.replace("_", " ")
    return (f"Save a {kind} email draft to {_application_label(db, application)}: \"{args.subject}\". "
            "Nothing is sent: review and send it from the candidate's page.")


def draft_candidate_email(db: Database, user: dict, args: EmailDraftArgs) -> dict:
    _ok(recruitment_agent.check_email_draft(db, args.model_dump()) or {})
    return _ok(recruitment_agent.save_email_draft(db, args.model_dump(), user, source="hr_assistant"))


def summarize_shortlist(db: Database, user: dict, args: ShortlistArgs) -> str:
    job = _job(db, args.job)
    count = db[APPLICATIONS].count_documents({"job_id": job["_id"]})
    if not count:
        raise HTTPException(status_code=422, detail=f"\"{job['title']}\" has no applications to shortlist yet.")
    move = " and move the eligible candidates to screening" if args.move_to_screening else ""
    top = f"the top {args.limit}" if args.limit else "a shortlist"
    return (f"Rank the {count} application(s) for \"{job['title']}\" against the job description and save {top}{move}. "
            "Earlier shortlist results for this job are replaced. It runs in the background; you'll get a notification "
            "when it's ready.")


def prepare_shortlist(db: Database, user: dict, args: ShortlistArgs) -> ShortlistArgs:
    """Store the job's id, so confirming ranks the job the summary named even if jobs change in between."""
    return args.model_copy(update={"job": _job(db, args.job)["_id"]})


def _publish_plan(db: Database, args: PublishArgs) -> tuple[dict, bool]:
    """The job, and whether it still has to be published. Refuses what publishing would refuse, before HR confirms."""
    from app.api.v1.recruitment import _validate_job_publish

    job = _job(db, args.job)
    if job.get("status") in ("closed", "archived"):
        raise HTTPException(status_code=409, detail=f"\"{job['title']}\" is {job['status']}; closed or archived jobs can't be published.")
    publish = job.get("status") != "published"
    if publish:
        _validate_job_publish(job)
    elif args.auto_screen_min_match is None:
        raise HTTPException(status_code=409, detail=f"\"{job['title']}\" is already published.")
    return job, publish


def summarize_publish(db: Database, user: dict, args: PublishArgs) -> str:
    job, publish = _publish_plan(db, args)
    parts = [f"Publish the job \"{job['title']}\" (now a draft): it opens for applications"] if publish else []
    if args.auto_screen_min_match is not None:
        parts.append(f"{'and turn' if publish else 'Turn'} on automatic screening for \"{job['title']}\": applicants with "
                     f"{args.auto_screen_min_match:g}% match or more move to Screening by themselves (nobody is rejected)")
    return " ".join(parts) + "."


def prepare_publish(db: Database, user: dict, args: PublishArgs) -> PublishArgs:
    """Store the job's id, so confirming publishes the job the summary named."""
    return args.model_copy(update={"job": _job(db, args.job)["_id"]})


def publish_job(db: Database, user: dict, args: PublishArgs) -> dict:
    from app.api.v1 import recruitment as recruitment_api

    job, publish = _publish_plan(db, args)  # it may have changed since the proposal
    if publish:
        recruitment_api.publish_job(job["_id"], db, user)  # validates, sets the public link, audits job_published
    if args.auto_screen_min_match is not None:
        recruitment_api.update_job(job["_id"], db, user, {"auto_screen": True, "auto_screen_min_match": args.auto_screen_min_match})
    saved = db[JOBS].find_one({"_id": job["_id"]})
    return {"job_title": saved["title"], "status": saved.get("status"), "auto_screen": bool(saved.get("auto_screen")),
            "auto_screen_min_match": saved.get("auto_screen_min_match")}


def guard_publish(args: PublishArgs, message: str) -> str | None:
    if not _said(message, r"\bpublish|\bgo live\b|\bauto[- ]?screen|\bmatch"):
        return "Ask for it explicitly, for example \"publish DevOps Engineer with 60% matching\"."
    return None


def shortlist_candidates(db: Database, user: dict, args: ShortlistArgs) -> dict:
    job = _job(db, args.job)
    return _ok(agent_tools.run_shortlist(db, user, job, args.limit, args.move_to_screening))


# --- Screening (match %, recommendation; HR's auto-screen rule) ----------------------------------

RECOMMENDATION_WORDS = {"shortlist": "shortlist", "review": "review", "not_a_fit": "not a fit"}


def screening_results(db: Database, user: dict, args: ScreeningArgs) -> dict:
    """Ranked by match. Names and numbers only: the AI summaries are written from resume text, which stays out."""
    job = _job(db, args.job)
    data = screening.ranked(db, job, 1, 100)
    rows = [item for item in data["items"] if not args.recommendation or (item["screening"] or {}).get("recommendation") == args.recommendation]
    return {
        "job_title": job["title"], "auto_screen": data["auto_screen"], "auto_screen_min_match": data["auto_screen_min_match"],
        "counts": data["counts"], "waiting_to_accept": data["waiting_to_accept"], "count": len(rows),
        "results": [{"application_id": item["application_id"], "candidate_name": item["candidate_name"], "stage": item["stage"],
                     "match": (item["screening"] or {}).get("match"),
                     "recommendation": (item["screening"] or {}).get("recommendation") or "pending",
                     "moved_by_rule": bool((item["screening"] or {}).get("auto_screened_at"))} for item in rows[:args.limit]],
    }


def _waiting(db: Database, job: dict, include_not_a_fit: bool) -> list[dict]:
    wanted = ["shortlist", "not_a_fit"] if include_not_a_fit else ["shortlist"]
    return list(db[APPLICATIONS].find({"job_id": job["_id"], "stage": "needs_review", "screening_recommendation": {"$in": wanted}},
                                      {"candidate_id": 1, "screening_recommendation": 1, "screening_match": 1})
                .sort([("screening_match", -1), ("_id", 1)]).limit(100))


def prepare_accept_screening(db: Database, user: dict, args: AcceptScreeningArgs) -> AcceptScreeningArgs:
    """Store the job id and the applications waiting now, so confirming changes the ones the card named."""
    job = _job(db, args.job)
    waiting = _waiting(db, job, args.include_not_a_fit)
    if not waiting:
        raise HTTPException(status_code=422, detail=f"No applications for \"{job['title']}\" are waiting with a recommendation to "
                                                    "accept. Candidates marked \"review\" need your decision on their page.")
    return args.model_copy(update={"job": job["_id"], "application_ids": [row["_id"] for row in waiting],
                                   "expected": {row["_id"]: row["screening_recommendation"] for row in waiting}})


def summarize_accept_screening(db: Database, user: dict, args: AcceptScreeningArgs) -> str:
    job = _job(db, args.job)
    rows = list(db[APPLICATIONS].find({"_id": {"$in": args.application_ids}, "job_id": job["_id"]},
                                      {"candidate_id": 1, "screening_recommendation": 1, "screening_match": 1}))
    names = {c["_id"]: c.get("name") for c in db[CANDIDATES].find({"_id": {"$in": [r["candidate_id"] for r in rows]}}, {"name": 1})}

    def listed(recommendation: str) -> list[str]:
        return [f"{names.get(r['candidate_id']) or 'Unnamed'} ({r.get('screening_match') or 0:g}%)" for r in rows
                if r.get("screening_recommendation") == recommendation]

    moving, rejecting = listed("shortlist"), listed("not_a_fit")
    parts = [f"Accept the screening recommendations for \"{job['title']}\":"]
    if moving:
        parts.append(f"move {len(moving)} to Screening ({', '.join(moving[:10])}{', …' if len(moving) > 10 else ''})")
    if rejecting:
        parts.append(f"{'and ' if moving else ''}reject {len(rejecting)} ({', '.join(rejecting[:10])}{', …' if len(rejecting) > 10 else ''})")
    return " ".join(parts) + ". Candidates marked \"review\" are left for you."


def accept_screening(db: Database, user: dict, args: AcceptScreeningArgs) -> dict:
    job = _job(db, args.job)
    return screening.accept(db, user, job["_id"], args.application_ids, args.expected or None)


# Guards: a change must be something HR asked for in their own words, as the older Recruitment assistant requires.
def _said(message: str, pattern: str) -> bool:
    return bool(re.search(pattern, message or "", re.I))


def guard_stage(args: StageArgs, message: str) -> str | None:
    if args.stage == "rejected" and not _said(message, r"\breject"):
        return "To reject a candidate, say so in your message, for example \"reject application <ref>\"."
    if not _said(message, r"\b(move|mark|set|change|advance|put|promote|reject\w*|stage|hire|offer)\b"):
        return "Say which change you want, for example \"move application <ref> to screening\"."
    return None


def guard_job_draft(args: JobDraftArgs, message: str) -> str | None:
    if not _said(message, r"\b(create|draft|new|add|open|post|set up)\b"):
        return "Ask for the job posting explicitly, for example \"create a job for Data Analyst\"."
    if args.publish and not _said(message, r"\bpublish|\bgo live\b"):
        return "Ask to publish it explicitly, for example \"create a job for Data Analyst and publish it\"."
    if args.auto_screen_min_match is not None and not _said(message, r"\bauto[- ]?screen|\bmatch|\bscreen"):
        return "Ask for automatic screening explicitly, for example \"... with 60% matching\"."
    return None


def guard_prepare_offer(args: PrepareOfferArgs, message: str) -> str | None:
    if not _said(message, r"\boffers?\b") or not _said(message, r"\b(prepare|draft|create|make|start|extend|raise|new)\b"):
        return "Ask for the offer explicitly, for example \"prepare an offer for Asha Patil\"."
    return None


def guard_send_offer(args: CandidateArgs, message: str) -> str | None:
    if not _said(message, r"\boffers?\b") or not _said(message, r"\b(send|resend|e-?mail)\b"):
        return "Ask to send the offer explicitly, for example \"send the offer to Asha Patil\"."
    return None


def guard_confirm_hire(args: CandidateArgs, message: str) -> str | None:
    if not _said(message, r"\b(hire|hired|hiring|onboard\w*)\b"):
        return "Ask for it explicitly, for example \"confirm the hire of Asha Patil\"."
    return None


def guard_email(args: EmailDraftArgs, message: str) -> str | None:
    if not _said(message, r"\b(e-?mails?|mail|write|draft|message|letter)\b"):
        return "Ask for the email explicitly, for example \"draft a rejection email for <name>\"."
    return None


def guard_shortlist(args: ShortlistArgs, message: str) -> str | None:
    if re.match(r"\s*(who|whom|what|which|how|should)\b", message or "", re.I):
        return ("That's a question, not a request to rank again: every application is screened when it arrives, so "
                "answer it with screening_results.")
    if not _said(message, r"\b(shortlist|rank|screen|re-?rank)\b"):
        return "Ask for the shortlist explicitly, for example \"shortlist candidates for Data Analyst\"."
    if args.move_to_screening and not _said(message, r"\b(move|advance|promote|screening)\b"):
        return "Shortlisting doesn't move anyone unless you ask: say \"and move them to screening\"."
    return None


def guard_accept_screening(args: AcceptScreeningArgs, message: str) -> str | None:
    if not (_said(message, r"\b(accept|apply|approve|move|advance|go ahead)\b") and _said(message, r"\brecommend")):
        return "Say it in your own words, for example \"accept the screening recommendations for Data Analyst\"."
    if args.include_not_a_fit and not _said(message, r"\breject"):
        return "Rejecting candidates needs you to say so: \"… and reject the ones that are not a fit\"."
    return None


RECRUITMENT_TOOLS = [
    Tool("list_jobs", "recruitment", "Job postings with status, application counts and interview rounds.", HR, "read", JobListArgs, list_jobs),
    Tool("hiring_summary", "recruitment", "Applications by stage, upcoming interviews, pending evaluations and email problems, "
         "for one job or all.", HR, "read", JobArgs, hiring_summary),
    Tool("hiring_funnel", "recruitment", "Hiring analytics for applications received in the last N days (default 90), one "
         "job or all: the funnel (applied, screening, interview, offer, hired) with conversion rates, where rejected "
         "candidates dropped out, time to hire and to the first interview (median and average days), offers sent and the "
         "acceptance rate, applications by source, and the busiest jobs with time to fill. Use it for \"hiring funnel\", "
         "\"time to hire\", \"offer acceptance rate\", \"conversion rate\", \"where do our candidates come from\".",
         HR, "read", FunnelArgs, hiring_funnel),
    Tool("search_applications", "recruitment", "Search applications by candidate name, job or stage, ranked by ATS score.",
         HR, "read", SearchApplicationsArgs, search_applications),
    Tool("application_details", "recruitment", "One application: parsed resume, match evidence and missing criteria.",
         HR, "read", ApplicationArgs, application_details),
    Tool("candidate_decision", "recruitment", "Where one candidate stands, by name or application id: every round's outcome "
         "and rating, rounds passed, the screening match, and the next step (for example ready for an offer decision). "
         "Use it for \"is <name> ready for an offer\", \"how did <name> do\", \"decision summary for <name>\".",
         HR, "read", CandidateArgs, candidate_decision),
    Tool("offer_status", "recruitment", "One candidate's job offer, by name or application id: status (draft, waiting for "
         "approval, approved, sent, accepted, declined, expired, withdrawn), version, joining date, deadline, whether the pay "
         "is set and the next step. Never the pay. Use it for \"offer status for <name>\", \"has <name> accepted the offer\".",
         HR, "read", CandidateArgs, offer_status),
    Tool("interview_outcomes", "recruitment", "Recorded interview outcomes and feedback for a job, optionally one round.",
         HR, "read", OutcomeArgs, interview_outcomes),
    Tool("resume_evidence", "recruitment", "Search resumes for a job by meaning (needs embeddings and Pinecone).",
         HR, "read", EvidenceArgs, resume_evidence),
    Tool("prepare_interview_schedule", "recruitment", "Prepare an interview scheduling plan from HR's request. Books nothing: "
         "HR reviews the plan and presses Confirm plan and book. Uses HR's own message. Interviewers on approved leave "
         "are never given a slot. Pass interviewer_emails only for interviewers HR asked for.", HR, "read", ScheduleArgs,
         prepare_interview_schedule, uses_message=True),
    Tool("set_application_stage", "recruitment", "Propose moving one application to another stage. Needs confirmation. "
         "Candidates reach the interview stage by booking an interview instead.", HR, "write", StageArgs, set_application_stage, summarize_stage, guard=guard_stage),
    Tool("create_job_draft", "recruitment", "Propose a new job posting. Call it straight away with the title and only the "
         "details HR gave; every other field (description, responsibilities, skills, experience, department, deadline) is "
         "drafted automatically and the assistant asks HR about the rest itself, so never list questions yourself. HR "
         "reviews it on a card with Accept, Edit and Reject. If HR also asked to publish it (and a match threshold), set "
         "publish (and auto_screen_min_match): accepting then saves and publishes it. Ask only for a missing title.",
         HR, "write", JobDraftArgs, create_job_draft, summarize_job_draft, prepare=prepare_job_draft, guard=guard_job_draft,
         edit=edit_job_draft),
    Tool("draft_candidate_email", "recruitment", "Propose saving an email draft to a candidate (never sent here). No internal scores "
         "or HR notes in it. Needs confirmation.", HR, "write", EmailDraftArgs, draft_candidate_email, summarize_email_draft, guard=guard_email),
    Tool("shortlist_candidates", "recruitment", "Propose ranking a job's applications again against its description and saving "
         "the shortlist (optionally moving eligible ones to screening). Only when HR asks to rank or re-run it: applications are "
         "screened automatically, so for \"who should I shortlist\" use screening_results. Needs confirmation.", HR, "write", ShortlistArgs,
         shortlist_candidates, summarize_shortlist, prepare=prepare_shortlist, guard=guard_shortlist),
    Tool("publish_job", "recruitment", "Propose publishing a draft job posting (it opens for applications), and/or turning on its "
         "automatic screening with a match threshold (\"publish it with 60% matching criteria\"). For a job that already exists: "
         "never draft a new one for this. Needs confirmation.", HR, "write", PublishArgs, publish_job, summarize_publish,
         prepare=prepare_publish, guard=guard_publish),
    Tool("prepare_offer", "recruitment", "Propose preparing a job offer draft for one candidate, filled from the job (title, "
         "department, location, a joining date 30 days ahead unless HR gave one). Never sets or mentions pay: an administrator "
         "sets the pay and approves it on the candidate's page. Needs confirmation.", HR, "write", PrepareOfferArgs, prepare_offer,
         summarize_prepare_offer, prepare=prepare_offer_args, guard=guard_prepare_offer),
    Tool("send_offer", "recruitment", "Propose emailing an approved offer to the candidate with a one-time link to read and "
         "accept or decline it (again with a new link if it was already sent). Needs confirmation.", HR, "write", CandidateArgs,
         send_offer, summarize_send_offer, prepare=prepare_send_offer, guard=guard_send_offer),
    Tool("confirm_hire", "recruitment", "Propose confirming the hire of a candidate who accepted their offer: adds them to the "
         "employee directory from the candidate and the offer (no retyping; the approved pay is copied, never shown), files "
         "the signed letter, starts the onboarding checklist and emails a sign-up link. Needs confirmation.", HR, "write",
         CandidateArgs, confirm_hire, summarize_confirm_hire, prepare=prepare_confirm_hire, guard=guard_confirm_hire),
    Tool("screening_results", "recruitment", "Automatic screening of a job's applicants, best match first: match %, the "
         "recommendation (shortlist, review, not a fit), stage, and whether the job's auto-screen rule moved them. Use it for "
         "\"who should I shortlist\", match scores and recommendations.", HR, "read", ScreeningArgs, screening_results),
    Tool("accept_screening", "recruitment", "Propose accepting a job's screening recommendations: waiting candidates "
         "recommended for the shortlist move to Screening; with include_not_a_fit, the not-a-fit ones are rejected. "
         "Needs confirmation.", HR, "write", AcceptScreeningArgs, accept_screening, summarize_accept_screening,
         prepare=prepare_accept_screening, guard=guard_accept_screening),
]

from app.services.agent.interview_setup import INTERVIEW_TOOLS  # noqa: E402  (they use helpers above)

RECRUITMENT_TOOLS += INTERVIEW_TOOLS
