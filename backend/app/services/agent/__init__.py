"""Multi-agent HR assistant (Phase 2: the core).

- ``tools``: the tool registry. Every tool wraps an existing service function, declares which roles may use it
  and whether it reads or writes. Identity (who "me" is) always comes from the signed-in user, never from the model.
- ``actions``: write tools never run directly. They create a proposal in ``agent_actions`` that the person confirms;
  confirming runs the same service function the REST API uses, exactly once.
- ``supervisor``: routes a message to a domain and answers it, with deterministic rules (no LLM needed) or, when an
  LLM is configured, with tool calling over the same registry.

The recruitment assistant (``services/recruitment_agent.py``) is separate and unchanged.
"""
