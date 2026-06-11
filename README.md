# Discord Translation Bot

A Discord bot that translates messages via flag reactions and explains messages (text or images) with an LLM via `!explain`.

## Features
- 🌍 Translate via flag reactions — react with a country flag, get the message translated into that language
- 🔀 Switchable translation engine — free Google API or an LLM, swap at runtime with `!translator`
- 🧠 `!explain` — reply to a message and type `!explain` to get an LLM explanation of its text or image(s)
- 🔁 Provider fallback — **Gemini (free)** → Anthropic (Claude) → OpenAI (ChatGPT) by default; order configurable via `PROVIDER_ORDER`; multiple keys per provider supported
- 🆓 Free option — Gemini has a free tier, so `!explain` can run at **zero cost** with just `GEMINI_API_KEY`
- ⏸️ Paid cooldown — if a paid key errors, it's skipped for 24h (falls through to Gemini), retried only after
- 📊 Daily token budget — capped at 200k tokens/day (configurable), resets 00:00 UTC
- 🚀 systemd & Docker support
- 🧠 In-memory translation cache (no DB)

## Requirements
- Python 3.9+
- Discord bot token (enable the **Message Content** and **Server Members/Reactions** privileged intents in the Discord Developer Portal)
- (Optional, for `!explain`) an API key from Anthropic, OpenAI, **and/or Gemini** — Gemini's is free (no card) at https://aistudio.google.com

## Configuration

Copy `.env.example` to `.env` and fill it in:

```bash
cp .env.example .env
```

| Variable | Required | Default | Notes |
|---|---|---|---|
| `DISCORD_TOKEN` | yes | — | Discord bot token |
| `GEMINI_API_KEY` | for `!explain` | — | **Free** (no card). Comma-separated. Tried first — enough on its own |
| `ANTHROPIC_API_KEY` | for `!explain` | — | Paid. One or more keys, comma-separated |
| `OPENAI_API_KEY` | for `!explain` | — | Paid. Comma-separated |
| `PROVIDER_ORDER` | no | `gemini,anthropic,openai` | Fallback order across providers |
| `TRANSLATE_ENGINE` | no | `api` | Startup translation engine: `api` or `llm` (switch live with `!translator`) |
| `ANTHROPIC_MODEL` | no | `claude-opus-4-8` | Bump to use a newer Claude without code changes |
| `OPENAI_MODEL` | no | `gpt-5.5` | Bump to use a newer GPT without code changes |
| `GEMINI_MODEL` | no | `gemini-2.5-flash` | Or `gemini-2.5-flash-lite` (~1500 req/day) |
| `PAID_COOLDOWN_HOURS` | no | `24` | Skip a paid key for this long after it errors |
| `DAILY_TOKEN_LIMIT` | no | `200000` | Combined input+output tokens per day (all providers) |
| `GITHUB_URL` | no | this repo | Shown in the "limit reached" message |
| `USAGE_STATE_FILE` | no | `usage_state.json` | Daily counter persistence path |

The fallback order follows `PROVIDER_ORDER` (default **Gemini → Anthropic → OpenAI**), trying every key of each provider in turn. For a zero-cost setup, set only `GEMINI_API_KEY`. If no LLM key is set, `!explain` is disabled but flag translation still works.

## Usage
- **Translate:** react to any text message with a country flag (e.g. 🇩🇪, 🇯🇵). The bot replies with the translation and adds a ✅.
- **Explain:** reply to a message and send `!explain`. You can add an instruction that **overrides the defaults**, e.g. `!explain answer in Japanese`, `!explain опиши на японском`, `!explain TL;DR`. With no instruction: images are described in English, text is answered in the message's own language.
  - By default the bot first shows a bilingual (EN/JP) **consent prompt** with Agree/Cancel buttons, warning that the content goes to an external AI (whose free tier may train on it). Only the person who ran `!explain` can press it. Disable with `EXPLAIN_REQUIRE_CONSENT=false`.
- **Switch translation engine:** `!translator` shows the current engine; `!translator llm` or `!translator api` switches it at runtime (server-admin only). The `llm` engine falls back to the free Google API if the LLM fails or the daily token budget is used up.

## Install (local)
```bash
pip install -r requirements.txt
export DISCORD_TOKEN=...        # or put it in .env
python app.py
```

## Docker
`.env` is excluded from the image — pass secrets at run time:
```bash
docker build -t discord-bot .
docker run --env-file .env discord-bot
```

## Development / Tests
```bash
pip install -r requirements-dev.txt   # adds pytest + pytest-asyncio
pytest                                 # full suite (no network; everything mocked)
python benchmark.py                    # local hot-path performance report
```

## systemd (Linux)
`install.sh` creates a venv and installs/enables a service that loads all config from `.env` in the repo directory (`EnvironmentFile=` — no secrets in the unit file). The token comes from `.env`; if you export `DISCORD_TOKEN` instead, the script writes it into `.env` for you. LLM keys go in the same `.env`:
```bash
export DISCORD_TOKEN=...   # optional if .env already has it
./install.sh
```
