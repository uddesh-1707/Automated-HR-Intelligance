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
    editable: bool = False
    args: dict | None = None
    awaiting: str | None = None


class AgentActionEdit(BaseModel):
    """Only the fields that change; the tool's own arguments model validates the result."""
    args: dict = Field(min_length=1, max_length=20)


class ToolCallSummary(BaseModel):
    name: str
    status: Literal["ok", "error", "proposed"]


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    domain: str
    specialist: str = "general"  # time, people, payroll, documents, recruitment or general; "a+b" when several answered
    specialists: list[str] = []  # the specialists that answered parts of the message, in order
    consulted: list[str] = []  # specialists the answering one asked for facts (agent-to-agent)
    mode: Literal["rules", "llm"]
    routed_by: Literal["rules", "llm"] = "rules"  # who chose the specialist: keyword rules or the model
    actions: list[AgentAction]
    plans: list[dict] = []  # interview scheduling plans prepared in this reply; HR confirms them separately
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
    specialist: str | None = None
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
    specialist: str | None = None
    consulted: list[str] = Field(default_factory=list)  # specialists asked for facts while answering
    actions: list[AgentAction] = Field(default_factory=list)  # the cards this reply showed, in their current state
    plan_ids: list[str] = Field(default_factory=list)  # interview plans this reply prepared (reload each one)


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=80)


class ConversationRead(ConversationSummary):
    messages: list[ConversationMessage]
