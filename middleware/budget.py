"""Global daily token budget (resets 00:00 UTC).

The counter is authoritative in memory (so a failed disk write never loses the
running total) and persisted to disk best-effort. reserve()/settle() make the
check-and-spend atomic, so concurrent /explain calls can't blow past the cap by
more than one in-flight reservation.
"""
import json
import asyncio
from datetime import datetime, timezone

from . import config

_lock = asyncio.Lock()
_usage = None  # {"date": str, "tokens": int}; seeded from disk on first use


def _today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _load_from_disk():
    try:
        data = json.loads(config.USAGE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    tokens = data.get("tokens", 0)
    if isinstance(tokens, bool) or not isinstance(tokens, (int, float)):
        tokens = 0
    return {"date": data.get("date"), "tokens": int(tokens)}


def _current():
    """Authoritative usage for the current UTC day; seeds from disk, resets daily."""
    global _usage
    today = _today()
    if _usage is None:
        disk = _load_from_disk()
        _usage = disk if disk["date"] == today else {"date": today, "tokens": 0}
    elif _usage["date"] != today:
        _usage = {"date": today, "tokens": 0}
    return _usage


def _persist():
    try:
        config.USAGE_FILE.write_text(json.dumps(_usage), encoding="utf-8")
    except OSError as e:
        print(f"[explain] could not persist usage to {config.USAGE_FILE}: {e}")


async def reserve(estimate):
    """Atomically refuse if already at the cap, else reserve an estimated cost.
    Returns True if reserved (the caller must settle() afterwards)."""
    async with _lock:
        usage = _current()
        if usage["tokens"] >= config.DAILY_TOKEN_LIMIT:
            return False
        usage["tokens"] += int(estimate)
        _persist()
        return True


async def settle(reserved, actual):
    """Replace a prior reservation with the real (or zero, on failure) token count."""
    async with _lock:
        usage = _current()
        usage["tokens"] += int(actual) - int(reserved)
        if usage["tokens"] < 0:
            usage["tokens"] = 0
        _persist()
        return usage["tokens"]
