"""Central configuration, loaded from environment / .env at import time."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _csv_env(name):
    """Read a comma-separated env var into a list of trimmed, non-empty values."""
    return [part.strip() for part in os.getenv(name, "").split(",") if part.strip()]


def _int_env(name, default):
    """Read an int env var, falling back to default on missing/invalid/non-positive."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        print(f"⚠️ Invalid {name}={raw!r}; using {default}")
        return default
    if value <= 0:
        print(f"⚠️ {name}={value} must be positive; using {default}")
        return default
    return value


def _bool_env(name, default):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# --- Discord ---
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
PREFIX = "!"

# --- LLM (/explain). Multiple keys per provider may be comma-separated for fallback.
# PROVIDER_ORDER sets the fallback order; within each provider every key is tried in turn.
# Default tries free Gemini first, then the paid ones. Gemini has a free tier, so a
# key-free-of-charge setup is just GEMINI_API_KEY alone. ---
ANTHROPIC_KEYS = _csv_env("ANTHROPIC_API_KEY")
OPENAI_KEYS = _csv_env("OPENAI_API_KEY")
GEMINI_KEYS = _csv_env("GEMINI_API_KEY")
PROVIDER_ORDER = [p.strip().lower() for p in
                  os.getenv("PROVIDER_ORDER", "gemini,anthropic,openai").split(",") if p.strip()]
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-opus-4-8")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.5")
OPENAI_REASONING_EFFORT = os.getenv("OPENAI_REASONING_EFFORT", "low")
# Gemini (free tier) is reached via its OpenAI-compatible endpoint.
# NOTE: gemini-2.5-flash is free + vision-capable now, but Google shuts it down
# 2026-10-16 — switch GEMINI_MODEL to the current free flash model (e.g.
# gemini-3-flash-preview) before then. Do NOT use gemini-3.5-flash (that one is paid).
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_BASE_URL = os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
# Gemini 2.5 "thinks" by default and thinking tokens share the output budget, which can
# swallow the visible reply. "low" caps it (valid on 2.5 and 3.x); "none" fully disables
# thinking but is rejected by Gemini 3.x. Empty -> "" omits it (uses the API default).
GEMINI_REASONING_EFFORT = os.getenv("GEMINI_REASONING_EFFORT", "low")
# If a paid provider (Anthropic/OpenAI) key errors, skip it for this many hours.
PAID_COOLDOWN_HOURS = _int_env("PAID_COOLDOWN_HOURS", 24)
PAID_COOLDOWN_SECONDS = PAID_COOLDOWN_HOURS * 3600

# Show a consent prompt (data may be sent to an external AI) before each /explain.
EXPLAIN_REQUIRE_CONSENT = _bool_env("EXPLAIN_REQUIRE_CONSENT", True)
CONSENT_TIMEOUT_SECONDS = _int_env("CONSENT_TIMEOUT_SECONDS", 60)

# Flag-reaction translation engine: "api" (free GoogleTranslator) or "llm" (uses the
# providers above). Switchable at runtime with the /translator command. The LLM engine
# falls back to the API translator if the LLM fails or the daily budget is exhausted.
TRANSLATE_ENGINE = os.getenv("TRANSLATE_ENGINE", "api").strip().lower()

# --- Budget ---
DAILY_TOKEN_LIMIT = _int_env("DAILY_TOKEN_LIMIT", 200000)
USAGE_FILE = Path(os.getenv("USAGE_STATE_FILE", "usage_state.json"))

# --- Misc ---
GITHUB_URL = os.getenv("GITHUB_URL", "https://github.com/Reonidok/discord-bot-py")
MAX_IMAGES = 4               # cap images per request to bound token usage
MAX_OUTPUT_TOKENS = 1500     # Anthropic output cap (counts output tokens only)
# OpenAI reasoning models count reasoning + visible output against this combined
# budget, so it must be generous or the reply can come back empty.
OPENAI_MAX_OUTPUT_TOKENS = _int_env("OPENAI_MAX_OUTPUT_TOKENS", 6000)
# Gemini 2.5 Flash "thinks" by default, which eats the output budget like GPT-5 — keep it generous.
GEMINI_MAX_OUTPUT_TOKENS = _int_env("GEMINI_MAX_OUTPUT_TOKENS", 8000)
MAX_REPLY_CHARS = 1990       # Discord hard limit is 2000 per message
ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}

SYSTEM_PROMPT = (
    "You are a concise, helpful assistant in a Discord chat. The user wants you to "
    "explain a message (its text and/or images).\n"
    "If the user gives an explicit instruction (shown as \"User's request\"), FOLLOW IT — "
    "including the language to answer in, the format, and what to focus on. The user's "
    "instruction always overrides the defaults below.\n"
    "Defaults, used only when the user gives no such instruction: for an image, describe "
    "and explain it in English; for text only, answer in the SAME language as that text.\n"
    "Be clear and reasonably brief."
)
