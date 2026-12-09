"""Live evaluation of the supervisor's model routing (opt-in: it calls the configured LLM and costs tokens).

    RUN_LLM_ROUTING_EVAL=1 ./.venv/Scripts/python.exe -m pytest tests/agent_eval/test_llm_routing_eval.py -s -p no:cacheprovider

It runs ``supervisor.choose_domain`` (the same decision the chat makes) with the real model on:
- a sample of the rules evaluation set (``LLM_EVAL_LIMIT``, default 60; 0 = all), one message per text;
- ``CONTEXT_CASES``: follow-ups that only the conversation explains (the keyword rules can't answer these).
Skipped without the flag or without a configured LLM. Fails below 90% on either part.
"""

import os
import time

import pytest

from app.services.agent import supervisor
from app.services.agent.specialists import DOMAIN_SPECIALIST
from app.services.llm import LLMProviderError, get_llm_client
from agent_eval_cases import CASES
from test_routing_eval import company, fixed_clock  # noqa: F401 (fixtures)

LIVE_CLIENT = None
if os.environ.get("RUN_LLM_ROUTING_EVAL") == "1":
    try:  # read before the test fixtures blank the LLM settings
        LIVE_CLIENT = get_llm_client()
    except Exception:  # noqa: BLE001 - not configured: the test is skipped
        LIVE_CLIENT = None

pytestmark = pytest.mark.skipif(LIVE_CLIENT is None, reason="set RUN_LLM_ROUTING_EVAL=1 with an LLM configured in .env")
TARGET = 0.90

APPLICANTS = [{"role": "user", "content": "show all applicants for QA Lead with their match"},
              {"role": "assistant", "content": "QA Lead applicants: Ravi Kumar (Screening, 85.5%), Pallavi Ranamale (Needs review, 32.3%)."}]
TEAM_LEAVE = [{"role": "user", "content": "show my team's pending leave"},
              {"role": "assistant", "content": "Asha Rao asked for CL on 14 Dec, waiting for you. Say approve or reject."}]

# (role, history, message, expected specialist)
CONTEXT_CASES = [
    ("admin", APPLICANTS, "reject prathmesh Santosh Bavge", "recruitment"),
    ("admin", APPLICANTS, "reject him", "recruitment"),
    ("admin", APPLICANTS, "but you earlier rejected it", "recruitment"),
    ("admin", APPLICANTS, "move the second one forward", "recruitment"),
    ("recruiter", APPLICANTS, "send her a rejection", "recruitment"),
    ("hr_manager", APPLICANTS, "decline the lower one", "recruitment"),
    ("admin", APPLICANTS, "ok and how many leaves do I have left?", "time"),
    ("manager", TEAM_LEAVE, "reject it, we have a release that week", "time"),
    ("manager", TEAM_LEAVE, "approve", "time"),
    ("manager", TEAM_LEAVE, "who else is off that week?", "time"),
    ("employee", [], "I can't come in tomorrow, I'm not feeling well", "time"),
    ("employee", [], "when will I get my salary slip", "payroll"),
    ("employee", [], "my passport is about to expire, what do I do", "documents"),
    ("admin", [], "who does Arjun report to", "people"),
    ("employee", [], "thanks, that's all", "general"),
]


def _choose(db, user, message, history):
    for attempt in range(4):  # free tiers rate-limit: back off and try again
        try:
            domain, _ = supervisor.choose_domain(db, user, message, None, history, LIVE_CLIENT)
            return DOMAIN_SPECIALIST.get(domain, "general")
        except LLMProviderError:
            time.sleep(5 * 2 ** attempt)
    return "error"


def test_llm_routing_accuracy(company):  # noqa: F811
    db, users, values = company
    limit = int(os.environ.get("LLM_EVAL_LIMIT", "60"))
    unique, seen = [], set()
    for role, template, specialist, _tool in CASES:
        if template not in seen:
            seen.add(template)
            unique.append((role, template.format(**values), specialist))
    sample = unique if limit <= 0 else unique[:: max(1, len(unique) // limit)][:limit]

    def score(rows):
        ok, misses = 0, []
        for role, history, message, expected in rows:
            got = _choose(db, users[role], message, history)
            ok += got == expected
            if got != expected:
                misses.append(f"  [{role}] {message!r}: got {got}, expected {expected}")
        return ok, misses

    set_ok, set_misses = score([(role, [], message, expected) for role, message, expected in sample])
    ctx_ok, ctx_misses = score(CONTEXT_CASES)
    print(f"\nLLM routing evaluation ({getattr(LIVE_CLIENT, 'model', '?')})")
    print(f"  evaluation set sample: {set_ok}/{len(sample)} = {set_ok / len(sample):.1%}")
    print(f"  conversation follow-ups: {ctx_ok}/{len(CONTEXT_CASES)} = {ctx_ok / len(CONTEXT_CASES):.1%}")
    if set_misses or ctx_misses:
        print("Misses:\n" + "\n".join(set_misses + ctx_misses))
    assert set_ok / len(sample) >= TARGET and ctx_ok / len(CONTEXT_CASES) >= TARGET
