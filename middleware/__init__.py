"""Bot logic, split by concern. app.py only wires the bot and dispatches by input.

- config            — settings from env / .env
- translate         — flag-reaction translation (handle_flag_reaction)
- explain           — /explain orchestration (handle)
- llm               — LLM providers + fallback
- budget            — daily token budget
- messages          — user-facing refusal/helper strings
"""
from . import config, llm
from .explain import handle as handle_explain
from .translate import handle_flag_reaction

__all__ = ["config", "llm", "handle_explain", "handle_flag_reaction"]
