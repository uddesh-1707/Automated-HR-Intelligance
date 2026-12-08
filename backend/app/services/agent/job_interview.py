"""Follow-up questions that fill in a job posting the HR assistant drafted.

HR asks for a job ("create a job for QA Lead"). The draft is stored as a proposal (``create_job_draft``) with whatever HR
typed plus the assistant's suggestions. Then, for each field still missing, the assistant asks one question in the
chat; HR's next message in that conversation is the answer. It is saved into the proposal through ``actions.edit``
(validated, audited, the same path as the card's Edit), and the next question follows. HR can say "skip" to leave a
field empty, "keep" to accept the suggested deadline, or "cancel" to drop the draft. When nothing is left to ask, HR
reviews the complete card and presses Accept.

The answer is read here, before routing and before any LLM, so an answer is never mistaken for a new request and never
reaches the model. A message ending in "?" is a question, not an answer: it is answered normally and the question
stays open. The question being waited for is stored on the proposal (``awaiting``; ``asked`` lists the fields already
asked), so it survives between requests and ends with the proposal (confirmed, cancelled, edited on the card or expired).
"""

import re
from datetime import datetime, time, timezone

from fastapi import HTTPException
from pymongo.database import Database

from app.models import AGENT_ACTIONS
from app.services import job_suggestions
from app.services.agent import actions
from app.services.attendance import IST, today_ist

TOOL = "create_job_draft"

# Asked in this order, only for fields still empty (the deadline also when it is only the 30-day suggestion).
QUESTIONS = {
    "department": "Which team or department is the {title} role in?",
    "description": "What does the role involve? Describe it in a sentence or two: this is the job description candidates read.",
    "responsibilities": "What are the main responsibilities? Put each one on a new line or separate them with semicolons.",
    "required_skills": "Which skills are required? Separate them with commas.",
    "preferred_skills": "Any preferred (nice-to-have) skills? Separate them with commas, or say \"skip\".",
    "minimum_experience": "How many years of experience at minimum? Give a number, or say \"fresher\".",
    "deadline": "When should applications close? Give a date such as 15 Jan, or say \"keep\" for {deadline}.",
}
LABELS = {"department": "department", "description": "description", "responsibilities": "responsibilities",
          "required_skills": "required skills", "preferred_skills": "preferred skills",
          "minimum_experience": "minimum experience", "deadline": "deadline"}
SKIP = re.compile(r"^\s*(?:skip|none|no|nope|n/?a|nothing|not needed|not required|leave it(?: empty| blank)?|-)\s*[.!]?\s*$", re.I)
CANCEL = re.compile(r"^\s*(?:cancel|stop|discard|never ?mind|forget it|abort)\b", re.I)
KEEP = re.compile(r"^\s*(?:keep(?: it| that)?|ok(?:ay)?|yes|yep|sure|fine|that'?s fine|sounds good|default|"
                  r"use (?:that|it|yours|the default|the suggestion))\s*[.!]?\s*$", re.I)
HINT = "Answer here, say \"skip\" to leave a field out, or \"cancel\" to drop the draft."


def _deadline_text(value) -> str:
    if not value:
        return "no deadline"
    when = datetime.fromisoformat(value) if isinstance(value, str) else value
    return when.astimezone(IST).strftime("%d %b %Y")


def _empty(args: dict, field: str) -> bool:
    return args.get(field) in (None, "", [])


def next_question(args: dict, asked: list[str]) -> str | None:
    """The next field to ask about, or None when the posting is complete enough to review."""
    for field in QUESTIONS:
        if field in asked:
            continue
        if field == "deadline":
            if _empty(args, "deadline") or "deadline" in (args.get("assumed") or []):
                return field
        elif _empty(args, field):
            return field
    return None


def question_text(field: str, args: dict) -> str:
    return QUESTIONS[field].format(title=args.get("title") or "this", deadline=_deadline_text(args.get("deadline")))


# --- Reading an answer ---------------------------------------------------------------------------

def _items(text: str, *, sentences: bool) -> list[str]:
    parts = re.split(r"\n|;|•", text)
    if len(parts) == 1 and (not sentences or text.count(",") >= 2):
        parts = re.split(r",|/|\band\b", text) if not sentences else text.split(",")
    return [part.strip(" -*.\t") for part in parts if part.strip(" -*.\t")][:40]


def _department(text: str, db: Database) -> str:
    name = re.sub(r"^(?:it'?s |it is )?(?:in )?(?:the )?", "", text.strip(" ."), flags=re.I)
    name = re.sub(r"\s+(?:team|department|dept)$", "", name, flags=re.I).strip()
    existing = {item.casefold(): item for item in job_suggestions.department_names(db)}
    return existing.get(name.casefold(), name)


def parse_answer(field: str, text: str, db: Database) -> tuple[dict | None, str | None]:
    """({field: value} to save, or None) and a problem to tell HR when the answer can't be used."""
    text = text.strip()
    if field == "deadline" and KEEP.match(text):
        return {}, None
    if SKIP.match(text):
        return ({"deadline": None} if field == "deadline" else {}), None
    if field == "department":
        name = _department(text, db)
        return ({"department": name}, None) if 2 <= len(name) <= 120 else (None, "That doesn't look like a team name.")
    if field == "description":
        return ({"description": text}, None) if len(text) >= 15 else (None, "That's a bit short for a job description.")
    if field == "responsibilities":
        items = _items(text, sentences=True)
        return ({"responsibilities": items}, None) if items else (None, "I couldn't find any responsibilities in that.")
    if field in ("required_skills", "preferred_skills"):
        items = [item[:60] for item in _items(text, sentences=False)]
        return ({field: items}, None) if items else (None, "I couldn't find any skills in that.")
    if field == "minimum_experience":
        if re.search(r"\b(fresher|freshers|no experience|entry[- ]level|graduate)\b", text, re.I):
            return {"minimum_experience": 0}, None
        match = re.search(r"\d+(?:\.\d+)?", text)
        if match and float(match.group()) <= 40:
            return {"minimum_experience": float(match.group())}, None
        return None, "I need a number of years, such as 3."
    if field == "deadline":
        from app.services.agent.rules import parse_dates  # rules imports this module's caller; import late

        dates = parse_dates(text, today_ist())
        if not dates:
            return None, "I couldn't read a date in that."
        if dates[0] <= today_ist():
            return None, "The deadline has to be after today."
        return {"deadline": datetime.combine(dates[0], time(23, 59), tzinfo=IST).astimezone(timezone.utc).isoformat()}, None
    return {}, None


# --- Conversation state --------------------------------------------------------------------------

def pending(db: Database, user: dict, conversation_id: str) -> dict | None:
    """The open job draft in this conversation that is waiting for an answer, if any."""
    return db[AGENT_ACTIONS].find_one({
        "user_id": user["_id"], "conversation_id": conversation_id, "tool": TOOL, "status": "proposed",
        "awaiting": {"$exists": True}, "expires_at": {"$gt": datetime.now(timezone.utc)},
    }, sort=[("created_at", -1)])


def _set_awaiting(db: Database, action_id: str, field: str | None, asked: list[str]) -> dict:
    update = {"$set": {"asked": asked, "awaiting": field}} if field else {"$set": {"asked": asked}, "$unset": {"awaiting": ""}}
    db[AGENT_ACTIONS].update_one({"_id": action_id, "status": "proposed"}, update)
    return db[AGENT_ACTIONS].find_one({"_id": action_id})


def _review_text(args: dict) -> str:
    lines = [f"That's everything for the \"{args.get('title')}\" posting. Review it below: Accept saves it as a draft, "
             "Edit changes any field, Reject discards it."]
    suggested = [LABELS[key] for key in args.get("assumed") or [] if key in LABELS and key != "deadline"]
    if suggested:
        listed = suggested[0] if len(suggested) == 1 else ", ".join(suggested[:-1]) + " and " + suggested[-1]
        lines.append(f"I suggested the {listed}: check they fit the role.")
    if _empty(args, "description") and _empty(args, "responsibilities"):
        lines.append("It has no description or responsibilities, so it can't be published until you add them with Edit.")
    return "\n".join(lines)


def begin(db: Database, user: dict, proposal: dict) -> tuple[str, dict]:
    """Right after the draft is proposed: the first question (or the review prompt) and the refreshed proposal."""
    doc = db[AGENT_ACTIONS].find_one({"_id": proposal["id"]}) or {}
    args = doc.get("args") or {}
    field = next_question(args, [])
    doc = _set_awaiting(db, proposal["id"], field, [])
    if field is None:
        return _review_text(args), actions.serialize(doc)
    intro = f"I started a draft for the \"{args.get('title')}\" job posting"
    suggested = [LABELS[key] for key in args.get("assumed") or [] if key in LABELS and key != "deadline"]
    if suggested:
        intro += " and suggested the " + (suggested[0] if len(suggested) == 1 else ", ".join(suggested[:-1]) + " and " + suggested[-1])
    return f"{intro}. A few questions to finish it. {HINT}\n{question_text(field, args)}", actions.serialize(doc)


def answer(db: Database, user: dict, doc: dict, message: str) -> tuple[str, dict | None]:
    """Save HR's answer to the waiting question and ask the next one. Returns (reply, proposal or None if cancelled)."""
    field = doc["awaiting"]
    if CANCEL.match(message):
        cancelled = actions.cancel(db, user, doc["_id"])
        return f"I dropped the \"{doc['args'].get('title')}\" draft. Nothing was saved.", cancelled
    changes, problem = parse_answer(field, message, db)
    if problem:
        return f"{problem} {question_text(field, doc['args'])}", actions.serialize(doc)
    if changes:
        try:
            actions.edit(db, user, doc["_id"], changes)
        except HTTPException as error:
            return f"{error.detail} {question_text(field, doc['args'])}", actions.serialize(doc)
    current = db[AGENT_ACTIONS].find_one({"_id": doc["_id"]})
    asked = [*(current.get("asked") or []), field]
    args = current.get("args") or {}
    following = next_question(args, asked)
    current = _set_awaiting(db, doc["_id"], following, asked)
    if following is None:
        return _review_text(args), actions.serialize(current)
    noted = "Skipped." if not changes and field != "deadline" else "Got it."
    return f"{noted} {question_text(following, args)}", actions.serialize(current)
