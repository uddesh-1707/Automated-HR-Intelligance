"""The interview steps around scheduling, for the Recruitment specialist.

1. ``set_interview_rounds``: a card (Accept / Edit / Reject) with the job's rounds, in order, each with its length,
   type and interviewers. Before it is shown, Recruitment asks the **People** specialist who could interview (the
   job's department, or the people HR named) and the **Time** specialist who is on approved leave in the next two
   weeks (``collaboration.ask``: the same tools and permissions the person has; a recruiter can't see leave, so it
   isn't checked for them and the card says so). Accepting saves the rounds (each needs the one before it) and, when
   HR also asked to schedule, prepares the first round's plan at once (still a plan HR confirms: nothing is booked).
2. ``prepare_interview_schedule`` (recruitment_tools): the plan; a job without rounds is offered this card first.
3. ``record_interview_outcome``: how an interview went (passed, failed, on hold). Marks a finished interview completed
   and records the outcome with the same function as the Interviews page, so the pipeline moves on and the next round
   can be scheduled.
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, EmailStr, Field, ValidationError, model_validator
from pydantic.json_schema import SkipJsonSchema
from pymongo.database import Database

from app.models import APPLICATIONS, AUDIT_LOGS, CANDIDATES, INTERVIEWS, JOBS
from app.schemas import InterviewOutcomeUpdate, InterviewRoundConfig, InterviewRoundsWrite, InterviewSchedulePlanRequest
from app.services.agent.base import HR, Tool
from app.services.attendance import IST, today_ist

RoundType = Literal["phone", "video", "onsite", "technical", "other"]
Name = Annotated[str, Field(min_length=2, max_length=80)]
MAX_ROUNDS = 6
LEAVE_LOOKAHEAD_DAYS = 14
SENIOR = re.compile(r"\b(lead|senior|sr|manager|head|principal|architect|director)\b", re.I)


class RoundSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=120, description="e.g. Technical round, HR round.")
    interview_type: RoundType = "technical"
    duration_minutes: int = Field(default=60, ge=15, le=240)
    interviewers: list[EmailStr] = Field(default_factory=list, max_length=5, description=(
        "Interviewers' work emails, only ones HR gave or the People specialist told you. Leave empty to have them "
        "found in the job's department and checked against leave."))
    interviewer_names: list[Name] = Field(default_factory=list, max_length=5, description=(
        "Names HR gave (\"with Ravi\") whose emails you don't know: they are looked up in the directory."))
    location: str | None = Field(default=None, max_length=500, description="Meeting link or address: needed for video and onsite.")
    requires_hr: bool = Field(default=False, description="An HR round: the HR person asking interviews.")

    @model_validator(mode="after")
    def _location(self) -> "RoundSpec":
        if self.interview_type in ("video", "onsite") and not self.location:
            raise ValueError(f"{self.name}: a video or on-site round needs a meeting link or location.")
        return self


class RoundsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: str = Field(min_length=1, max_length=200, description="The job's title as HR said it.")
    rounds: list[RoundSpec] = Field(default_factory=list, max_length=MAX_ROUNDS, description=(
        "The rounds in order, only as HR described them. Leave empty for the usual: a technical round, then an HR round."))
    schedule_after: bool = Field(default=False, description=(
        "Only when HR also asked to schedule the interviews: accepting saves the rounds and prepares the first "
        "round's schedule, which HR still confirms."))
    # Set by the assistant, never by the model: HR's own words for the plan, what it chose, what it couldn't check.
    schedule_request: SkipJsonSchema[str | None] = None
    job_title: SkipJsonSchema[str | None] = None
    assumed: SkipJsonSchema[list[str]] = Field(default_factory=list)
    notes: SkipJsonSchema[list[str]] = Field(default_factory=list)


class InterviewResultArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate: str = Field(min_length=2, max_length=200, description="The candidate's name (or application ref).")
    round: str | None = Field(default=None, max_length=120, description="The round's name, when they had several.")
    outcome: Literal["passed", "failed", "on_hold"]
    notes: str = Field(default="", max_length=2000, description="Only feedback HR wrote in the message; never invent it.")
    interview_id: SkipJsonSchema[str | None] = None


# --- Rounds --------------------------------------------------------------------------------------

DEFAULT_ROUNDS = [
    {"name": "Technical round", "interview_type": "technical", "duration_minutes": 60},
    {"name": "HR round", "interview_type": "phone", "duration_minutes": 30, "requires_hr": True},
]
# Kinds of round HR names in their own words (rules path), most specific first: (pattern, name, type, minutes, HR).
KINDS = [
    (r"\b(?:coding|assignment|take[- ]home|machine test|live coding)\b", "Coding round", "technical", 90, False),
    (r"\bsystem design\b", "System design round", "technical", 60, False),
    (r"\btech(?:nical)?\b", "Technical round", "technical", 60, False),
    (r"\b(?:hiring manager|manager(?:ial)?)\b", "Hiring manager round", "other", 45, False),
    (r"\b(?:phone screen\w*|screening call|intro(?:ductory)? call)\b", "Phone screen", "phone", 30, False),
    (r"\b(?:hr|human resources|culture(?: fit)?)\b", "HR round", "phone", 30, True),
    (r"\bfinal\b", "Final round", "other", 45, False),
]
_KIND_START = (r"(?:an?\s+|the\s+)?(?:\d{2,3}[\s-]*min\w*\s+)?(?:coding|system design|tech\w*|hiring manager|manager\w*|"
               r"phone screen\w*|screening call|intro\w* call|hr|human resources|culture|final)\b")
# Steps: separators, and "and" only when a round type follows ("a technical round and an HR round"), never between
# names ("with Asha and Ravi").
STEP_SPLIT = re.compile(r"\s*(?:,|;|\bthen\b|\bfollowed by\b|\bafter that\b|\band finally\b|\bnext\b|"
                        r"\band\b(?=\s+" + _KIND_START + r"))\s*", re.I)
MINUTES = re.compile(r"\b(\d{2,3})\s*-?\s*(?:min(?:ute)?s?)\b|\b(\d(?:\.\d)?)\s*-?\s*(?:hours?|hrs?)\b", re.I)
# Interviewers after "with", up to the end or to words that are not names ("with Ravi for Data Analyst next week").
WITH_NAMES = re.compile(r"\bwith\s+(.+?)(?=\s+(?:for|on|at|in|from|by|during|next|this|tomorrow|today|"
                        r"before|after)\b|\s*$)", re.I)
NOT_A_NAME = re.compile(r"^(?:the|a|an|someone|somebody|anyone|any|one|two|an?\s+interviewer|interviewers?|people|"
                        r"members?|team|panel|engineering|hr|me|us)\b", re.I)


def parse_rounds(message: str, job_title: str = "") -> list[dict]:
    """Rounds HR described ("a 45-minute technical round with Ravi, then an HR round"); [] when none were named."""
    text = message.split(":", 1)[1] if ":" in message else message
    if job_title:
        text = re.sub(re.escape(job_title), " ", text, flags=re.I)
    rounds: list[dict] = []
    for chunk in STEP_SPLIT.split(text):
        hits = [(m.start(), kind) for kind in KINDS for m in [re.search(kind[0], chunk, re.I)] if m]
        if not hits:
            continue
        _, (_, name, kind_type, minutes, hr) = min(hits, key=lambda hit: hit[0])
        length = MINUTES.search(chunk)
        if length:
            minutes = int(length.group(1)) if length.group(1) else int(float(length.group(2)) * 60)
        names = []
        found = WITH_NAMES.search(chunk)
        if found and not NOT_A_NAME.match(found.group(1)):
            names = [part.strip(" .") for part in re.split(r"\s+and\s+|/|&", found.group(1)) if part.strip(" .")][:5]
            names = [n for n in names if 2 <= len(n) <= 80 and not NOT_A_NAME.match(n)]
        taken = sum(1 for item in rounds if item["name"].startswith(name))
        rounds.append({"name": f"{name} {taken + 1}" if taken else name, "interview_type": kind_type,
                       "duration_minutes": max(15, min(240, minutes)), "requires_hr": hr, "interviewer_names": names})
    return rounds[:MAX_ROUNDS]


def _job_for(db: Database, hint: str) -> dict:
    from app.services.agent.recruitment_tools import _job
    return _job(db, hint)


def _person(turn, name: str) -> dict:
    """People answers who "Ravi" is: one current employee, or a question back to HR."""
    from app.services.agent import collaboration

    found = collaboration.ask(turn, "people", "search_people", {"query": name}) or {"people": []}
    people = [p for p in found.get("people", []) if p.get("status") != "exited" and p.get("email")]
    exact = [p for p in people if p["name"].casefold() == name.casefold()]
    people = exact or people
    if not people:
        raise HTTPException(status_code=422, detail=f"No current employee called {name} in the directory. Who should interview instead?")
    if len(people) > 1:
        options = "; ".join(f"{p['name']} ({p['email']}, {p.get('designation') or p.get('department') or 'no title'})" for p in people[:5])
        raise HTTPException(status_code=422, detail=f"Several people match \"{name}\": {options}. Which one?")
    return people[0]


def _leave_by_name(turn, notes: list[str]) -> dict[str, str] | None:
    """Time answers who is on approved leave in the next two weeks: {name: dates}. None when the person can't see leave."""
    from app.services.agent import collaboration

    start = today_ist()
    answer = collaboration.ask(turn, "time", "on_leave_between",
                               {"start_date": start.isoformat(), "end_date": (start + timedelta(days=LEAVE_LOOKAHEAD_DAYS)).isoformat()})
    if answer is None:
        notes.append("Leave wasn't checked: your role can't see leave. The schedule still skips interviewers' approved leave days.")
        return None
    away: dict[str, str] = {}
    for item in answer.get("requests", []):
        dates = item["start_date"] if item["start_date"] == item["end_date"] else f"{item['start_date']} to {item['end_date']}"
        away[str(item["employee"]).casefold()] = dates
    return away


def _department_pool(turn, job: dict, notes: list[str]) -> list[dict]:
    """People answers who works in the job's department (current employees with an email), senior titles first."""
    from app.services.agent import collaboration

    department = (job.get("department") or "").strip()
    if not department:
        notes.append(f"{job['title']} has no department, so no interviewer was suggested for some rounds: add them with Edit.")
        return []
    try:
        found = collaboration.ask(turn, "people", "search_people", {"department": department}) or {"people": []}
    except HTTPException:
        notes.append(f"There is no {department} department in the directory, so no interviewer was suggested: add them with Edit.")
        return []
    people = [p for p in found.get("people", []) if p.get("email") and p.get("status") != "exited"
              and p["email"].lower() != str(turn.user.get("email") or "").lower()]
    return sorted(people, key=lambda p: (not SENIOR.search(p.get("designation") or ""), p["name"]))


def collaborate_rounds(turn, args: RoundsArgs) -> RoundsArgs:
    """Before the card is shown: fill the rounds and their interviewers by asking People and Time."""
    job = _job_for(turn.db, args.job)
    assumed, notes = list(args.assumed), list(args.notes)
    rounds = [spec.model_copy() for spec in args.rounds]
    if not rounds:
        rounds = [RoundSpec(**item) for item in DEFAULT_ROUNDS]
        assumed.append("rounds")
    needs_pool = any(not r.interviewers and not r.interviewer_names and not r.requires_hr for r in rounds)
    named = any(r.interviewer_names for r in rounds)
    pool = _department_pool(turn, job, notes) if needs_pool else []
    away = _leave_by_name(turn, notes) if (pool or named) else None  # only when there is someone to check
    free = [p for p in pool if p["name"].casefold() not in (away or {})]
    skipped = [p for p in pool if p["name"].casefold() in (away or {})]
    if skipped:
        notes.append("Not suggested because of approved leave: " + ", ".join(f"{p['name']} ({away[p['name'].casefold()]})" for p in skipped) + ".")
    if needs_pool and pool and not free:
        notes.append("Everyone in the department is on leave soon: choose interviewers with Edit.")
    turn_email = str(turn.user.get("email") or "").lower()
    picked = 0
    for index, spec in enumerate(rounds):
        emails = [str(e).lower() for e in spec.interviewers]
        for name in spec.interviewer_names:
            person = _person(turn, name)
            emails.append(person["email"].lower())
            dates = (away or {}).get(person["name"].casefold())
            if dates:
                notes.append(f"{person['name']} has approved leave ({dates}): the schedule will avoid those days.")
        if not emails and spec.requires_hr and turn_email:
            emails = [turn_email]
            assumed.append(f"interviewers:{index}")
        elif not emails and free:
            emails = [free[picked % len(free)]["email"].lower()]  # a different person per round while there are enough
            picked += 1
            assumed.append(f"interviewers:{index}")
        rounds[index] = spec.model_copy(update={"interviewers": list(dict.fromkeys(emails)), "interviewer_names": []})
    return args.model_copy(update={
        "job": job["_id"], "rounds": rounds, "assumed": list(dict.fromkeys(assumed)), "notes": list(dict.fromkeys(notes)),
        "schedule_request": turn.message[:1000] if args.schedule_after else None,
    })


def _configs(db: Database, job: dict, args: RoundsArgs) -> list[InterviewRoundConfig]:
    """The rounds as the Interviews page stores them: ids kept for rounds that keep their name, each after the previous."""
    existing = {str(item.get("name", "")).casefold(): item for item in job.get("interview_rounds", [])}
    configs: list[InterviewRoundConfig] = []
    for order, spec in enumerate(args.rounds, start=1):
        if not spec.interviewers:
            raise HTTPException(status_code=422, detail=f"{spec.name} needs an interviewer: press Edit and add one.")
        previous = existing.get(spec.name.casefold()) or {}
        try:
            configs.append(InterviewRoundConfig(
                round_id=previous.get("round_id") or uuid4().hex, name=spec.name, order=order,
                duration_minutes=spec.duration_minutes, interview_type=spec.interview_type,
                required_interviewers=spec.interviewers, requires_hr=spec.requires_hr, location=spec.location,
                prerequisite_round_ids=[configs[-1].round_id] if configs else [],
                **{key: previous[key] for key in ("working_day_start_hour", "working_day_end_hour", "slot_interval_minutes") if key in previous},
            ))
        except ValidationError as error:
            raise HTTPException(status_code=422, detail=f"{spec.name}: {error.errors()[0]['msg'].removeprefix('Value error, ')}") from None
    kept = {config.round_id for config in configs}
    dropped = [item for item in job.get("interview_rounds", []) if item.get("round_id") not in kept]
    for item in dropped:
        if db[INTERVIEWS].find_one({"job_id": job["_id"], "round_id": item.get("round_id"), "status": {"$ne": "cancelled"}}, {"_id": 1}):
            raise HTTPException(status_code=409, detail=f"{item.get('name')} already has interviews, so it can't be removed: keep "
                                                        "its name, or change rounds on the Interviews page.")
    return configs


def prepare_rounds(db: Database, user: dict, args: RoundsArgs) -> RoundsArgs:
    job = _job_for(db, args.job)
    if job.get("status") in ("closed", "archived"):
        raise HTTPException(status_code=409, detail=f"\"{job['title']}\" is {job['status']}: its interviews can't be set up.")
    return args.model_copy(update={"job": job["_id"], "job_title": job["title"]})


def summarize_rounds(db: Database, user: dict, args: RoundsArgs) -> str:
    job = db[JOBS].find_one({"_id": args.job}) or _job_for(db, args.job)
    me = str(user.get("email") or "").lower()
    lines = []
    for order, spec in enumerate(args.rounds, start=1):
        people = ", ".join("you" if email == me else email for email in spec.interviewers) or "no interviewer yet"
        lines.append(f"{order}. {spec.name}, {spec.duration_minutes} min, {spec.interview_type}, with {people}.")
    current = len(job.get("interview_rounds", []))
    text = f"Set up {len(args.rounds)} interview round{'s' if len(args.rounds) != 1 else ''} for {job['title']}"
    text += f" (replaces its {current} current round{'s' if current != 1 else ''}):" if current else ":"
    text += " " + " ".join(lines)
    if len(args.rounds) > 1:
        text += " Each round needs a pass in the one before it."
    if args.schedule_after and args.rounds:
        text += f" Then prepare the {args.rounds[0].name} schedule (a plan to confirm; nothing is booked)."
    return text


def edit_rounds(db: Database, user: dict, before: RoundsArgs, after: RoundsArgs) -> RoundsArgs:
    """HR's edit: the job and HR's original words stay; names typed on the card are looked up as plain emails only."""
    if after.job != before.job:
        raise HTTPException(status_code=422, detail="The job can't be changed here. Reject this card and ask for the other job.")
    if any(spec.interviewer_names for spec in after.rounds):
        raise HTTPException(status_code=422, detail="Give the interviewers' work emails on the card.")
    changed = {str(i) for i, spec in enumerate(after.rounds) if i >= len(before.rounds) or spec.interviewers != before.rounds[i].interviewers}
    assumed = [item for item in before.assumed if item != "rounds" and item.split(":")[-1] not in changed]
    return after.model_copy(update={"schedule_request": before.schedule_request if after.schedule_after else None,
                                    "assumed": assumed, "notes": before.notes, "job_title": before.job_title})


def set_interview_rounds(db: Database, user: dict, args: RoundsArgs) -> dict:
    from app.api.v1.interview_workflow import _create_plan, save_job_rounds

    job = db[JOBS].find_one({"_id": args.job})
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    configs = _configs(db, job, args)
    save_job_rounds(job["_id"], InterviewRoundsWrite(rounds=configs), db, user)  # audited interview_rounds_configured
    result = {"id": job["_id"], "job_title": job["title"], "rounds": len(configs)}
    if args.schedule_after and configs:
        instruction = args.schedule_request or f"Schedule {configs[0].name} for {job['title']}"
        plan = _create_plan(db, InterviewSchedulePlanRequest(job_id=job["_id"], round_id=configs[0].round_id,
                                                            instruction=instruction), user)
        if plan.get("plan_id"):
            result["plan_id"] = plan["plan_id"]
            result["note"] = f"Rounds saved. {configs[0].name} schedule prepared: review it and press Confirm plan and book."
        else:
            result["note"] = "Rounds saved, but the schedule wasn't prepared: " + str(plan.get("clarifying_question") or plan.get("error") or "")
    return result


def guard_rounds(args: RoundsArgs, message: str) -> str | None:
    if not re.search(r"\b(rounds?|interviews?|interviewers?|panel|schedul\w*)\b", message or "", re.I):
        return "Ask for it explicitly, for example \"set up interview rounds for DevOps Engineer\"."
    if args.schedule_after and not re.search(r"\b(schedul\w*|book)\b", message or "", re.I):
        return "Scheduling needs you to ask for it: \"... and schedule them next week\"."
    return None


# --- Outcomes ------------------------------------------------------------------------------------

def _ended(interview: dict) -> bool:
    start = interview.get("starts_at")
    if not isinstance(start, datetime):
        return False
    start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
    return start + timedelta(minutes=int(interview.get("duration_minutes") or 60)) <= datetime.now(timezone.utc)


def _when(interview: dict) -> str:
    start = interview.get("starts_at")
    if not isinstance(start, datetime):
        return "no time set"
    start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
    return start.astimezone(IST).strftime("%d %b %H:%M IST")


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.casefold()))


def find_interview(db: Database, candidate: str, round_hint: str | None = None) -> dict:
    """The interview HR means: the candidate named in the hint (full or first name, or the application ref), then the
    round named, then the one finished and still waiting for an outcome."""
    hint = f"{candidate} {round_hint or ''}"
    interviews = list(db[INTERVIEWS].find({"status": {"$ne": "cancelled"}}).sort("starts_at", -1).limit(500))
    names = {c["_id"]: c.get("name") or "" for c in db[CANDIDATES].find(
        {"_id": {"$in": list({i.get("candidate_id") for i in interviews})}}, {"name": 1})}
    words = _words(hint)

    def named(interview: dict) -> bool:
        if interview.get("application_id") and interview["application_id"] in hint:
            return True
        full = names.get(interview.get("candidate_id"), "")
        parts = [w for w in re.findall(r"[a-z0-9]+", full.casefold()) if len(w) >= 3]
        return bool(full) and (full.casefold() in hint.casefold() or (parts and parts[0] in words))

    def full_name(interview: dict) -> bool:
        full = names.get(interview.get("candidate_id"), "")
        return bool(full) and full.casefold() in hint.casefold()

    # A full name (or the application ref) beats a first name that other candidates share.
    mine = [i for i in interviews if full_name(i) or (i.get("application_id") and i["application_id"] in hint)]
    mine = mine or [i for i in interviews if named(i)]
    if not mine:
        raise HTTPException(status_code=404, detail="I couldn't find an interview for that candidate. Check the name on the Interviews page.")
    people = {i["application_id"] for i in mine}
    if len(people) > 1:
        jobs = {j["_id"]: j.get("title") for j in db[JOBS].find({"_id": {"$in": list({i.get("job_id") for i in mine})}}, {"title": 1})}
        options = "; ".join(sorted({f"{names.get(i.get('candidate_id'))} ({jobs.get(i.get('job_id'), 'a job')})" for i in mine}))
        raise HTTPException(status_code=422, detail=f"Several candidates match: {options}. Say the full name.")
    by_round = [i for i in mine if i.get("round_name") and str(i["round_name"]).casefold() in hint.casefold()]
    if not by_round:
        by_round = [i for i in mine if i.get("round_name") and _words(i["round_name"]) - {"round", "interview"} and
                    (_words(i["round_name"]) - {"round", "interview"}) <= words]
    if len(by_round) == 1:
        return by_round[0]
    candidates = by_round or mine
    waiting = [i for i in candidates if _ended(i) and i.get("outcome", "pending_evaluation") == "pending_evaluation"]
    if len(waiting) == 1:
        return waiting[0]
    if len(candidates) == 1:
        return candidates[0]
    rounds = ", ".join(sorted({str(i.get("round_name") or "unnamed") for i in candidates}))
    raise HTTPException(status_code=422, detail=f"Which round? {names.get(candidates[0].get('candidate_id'))} has: {rounds}.")


def _outcome_check(db: Database, interview_id: str) -> dict:
    interview = db[INTERVIEWS].find_one({"_id": interview_id})
    if interview is None or interview.get("status") == "cancelled":
        raise HTTPException(status_code=404, detail="That interview no longer exists or was cancelled.")
    if interview.get("status") != "completed" and not _ended(interview):
        raise HTTPException(status_code=409, detail=f"{interview.get('round_name') or 'The interview'} is on {_when(interview)} "
                                                    "and hasn't happened yet: record the outcome afterwards.")
    return interview


def prepare_outcome(db: Database, user: dict, args: InterviewResultArgs) -> InterviewResultArgs:
    interview = find_interview(db, args.candidate, args.round)
    _outcome_check(db, interview["_id"])
    return args.model_copy(update={"interview_id": interview["_id"]})


OUTCOME_WORDS = {"passed": "passed", "failed": "not passed", "on_hold": "on hold"}


def summarize_outcome(db: Database, user: dict, args: InterviewResultArgs) -> str:
    interview = _outcome_check(db, args.interview_id)
    candidate = (db[CANDIDATES].find_one({"_id": interview.get("candidate_id")}, {"name": 1}) or {}).get("name", "The candidate")
    job = (db[JOBS].find_one({"_id": interview.get("job_id")}, {"title": 1, "interview_rounds": 1}) or {})
    text = (f"Record {candidate}'s {interview.get('round_name') or 'interview'} ({job.get('title', 'job')}, {_when(interview)}) "
            f"as {OUTCOME_WORDS[args.outcome]}")
    previous = interview.get("outcome", "pending_evaluation")
    if previous != "pending_evaluation" and previous != args.outcome:
        text += f" (it was {OUTCOME_WORDS.get(previous, previous)})"
    text += " and mark the interview completed." if interview.get("status") != "completed" else "."
    if args.outcome == "passed":
        rounds = sorted(job.get("interview_rounds", []), key=lambda r: r.get("order", 0))
        current = next((r for r in rounds if r.get("round_id") == interview.get("round_id")), None)
        following = [r for r in rounds if current and r.get("order", 0) > current.get("order", 0)]
        text += (f" They can then be scheduled for {following[0]['name']}." if following
                 else " That was the last round: next is an offer (move their stage when you decide).")
    if args.notes:
        text += " Your notes are saved with it."
    return text


def record_interview_outcome(db: Database, user: dict, args: InterviewResultArgs) -> dict:
    from app.api.v1.interviews import record_interview_outcome as record

    interview = _outcome_check(db, args.interview_id)  # it may have changed since the proposal
    if interview.get("status") != "completed":
        db[INTERVIEWS].update_one({"_id": interview["_id"], "status": "scheduled"},
                                  {"$set": {"status": "completed", "updated_at": datetime.now(timezone.utc)}})
        db[AUDIT_LOGS].insert_one({"event": "interview_completed", "interview_id": interview["_id"],
                                   "application_id": interview.get("application_id"), "job_id": interview.get("job_id"),
                                   "user_id": user["_id"], "source": "hr_assistant", "created_at": datetime.now(timezone.utc)})
    saved = record(interview["_id"], InterviewOutcomeUpdate(outcome=args.outcome, evaluation_notes=args.notes), db, user)
    return {"id": saved.id, "status": saved.status, "outcome": saved.outcome}


def guard_outcome(args: InterviewResultArgs, message: str) -> str | None:
    patterns = {"passed": r"\b(pass(ed|es)?|clear(ed|s)?|clear|selected|clean)\b",
                "failed": r"\b(fail(ed|s)?|not (pass|clear)|did(n't| not) (pass|clear)|rejected|not selected)\b",
                "on_hold": r"\b(on hold|hold)\b"}
    if not re.search(patterns[args.outcome], message or "", re.I):
        return f"Say the outcome in your own words, for example \"Ravi {OUTCOME_WORDS[args.outcome]} the technical round\"."
    return None


INTERVIEW_TOOLS = [
    Tool("set_interview_rounds", "recruitment", "Propose a job's interview rounds (in order, each with length, type and "
         "interviewers) on a card HR accepts, edits or rejects. Call it straight away with what HR said: interviewers HR "
         "didn't name are found in the job's department and checked against leave for you (you may also ask People and "
         "Time first and pass their emails). Set schedule_after when HR also asked to schedule them. Use it too when "
         "scheduling finds the job has no rounds.", HR, "write", RoundsArgs, set_interview_rounds, summarize_rounds,
         prepare=prepare_rounds, guard=guard_rounds, edit=edit_rounds, collaborate=collaborate_rounds),
    Tool("record_interview_outcome", "recruitment", "Propose recording how a finished interview went (passed, failed, on "
         "hold) for a candidate, with HR's notes; it marks the interview completed. Passing makes them eligible for the "
         "next round. Needs confirmation.", HR, "write", InterviewResultArgs, record_interview_outcome, summarize_outcome,
         prepare=prepare_outcome, guard=guard_outcome),
]
