from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ActionStatus = Literal["proposed", "executing", "executed", "failed", "cancelled", "expired"]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = Field(default=None, max_length=64)


class AgentAction(BaseModel):
    id: str
    tool: str
    domain: str
    summary: str
    status: ActionStatus
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None = None
    result: dict | None = None
    error: str | None = None
    conversation_id: str | None = None


class ToolCallSummary(BaseModel):
    name: str
    status: Literal["ok", "error", "proposed"]


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    domain: str
    mode: Literal["rules", "llm"]
    actions: list[AgentAction]
    tool_calls: list[ToolCallSummary]


class AgentActionPage(BaseModel):
    items: list[AgentAction]
    total: int
    page: int
    page_size: int


class ConversationSummary(BaseModel):
    id: str
    title: str
    domain: str | None = None
    created_at: datetime
    updated_at: datetime


class ConversationPage(BaseModel):
    items: list[ConversationSummary]
    total: int
    page: int
    page_size: int


class ConversationMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    at: datetime
    action_ids: list[str] = Field(default_factory=list)


class ConversationRead(ConversationSummary):
    messages: list[ConversationMessage]
