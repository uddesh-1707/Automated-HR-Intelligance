"""Specialists asking each other for facts in code: the rules-path twin of the model's ``ask_specialist``.

A specialist preparing something (Recruitment setting up interview rounds) asks another specialist one structured
question by naming one of that specialist's **read** tools. The question runs with the other specialist's tools only,
for the same person and with the same permissions (a recruiter asking Time still sees no leave: the answer is None),
inside the same reply: the lookup is in ``tool_calls``, the run trace has a ``consult:<name>`` step, and the reply's
``consulted`` names who answered, as when the model asks.
"""

from datetime import datetime, timezone

from fastapi import HTTPException

from app.services.agent.turn import Turn


def _now() -> datetime:
    return datetime.now(timezone.utc)


def can_ask(turn: Turn, specialist: str, tool: str) -> bool:
    from app.services.agent.specialists import SPECIALISTS

    target = SPECIALISTS.get(specialist)
    return target is not None and any(t.name == tool and t.kind == "read" and not t.uses_message
                                      for t in target.tools(turn.user))


def ask(turn: Turn, specialist: str, tool: str, args: dict) -> dict | None:
    """The other specialist's answer, or None when the person may not ask it that (their role can't see that data).

    Errors from the lookup (no such department, ...) are raised as they are, for the asker to explain.
    """
    from app.services.agent.specialists import SPECIALISTS

    if not can_ask(turn, specialist, tool):
        return None
    target = SPECIALISTS[specialist]
    reads = [t for t in target.tools(turn.user) if t.name == tool]
    helper = Turn(turn.db, turn.user, turn.conversation_id, turn.trace, reads, turn.message)
    helper.tool_calls = turn.tool_calls  # what the other specialist looked up is part of this reply
    started = _now()
    try:
        result = helper.read(tool, args)
    except HTTPException:
        turn.trace.step("agent", f"consult:{specialist}", "error", started)
        raise
    turn.trace.step("agent", f"consult:{specialist}", "ok", started)
    if specialist not in turn.consulted:
        turn.consulted.append(specialist)
    return result
