"""HR assistant (supervisor agent) for every signed-in role.

Unlike other HR modules this uses ``CurrentUser``: employees and HR both use it, and each tool declares the roles
it serves (checked when the tool is offered and again when it runs). Changes are only ever proposals here; they
run when the same person confirms them with ``POST /agent/actions/{id}/confirm``.
"""

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import CurrentUser
from app.core.config import settings
from app.core.database import MongoDatabase
from app.schemas.agent import AgentAction, AgentActionPage, ActionStatus, ChatRequest, ChatResponse, ConversationPage, ConversationRead
from app.services.agent import actions, store, supervisor

router = APIRouter()


def _enabled() -> None:
    if not settings.agent_chat_enabled:
        raise HTTPException(status_code=503, detail="The HR assistant is turned off.")


# Static routes first, then /{id}.
@router.post("/chat", response_model=ChatResponse)
def chat(data: ChatRequest, db: MongoDatabase, user: CurrentUser) -> dict:
    _enabled()
    if not data.message.strip():
        raise HTTPException(status_code=422, detail="Type a message first.")
    return supervisor.chat(db, user, data.message, data.conversation_id)


@router.get("/conversations", response_model=ConversationPage)
def list_conversations(db: MongoDatabase, user: CurrentUser, page: int = Query(default=1, ge=1),
                       page_size: int = Query(default=20, ge=1, le=100)) -> dict:
    return store.list_conversations(db, user, page, page_size)


@router.get("/conversations/{conversation_id}", response_model=ConversationRead)
def read_conversation(conversation_id: str, db: MongoDatabase, user: CurrentUser) -> dict:
    return store.read_conversation(db, user, conversation_id)


@router.get("/actions", response_model=AgentActionPage)
def list_actions(db: MongoDatabase, user: CurrentUser, status: ActionStatus | None = None,
                 page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100)) -> dict:
    return actions.list_actions(db, user, status, page, page_size)


@router.post("/actions/{action_id}/confirm", response_model=AgentAction)
def confirm_action(action_id: str, db: MongoDatabase, user: CurrentUser) -> dict:
    _enabled()
    return actions.confirm(db, user, action_id)


@router.post("/actions/{action_id}/cancel", response_model=AgentAction)
def cancel_action(action_id: str, db: MongoDatabase, user: CurrentUser) -> dict:
    return actions.cancel(db, user, action_id)
