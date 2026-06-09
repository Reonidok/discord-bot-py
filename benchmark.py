"""Micro-benchmark of the bot's LOCAL hot paths (CPU/disk only).

NOTE: real-world /explain and translation latency is dominated by network calls
to the LLM / translation APIs and to Discord (hundreds of ms to seconds). Those
are NOT measured here — this only covers the local processing the bot does per
event, so you can see that none of it is a bottleneck.

Run: ./venv/bin/python benchmark.py
"""
import asyncio
import base64
import tempfile
import time
from pathlib import Path

import middleware.config as config

config.ANTHROPIC_KEYS = ["a", "a2"]
config.OPENAI_KEYS = ["o"]
config.GEMINI_KEYS = ["g"]
config.PROVIDER_ORDER = ["gemini", "anthropic", "openai"]
config.USAGE_FILE = Path(tempfile.mkdtemp()) / "usage.json"
config.DAILY_TOKEN_LIMIT = 10 ** 12

from middleware import messages, llm, textutil, explain, budget  # noqa: E402

LONG_TEXT = "x" * 4000
IMG_BYTES = b"\x00" * 100_000
IMAGES = [("image/png", base64.standard_b64encode(IMG_BYTES).decode())]


def bench(name, fn, iters):
    for _ in range(min(1000, iters)):   # warmup
        fn()
    t0 = time.perf_counter()
    for _ in range(iters):
        fn()
    dt = time.perf_counter() - t0
    return (name, iters, dt / iters * 1e6, iters / dt)


def bench_async(name, coro_fn, iters):
    async def loop():
        for _ in range(iters):
            await coro_fn()
    t0 = time.perf_counter()
    asyncio.run(loop())
    dt = time.perf_counter() - t0
    return (name, iters, dt / iters * 1e6, iters / dt)


async def _budget_roundtrip():
    await budget.reserve(100)
    await budget.settle(100, 50)


def main():
    results = [
        bench("messages.lang_for (Cyrillic detect)",
              lambda: messages.lang_for("Привет, как дела сегодня?"), 200_000),
        bench("llm._attempts() (4 keys, ordered)",
              lambda: llm._attempts(), 200_000),
        bench("llm._openai_style_content (+1 image)",
              lambda: llm._openai_style_content("hello", IMAGES), 200_000),
        bench("explain._build_user_text",
              lambda: explain._build_user_text("a message", "answer in JP", True), 200_000),
        bench("llm._translate_system",
              lambda: llm._translate_system("ja"), 200_000),
        bench("textutil.split_for_discord (4000 chars)",
              lambda: textutil.split_for_discord(LONG_TEXT, 1990), 200_000),
        bench("base64 encode 100 KB image",
              lambda: base64.standard_b64encode(IMG_BYTES), 20_000),
        bench_async("budget reserve+settle (incl. disk write)",
                    _budget_roundtrip, 10_000),
    ]

    print()
    print("Local hot-path benchmark (CPU/disk only — excludes network/LLM/Discord)")
    print("=" * 78)
    print(f"{'operation':<44}{'iters':>8}{'µs/op':>11}{'ops/sec':>15}")
    print("-" * 78)
    for name, iters, per, ops in results:
        print(f"{name:<44}{iters:>8,}{per:>11.3f}{ops:>15,.0f}")
    print("=" * 78)
    print("Reminder: a real /explain call is dominated by the LLM round-trip "
          "(~1-10 s),\nnot by any of the above (all sub-millisecond).")


if __name__ == "__main__":
    main()
