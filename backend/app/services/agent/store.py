"""Conversations (own only) and run traces for the HR assistant.

Conversations keep the text people saw, capped at ``MAX_MESSAGES``. Traces record which tools ran, how long they
took and whether they failed: never tool results or arguments' values, so no personal data is copied into them.
"""

import re
from datetime import datetime, timezone

from fastapi import HTTPException
from pymongo.database import Database

from app.models import AGENT_ACTIONS, AGENT_CONVERSATIONS, AGENT_RUNS, AUDIT_LOGS, new_id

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


ACTION_OUTCOMES = {"proposed": "waiting for the person to press Confirm", "executing": "being done now", "executed": "DONE",
                   "cancelled": "cancelled by the person", "failed": "FAILED", "expired": "expired without being confirmed"}


def history_messages(conversation: dict, limit: int = 12, db: Database | None = None) -> list[dict]:
    """Recent user/assistant text only (no tool payloads), in LLM message format.

    With ``db``, each reply that showed action cards also says what became of them ("Save the job posting ... : DONE"):
    the person confirms on the card, outside the chat text, so without this the model believes nothing happened.
    """
    messages = [m for m in conversation.get("messages", [])[-limit:] if m.get("role") in ("user", "assistant") and m.get("content")]
    ids = [action_id for m in messages for action_id in m.get("action_ids", [])]
    actions = {a["_id"]: a for a in db[AGENT_ACTIONS].find({"_id": {"$in": ids}}, {"summary": 1, "status": 1})} if db is not None and ids else {}
    history = []
    for m in messages:
        content = m["content"]
        cards = [actions[a] for a in m.get("action_ids", []) if a in actions]
        if cards:
            content += "\n" + "\n".join(f"[Action card: {card.get('summary', '')[:300]} Status: "
                                         f"{ACTION_OUTCOMES.get(card.get('status'), card.get('status'))}.]" for card in cards)
        history.append({"role": m["role"], "content": content})
    return history


def _summary(c: dict) -> dict:
    return {"id": c["_id"], "title": c["title"], "domain": c.get("domain"), "specialist": c.get("specialist"),
            "created_at": c["created_at"], "updated_at": c["updated_at"]}


def list_conversations(db: Database, user: dict, page: int, page_size: int, q: str | None = None) -> dict:
    """The person's own chats, most recent first. ``q`` matches the title or anything said in the chat."""
    query: dict = {"user_id": user["_id"]}
    if q and q.strip():
        pattern = {"$regex": re.escape(q.strip()[:100]), "$options": "i"}
        query["$or"] = [{"title": pattern}, {"messages.content": pattern}]
    total = db[AGENT_CONVERSATIONS].count_documents(query)
    rows = db[AGENT_CONVERSATIONS].find(query, {"messages": 0}).sort([("updated_at", -1), ("_id", 1)]).skip((page - 1) * page_size).limit(page_size)
    return {"items": [_summary(r) for r in rows], "total": total, "page": page, "page_size": page_size}


def read_conversation(db: Database, user: dict, conversation_id: str) -> dict:
    """A chat with its messages and the cards they showed (proposals in their current state; plan ids to reload)."""
    from app.services.agent.actions import serialize  # actions imports tools; keep this module light to import

    c = get_conversation(db, user, conversation_id)
    messages = c.get("messages", [])
    action_ids = [a for m in messages for a in m.get("action_ids", [])]
    found = {row["_id"]: serialize(row) for row in db[AGENT_ACTIONS].find({"_id": {"$in": action_ids}, "user_id": user["_id"]})} if action_ids else {}
    # A job draft comes back with each follow-up answer; as in the live chat, its card shows only on the latest reply.
    last = {action_id: index for index, m in enumerate(messages) for action_id in m.get("action_ids", [])}
    return {**_summary(c), "messages": [
        {"role": m["role"], "content": m["content"], "at": m["at"], "action_ids": m.get("action_ids", []), "specialist": m.get("specialist"),
         "consulted": m.get("consulted", []),
         "actions": [found[a] for a in m.get("action_ids", []) if a in found and last[a] == index], "plan_ids": m.get("plan_ids", [])}
        for index, m in enumerate(messages)]}


def rename_conversation(db: Database, user: dict, conversation_id: str, title: str) -> dict:
    title = " ".join(title.split())[:80]
    if not title:
        raise HTTPException(status_code=422, detail="Give the chat a name.")
    get_conversation(db, user, conversation_id)
    # Renaming doesn't count as activity: the list order and the 90-day clean-up stay as they were.
    db[AGENT_CONVERSATIONS].update_one({"_id": conversation_id, "user_id": user["_id"]}, {"$set": {"title": title}})
    db[AUDIT_LOGS].insert_one({"event": "agent_conversation_renamed", "user_id": user["_id"], "conversation_id": conversation_id,
                               "fields": ["title"], "created_at": _now()})
    return _summary(get_conversation(db, user, conversation_id))


def delete_conversation(db: Database, user: dict, conversation_id: str) -> None:
    """Deletes the person's own chat text. Changes made from it stay, with their own audit entries."""
    result = db[AGENT_CONVERSATIONS].delete_one({"_id": conversation_id, "user_id": user["_id"]})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    db[AUDIT_LOGS].insert_one({"event": "agent_conversation_deleted", "user_id": user["_id"], "conversation_id": conversation_id,
                               "created_at": _now()})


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
