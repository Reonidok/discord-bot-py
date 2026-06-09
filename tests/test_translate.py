import pytest

import middleware.budget as budget
import middleware.config as config
import middleware.llm as llm
import middleware.translate as translate
from tests.fakes import FakeMessage, FakeReaction, FakeUser, FakeMember


# --- engine switch --------------------------------------------------------

def test_engine_get_set():
    assert translate.get_engine() == "api"
    assert translate.set_engine("llm") is True
    assert translate.get_engine() == "llm"
    assert translate.set_engine("API") is True        # case-insensitive
    assert translate.get_engine() == "api"
    assert translate.set_engine("bogus") is False      # invalid -> unchanged
    assert translate.get_engine() == "api"


def test_flag_map():
    assert translate.FLAG_TO_LANG["🇯🇵"] == "ja"
    assert translate.FLAG_TO_LANG["🇩🇪"] == "de"


# --- translate_text engine routing ----------------------------------------

async def test_translate_text_api(monkeypatch):
    translate.set_engine("api")
    monkeypatch.setattr(translate, "_api_translate", lambda t, l: f"[{l}]{t}")
    assert await translate.translate_text("hi", "ru") == "[ru]hi"


async def test_translate_text_llm(monkeypatch):
    translate.set_engine("llm")
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def fake_tr(text, lang):
        return ("LLMOUT", 5)
    monkeypatch.setattr(llm, "translate", fake_tr)
    assert await translate.translate_text("hi", "ja") == "LLMOUT"


async def test_translate_text_llm_fails_falls_back_to_api(monkeypatch):
    translate.set_engine("llm")
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def boom(text, lang):
        raise RuntimeError("llm down")
    monkeypatch.setattr(llm, "translate", boom)
    monkeypatch.setattr(translate, "_api_translate", lambda t, l: "APIFALLBACK")
    assert await translate.translate_text("hi", "ja") == "APIFALLBACK"


async def test_translate_text_llm_budget_exhausted_uses_api(monkeypatch):
    translate.set_engine("llm")
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 0)    # over cap immediately

    async def should_not_run(text, lang):
        raise AssertionError("LLM must not be called when budget is exhausted")
    monkeypatch.setattr(llm, "translate", should_not_run)
    monkeypatch.setattr(translate, "_api_translate", lambda t, l: "APIONLY")
    assert await translate.translate_text("hi", "ja") == "APIONLY"


# --- handle_flag_reaction -------------------------------------------------

async def test_flag_reaction_ignores_bot():
    msg = FakeMessage(content="hello")
    await translate.handle_flag_reaction(FakeReaction("🇯🇵", msg), FakeUser(bot=True))
    assert msg.replies == []


async def test_flag_reaction_unknown_flag():
    msg = FakeMessage(content="hello")
    await translate.handle_flag_reaction(FakeReaction("🍕", msg), FakeUser())
    assert msg.replies == []


async def test_flag_reaction_empty_message():
    msg = FakeMessage(content="")
    await translate.handle_flag_reaction(FakeReaction("🇯🇵", msg), FakeUser())
    assert msg.replies == []


async def test_flag_reaction_happy_path(monkeypatch):
    async def fake_tt(text, lang):
        return f"translated-{lang}"
    monkeypatch.setattr(translate, "translate_text", fake_tt)

    msg = FakeMessage(content="hello", id=7)
    await translate.handle_flag_reaction(FakeReaction("🇯🇵", msg), FakeUser())
    assert "translated-ja" in msg.replies[-1][0]
    assert "✅" in msg.reactions_added
    assert (7, "ja") in translate.translated_cache


async def test_flag_reaction_cache_skips(monkeypatch):
    async def fake_tt(text, lang):
        return "x"
    monkeypatch.setattr(translate, "translate_text", fake_tt)
    translate.translated_cache[(7, "ja")] = True
    msg = FakeMessage(content="hello", id=7)
    await translate.handle_flag_reaction(FakeReaction("🇯🇵", msg), FakeUser())
    assert msg.replies == []   # cached -> skipped


# --- /translator command --------------------------------------------------

async def test_command_shows_engine():
    msg = FakeMessage(content="/translator", author=FakeMember())
    await translate.handle_command(msg, "")
    assert "api" in msg.replies[-1][0].lower()


async def test_command_switch_requires_admin():
    msg = FakeMessage(content="/translator llm", author=FakeMember(admin=False))
    await translate.handle_command(msg, "llm")
    assert translate.get_engine() == "api"          # unchanged
    assert "admin" in msg.replies[-1][0].lower()


async def test_command_admin_switch():
    msg = FakeMessage(content="/translator llm", author=FakeMember(admin=True))
    await translate.handle_command(msg, "llm")
    assert translate.get_engine() == "llm"
    assert "llm" in msg.replies[-1][0].lower()


async def test_command_invalid_engine():
    msg = FakeMessage(content="/translator x", author=FakeMember(admin=True))
    await translate.handle_command(msg, "x")
    assert translate.get_engine() == "api"          # unchanged


# --- _api_translate (line 53) ---------------------------------------------

def test_api_translate_wraps_google_translator(monkeypatch):
    captured = {}

    class FakeGoogleTranslator:
        def __init__(self, source=None, target=None):
            captured["source"] = source
            captured["target"] = target

        def translate(self, text):
            captured["text"] = text
            return f"GT::{text}"

    monkeypatch.setattr(translate, "GoogleTranslator", FakeGoogleTranslator)

    # _api_translate is sync — call it directly, no await.
    result = translate._api_translate("hi", "ru")
    assert result == "GT::hi"
    assert captured["source"] == "auto"
    assert captured["target"] == "ru"
    assert captured["text"] == "hi"


# --- handle_flag_reaction error branch (lines 104-106) --------------------

async def test_flag_reaction_translate_error_branch(monkeypatch):
    async def boom(text, lang):
        raise RuntimeError("translation backend exploded")
    monkeypatch.setattr(translate, "translate_text", boom)

    msg = FakeMessage(content="some non-empty text", id=42)
    await translate.handle_flag_reaction(FakeReaction("🇯🇵", msg), FakeUser())

    # An error reply was sent, and it surfaces the failure (no LLM internals,
    # just the generic "Translation error" prefix from the except branch).
    assert len(msg.replies) == 1
    assert "Translation error" in msg.replies[-1][0]
    # No success-marker reaction and the cache key must NOT be recorded so the
    # message can be retried later.
    assert "✅" not in msg.reactions_added
    assert (42, "ja") not in translate.translated_cache


# --- hardening: exact happy-path reply shape ------------------------------

async def test_flag_reaction_happy_path_exact_reply_and_marker(monkeypatch):
    """Pin the full reply format (lang code + flag emoji prefix), that exactly
    one (un-chunked) reply is sent, and that the ✅ lands on the reacted message."""
    async def fake_tt(text, lang):
        # The handler must forward the ORIGINAL message content + the resolved lang.
        assert text == "hello world"
        assert lang == "ja"
        return f"translated::{text}"
    monkeypatch.setattr(translate, "translate_text", fake_tt)

    msg = FakeMessage(content="hello world", id=11)
    reaction = FakeReaction("🇯🇵", msg)
    await translate.handle_flag_reaction(reaction, FakeUser())

    # Exactly one reply, with the full formatted prefix (a dropped lang/emoji or
    # a chunking regression would change this).
    assert len(msg.replies) == 1
    assert msg.replies[0][0] == "**Translation (ja) 🇯🇵:** translated::hello world"
    # The success marker is added to reaction.message, exactly once.
    assert msg.reactions_added == ["✅"]
    assert (11, "ja") in translate.translated_cache


async def test_flag_reaction_error_surfaces_exception_text(monkeypatch):
    """The except branch must include the real exception text (not just the
    'Translation error' prefix) — a regression swallowing `e` would fail here."""
    async def boom(text, lang):
        raise RuntimeError("backend 503")
    monkeypatch.setattr(translate, "translate_text", boom)

    msg = FakeMessage(content="text", id=99)
    await translate.handle_flag_reaction(FakeReaction("🇩🇪", msg), FakeUser())

    assert msg.replies[-1][0] == "Translation error: backend 503"
    assert msg.reactions_added == []
    assert (99, "de") not in translate.translated_cache


async def test_flag_reaction_marker_failure_keeps_cache_but_replies_error(monkeypatch):
    """add_reaction fails AFTER a successful translate + reply: the cache key was
    already written (so no pointless retry), yet the except branch still fires and
    sends an error reply. Pins the cache-set-before-add_reaction ordering."""
    async def fake_tt(text, lang):
        return "ok"
    monkeypatch.setattr(translate, "translate_text", fake_tt)

    class MarkerFailMessage(FakeMessage):
        async def add_reaction(self, emoji):
            raise RuntimeError("cannot react")

    msg = MarkerFailMessage(content="text", id=77)
    await translate.handle_flag_reaction(FakeReaction("🇯🇵", msg), FakeUser())

    # The successful content reply happened first, then the error reply.
    assert len(msg.replies) == 2
    assert msg.replies[0][0] == "**Translation (ja) 🇯🇵:** ok"
    assert msg.replies[1][0] == "Translation error: cannot react"
    assert msg.reactions_added == []          # marker never landed
    # Cache key set before add_reaction, so it survives the failure.
    assert (77, "ja") in translate.translated_cache


# --- hardening: translate_text engine internals ---------------------------

async def test_translate_text_api_calls_real_wrapper(monkeypatch):
    """The existing api-routing test stubs out _api_translate entirely. Here we
    leave the real wrapper in place and only fake the SDK, proving the api engine
    routes through _api_translate -> GoogleTranslator(source='auto', target=lang)."""
    translate.set_engine("api")
    seen = {}

    class FakeGoogleTranslator:
        def __init__(self, source=None, target=None):
            seen["source"] = source
            seen["target"] = target

        def translate(self, text):
            seen["text"] = text
            return f"sdk::{text}"

    monkeypatch.setattr(translate, "GoogleTranslator", FakeGoogleTranslator)
    # LLM must never be consulted on the api path.
    async def no_llm(text, lang):
        raise AssertionError("llm.translate must not run on the api engine")
    monkeypatch.setattr(llm, "translate", no_llm)

    assert await translate.translate_text("hi", "fr") == "sdk::hi"
    assert seen == {"source": "auto", "target": "fr", "text": "hi"}


async def test_translate_text_llm_settles_budget_to_actual(monkeypatch):
    """On the LLM path, the worst-case reservation must be reconciled down to the
    real token count via settle() — otherwise the daily budget leaks the estimate."""
    translate.set_engine("llm")
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def fake_tr(text, lang):
        return ("LLMOUT", 5)
    monkeypatch.setattr(llm, "translate", fake_tr)

    assert await translate.translate_text("hi", "ja") == "LLMOUT"
    # estimate = max(len("hi")//2, 256) + 256 = 512; reserve 512, settle to 5.
    usage = budget._current()
    assert usage["tokens"] == 5


async def test_translate_text_llm_empty_output_falls_back_to_api(monkeypatch):
    """A *successful* LLM call that returns an empty string must NOT be used; the
    `if translated:` guard sends it to the API translator instead. Distinct from the
    raises/budget-exhausted branches."""
    translate.set_engine("llm")
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def empty_tr(text, lang):
        return ("", 4)
    monkeypatch.setattr(llm, "translate", empty_tr)
    monkeypatch.setattr(translate, "_api_translate", lambda t, l: "APIFALLBACK")

    assert await translate.translate_text("hi", "ja") == "APIFALLBACK"
    # The (real, non-empty) LLM usage was still settled — 4 tokens, not the estimate.
    assert budget._current()["tokens"] == 4


async def test_translate_text_llm_skips_budget_when_no_providers(monkeypatch):
    """Engine is 'llm' but no providers configured -> llm.has_providers() is False,
    so we go straight to the API translator and never touch the budget."""
    translate.set_engine("llm")
    monkeypatch.setattr(config, "GEMINI_KEYS", [])
    monkeypatch.setattr(config, "ANTHROPIC_KEYS", [])
    monkeypatch.setattr(config, "OPENAI_KEYS", [])
    assert llm.has_providers() is False

    async def reserve_must_not_run(estimate):
        raise AssertionError("budget.reserve must not run when no providers exist")
    monkeypatch.setattr(budget, "reserve", reserve_must_not_run)
    monkeypatch.setattr(translate, "_api_translate", lambda t, l: "APIONLY")

    assert await translate.translate_text("hi", "ja") == "APIONLY"
