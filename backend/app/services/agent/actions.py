"""Proposals made by the assistant, and their confirmation by a person.

A write tool never runs inside a chat. It is validated, previewed (``summarize``) and stored here as ``proposed``.
Only the person who received the proposal can confirm it, through a separate authenticated request. Confirming
claims the proposal atomically (``proposed`` -> ``executing``), so it runs at most once, re-checks the person's role
against the tool, re-validates the stored arguments and then calls the same service function the REST API uses.

Statuses: proposed -> executing -> executed | failed; proposed -> cancelled | expired. A proposal left in
``executing`` (a crash mid-way) is marked ``failed`` by the sweep job with "outcome unknown"; it is never retried.
"""

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from pydantic import ValidationError
from pymongo import ReturnDocument
from pymongo.database import Database

from app.models import AGENT_ACTIONS, AUDIT_LOGS, USERS, new_id
from app.services.agent.tools import TOOLS, get_tool

logger = logging.getLogger(__name__)

PROPOSAL_TTL = timedelta(minutes=30)
EXECUTING_STUCK_AFTER = timedelta(minutes=10)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(tool: str, args: dict) -> str:
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True, default=str).encode()).hexdigest()


def _validation_message(error: ValidationError) -> str:
    first = error.errors()[0] if error.errors() else {}
    where = ".".join(str(part) for part in first.get("loc", ()) if part != "__root__")
    message = str(first.get("msg", "Invalid details.")).removeprefix("Value error, ")
    return f"{where}: {message}" if where else message


def validate_args(tool, raw: dict):
    try:
        return tool.args.model_validate(raw or {})
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=_validation_message(error)) from None


def serialize(doc: dict) -> dict:
    return {
        "id": doc["_id"], "tool": doc["tool"], "domain": doc["domain"], "summary": doc["summary"], "status": doc["status"],
        "created_at": doc["created_at"], "expires_at": doc["expires_at"], "decided_at": doc.get("decided_at"),
        "result": doc.get("result"), "error": doc.get("error"), "conversation_id": doc.get("conversation_id"),
    }


def propose(db: Database, user: dict, tool_name: str, raw_args: dict, *, conversation_id: str | None, run_id: str | None) -> dict:
    """Validate and preview a write; store it for the person to confirm. Raises HTTPException when it can't be done."""
    tool = get_tool(tool_name, user)
    if tool.kind != "write":
        raise HTTPException(status_code=422, detail="Only changes need confirmation.")
    args = validate_args(tool, raw_args)
    try:
        summary = tool.summarize(db, user, args) if tool.summarize else tool.description
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=_validation_message(error)) from None
    stored_args = args.model_dump(mode="json")
    now = _now()
    doc = {
        "_id": new_id(), "tool": tool.name, "domain": tool.domain, "args": stored_args, "args_hash": _hash(tool.name, stored_args),
        "summary": summary[:600], "status": "proposed", "user_id": user["_id"], "role": user.get("role"),
        "conversation_id": conversation_id, "run_id": run_id, "created_at": now, "expires_at": now + PROPOSAL_TTL,
    }
    db[AGENT_ACTIONS].insert_one(doc)
    return serialize(doc)


def _audit(db: Database, event: str, user: dict, action: dict, **extra) -> None:
    # Field names only: the arguments can include reasons or notes the person typed.
    db[AUDIT_LOGS].insert_one({"event": event, "user_id": user["_id"], "action_id": action["_id"], "tool": action["tool"],
                               "arg_fields": sorted(action.get("args", {})), "created_at": _now(), **extra})


def _own_or_404(db: Database, user: dict, action_id: str) -> dict:
    action = db[AGENT_ACTIONS].find_one({"_id": action_id, "user_id": user["_id"]})
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found.")
    return action


def _not_open(action: dict, now: datetime) -> HTTPException:
    if action["status"] == "proposed" and _aware(action["expires_at"]) <= now:
        return HTTPException(status_code=409, detail="This suggestion has expired. Ask the assistant again.")
    return HTTPException(status_code=409, detail=f"This action is already {action['status']}.")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def confirm(db: Database, user: dict, action_id: str) -> dict:
    action = _own_or_404(db, user, action_id)
    now = _now()
    claimed = db[AGENT_ACTIONS].find_one_and_update(
        {"_id": action_id, "user_id": user["_id"], "status": "proposed", "expires_at": {"$gt": now}},
        {"$set": {"status": "executing", "decided_at": now}},
        return_document=ReturnDocument.AFTER,
    )
    if claimed is None:
        raise _not_open(db[AGENT_ACTIONS].find_one({"_id": action_id}) or action, now)

    def finish(status: str, **fields) -> dict:
        update = {"status": status, "finished_at": _now(), **fields}
        if db[AGENT_ACTIONS].update_one({"_id": action_id, "status": "executing"}, {"$set": update}).modified_count == 0:
            # The sweep gave up on it meanwhile: report what is stored, not what we hoped.
            return serialize(db[AGENT_ACTIONS].find_one({"_id": action_id}) or {**claimed, **update})
        return serialize({**claimed, **update})

    # The person's current account, not what it was when the proposal was made.
    current = db[USERS].find_one({"_id": user["_id"]}) or {}
    try:
        if current.get("disabled") or current.get("role") != claimed["role"]:
            raise HTTPException(status_code=403, detail="Your access has changed since this was suggested.")
        tool = get_tool(claimed["tool"], current)
        args = validate_args(tool, claimed["args"])
        if _hash(tool.name, args.model_dump(mode="json")) != claimed["args_hash"]:
            raise HTTPException(status_code=409, detail="This action was changed after it was suggested.")
        result = tool.handler(db, current, args)
    except HTTPException as error:
        finish("failed", error=str(error.detail))
        _audit(db, "agent_action_failed", user, claimed, status_code=error.status_code)
        raise
    except Exception:
        logger.exception("Agent action %s (%s) failed", action_id, claimed["tool"])
        finish("failed", error="Something went wrong. Check the page for this record before trying again.")
        _audit(db, "agent_action_failed", user, claimed, status_code=500)
        raise HTTPException(status_code=500, detail="Something went wrong. Check the page for this record before trying again.") from None
    done = finish("executed", result=_compact(result))
    _audit(db, "agent_action_executed", user, claimed)
    return done


def _compact(result) -> dict | None:
    if not isinstance(result, dict):
        return None
    keep = ("id", "status", "type", "start_date", "end_date", "days", "date", "checked_in", "checked_out")
    return {key: result[key] for key in keep if key in result and (isinstance(result[key], (str, int, float, bool)) or result[key] is None)}


def cancel(db: Database, user: dict, action_id: str) -> dict:
    action = _own_or_404(db, user, action_id)
    now = _now()
    updated = db[AGENT_ACTIONS].find_one_and_update(
        {"_id": action_id, "user_id": user["_id"], "status": "proposed"},
        {"$set": {"status": "cancelled", "decided_at": now}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=409, detail=f"This action is already {action['status']}.")
    return serialize(updated)


def list_actions(db: Database, user: dict, status_filter: str | None, page: int, page_size: int) -> dict:
    query: dict = {"user_id": user["_id"]}
    if status_filter:
        query["status"] = status_filter
    total = db[AGENT_ACTIONS].count_documents(query)
    rows = db[AGENT_ACTIONS].find(query).sort([("created_at", -1), ("_id", 1)]).skip((page - 1) * page_size).limit(page_size)
    return {"items": [serialize(row) for row in rows], "total": total, "page": page, "page_size": page_size}


def sweep_actions(db: Database, now: datetime | None = None) -> dict:
    """Scheduler job: expire old proposals; fail ones stuck mid-execution (never retried). Idempotent."""
    now = now or _now()
    expired = db[AGENT_ACTIONS].update_many(
        {"status": "proposed", "expires_at": {"$lte": now}}, {"$set": {"status": "expired", "finished_at": now}}
    ).modified_count
    stuck = db[AGENT_ACTIONS].update_many(
        {"status": "executing", "decided_at": {"$lte": now - EXECUTING_STUCK_AFTER}},
        {"$set": {"status": "failed", "finished_at": now,
                  "error": "The outcome is unknown. Check the related page before trying again."}},
    ).modified_count
    return {"expired": expired, "stuck_failed": stuck}


__all__ = ["TOOLS", "cancel", "confirm", "list_actions", "propose", "sweep_actions"]
