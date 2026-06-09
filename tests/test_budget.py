import json

import pytest

import middleware.config as config
import middleware.budget as budget


@pytest.fixture(autouse=True)
def _small_cap(monkeypatch):
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 1000)


async def test_reserve_and_settle():
    assert await budget.reserve(800) is True
    total = await budget.settle(800, 300)     # reconcile 800 -> real 300
    assert total == 300
    on_disk = json.loads(config.USAGE_FILE.read_text())
    assert on_disk["tokens"] == 300


async def test_reserve_refuses_at_cap():
    assert await budget.reserve(900) is True       # reserved 900 (< 1000)
    assert await budget.reserve(900) is True       # 1800 reserved — crosses cap
    assert await budget.reserve(10) is False       # already >= cap -> refused
    await budget.settle(900, 50)                    # free most of the second reservation
    assert await budget.reserve(10) is True         # back under cap


async def test_settle_release_on_failure():
    assert await budget.reserve(500) is True
    total = await budget.settle(500, 0)   # actual=0 releases the reservation
    assert total == 0


async def test_day_rollover_resets(monkeypatch):
    monkeypatch.setattr(budget, "_today", lambda: "2026-06-01")
    await budget.reserve(500)
    assert budget._current()["tokens"] == 500
    monkeypatch.setattr(budget, "_today", lambda: "2026-06-02")  # next day
    assert budget._current()["tokens"] == 0


def test_load_corrupt_non_dict(monkeypatch):
    config.USAGE_FILE.write_text("[1, 2, 3]")          # valid JSON, wrong shape
    data = budget._load_from_disk()
    assert data == {"date": None, "tokens": 0}


def test_load_bad_tokens(monkeypatch):
    config.USAGE_FILE.write_text(json.dumps({"date": "2026-06-02", "tokens": "abc"}))
    data = budget._load_from_disk()
    assert data["tokens"] == 0


def test_load_missing_file():
    # autouse fixture points at a fresh path that doesn't exist yet
    data = budget._load_from_disk()
    assert data["tokens"] == 0


class _RaisingPath:
    """A Path-like whose write_text always raises OSError (read_text -> missing)."""
    def write_text(self, *a, **kw):
        raise OSError("disk full")

    def read_text(self, *a, **kw):
        raise FileNotFoundError


async def test_persist_failure_keeps_memory_total(monkeypatch, capsys):
    # Disk persistence is best-effort: a write that raises OSError must not
    # propagate, and the in-memory running total must stay correct.
    monkeypatch.setattr(config, "USAGE_FILE", _RaisingPath())

    assert await budget.reserve(400) is True          # write_text raises, swallowed
    assert budget._current()["tokens"] == 400          # in-memory total intact

    total = await budget.settle(400, 250)              # write_text raises again, swallowed
    assert total == 250                                # reconciled in memory
    assert budget._current()["tokens"] == 250

    # The handler logs but never raises; the budget remains usable afterwards.
    out = capsys.readouterr().out
    assert "could not persist usage" in out
    assert await budget.reserve(100) is True
    assert budget._current()["tokens"] == 350


async def test_settle_clamps_negative_to_zero(monkeypatch):
    # reserve a small amount, then settle against a much larger "reserved" so the
    # arithmetic would drive tokens negative -> must clamp to 0, not go below.
    assert await budget.reserve(100) is True
    total = await budget.settle(reserved=5000, actual=0)
    assert total == 0
    assert budget._current()["tokens"] == 0
    # Still usable after the clamp.
    assert await budget.reserve(50) is True
    assert budget._current()["tokens"] == 50


# --- hardening: coercion, persisted shape, refused-reserve, disk seeding, atomicity ---


async def test_reserve_and_settle_coerce_float_to_int():
    # reserve/settle apply int(...) to their args. A float estimate/actual must be
    # truncated (not stored as a float, not rounded) so the running total stays an int.
    assert await budget.reserve(100.9) is True
    assert budget._current()["tokens"] == 100          # int(100.9) == 100
    total = await budget.settle(100.9, 250.7)           # int(250.7) - int(100.9)
    assert total == 250
    assert budget._current()["tokens"] == 250
    assert isinstance(budget._current()["tokens"], int)


async def test_persist_records_current_date_and_tokens():
    # _persist writes the whole _usage dict, not just the token count: the on-disk
    # date must match the current UTC day so a restart on the same day reloads it.
    assert await budget.reserve(123) is True
    on_disk = json.loads(config.USAGE_FILE.read_text())
    assert on_disk == {"date": budget._today(), "tokens": 123}


async def test_refused_reserve_does_not_increment(monkeypatch):
    # When already at/over the cap, reserve() must return False AND leave the total
    # untouched — a refusal that still spent tokens would be a silent overcharge.
    assert await budget.reserve(1000) is True           # exactly at the cap
    before = budget._current()["tokens"]
    assert before == 1000
    assert await budget.reserve(500) is False
    assert await budget.reserve(1) is False
    assert budget._current()["tokens"] == before        # unchanged by the refusals
    # ...and nothing extra was persisted either.
    assert json.loads(config.USAGE_FILE.read_text())["tokens"] == before


async def test_current_seeds_running_total_from_same_day_disk():
    # Restart-survival: a usage file dated *today* must seed the in-memory counter,
    # so the existing spend counts toward the cap immediately.
    config.USAGE_FILE.write_text(json.dumps({"date": budget._today(), "tokens": 700}))
    budget._usage = None                                # simulate a fresh process
    assert budget._current()["tokens"] == 700           # loaded from disk, not zero
    # reserve() refuses only once the total has *reached* the cap (the documented
    # "overshoot by at most one in-flight reservation" semantics): the seeded 700
    # is still under 1000, so one reserve goes through and pushes over...
    assert await budget.reserve(400) is True
    assert budget._current()["tokens"] == 1100          # 700 (seeded) + 400
    # ...and now that the total is at/over the cap, the next reserve is refused.
    assert await budget.reserve(1) is False
    assert budget._current()["tokens"] == 1100          # refusal left it unchanged


async def test_current_ignores_stale_day_disk(monkeypatch):
    # A usage file from a previous day must NOT seed today's counter; it resets to 0.
    config.USAGE_FILE.write_text(json.dumps({"date": "2000-01-01", "tokens": 999}))
    budget._usage = None
    cur = budget._current()
    assert cur["tokens"] == 0
    assert cur["date"] == budget._today()
    # Full cap is available despite the stale (ignored) on-disk spend.
    assert await budget.reserve(1000) is True


def test_load_bool_tokens_coerced_to_zero():
    # bool is a subclass of int; the explicit isinstance(tokens, bool) guard must
    # reject it so True does not slip through as tokens == 1.
    config.USAGE_FILE.write_text(json.dumps({"date": "2026-06-02", "tokens": True}))
    data = budget._load_from_disk()
    assert data["tokens"] == 0
    assert data["date"] == "2026-06-02"


def test_load_float_tokens_truncated_to_int():
    # A float token count is accepted but coerced via int() (truncate, not round).
    config.USAGE_FILE.write_text(json.dumps({"date": "2026-06-02", "tokens": 12.9}))
    data = budget._load_from_disk()
    assert data["tokens"] == 12
    assert isinstance(data["tokens"], int)


async def test_concurrent_reserves_respect_cap_atomically():
    # The asyncio.Lock makes check-and-spend atomic: 100 concurrent reserves of 100
    # against a 1000 cap must grant exactly 10 (never over-grant), and the final
    # total must land exactly on the cap, never above it.
    import asyncio

    results = await asyncio.gather(*[budget.reserve(100) for _ in range(100)])
    assert sum(results) == 10
    assert budget._current()["tokens"] == 1000
    assert budget._current()["tokens"] <= config.DAILY_TOKEN_LIMIT
