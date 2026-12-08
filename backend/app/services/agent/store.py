"""Conversations (own only) and run traces for the HR assistant.

Conversations keep the text people saw, capped at ``MAX_MESSAGES``. Traces record which tools ran, how long they
took and whether they failed: never tool results or arguments' values, so no personal data is copied into them.
"""

from datetime import datetime, timezone

from fastapi import HTTPException
from pymongo.database import Database

from app.models import AGENT_CONVERSATIONS, AGENT_RUNS, new_id

MAX_MESSAGES = 100


def _now() -> datetime:
    return datetime.now(timezone.utc)


def get_conversation(db: Database, user: dict, conversation_id: str) -> dict:
    conversation = db[AGENT_CONVERSATIONS].find_one({"_id": conversation_id, "user_id": user["_id"]})
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return conversation


def start_conversation(db: Database, user: dict, first_message: str) -> dict:
    now = _now()
    doc = {"_id": new_id(), "user_id": user["_id"], "title": first_message.strip()[:80], "domain": None,
           "messages": [], "created_at": now, "updated_at": now}
    db[AGENT_CONVERSATIONS].insert_one(doc)
    return doc


def append_turn(db: Database, conversation_id: str, domain: str | None, messages: list[dict], specialist: str | None = None) -> None:
    now = _now()
    stamped = [{**message, "at": now} for message in messages]
    db[AGENT_CONVERSATIONS].update_one(
        {"_id": conversation_id},
        {"$push": {"messages": {"$each": stamped, "$slice": -MAX_MESSAGES}}, "$set": {"updated_at": now, "domain": domain, "specialist": specialist}},
    )


def history_messages(conversation: dict, limit: int = 12) -> list[dict]:
    """Recent user/assistant text only (no tool payloads), in LLM message format."""
    return [{"role": m["role"], "content": m["content"]} for m in conversation.get("messages", [])[-limit:]
            if m.get("role") in ("user", "assistant") and m.get("content")]


def list_conversations(db: Database, user: dict, page: int, page_size: int) -> dict:
    query = {"user_id": user["_id"]}
    total = db[AGENT_CONVERSATIONS].count_documents(query)
    rows = db[AGENT_CONVERSATIONS].find(query, {"messages": 0}).sort([("updated_at", -1), ("_id", 1)]).skip((page - 1) * page_size).limit(page_size)
    return {"items": [{"id": r["_id"], "title": r["title"], "domain": r.get("domain"), "specialist": r.get("specialist"), "created_at": r["created_at"],
                       "updated_at": r["updated_at"]} for r in rows], "total": total, "page": page, "page_size": page_size}


def read_conversation(db: Database, user: dict, conversation_id: str) -> dict:
    c = get_conversation(db, user, conversation_id)
    return {"id": c["_id"], "title": c["title"], "domain": c.get("domain"), "specialist": c.get("specialist"), "created_at": c["created_at"], "updated_at": c["updated_at"],
            "messages": [{"role": m["role"], "content": m["content"], "at": m["at"], "action_ids": m.get("action_ids", []), "specialist": m.get("specialist")}
                         for m in c.get("messages", [])]}


class RunTrace:
    def __init__(self, user: dict, conversation_id: str):
        self.id = new_id()
        self.user = user
        self.conversation_id = conversation_id
        self.steps: list[dict] = []
        self.started = _now()

    def step(self, kind: str, name: str, status: str, started: datetime, error: str | None = None) -> None:
        self.steps.append({"type": kind, "name": name, "status": status,
                           "ms": int((_now() - started).total_seconds() * 1000), **({"error": error[:300]} if error else {})})

    def save(self, db: Database, *, domain: str, mode: str, model: str | None = None, specialist: str | None = None) -> None:
        try:
            db[AGENT_RUNS].insert_one({
                "_id": self.id, "conversation_id": self.conversation_id, "user_id": self.user["_id"], "role": self.user.get("role"),
                "domain": domain, "specialist": specialist, "mode": mode, "model": model, "steps": self.steps[:50],
                "latency_ms": int((_now() - self.started).total_seconds() * 1000), "created_at": self.started,
            })
        except Exception:  # a trace must never break a reply
            pass
