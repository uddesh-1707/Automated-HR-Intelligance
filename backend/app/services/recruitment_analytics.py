"""Hiring funnel analytics (stage 9 of the recruitment pipeline, docs/MULTI_AGENT_HRMS_PLAN.md section 0.1).

A cohort is the applications received in a date range (IST days), optionally for one job. For each application the
furthest stage it reached is worked out from what is already recorded, so older applications count too:
its current stage, stage changes in the audit log (Candidate page, assistant, automatic screening, shortlists,
offer sent), interviews booked for it (not cancelled) and offers sent to it. Rejected applications count up to
the stage they reached, which is also where they dropped out.

Read-only. No candidate names, notes or pay: counts, rates and days only.
"""

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from statistics import mean, median

from fastapi import HTTPException
from pymongo.database import Database

from app.models import APPLICATIONS, AUDIT_LOGS, INTERVIEWS, JOBS, OFFERS
from app.services.attendance import IST

DEFAULT_DAYS = 90
MAX_DAYS = 731
FUNNEL = (("applied", "Applied"), ("screening", "Screening"), ("interview", "Interview"), ("offer", "Offer"),
          ("hired", "Hired"))
RANK = {"needs_review": 0, "screening": 1, "interview": 2, "offer": 3, "hired": 4}
SOURCES = {"careers_page": "Careers page", "google_forms": "Google Forms"}
OFFER_SENT_STATES = ("sent", "accepted", "declined", "expired")


def _today() -> date:
    return datetime.now(timezone.utc).astimezone(IST).date()


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


def _start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=IST).astimezone(timezone.utc)


def date_range(date_from: str | None, date_to: str | None) -> tuple[date, date]:
    try:
        end = date.fromisoformat(date_to) if date_to else _today()
        start = date.fromisoformat(date_from) if date_from else end - timedelta(days=DEFAULT_DAYS - 1)
    except ValueError:
        raise HTTPException(status_code=422, detail="Dates must be in YYYY-MM-DD format.")
    if start > end:
        raise HTTPException(status_code=422, detail="The start date must be on or before the end date.")
    if (end - start).days + 1 > MAX_DAYS:
        raise HTTPException(status_code=422, detail="Choose a range of at most two years.")
    return start, end


def _source(application: dict) -> str:
    if application.get("source"):
        return application["source"]
    return "careers_page" if "applicant_provided" in application else "google_forms"  # before sources were stored


def _days(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return max((_aware(end) - _aware(start)).total_seconds() / 86400, 0.0)


def _stats(values: list[float]) -> dict:
    if not values:
        return {"count": 0, "median_days": None, "average_days": None}
    return {"count": len(values), "median_days": round(median(values), 1), "average_days": round(mean(values), 1)}


def _rate(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def funnel(db: Database, *, job_id: str | None = None, date_from: str | None = None, date_to: str | None = None) -> dict:
    start, end = date_range(date_from, date_to)
    job = None
    if job_id:
        job = db[JOBS].find_one({"_id": job_id}, {"title": 1})
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
    query: dict = {"applied_at": {"$gte": _start(start), "$lt": _start(end + timedelta(days=1))}}
    if job_id:
        query["job_id"] = job_id
    applications = list(db[APPLICATIONS].find(query, {"job_id": 1, "stage": 1, "applied_at": 1, "source": 1,
                                                      "applicant_provided": 1}))
    ids = [a["_id"] for a in applications]

    reached = {a["_id"]: RANK.get(a.get("stage"), 0) for a in applications}
    hired_at: dict[str, datetime] = {}
    for entry in db[AUDIT_LOGS].find({"application_id": {"$in": ids}, "$or": [
            {"new_stage": {"$exists": True}}, {"event": "application_shortlisted_from_resume"}]},
            {"application_id": 1, "event": 1, "new_stage": 1, "previous_stage": 1, "created_at": 1}):
        app_id = entry["application_id"]
        stages = [entry.get("new_stage"), entry.get("previous_stage")]
        if entry.get("event") == "application_shortlisted_from_resume":
            stages.append("screening")
        reached[app_id] = max([reached[app_id], *(RANK.get(s, 0) for s in stages if s)])
        if entry.get("new_stage") == "hired" and entry.get("created_at"):
            hired_at.setdefault(app_id, entry["created_at"])

    first_interview: dict[str, datetime] = {}
    for item in db[INTERVIEWS].find({"application_id": {"$in": ids}, "status": {"$ne": "cancelled"}},
                                    {"application_id": 1, "starts_at": 1}):
        app_id = item["application_id"]
        reached[app_id] = max(reached[app_id], RANK["interview"])
        if item.get("starts_at") and (app_id not in first_interview or item["starts_at"] < first_interview[app_id]):
            first_interview[app_id] = item["starts_at"]

    offers = Counter()
    for offer in db[OFFERS].find({"application_id": {"$in": ids}, "sent_at": {"$ne": None}},
                                 {"application_id": 1, "status": 1, "employee_id": 1, "hired_at": 1}):
        app_id = offer["application_id"]
        reached[app_id] = max(reached[app_id], RANK["offer"])
        status = "accepted" if offer.get("employee_id") else offer.get("status")
        offers[status if status in OFFER_SENT_STATES or status == "withdrawn" else "other"] += 1
        if offer.get("hired_at"):
            hired_at[app_id] = offer["hired_at"]  # the confirmed hire is the most exact time

    by_id = {a["_id"]: a for a in applications}
    for app_id, application in by_id.items():
        if application.get("stage") == "hired":
            reached[app_id] = RANK["hired"]

    total = len(applications)
    counts = [sum(1 for app_id in ids if reached[app_id] >= rank) for rank in range(len(FUNNEL))]
    stages = []
    for index, (key, label) in enumerate(FUNNEL):
        stages.append({"key": key, "label": label, "count": counts[index],
                       "from_previous": _rate(counts[index], counts[index - 1]) if index else None,
                       "of_applied": _rate(counts[index], total)})

    rejected = [app_id for app_id in ids if by_id[app_id].get("stage") == "rejected"]
    dropped = Counter(reached[app_id] for app_id in rejected)
    drop_off = [{"key": FUNNEL[rank][0], "label": FUNNEL[rank][1], "rejected": dropped.get(rank, 0)}
                for rank in range(len(FUNNEL) - 1)]

    to_hire = [_days(by_id[a].get("applied_at"), hired_at.get(a)) for a in ids if by_id[a].get("stage") == "hired"]
    to_interview = [_days(by_id[a].get("applied_at"), first_interview.get(a)) for a in ids if a in first_interview]

    decided = offers["accepted"] + offers["declined"] + offers["expired"]
    offer_summary = {"sent": sum(offers.values()), "accepted": offers["accepted"], "declined": offers["declined"],
                     "expired": offers["expired"], "waiting": offers["sent"], "withdrawn": offers["withdrawn"],
                     "acceptance_rate": _rate(offers["accepted"], decided)}

    source_rows: dict[str, Counter] = defaultdict(Counter)
    for app_id in ids:
        row = source_rows[_source(by_id[app_id])]
        row["applications"] += 1
        row["interviewed"] += reached[app_id] >= RANK["interview"]
        row["hired"] += reached[app_id] >= RANK["hired"]
    sources = sorted(({"key": key, "label": SOURCES.get(key, key.replace("_", " ").capitalize()), **row,
                       "hire_rate": _rate(row["hired"], row["applications"])} for key, row in source_rows.items()),
                     key=lambda r: -r["applications"])

    return {
        "date_from": start.isoformat(), "date_to": end.isoformat(),
        "job": {"id": job["_id"], "title": job["title"]} if job else None,
        "applications": total,
        "open": sum(1 for a in applications if a.get("stage") not in ("hired", "rejected")),
        "hired": counts[-1], "rejected": len(rejected),
        "stages": stages, "drop_off": drop_off,
        "time_to_hire": _stats([d for d in to_hire if d is not None]),
        "time_to_first_interview": _stats([d for d in to_interview if d is not None]),
        "offers": offer_summary, "sources": sources,
        "jobs": [] if job_id else _jobs(db, applications, reached, hired_at),
    }


def _jobs(db: Database, applications: list[dict], reached: dict, hired_at: dict) -> list[dict]:
    """Per job in the cohort; time to fill = first publication to the first confirmed hire among these applications."""
    grouped: dict[str, list[dict]] = defaultdict(list)
    for application in applications:
        grouped[application["job_id"]].append(application)
    jobs = {j["_id"]: j for j in db[JOBS].find({"_id": {"$in": list(grouped)}},
                                                {"title": 1, "status": 1, "openings": 1, "created_at": 1})}
    published = {}
    for entry in db[AUDIT_LOGS].find({"event": "job_published", "job_id": {"$in": list(grouped)}},
                                     {"job_id": 1, "created_at": 1}).sort("created_at", 1):
        published.setdefault(entry["job_id"], entry["created_at"])
    rows = []
    for job_id, items in grouped.items():
        job = jobs.get(job_id, {})
        hires = sorted(_aware(hired_at[a["_id"]]) for a in items if a["_id"] in hired_at and a.get("stage") == "hired")
        opened = published.get(job_id) or job.get("created_at")
        rows.append({
            "job_id": job_id, "title": job.get("title", "Deleted job"), "status": job.get("status"),
            "openings": job.get("openings") or 1, "applications": len(items),
            "interviewed": sum(1 for a in items if reached[a["_id"]] >= RANK["interview"]),
            "offers": sum(1 for a in items if reached[a["_id"]] >= RANK["offer"]),
            "hired": sum(1 for a in items if reached[a["_id"]] >= RANK["hired"]),
            "time_to_fill_days": round(_days(opened, hires[0]), 1) if hires and opened else None,
        })
    return sorted(rows, key=lambda r: (-r["applications"], r["title"]))
