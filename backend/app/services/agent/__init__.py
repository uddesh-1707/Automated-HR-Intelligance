"""Multi-agent HR assistant: a supervisor that hands each message to a specialist.

- ``tools``: the tool registry. Every tool wraps an existing service function, declares which roles may use it
  and whether it reads or writes. Identity (who "me" is) always comes from the signed-in user, never from the model.
- ``actions``: write tools never run directly. They create a proposal in ``agent_actions`` that the person confirms;
  confirming runs the same service function the REST API uses, exactly once.
- ``supervisor``: routes a message to a domain and hands it to a specialist (``specialists``), which answers with only
  its own tools: deterministic rules (``rules``, no LLM needed) or, when an LLM is configured, tool calling.
- ``recruitment_tools``: the Recruitment specialist's tools (HR only), on the same contract and confirmation flow.
- ``turn``: what one reply did (tools called, proposals, interview plans), for the response and the run trace.

The older recruitment assistant (``services/recruitment_agent.py``, ``POST /recruitment/assistant``) still works; both
share the same helpers in ``agent_tools`` and ``recruitment_agent``.
"""
