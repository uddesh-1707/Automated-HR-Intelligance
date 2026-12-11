"""Rules path: deterministic answers for the common questions, one handler per specialist (no LLM needed).

Reads run straight away; changes become proposals the person confirms (``Turn.propose``).
"""

import re
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException
from pymongo.database import Database

from app.services import leave as leave_service
from app.services import recruitment_agent
from app.services.agent.base import HR_ROLES
from app.services.agent.turn import Turn
from app.services.attendance import IST, today_ist

# "as" starts a reason ("cancel it as I am unwell"), but not in "mark it as done" or "mark Asha as hired".
REASON_SPLIT = re.compile(r"\b(?:because(?:\s+of)?\b|due\s+to\b|(?:reason|note)\s*:|as\b(?!\s+(?:done|complete[d]?|finished|hired)\b))\s*", re.I)


def split_reason(message: str) -> tuple[str, str | None]:
    """'Apply CL on 12 Dec because of a wedding on 20 Dec' -> ('Apply CL on 12 Dec ', 'a wedding on 20 Dec')."""
    parts = REASON_SPLIT.split(message, maxsplit=1)
    if len(parts) == 1:
        return message, None
    reason = parts[1].strip(" :.-")
    return parts[0], reason or None



MONTHS = {name: index for index, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
MONTH_WORD = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
              r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
DATE_TOKEN = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|day after tomorrow|today|tomorrow|"
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH_WORD}|{MONTH_WORD}\s+\d{{1,2}}(?:st|nd|rd|th)?)\b", re.I)


def _parse_date(token: str, today: date) -> date | None:
    text = token.lower().strip()
    if text == "today":
        return today
    if text == "tomorrow":
        return today + timedelta(days=1)
    if text == "day after tomorrow":
        return today + timedelta(days=2)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    match = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]{3,9})", text) or None
    day_text, month_text = (match.group(1), match.group(2)) if match else (None, None)
    if not match:
        match = re.fullmatch(r"([a-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?", text)
        if not match:
            return None
        month_text, day_text = match.group(1), match.group(2)
    month = MONTHS.get(month_text[:3])
    if not month:
        return None
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, int(day_text))
        except ValueError:
            continue
        if candidate >= today - timedelta(days=60):  # "5 Jan" in December means next January
            return candidate
    return None


def parse_dates(message: str, today: date) -> list[date]:
    return [d for d in (_parse_date(m.group(0), today) for m in DATE_TOKEN.finditer(message)) if d]


GENERIC_WORDS = {"leave", "leaves", "day", "days", "time", "paid"}


def _leave_type_code(db: Database, message: str) -> str | None:
    text = message.lower()
    types = [t for t in leave_service.list_types(db) if t.active]
    for t in types:
        if re.search(rf"\b{re.escape(t.code.lower())}\b", text):
            return t.code
    for t in types:
        first_word = t.name.lower().split()[0]
        if len(first_word) >= 4 and first_word not in GENERIC_WORDS and re.search(rf"\b{re.escape(first_word)}\b", text):
            return t.code
    if re.search(r"\b(unpaid|without pay)\b", text):
        return next((t.code for t in types if not t.paid), None)
    return None


REQUEST_ID = re.compile(r"\b([0-9a-f]{24}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32})\b", re.I)


def _days(value: float) -> str:
    return f"{value:g} day" + ("" if value == 1 else "s")


def _requests_text(requests: list[dict], empty: str, with_ids: bool = False) -> str:
    if not requests:
        return empty
    lines = []
    for r in requests[:10]:
        when = r["start_date"] if r["start_date"] == r["end_date"] else f"{r['start_date']} to {r['end_date']}"
        who = f"{r['employee']}: " if with_ids else ""
        ref = f" (ref {r['id']})" if with_ids or r.get("can_cancel") else ""
        waiting = f", waiting for {r['waiting_for']}" if r.get("waiting_for") else ""
        lines.append(f"- {who}{r['type']} {when}, {_days(r['days'])}, {r['status']}{waiting}{ref}")
    return "\n".join(lines)


RECRUITER_LEAVE = ("Leave isn't part of the recruiter role. Each request goes to the employee's reporting manager; "
                   "HR managers and administrators handle escalations and overrides. Ask one of them if something is stuck.")


def help_text(user: dict) -> str:
    if user.get("role") in HR_ROLES:
        leave = ("I can show the pending leave queue (with who each request waits for), who's on leave today, " if user.get("role") != "recruiter"
                 else "I can show ")
        return (leave + "headcount, find people in the directory and your unread notifications. "
                + ("Reporting managers approve leave first; you handle escalations and overrides. " if user.get("role") != "recruiter" else "")
                + "For recruitment I can list jobs, "
                "summarize hiring, find candidates, shortlist, prepare interview schedules, prepare and send offers, confirm "
                "hires and change a candidate's stage. I can also show onboarding checklists and what a new joiner still has to submit. "
                "You confirm each change.")
    return ("I can help with your leave (balances, requests, applying or cancelling), attendance (today, this month, "
            "check in or out), payslips, documents, your onboarding checklist and notifications. Managers can review their "
            "team's leave and their new joiners' onboarding tasks. "
            "Try \"How many leaves do I have?\" or \"Apply CL tomorrow because of a family function\". "
            "Anything that changes a record waits for you to press Confirm.")


def _rules_leave(turn: Turn, message: str) -> str:
    text = message.lower()
    user = turn.user
    is_hr = user.get("role") in HR_ROLES
    request_id = REQUEST_ID.search(message)
    head = split_reason(message)[0].lower()
    decision = re.search(r"\b(approve|reject|decline)\b", head)
    if user.get("role") == "recruiter":
        return RECRUITER_LEAVE
    if decision and request_id:
        args = {"request_id": request_id.group(1), "decision": "approve" if decision.group(1) == "approve" else "reject",
                "note": split_reason(message)[1]}
        proposal = turn.propose("decide_leave", args)
        return f"{proposal['summary']}\nPress Confirm to record this decision."
    if is_hr:
        if re.search(r"\b(on leave|away|out of office|off today)\b", text):
            result = turn.read("on_leave_today")
            return (f"On leave today ({result['date']}):\n" + _requests_text(result["requests"], "", with_ids=False)) if result["requests"] \
                else "Nobody is on approved leave today."
        result = turn.read("hr_pending_leave")
        return (f"{result['total']} leave request(s) waiting for a decision:\n" + _requests_text(result["requests"], "", with_ids=True) +
                "\nSay \"approve <ref>\" or \"reject <ref> because …\".") if result["requests"] else "No leave requests are waiting for a decision."
    if re.search(r"\b(team|reports?|approvals|my approval|to approve|pending for me|waiting for me)\b", head):
        result = turn.read("team_pending_leave")
        return (f"{result['total']} request(s) from your team waiting for you:\n" + _requests_text(result["requests"], "", with_ids=True) +
                "\nSay \"approve <ref>\" or \"reject <ref> because …\".") if result["requests"] else "Nothing from your team is waiting for you."
    if re.search(r"\bcancel\b", head):
        if request_id:
            proposal = turn.propose("cancel_my_leave", {"request_id": request_id.group(1), "reason": split_reason(message)[1]})
            return f"{proposal['summary']}\nPress Confirm to cancel it."
        result = turn.read("my_leave_requests")
        open_ones = [r for r in result["requests"] if r["can_cancel"]]
        return ("Which one? Say \"cancel <ref>\":\n" + _requests_text(open_ones, "")) if open_ones else "You have no leave that can be cancelled."
    asking = re.match(r"\s*(is|are|was|did|has|have|which|show|list)\b", head) or re.search(r"\b(status|my requests|pending|still)\b", head)
    if re.search(r"\b(apply|book|take|request|need|want)\b", head) and not asking:
        return _rules_apply(turn, message)
    if re.search(r"\b(requests?|status|applied|history|upcoming|approved|rejected|declined|pending)\b", text):
        result = turn.read("my_leave_requests")
        return "Your leave this year:\n" + _requests_text(result["requests"], "You haven't applied for any leave this year.")
    result = turn.read("my_leave_balances")
    lines = [f"- {b['code']} ({b['name']}): " + ("no limit (unpaid)" if b["available"] is None else f"{b['available']:g} available")
             + (f", {b['pending']:g} pending" if b["pending"] else "") for b in result["balances"]]
    return f"Your leave balances for {result['year']}:\n" + "\n".join(lines) if lines else "You have no leave types set up yet. Ask HR."


def _rules_apply(turn: Turn, message: str) -> str:
    today = today_ist()
    head, reason = split_reason(message)  # the type and dates come from before the reason only
    code = _leave_type_code(turn.db, head)
    dates = parse_dates(head, today)
    if not code or not dates:
        missing = " and ".join(part for part, gone in (("the leave type (e.g. CL, SL, EL)", not code), ("the date(s)", not dates)) if gone)
        return f"I can prepare that. Please tell me {missing}, for example \"Apply CL on 12 Dec because of a family function\"."
    if len(dates) > 2:
        return "I found more than two dates. Please give one date, or a start and an end date, for example \"Apply EL from 12 Dec to 16 Dec\"."
    start, end = min(dates), max(dates)
    half = None
    if re.search(r"\bhalf[\s-]?day\b", head, re.I):
        end = start
        half = "second_half" if re.search(r"\b(second|afternoon|post[\s-]?lunch)\b", head, re.I) else "first_half"
    if not reason or len(reason) < 3:
        reason = "Requested through the HR assistant"
    proposal = turn.propose("apply_leave", {"leave_type_code": code, "start_date": start.isoformat(), "end_date": end.isoformat(),
                                            "half_day": half, "reason": reason[:1000]})
    return f"{proposal['summary']}\nPress Confirm to send it to your approver."


def _rules_attendance(turn: Turn, message: str) -> str:
    text = message.lower()
    question = re.search(r"\b(did i|have i|when|what time)\b", text)
    if re.search(r"check(?:\s+me)?[\s-]?out|clock(ed)? ?out", text) and not question:
        return turn.propose("check_out", {})["summary"] + "\nPress Confirm to check out."
    if re.search(r"check(?:\s+me)?[\s-]?in|clock(ed)? ?in", text) and not question:
        return turn.propose("check_in", {})["summary"] + "\nPress Confirm to check in."
    if re.search(r"\b(month\w*|lop|summary|absent|late days|how many)\b", text):
        s = turn.read("my_attendance_month")
        return (f"This month so far: {s.get('present', 0)} present, {s.get('half_day', 0)} half day(s), {s.get('absent', 0)} absent, "
                f"{s.get('late', 0)} late. LOP {s.get('lop_days', 0):g} day(s); paid days {s.get('paid_days', 0):g}.")
    t = turn.read("my_attendance_today")
    if not t["working_day"]:
        return f"Today ({t['date']}) is not a working day" + (f": {t['holiday']}." if t["holiday"] else ".")
    if t["checked_in"]:
        out = f", checked out at {t['checked_out']}" if t["checked_out"] else " (not checked out yet)"
        return f"Today ({t['date']}): checked in at {t['checked_in']}{' (late)' if t['late'] else ''}{out}. Status: {t['status'].replace('_', ' ')}."
    return f"You haven't checked in today ({t['date']}). Work starts at {t['work_start']}. Say \"check in\" and I'll prepare it."


def _rules_payroll(turn: Turn) -> str:
    if turn.user.get("role") in HR_ROLES:
        return "Payroll runs are on the Payroll page (administrators only). I don't show salary figures in chat."
    result = turn.read("my_payslips")
    if not result["payslips"]:
        return "You don't have any finalized payslips yet."
    p = result["payslips"][0]
    return (f"Your latest payslip ({p['month']}): net pay ₹{p['net_pay']:,}, gross ₹{p['gross_earnings']:,}, deductions ₹{p['total_deductions']:,} "
            f"(TDS ₹{p['tds']:,}). Paid days {p['paid_days']:g}, LOP {p['lop_days']:g}. Download the PDF from My payslips.")


def _rules_documents(turn: Turn, message: str) -> str:
    if turn.user.get("role") in HR_ROLES:
        return "Employee documents are on the Documents page; expiring ones are flagged there and in your notifications."
    result = turn.read("my_documents")
    items = result["documents"]
    if re.search(r"expir", message, re.I):
        limit = (today_ist() + timedelta(days=60)).isoformat()
        items = [d for d in items if d["expires_on"] and str(d["expires_on"]) <= limit]
        if not items:
            return "None of your documents expire in the next 60 days."
    if not items:
        return "You have no documents on file yet. Upload them from My documents."
    return "Your documents:\n" + "\n".join(
        f"- {d['title']} ({d['type']}): {d['status']}" + (f", expires {d['expires_on']}" if d["expires_on"] else "") for d in items[:15])


def _rules_people(turn: Turn, message: str) -> str:
    if turn.user.get("role") not in HR_ROLES:
        return "I can only show your own records. Your manager and team are on your profile page."
    if re.search(r"\b(headcount|how many (employees|people))\b", message, re.I):
        s = turn.read("headcount")
        return f"{s['total']} employee records: " + ", ".join(f"{count} {status.replace('_', ' ')}" for status, count in s["by_status"].items()) + "."
    match = re.search(r"\b(?:who is|find|search(?: for)?|look ?up|details of|about)\s+(.+)", message, re.I)
    query = (match.group(1) if match else "").strip(" ?.!\"'")
    if not query:
        return "Who should I look for? Give a name, email or employee code."
    result = turn.read("search_people", {"query": query[:100]})
    if not result["people"]:
        return f"No one matches \"{query}\"."
    return f"{result['total']} match(es):\n" + "\n".join(
        f"- {p['name']} ({p['code']}), {p['designation'] or 'no designation'}, {p['department'] or 'no department'}, {p['status'].replace('_', ' ')}"
        for p in result["people"])


def _rules_notifications(turn: Turn) -> str:
    result = turn.read("my_notifications")
    if not result["items"]:
        return "You're all caught up: no unread notifications."
    return f"You have {result['unread']} unread notification(s):\n" + "\n".join(f"- {n['title']}" for n in result["items"][:10])




# --- Recruitment (HR) ----------------------------------------------------------------------------

APPLICATION_ID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
SCHEDULE_VERB = re.compile(r"\b(schedule|reschedule|book)\b", re.I)
QUESTION_START = re.compile(r"^\s*(how|what|why|which|who|when|where|is|are|was|were|did|does|do|can|could)\b", re.I)
STAGE_WORDS = [
    ("needs_review", r"needs?[\s_-]?review|unreviewed|new"), ("screening", r"screening"), ("offer", r"offer"),
    ("hired", r"hired?"), ("rejected", r"reject\w*"), ("interview", r"interview(?:ing)?(?: stage)?"),
]
CANDIDATE_NOUN = r"(?:candidates?|applicants?|applications?|resumes?|cvs?|profiles?)"
RECRUITMENT_HELP = ("For recruitment I can list jobs, give a hiring summary or the hiring funnel (conversion, time to hire, "
                    "offer acceptance, sources), find candidates and applications, show interview "
                    "outcomes, prepare interview schedules, shortlist applicants, move a candidate to another stage and create draft "
                    "job postings. Changes wait for you to press Confirm. Try \"hiring summary\" or \"shortlist candidates for Backend Engineer\".")
EMAIL_HELP = ("I can draft candidate emails when an AI model is set up for the assistant. Without one, write the email on the "
              "candidate's page under Email drafts; nothing is sent until you approve it there.")


def _stage(text: str, after_to: bool = False) -> str | None:
    """The application stage a message names. ``after_to`` reads only what follows "to" ("move X to screening")."""
    if after_to:
        match = re.search(r"\b(?:to|into|as)\s+(.+)$", text, re.I)
        text = match.group(1) if match else ""
    for stage, pattern in STAGE_WORDS:
        if re.search(rf"\b(?:{pattern})\b", text, re.I):
            return stage
    return None


# "reject Prathmesh Bavge": a candidate named without an application ref. The name is checked against candidates
# before anything uses it, so "reject the rest" or a leave request never turns into a candidate search.
CANDIDATE_REJECT = re.compile(r"^\s*(?:please\s+)?(?:reject|decline)\s+(?:the\s+)?(?:(?:candidate|applicant)\s+)?"
                              r"(?P<name>[^\W\d_][^\W\d_ .'-]*(?:[ .'-]+[^\W\d_][^\W\d_.'-]*){0,5})\s*[.!]?\s*$", re.I)


def rejected_candidate_name(head: str) -> str | None:
    match = CANDIDATE_REJECT.match(head)
    return match.group("name").strip() if match else None


def _applications_text(results: list[dict]) -> str:
    lines = []
    for item in results[:10]:
        score = f", ATS {item['ats_score']:g}/100" if isinstance(item.get("ats_score"), (int, float)) else ""
        lines.append(f"- {item['candidate_name']} · {item['job_title']} · {str(item.get('stage') or '').replace('_', ' ')}{score} "
                     f"(ref {item['application_id']})")
    return "\n".join(lines)


def _search_query(head: str) -> str | None:
    """What to search applications for: a name or job words, without the filler around them."""
    match = re.search(rf"\b{CANDIDATE_NOUN}\b\s*(?:for|named|called|matching|from|of)?\s*(?:the\s+)?(.*)$", head, re.I)
    rest = match.group(1) if match else ""
    if not rest.strip():
        before = re.search(rf"\b(?:find|search(?:\s+for)?|look\s*up|show(?:\s+me)?|get)\s+(.+?)(?:'s)?\s+{CANDIDATE_NOUN}\b", head, re.I)
        rest = before.group(1) if before else ""
    rest = re.sub(rf"\b(?:in|at|with)\s+(?:the\s+)?(?:{'|'.join(p for _, p in STAGE_WORDS)})(?:\s+stage)?\b", " ", rest, flags=re.I)
    rest = re.sub(r"\b(?:top|best|first)\s+\d+\b|\b(?:all|the|job|role|position|stage|please|now|today|list)\b|[?.!]", " ", rest, flags=re.I)
    rest = " ".join(rest.split())
    return rest[:200] or None


# Pipeline order and plain wording for application stages in the hiring summary.
STAGE_PHRASES = {"needs_review": "waiting for review", "screening": "in screening", "interview": "at the interview stage",
                 "offer": "with an offer", "hired": "hired", "rejected": "rejected"}
JOB_STATUS_ORDER = ("published", "draft", "closed")


def _count(n: int, singular: str, plural: str | None = None) -> str:
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def _hiring_summary_text(result: dict) -> str:
    """'Hiring summary for all jobs (3 jobs, all closed). Applications: 13 (9 waiting for review, 4 at the interview stage). …'"""
    by_status = {status: n for status, n in (result.get("jobs_by_status") or {}).items() if n}
    statuses = sorted(by_status, key=lambda s: (JOB_STATUS_ORDER.index(s) if s in JOB_STATUS_ORDER else len(JOB_STATUS_ORDER), s))
    if result.get("job_title"):
        heading = f"Hiring summary for {result['job_title']}" + (f" ({statuses[0]})" if statuses else "")
    elif not by_status:
        heading = "Hiring summary for all jobs (no job postings yet)"
    else:
        total_jobs = sum(by_status.values())
        if len(statuses) == 1:
            detail = statuses[0] if total_jobs == 1 else f"all {statuses[0]}"
        else:
            detail = ", ".join(f"{by_status[s]} {s}" for s in statuses)
        heading = f"Hiring summary for all jobs ({_count(total_jobs, 'job')}, {detail})"

    stages = result["applications_by_stage"]
    total = sum(stages.values())
    ordered = [s for s in STAGE_PHRASES if stages.get(s)] + sorted(s for s in stages if s not in STAGE_PHRASES and stages[s])
    parts = ", ".join(f"{stages[s]} {STAGE_PHRASES.get(s, s.replace('_', ' '))}" for s in ordered)
    applications = f"Applications: {total} ({parts})." if total else "No applications yet."

    interviews = (f"Interviews: {result['upcoming_interviews']} upcoming, "
                  f"{result['awaiting_evaluation']} waiting for an evaluation, {result['on_hold']} on hold.")
    emails = result["emails_not_delivered"]
    email_line = (f" {_count(emails, 'interview email')} not delivered: check them in Recruitment." if emails
                  else " No undelivered interview emails.")
    return f"{heading}. {applications} {interviews}{email_line}"


def _job_title(head: str) -> str | None:
    match = re.search(r"\b(?:for|called|titled|named|as)\s+(?:an?\s+|the\s+)?[\"']?(.+?)[\"']?\s*[?.!]*$", head, re.I)
    if match:
        return match.group(1).strip()[:180] or None
    match = re.search(r"\b(?:job|posting|role|position|opening|vacancy)\s*:\s*(.+)$", head, re.I)
    return match.group(1).strip(" \"'")[:180] if match else None


# Where a job title ends and HR's extra details start: "QA Lead with 3-5 years, skills: Selenium".
TITLE_END = re.compile(r"\s*(?:[,;(]|\s(?:with|having|requiring|needing|that needs|skills?|deadline|apply by|experience|exp)\b|"
                       r"\sin\s+(?:the\s+)?[\w&\- ]+?\s+(?:team|department|dept)\b|\s(?:department|team)\s*:)", re.I)
EXPERIENCE_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)", re.I)
EXPERIENCE_MIN = re.compile(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)", re.I)
# A skills list runs until the next detail ("…, in the Finance team", "…, deadline 15 Jan") or the end of a sentence.
SKILLS_END = r"(?=;|\.\s|\.$|$|,?\s+(?:preferred|nice|bonus|deadline|apply by|closes?|last date|in the|in|for the|department|team)\b)"
PREFERRED_SKILLS = re.compile(rf"\b(?:preferred|nice[- ]to[- ]have|bonus)\s+skills?\s*(?::|-|like|such as|including)?\s*(.+?){SKILLS_END}", re.I)
REQUIRED_SKILLS = re.compile(rf"\b(?:required\s+)?skills?\s*(?::|-|like|such as|including|in)\s*(.+?){SKILLS_END}", re.I)
def _skills(text: str) -> list[str]:
    return [item.strip(" .") for item in re.split(r",|/|\band\b", text) if item.strip(" .")][:20]


def _job_details(message: str, today: date) -> dict:
    """Details HR typed with the request ("with 3-5 years, skills: Selenium, Pytest, in the QA team, deadline 15 Jan").

    Whatever is not here, the assistant suggests (``prepare_job_draft``).
    """
    details: dict = {}
    if match := EXPERIENCE_RANGE.search(message):
        details["minimum_experience"] = min(float(match.group(1)), float(match.group(2)))
    elif match := EXPERIENCE_MIN.search(message):
        details["minimum_experience"] = float(match.group(1))
    preferred = PREFERRED_SKILLS.search(message)
    if preferred:
        details["preferred_skills"] = _skills(preferred.group(1))
    for match in REQUIRED_SKILLS.finditer(message):
        if not (preferred and preferred.start() <= match.start() < preferred.end()):
            details["required_skills"] = _skills(match.group(1))
            break
    if match := re.search(r"\b(?:in|for)\s+(?:the\s+)?([\w&\- ]{2,60}?)\s+(?:team|department|dept)\b|"
                          r"\b(?:department|team)\s*:\s*([\w&\- ]{2,60})", message, re.I):
        details["department"] = (match.group(1) or match.group(2)).strip()
    if match := re.search(r"\b(?:deadline|apply by|closes?(?: on)?|last date)\s*(?:is|of|on|by|:)?\s*([^,;]+)", message, re.I):
        dates = parse_dates(match.group(1), today)
        if dates:
            details["deadline"] = datetime.combine(dates[0], time(23, 59), tzinfo=IST).isoformat()
    return details


def proposal_reply(action: dict) -> str:
    """What to tell the person about a stored proposal (also used when the LLM couldn't finish its answer)."""
    return action["summary"] + "\nPress Confirm to go ahead."


# Questions about the automatic screening ("who should I shortlist for Data Analyst?"), not a request to run it again.
SCREENING_QUESTION = re.compile(
    r"\bwho should (?:i|we) (?:shortlist|interview|move|consider|pick)\b|\b(?:screening|match(?:ing)?) (?:results?|scores?|ranking)\b|"
    r"\b(?:ai|screening|your) recommendations?\b|\bwhat (?:does|do) (?:the )?(?:ai|screening) recommend\b|\bbest match(?:es)?\b|"
    r"\bmatch (?:%|percent(?:age)?)", re.I)
RECOMMENDATION_LABELS = {"shortlist": "shortlist", "review": "review", "not_a_fit": "not a fit", "pending": "not screened yet"}


def _screening_job(head: str) -> str | None:
    """The job in "accept the recommendations for Data Analyst and reject the rest": the title ends at the next clause."""
    title = _job_title(head)
    if not title:
        return None
    return re.split(r"\s+(?:and|but|then)\s+|[,;]", title, maxsplit=1)[0].strip(" \"'") or None


def _screening_text(result: dict) -> str:
    counts, waiting = result["counts"], result["waiting_to_accept"]
    text = (f"Screening for {result['job_title']}: {counts['shortlist']} to shortlist, {counts['review']} to review, "
            f"{counts['not_a_fit']} not a fit" + (f", {counts['pending']} not screened yet" if counts.get("pending") else "") + ".")
    if not result["results"]:
        return text + " No open applications."
    for row in result["results"]:
        match = "no score" if row["match"] is None else f"{row['match']:g}%"
        moved = " (moved by the job's rule)" if row["moved_by_rule"] else ""
        text += (f"\n- {row['candidate_name'] or 'Unnamed'}: {match}, "
                 f"{RECOMMENDATION_LABELS.get(row['recommendation'], row['recommendation'])}, "
                 f"{str(row['stage']).replace('_', ' ')}{moved} (ref {row['application_id']})")
    text += (f"\nAuto-screen is on: {result['auto_screen_min_match']:g}% or more moves to Screening by itself." if result["auto_screen"]
             else "\nAuto-screen is off for this job (turn it on in the job's Screening panel on the Recruitment page).")
    if waiting["shortlist"] or waiting["not_a_fit"]:
        text += (f"\n{waiting['shortlist']} waiting to move to Screening, {waiting['not_a_fit']} not a fit. Say \"accept the "
                 f"recommendations for {result['job_title']}\" to move them (add \"and reject the rest\" to reject the not-a-fit ones).")
    return text


_JOB_NOUN = r"(?:job|posting|role|position|opening|vacancy)"
CREATE_JOB = re.compile(rf"\b(?:create|add|open|draft|post)\s+(?:a|an|another)\b.{{0,25}}\b{_JOB_NOUN}\b|\bnew\s+(?:\w+\s+)?{_JOB_NOUN}\b|"
                        rf"\b(?:create|add|post)\s+{_JOB_NOUN}\b")
PUBLISH_JOB = re.compile(r"\bpublish\s+(?:the\s+)?(?:job\s+(?:posting\s+)?(?:for\s+)?|posting\s+(?:for\s+)?)?(?P<job>.+?)"
                         r"(?=\s+(?:with|at|and|using|so|now)\b|\s*\d+(?:\.\d+)?\s*%|[.!]?\s*$)", re.I)
PERCENT = re.compile(r"(\d{2,3}(?:\.\d+)?)\s*%")
THIS_JOB = re.compile(r"^(?:it|this|that|this one|that one|the job|this job|that job|the posting|the draft|this draft)$", re.I)


def _drafted_job(turn: Turn) -> str | None:
    """The job drafted most recently in this chat: "publish it" right after drafting means that one."""
    from app.models import AGENT_ACTIONS
    action = turn.db[AGENT_ACTIONS].find_one(
        {"conversation_id": turn.conversation_id, "user_id": turn.user["_id"], "tool": "create_job_draft",
         "status": {"$in": ["executed", "proposed"]}}, {"args.title": 1}, sort=[("created_at", -1)])
    return ((action or {}).get("args") or {}).get("title")


def _publish_reply(turn: Turn, head: str) -> str:
    match = PUBLISH_JOB.search(head)
    job = (match.group("job").strip(" .,!") if match else "")
    if not job or THIS_JOB.match(job):
        job = _drafted_job(turn) or ""
    if not job:
        return "Which job should I publish? Say \"publish <job title>\", for example \"publish DevOps Engineer with 60% matching\"."
    percent = PERCENT.search(head)
    args = {"job": job, **({"auto_screen_min_match": float(percent.group(1))} if percent else {})}
    return proposal_reply(turn.propose("publish_job", args))


SETUP_ROUNDS = re.compile(
    r"\b(?:set\s*up|setup|configure|create|add|define|plan|design|make)\b.{0,60}\b(?:interview\s+)?rounds?\b|"
    r"\b(?:set\s*up|setup|configure)\s+(?:the\s+|an?\s+)?interviews?\b|"
    r"\binterview\s+(?:process|pipeline|panel|rounds)\s+for\b", re.I)
OUTCOMES = [("failed", re.compile(r"\b(?:failed|fails|did(?:n't| not) (?:pass|clear)|not (?:passed|cleared))\b")),
            ("on_hold", re.compile(r"\bon hold\b")),
            ("passed", re.compile(r"\b(?:passed|passes|cleared|clears)\b"))]
# Wording that schedules interviews rather than defining rounds ("arrange interviews", "create a schedule").
SCHEDULING = re.compile(r"\b(?:re)?schedul\w*\b|\bbook\b|\b(?:arrange|organi[sz]e|plan)\b.{0,40}\binterviews?\b", re.I)  # includes everything SCHEDULE_VERB matches
# Asking about outcomes ("show candidates who passed"), not reporting one.
LISTING = re.compile(r"^\s*(?:show|list|display|view|see|find|get|give|tell)\b|\b(?:who|which|candidates|applicants|everyone|anyone)\b", re.I)
INTERVIEW_WORD = re.compile(r"\b(?:interview|round|technical|tech|hr|coding|final|screen)\b")


def _outcome(lower: str) -> str | None:
    if not INTERVIEW_WORD.search(lower):
        return None
    return next((name for name, pattern in OUTCOMES if pattern.search(lower)), None)


def _job_without_rounds(turn: Turn, message: str) -> dict | None:
    from app.api.v1.interview_workflow import _resolve_job_candidates
    job, _ = _resolve_job_candidates(turn.db, message, None)
    return job if job is not None and not job.get("interview_rounds") and turn.can("set_interview_rounds") else None


def _rounds_reply(turn: Turn, message: str, schedule: bool, job: dict | None = None) -> str:
    from app.api.v1.interview_workflow import _resolve_job_candidates
    from app.services.agent.interview_setup import parse_rounds
    if job is None:
        job, matches = _resolve_job_candidates(turn.db, message, None)
        if job is None:
            titles = ", ".join(j["title"] for j in matches[:5]) if matches else ""
            return "Which job are the interviews for?" + (f" For example: {titles}." if titles else "")
    rounds = parse_rounds(message, job["title"])
    proposal = turn.propose("set_interview_rounds", {"job": job["_id"], "rounds": rounds, "schedule_after": schedule})
    args = proposal["args"]
    asked = [name for name in ("people", "time") if name in turn.consulted]
    intro = (f"{job['title']} has no interview rounds yet, so let's set them up first. " if schedule and not job.get("interview_rounds")
             else "")
    if asked:
        intro += ("I asked People who could interview" + (" and Leave and attendance who is away in the next two weeks" if "time" in asked else "")
                  + ". ")
    notes = " ".join(args.get("notes") or [])
    after = " Accept saves them and prepares the schedule." if schedule else " Accept saves them."
    return f"{intro}{proposal['summary']}{(' ' + notes) if notes else ''}\nReview the rounds on the card: Edit to change them.{after}"


DECISION = re.compile(r"\bready for (?:an? |the )?offer\b|\boffer decision\b|\bdecision summary\b|"
                      r"\bhow did\b.+\bdo\b|\bwhere does\b.+\bstand\b", re.I)
DECISION_NAME = re.compile(r"(?:\bsummary (?:for|of)|\bhow did|\bwhere does|^\s*(?:is|was|has))\s+"
                           r"(?P<name>[A-Za-z][\w.'-]*(?:\s+(?!ready\b|do\b|stand\b|in\b|for\b|now\b)[A-Za-z][\w.'-]*){0,3})", re.I)
VERDICT_TEXT = {"ready_for_offer": "passed every round and is ready for an offer decision", "not_selected": "was not selected in a round",
                "on_hold": "is on hold after a round", "awaiting_feedback": "is waiting for interview feedback",
                "scheduled": "has the next interview booked", "in_progress": "is between rounds",
                "not_started": "hasn't been interviewed yet", "no_rounds": "is applying to a job with no interview rounds yet",
                "offer": "is at the offer stage", "hired": "is hired", "rejected": "was rejected"}


def decision_candidate_name(head: str) -> str | None:
    """The person a decision question is about ("is Asha ready for an offer", "where does Asha stand")."""
    if not DECISION.search(head):
        return None
    match = DECISION_NAME.search(head)
    return match.group("name").strip() if match else None


def _decision_reply(turn: Turn, head: str) -> str:
    ref = APPLICATION_ID.search(head)
    name = ref.group(0) if ref else decision_candidate_name(head)
    if not name:
        return "Which candidate? For example \"is Asha Patil ready for an offer?\""
    result = turn.read("candidate_decision", {"candidate": name})
    if result.get("matches"):
        return f"{result['question']}\n{_applications_text(result['matches'])}"
    lines = []
    for row in result["rounds"]:
        rated = f" (rating {row['rating']}/5)" if row.get("rating") is not None else ""
        lines.append(f"- {row['name']}: {(row['outcome'] or row['status']).replace('_', ' ')}{rated}")
    rounds = "\n".join(lines)
    rating = f", average rating {result['average_rating']}/5" if result.get("average_rating") is not None else ""
    return (f"{result['candidate_name']} ({result['job_title']}) {VERDICT_TEXT.get(result['verdict'], result['verdict'])}: "
            f"{result['rounds_passed']} of {result['rounds_total']} rounds passed{rating}.\n{rounds}\nNext: {result['next_step']}").strip()


OFFER_SEND = re.compile(r"\b(?:send|resend|e-?mail)\b.{0,40}\boffer\b", re.I)
OFFER_PREPARE = re.compile(r"\b(?:prepare|draft|create|make|start|extend|raise)\b.{0,40}\boffer\b", re.I)
OFFER_STATUS = re.compile(r"\boffer status\b|\bstatus of\b.{0,30}\boffer\b|"
                          r"\b(?:has|did)\b.+\b(?:accept|decline|answer|respond|reply|replied|sign)\w*\b.{0,25}\boffer\b", re.I)
OFFER_NAME = re.compile(r"\b(?:to|for|of)\s+(?P<name>[^\W\d_][\w.'-]*(?:\s+(?!on\b|with\b|joining\b|from\b|by\b|starting\b|as\b)"
                        r"[^\W\d_][\w.'-]*){0,3})", re.I)
OFFER_SUBJECT = re.compile(r"^\s*(?:has|did)\s+(?P<name>[^\W\d_][\w.'-]*(?:\s+(?!accept|decline|answer|respond|reply|replied|sign)"
                           r"[^\W\d_][\w.'-]*){0,3})", re.I)


def offer_candidate_name(head: str) -> str | None:
    """The candidate an offer request names: "send the offer to Asha", "has Asha accepted the offer"."""
    if not (OFFER_SEND.search(head) or OFFER_PREPARE.search(head) or OFFER_STATUS.search(head)):
        return None
    match = OFFER_SUBJECT.search(head) or OFFER_NAME.search(head.split("offer", 1)[-1]) or OFFER_NAME.search(head)
    name = match.group("name").strip() if match else None
    return None if name and name.lower() in ("the", "an", "a", "her", "him", "them", "this", "that") else name


def _offer_reply(turn: Turn, head: str) -> str | None:
    ref = APPLICATION_ID.search(head)
    name = ref.group(0) if ref else offer_candidate_name(head)
    if OFFER_STATUS.search(head) and not OFFER_SEND.search(head) and not OFFER_PREPARE.search(head):
        if not name:
            return "Whose offer? For example \"offer status for Asha Patil\"."
        result = turn.read("offer_status", {"candidate": name})
        if result.get("matches"):
            return f"{result['question']}\n{_applications_text(result['matches'])}"
        offer = result.get("offer")
        if not offer:
            return f"{result['candidate']} has no offer yet. Next: {result['next_step']}"
        deadline = ""
        if offer["status"] == "sent" and offer.get("expires_at"):
            deadline = f", open until {_ist_day(offer['expires_at'])}"
        viewed = " The candidate has opened it." if offer["status"] == "sent" and offer.get("candidate_viewed") else ""
        return (f"{result['candidate']}: offer {offer['code']} (version {offer['version']}) is {offer['status_text'].lower()}{deadline}."
                f"{viewed} Next: {result['next_step']}")
    if not name:
        return "Which candidate? For example \"prepare an offer for Asha Patil\"."
    if OFFER_SEND.search(head):
        return proposal_reply(turn.propose("send_offer", {"candidate": name}))
    args: dict = {"candidate": name}
    dates = parse_dates(head, today_ist())
    if dates:
        args["joining_date"] = dates[0].isoformat()
    return proposal_reply(turn.propose("prepare_offer", args))


HIRE_WORDS = re.compile(r"\bconfirm\w*\s+(?:the\s+)?hir(?:e|ing)\b|^\s*(?:please\s+)?hire\b|\bconfirm\b.{1,60}'s\s+hire\b", re.I)
_HIRE_NAME = r"[^\W\d_][\w.'-]*(?:\s+(?!and\b|as\b|for\b|with\b|from\b|today\b|now\b|please\b)[^\W\d_][\w.'-]*){0,3}"
HIRE_NAME = re.compile(rf"\bconfirm\w*\s+(?:the\s+)?hir(?:e|ing)\s+(?:of\s+|for\s+)?(?P<a>{_HIRE_NAME})|"
                       rf"\bconfirm\s+(?P<b>{_HIRE_NAME})'s\s+hire\b|^\s*(?:please\s+)?hire\s+(?P<c>{_HIRE_NAME})", re.I)


def _hire_reply(turn: Turn, head: str) -> str:
    ref = APPLICATION_ID.search(head)
    found = HIRE_NAME.search(head)
    name = ref.group(0) if ref else next((g for g in found.groups() if g), None) if found else None
    if not name:
        return "Whose hire? For example \"confirm the hire of Asha Patil\" (after they accepted the offer)."
    return proposal_reply(turn.propose("confirm_hire", {"candidate": name}))


def _ist_day(value) -> str:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return moment.astimezone(IST).strftime("%d %b %Y") if moment.tzinfo else moment.strftime("%d %b %Y")


FUNNEL = re.compile(r"\b(?:funnel|conversion(?:\s+rates?)?|time[- ]to[- ](?:hire|fill)|(?:offer\s+)?acceptance\s+rates?|"
                    r"(?:hiring|recruit\w*)\s+(?:analytics|metrics|stats|statistics|kpis?|numbers)|analytics|drop[- ]?offs?|"
                    r"sources?\s+of\s+(?:hires?|candidates|applicants|applications)|"
                    r"where\s+do\s+(?:our\s+|the\s+)?(?:candidates|applicants|applications)\s+come\s+from)\b", re.I)
FUNNEL_PERIOD = re.compile(r"\b(?:in\s+|for\s+|over\s+)?(?:the\s+)?(?:last|past|previous)\s+(\d{1,3})\s+(days?|weeks?|months?)\b|"
                           r"\b(?:in\s+|for\s+|over\s+)?(?:the\s+)?(?:last|past|this)\s+(week|month|quarter|year)\b", re.I)
PERIOD_DAYS = {"day": 1, "week": 7, "month": 30, "quarter": 90, "year": 365}


def _funnel_days(head: str) -> tuple[int, str]:
    match = FUNNEL_PERIOD.search(head)
    if not match:
        return 90, head
    if match.group(1):
        days = int(match.group(1)) * PERIOD_DAYS[match.group(2).lower().rstrip("s")]
    else:
        days = PERIOD_DAYS[match.group(3).lower()]
    return min(max(days, 7), 730), (head[:match.start()] + head[match.end():]).strip()


def _funnel_text(result: dict) -> str:
    scope = f"for {result['job']['title']}" if result.get("job") else "all jobs"
    lines = [f"Hiring funnel, applications from {result['date_from']} to {result['date_to']} ({scope}):"]
    if not result["applications"]:
        return lines[0] + " no applications in that period."
    steps = []
    for stage in result["stages"]:
        rate = f" ({stage['from_previous']:g}%)" if stage.get("from_previous") is not None else ""
        steps.append(f"{stage['label']} {stage['count']}{rate}")
    lines.append("- " + " → ".join(steps) + f". Open: {result['open']}, rejected: {result['rejected']}.")
    dropped = [f"{d['label'].lower()} {d['rejected']}" for d in result["drop_off"] if d["rejected"]]
    if dropped:
        lines.append("- Rejected after: " + ", ".join(dropped) + ".")
    hire, first = result["time_to_hire"], result["time_to_first_interview"]
    if hire["count"]:
        lines.append(f"- Time to hire: median {hire['median_days']:g} days (average {hire['average_days']:g}, {hire['count']} hire(s)).")
    if first["count"]:
        lines.append(f"- Time to first interview: median {first['median_days']:g} days.")
    offers = result["offers"]
    if offers["sent"]:
        rate = f"; acceptance rate {offers['acceptance_rate']:g}%" if offers["acceptance_rate"] is not None else ""
        lines.append(f"- Offers: {offers['sent']} sent, {offers['accepted']} accepted, {offers['declined']} declined, "
                     f"{offers['expired']} expired, {offers['waiting']} waiting{rate}.")
    if result["sources"]:
        lines.append("- Sources: " + ", ".join(f"{s['label']} {s['applications']} ({s['hired']} hired)" for s in result["sources"]) + ".")
    for job in result.get("jobs", [])[:5]:
        fill = f", filled in {job['time_to_fill_days']:g} days" if job.get("time_to_fill_days") is not None else ""
        lines.append(f"- {job['title']}: {job['applications']} applications, {job['interviewed']} interviewed, "
                     f"{job['hired']} hired{fill}.")
    return "\n".join(lines)


def _funnel_reply(turn: Turn, head: str) -> str:
    days, rest = _funnel_days(head)
    title = _job_title(rest)
    if title and title.lower().strip(" .?") in ("all jobs", "all", "everything", "all roles", "all positions"):
        title = None
    return _funnel_text(turn.read("hiring_funnel", {"days": days, **({"job": title} if title else {})}))


def _rules_recruitment(turn: Turn, message: str) -> str:
    head = split_reason(message)[0].strip()
    lower = head.lower()
    application = APPLICATION_ID.search(head)
    if re.match(r"\s*how (?:do|can|should|would) (?:i|we)\b", lower):  # asking how, not asking for it
        return RECRUITMENT_HELP
    if FUNNEL.search(head):
        return _funnel_reply(turn, head)
    if HIRE_WORDS.search(head):
        return _hire_reply(turn, head)
    if (OFFER_SEND.search(head) or OFFER_PREPARE.search(head) or OFFER_STATUS.search(head)) and not DECISION.search(head):
        return _offer_reply(turn, head)
    if DECISION.search(head):
        return _decision_reply(turn, head)
    scheduling = bool(SCHEDULING.search(head))
    if SETUP_ROUNDS.search(head) and not QUESTION_START.match(head) and not scheduling:
        return _rounds_reply(turn, message, schedule=False)
    outcome = _outcome(lower)
    if outcome and not scheduling and not QUESTION_START.match(head) and not LISTING.search(head) and not application:
        proposal = turn.propose("record_interview_outcome", {"candidate": head[:200], "outcome": outcome,
                                                             **({"notes": split_reason(message)[1][:2000]} if split_reason(message)[1] else {})})
        return proposal_reply(proposal)
    if scheduling and not QUESTION_START.match(head):
        job = _job_without_rounds(turn, message)
        if job is not None:  # nothing to schedule yet: set the rounds up first, and prepare the schedule on Accept
            return _rounds_reply(turn, message, schedule=True, job=job)
        result = turn.read("prepare_interview_schedule", {"instruction": message.strip()[:1000]})
        return recruitment_agent._schedule_answer(result)
    if re.search(r"\bpublish\b", lower) and not QUESTION_START.match(head) and not CREATE_JOB.search(lower):
        return _publish_reply(turn, head)
    if application and re.search(r"\b(move|mark|set|change|advance|reject|put|promote)\b", lower):
        # "as" also starts a reason ("... as he declined"), so "mark X as offer" loses its stage from the head: read it back.
        after_as = re.search(r"\bas\s+(?:an?\s+|the\s+)?(\w+(?:[\s_-]\w+)?)", message, re.I)
        stage = "rejected" if re.search(r"\breject", lower) else (
            _stage(head, after_to=True) or (_stage(after_as.group(1)) if after_as else None))
        if not stage:
            return "Which stage should it move to: needs review, screening, offer, hired or rejected?"
        proposal = turn.propose("set_application_stage", {"application_id": application.group(0), "stage": stage})
        return f"{proposal['summary']}\nPress Confirm to change the stage."
    name = None if application else rejected_candidate_name(head)
    if name:
        found = [row for row in turn.read("search_applications", {"query": name, "limit": 10}).get("results", [])
                 if name.lower() in str(row.get("candidate_name") or "").lower()]
        open_ones = [row for row in found if row.get("stage") != "rejected"]
        if len(open_ones) == 1:
            proposal = turn.propose("set_application_stage", {"application_id": open_ones[0]["application_id"], "stage": "rejected"})
            return f"{proposal['summary']}\nPress Confirm to change the stage."
        if open_ones:
            return f"{name} matches several applications. Which one?\n{_applications_text(open_ones)}\nSay \"reject application <ref>\"."
        if found:
            return f"{found[0]['candidate_name']}'s application is already rejected."
    if application:
        item = turn.read("application_details", {"application_id": application.group(0)})
        missing = ", ".join(str(m) for m in item.get("missing_criteria", [])[:5]) or "none recorded"
        score = f"ATS {item['ats_score']:g}/100" if isinstance(item.get("ats_score"), (int, float)) else "not scored yet"
        return (f"{item['candidate_name']} applied for {item['job_title']}: stage {str(item.get('stage') or '').replace('_', ' ')}, {score}. "
                f"Missing criteria: {missing}.")
    if re.search(r"\brecommend", lower) and re.search(r"\b(accept|apply|approve|move|advance|go ahead)\b", lower) \
            and not QUESTION_START.match(head):
        proposal = turn.propose("accept_screening", {"job": _screening_job(head),
                                                     "include_not_a_fit": bool(re.search(r"\breject", lower))})
        return proposal_reply(proposal)
    if SCREENING_QUESTION.search(lower):
        return _screening_text(turn.read("screening_results", {"job": _screening_job(head)}))
    if re.search(r"\bemails?\b", lower):
        return EMAIL_HELP
    if re.search(r"\b(shortlist|rank|re-?rank|screen)\b", lower) and not QUESTION_START.match(head):
        limit = re.search(r"\btop\s+(\d{1,3})\b", lower)
        proposal = turn.propose("shortlist_candidates", {
            "job": _job_title(head), "limit": int(limit.group(1)) if limit else None,
            "move_to_screening": bool(re.search(r"\b(move|advance|promote)\b", lower)),
        })
        return f"{proposal['summary']}\nPress Confirm to run it."
    if CREATE_JOB.search(lower):
        title = _job_title(head)
        title = TITLE_END.split(title, maxsplit=1)[0].strip(" \"'") if title else None
        if not title or len(title) < 2:
            return ("What's the job title? For example \"Create a job for Data Analyst\". You can add details too, such as "
                    "\"with 2-4 years, skills: SQL, Power BI, in the Finance team\"; I'll draft the rest for you to review.")
        publish = {"publish": True} if re.search(r"\bpublish", lower) else {}
        percent = PERCENT.search(head)
        screen = {"auto_screen_min_match": float(percent.group(1))} if percent and re.search(r"\b(match|screen)", lower) else {}
        proposal = turn.propose("create_job_draft", {"title": title, **_job_details(message, today_ist()), **publish, **screen})
        return proposal["summary"]  # the supervisor replaces this with the first follow-up question
    if re.search(r"\b(outcomes?|feedback|results?|evaluations?|passed|failed|on hold|cleared)\b", lower):
        outcome = next((value for value, word in (("passed", r"passed|cleared"), ("failed", "failed"), ("on_hold", "on hold"))
                        if re.search(rf"\b(?:{word})\b", lower)), None)
        result = turn.read("interview_outcomes", {"job": _job_title(head), "outcome": outcome})
        if not result["results"]:
            return f"No recorded interview outcomes for {result['job_title']} ({result['round']})."
        return (f"Interview outcomes for {result['job_title']} ({result['round']}):\n" + "\n".join(
            f"- {r['candidate_name']}: {r['round'] or 'interview'}, {str(r['outcome']).replace('_', ' ')}" for r in result["results"][:15]))
    if re.search(rf"\b{CANDIDATE_NOUN}\b", lower) and not re.search(r"\b(how many|summary|pipeline|overview|funnel)\b", lower):
        stage = _stage(head) if re.search(r"\b(in|at|with|are|stage)\b|rejected|hired", lower) else None
        limit = re.search(r"\b(?:top|best|first)\s+(\d{1,2})\b", lower)
        args = {"query": _search_query(head), "stage": stage, "limit": min(int(limit.group(1)), 20) if limit else 10}
        result = turn.read("search_applications", {k: v for k, v in args.items() if v is not None})
        if result.get("status") == "clarification_required":
            return result["clarifying_question"]
        if not result.get("results"):
            return "No applications match that."
        return f"{result['count']} application(s):\n" + _applications_text(result["results"])
    if re.search(r"\b(jobs?|openings?|postings?|positions?|vacanc\w+|roles?)\b", lower) and not re.search(
            r"\b(how many applications|summary|pipeline|overview|funnel)\b", lower):
        status = next((s for s in ("draft", "published", "closed", "archived") if s in lower), None)
        if status is None and re.search(r"\b(open|live|active)\b", lower):
            status = "published"
        result = turn.read("list_jobs", {"status": status} if status else {})
        if not result["jobs"]:
            return "There are no job postings" + (f" with status {status}." if status else " yet.")
        return f"{result['count']} job posting(s):\n" + "\n".join(
            f"- {j['title']} ({j['status']}): {j['applications']} application(s)" + (f", rounds: {', '.join(j['rounds'])}" if j["rounds"] else "")
            for j in result["jobs"][:20])
    if re.search(r"\b(summary|pipeline|overview|funnel|report|how many|stats|progress|status|interviews?|hiring|recruit\w*)\b", lower):
        title = _job_title(head)
        result = turn.read("hiring_summary", {"job": title} if title and title.lower() not in ("all jobs", "all", "everything") else {})
        return _hiring_summary_text(result)
    return RECRUITMENT_HELP


# --- One handler per specialist ------------------------------------------------------------------

NOT_LINKED = "Your account isn't linked to an employee record, so I can't look anything up. Ask HR."


def _not_linked(turn: Turn) -> bool:
    return turn.user.get("role") not in HR_ROLES and not turn.user.get("employee_id")


def rules_time(turn: Turn, message: str, domain: str) -> str:
    if turn.user.get("role") in HR_ROLES and domain == "attendance":
        return "Attendance for the team is on the Attendance page (daily register and monthly summary)."
    if _not_linked(turn):
        return NOT_LINKED
    return _rules_attendance(turn, message) if domain == "attendance" else _rules_leave(turn, message)


def rules_people(turn: Turn, message: str, domain: str) -> str:
    return NOT_LINKED if _not_linked(turn) else _rules_people(turn, message)


def rules_payroll(turn: Turn, message: str, domain: str) -> str:
    return NOT_LINKED if _not_linked(turn) else _rules_payroll(turn)


def rules_documents(turn: Turn, message: str, domain: str) -> str:
    return NOT_LINKED if _not_linked(turn) else _rules_documents(turn, message)


def rules_recruitment(turn: Turn, message: str, domain: str) -> str:
    return _rules_recruitment(turn, message)


ONBOARDING_DONE = re.compile(
    r"\b(?:mark|tick)\s+(?P<a>.+?)\s+(?:task\s+)?(?:as\s+)?(?:done|complete[d]?|finished)\b|"
    r"\bi(?:'ve|\s+have)?\s+(?:done|completed|finished|read)\s+(?P<b>.+?)(?:\s+task)?\s*[.!]?$|"
    r"\b(?P<c>[\w ]{3,60}?)\s+(?:task\s+)?is\s+(?:done|complete|finished)\b", re.I)
ONBOARDING_MISSING = re.compile(
    r"\b(?:missing|still|yet|left|pending|remaining|outstanding)\b.{0,40}\b(?:documents?|docs?|submit|upload)\b|"
    r"\b(?:documents?|docs?)\b.{0,30}\b(?:missing|still|left|remaining|outstanding)\b|"
    r"\bwhat (?:else )?(?:do i|should i|must i) (?:still )?(?:need to |have to )?(?:submit|upload)\b", re.I)
ONBOARDING_FOR = re.compile(r"\b(?:for|of)\s+(?P<name>[^\W\d_][\w.'-]*(?:\s+[^\W\d_][\w.'-]*){0,3})\s*[?.!]*\s*$", re.I)
ONBOARDING_POSSESSIVE = re.compile(r"(?P<name>[^\W\d_][\w.-]*(?:\s+[^\W\d_][\w.-]*){0,3})'s\s+(?:onboarding|checklist|joining|documents?)",
                                   re.I)
NOT_A_NAME = re.compile(r"^(?:my\b.*|me|mine|myself|i|onboarding|the new joiners?|new joiners?|everyone|all|this week|today|"
                        r"the checklist|checklist|joining)$", re.I)
NAME_LEAD = {"what", "show", "is", "how", "where", "and", "so", "tell", "me", "about", "on", "for", "of", "done", "as", "the",
             "to", "mark", "in", "at", "check", "see", "get", "status", "complete", "completed", "finished", "tick"}
_NAME_TAIL = re.compile(r"\s+(?:onboarding|checklist|status|progress|documents?|tasks?)\b.*$", re.I)


def _onboarding_name(text: str) -> str | None:
    found = ONBOARDING_POSSESSIVE.search(text) or ONBOARDING_FOR.search(text)
    if not found:
        return None
    words = _NAME_TAIL.sub("", found.group("name")).split()
    while words and words[0].casefold() in NAME_LEAD:
        words.pop(0)
    name = " ".join(words)
    return None if not name or NOT_A_NAME.match(name) else name


def _due(task: dict) -> str:
    when = date.fromisoformat(task["due_date"]).strftime("%d %b")
    return f"due {when}" + (", overdue" if task.get("overdue") else "")


def _onboarding_text(result: dict) -> str:
    if "in_progress" in result:
        if not result["in_progress"]:
            return "No onboarding checklist is in progress."
        rows = [f"- {row['employee_name']}, joining {date.fromisoformat(row['joining_date']).strftime('%d %b %Y')}: "
                f"{row['progress']} done" + (f", {row['overdue']} overdue" if row["overdue"] else "")
                + ("" if row["has_account"] else ", no account yet") for row in result["in_progress"]]
        return f"Onboarding in progress ({result['total_in_progress']}):\n" + "\n".join(rows)
    if "team" in result:
        rows = []
        for item in result["team"]:
            tasks = "; ".join(f"{t['title']} ({_due(t)})" for t in item["your_tasks"]) or "nothing for you right now"
            rows.append(f"- {item['employee_name']} ({item['progress']} done). Your tasks: {tasks}")
        return "Your new joiners:\n" + "\n".join(rows)
    who = "Your onboarding" if result.get("own") else f"{result['employee_name']}'s onboarding"
    if result["status"] == "completed":
        return f"{who} is complete ({result['progress']} tasks)."
    lines = [f"- {t['title']} ({t['owner']}, {_due(t)})" + (" - you can mark it done" if t["you_can_tick"] else "")
             for t in result["open_tasks"]]
    overdue = f", {result['overdue']} overdue" if result["overdue"] else ""
    return f"{who}: {result['progress']} tasks done{overdue}. Still open:\n" + "\n".join(lines)


def rules_onboarding(turn: Turn, message: str, domain: str) -> str:
    head = split_reason(message)[0].strip()
    if not turn.user.get("employee_id") and turn.user.get("role") not in HR_ROLES:
        return NOT_LINKED
    done = ONBOARDING_DONE.search(head)
    if done and turn.can("complete_onboarding_task"):
        task = next(g for g in done.groups() if g)
        name = _onboarding_name(task) or _onboarding_name(head)
        task = re.sub(r"\s+(?:for|of)\s+.+$", "", task, flags=re.I)
        task = re.sub(r"^(?:the|my)\s+|\s+task$", "", task.strip(), flags=re.I).strip()
        args = {"task": task or head, **({"employee": name} if name else {})}
        return proposal_reply(turn.propose("complete_onboarding_task", args))
    name = _onboarding_name(head)
    args = {"employee": name} if name else {}
    if ONBOARDING_MISSING.search(head):
        result = turn.read("missing_documents", args)
        who = "You" if result["own"] else result["employee_name"]
        if not result["documents"]:
            return f"{who} have nothing left to submit." if result["own"] else f"{who} has nothing left to submit."
        rows = [f"- {d['document']}: {d['state']} ({_due(d)})" for d in result["documents"]]
        where = "\nUpload them on My documents." if result["own"] else ""
        return f"Documents {'you' if result['own'] else result['employee_name']} still need to submit:\n" + "\n".join(rows) + where
    return _onboarding_text(turn.read("onboarding_status", args))


def rules_general(turn: Turn, message: str, domain: str) -> str:
    if domain == "recruitment":  # only reached by people who may not use the Recruitment specialist
        return "I can't help with recruitment. I can help with your leave, attendance, payslips and documents."
    if domain == "notifications":
        return NOT_LINKED if _not_linked(turn) else _rules_notifications(turn)
    return help_text(turn.user)
