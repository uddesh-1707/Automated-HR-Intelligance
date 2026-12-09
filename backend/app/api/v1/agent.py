"""HR assistant (supervisor agent) for every signed-in role.

Unlike other HR modules this uses ``CurrentUser``: employees and HR both use it, and each tool declares the roles
it serves (checked when the tool is offered and again when it runs). Changes are only ever proposals here; they
run when the same person confirms them with ``POST /agent/actions/{id}/confirm``.
"""

import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Query, Response

from app.api.deps import CurrentUser
from app.core.config import settings
from app.core.database import MongoDatabase
from app.schemas.agent import (
    AgentAction, AgentActionEdit, AgentActionPage, ActionStatus, ChatRequest, ChatResponse, ConversationPage, ConversationRead,
    ConversationRename, ConversationSummary,
)
from app.services.agent import actions, store, supervisor

router = APIRouter()

CHATS_PER_MINUTE = 20
_recent: dict[str, deque] = defaultdict(deque)
_recent_lock = threading.Lock()


def _rate_limit(user: dict) -> None:
    """Per-process limit on chats per user (each can call an external LLM up to four times)."""
    now = time.monotonic()
    with _recent_lock:
        stamps = _recent[user["_id"]]
        while stamps and now - stamps[0] > 60:
            stamps.popleft()
        if len(stamps) >= CHATS_PER_MINUTE:
            raise HTTPException(status_code=429, detail="You're sending messages too quickly. Wait a minute and try again.")
        stamps.append(now)


def _enabled() -> None:
    if not settings.agent_chat_enabled:
        raise HTTPException(status_code=503, detail="The HR assistant is turned off.")


# Static routes first, then /{id}.
@router.post("/chat", response_model=ChatResponse)
def chat(data: ChatRequest, db: MongoDatabase, user: CurrentUser) -> dict:
    _enabled()
    _rate_limit(user)
    if not data.message.strip():
        raise HTTPException(status_code=422, detail="Type a message first.")
    return supervisor.chat(db, user, data.message, data.conversation_id)


@router.get("/conversations", response_model=ConversationPage)
def list_conversations(db: MongoDatabase, user: CurrentUser, page: int = Query(default=1, ge=1),
                       page_size: int = Query(default=20, ge=1, le=100), q: str | None = Query(default=None, max_length=100)) -> dict:
    return store.list_conversations(db, user, page, page_size, q)


@router.get("/conversations/{conversation_id}", response_model=ConversationRead)
def read_conversation(conversation_id: str, db: MongoDatabase, user: CurrentUser) -> dict:
    return store.read_conversation(db, user, conversation_id)


@router.patch("/conversations/{conversation_id}", response_model=ConversationSummary)
def rename_conversation(conversation_id: str, data: ConversationRename, db: MongoDatabase, user: CurrentUser) -> dict:
    return store.rename_conversation(db, user, conversation_id, data.title)


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str, db: MongoDatabase, user: CurrentUser) -> Response:
    store.delete_conversation(db, user, conversation_id)
    return Response(status_code=204)


@router.get("/actions", response_model=AgentActionPage)
def list_actions(db: MongoDatabase, user: CurrentUser, status: ActionStatus | None = None,
                 page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100)) -> dict:
    return actions.list_actions(db, user, status, page, page_size)


@router.patch("/actions/{action_id}", response_model=AgentAction)
def edit_action(action_id: str, data: AgentActionEdit, db: MongoDatabase, user: CurrentUser) -> dict:
    """Change an open proposal before confirming it (job drafts only); only the fields sent change."""
    _enabled()
    return actions.edit(db, user, action_id, data.args)


@router.post("/actions/{action_id}/confirm", response_model=AgentAction)
def confirm_action(action_id: str, db: MongoDatabase, user: CurrentUser) -> dict:
    _enabled()
    return actions.confirm(db, user, action_id)


@router.post("/actions/{action_id}/cancel", response_model=AgentAction)
def cancel_action(action_id: str, db: MongoDatabase, user: CurrentUser) -> dict:
    return actions.cancel(db, user, action_id)
