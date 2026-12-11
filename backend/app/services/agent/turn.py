"""One reply of the HR assistant: the tools it may use, and what it did (for the response and the run trace)."""

import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from pymongo.database import Database

from app.services.agent import actions, store
from app.services.agent.tools import Tool, get_tool

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Turn:
    """Collects what one reply did. ``tools`` are the ones the answering specialist may use."""

    def __init__(self, db: Database, user: dict, conversation_id: str, trace: store.RunTrace, tools: list[Tool], message: str = ""):
        self.db, self.user, self.conversation_id, self.trace = db, user, conversation_id, trace
        self.message = message  # what the person wrote: guards and scheduling read this, never the model's text
        self.tools = tools
        self.proposals: list[dict] = []
        self.plans: list[dict] = []  # interview scheduling plans prepared in this reply (HR confirms them separately)
        self.tool_calls: list[dict] = []
        self.consults = 0  # questions this specialist asked other specialists in this reply
        self.consulted: list[str] = []  # which specialists answered them

    def tool(self, name: str) -> Tool:
        """A tool this specialist may use. The same refusal for "doesn't exist", "not yours" and "not this specialist's"."""
        if not any(tool.name == name for tool in self.tools):
            raise HTTPException(status_code=403, detail="That action isn't available to you.")
        return get_tool(name, self.user)  # checks the role again

    def can(self, name: str) -> bool:
        return any(tool.name == name for tool in self.tools)

    def read(self, name: str, args: dict | None = None) -> dict:
        started = _now()
        try:
            tool = self.tool(name)
            if tool.uses_message:
                if self.plans:
                    raise HTTPException(status_code=409, detail="One scheduling plan per reply: review the first one.")
                # The instruction is always the person's own message; the model may add only the other fields.
                args = {**(args or {}), "instruction": (self.message or (args or {}).get("instruction") or "")[:1000]}
            result = tool.handler(self.db, self.user, actions.validate_args(tool, args or {}))
        except HTTPException as error:
            self.trace.step("tool", name, "error", started, str(error.detail))
            self.tool_calls.append({"name": name, "status": "error"})
            raise
        except Exception:
            logger.exception("Assistant tool %s failed", name)
            self.trace.step("tool", name, "error", started, "unexpected error")
            self.tool_calls.append({"name": name, "status": "error"})
            raise HTTPException(status_code=500, detail="I couldn't look that up just now. Please try again or use the page directly.") from None
        self.trace.step("tool", name, "ok", started)
        self.tool_calls.append({"name": name, "status": "ok"})
        if isinstance(result, dict) and result.get("plan_id"):
            self.plans.append(result)
        return result

    def propose(self, name: str, args: dict) -> dict:
        started = _now()
        if self.proposals:
            raise HTTPException(status_code=409, detail="Let's do one change at a time: confirm or cancel the first one.")
        try:
            tool = self.tool(name)
            if tool.collaborate:  # ask the other specialists first (only when the person's own words ask for it)
                checked = actions.validate_args(tool, args)
                problem = tool.guard(checked, self.message) if tool.guard else None
                if problem:
                    raise HTTPException(status_code=422, detail=problem)
                args = tool.collaborate(self, checked).model_dump(mode="json")
            proposal = actions.propose(self.db, self.user, name, args, conversation_id=self.conversation_id, run_id=self.trace.id,
                                       message=self.message)
        except HTTPException as error:
            self.trace.step("proposal", name, "error", started, str(error.detail))
            self.tool_calls.append({"name": name, "status": "error"})
            raise
        except Exception:
            logger.exception("Assistant proposal %s failed", name)
            self.trace.step("proposal", name, "error", started, "unexpected error")
            self.tool_calls.append({"name": name, "status": "error"})
            raise HTTPException(status_code=500, detail="I couldn't prepare that change. Please use the page directly.") from None
        self.trace.step("proposal", name, "ok", started)
        self.tool_calls.append({"name": name, "status": "proposed"})
        self.proposals.append(proposal)
        return proposal
