import pytest

import discord

import middleware.config as config
import middleware.llm as llm
import middleware.budget as budget
import middleware.explain as explain
import middleware.consent as consent
import middleware.messages as messages
from tests.fakes import FakeMessage, FakeChannel, FakeReference, FakeAttachment, FakeBot, FakeUser


# --- pure helpers ---------------------------------------------------------

def test_build_user_text_instruction_priority():
    t = explain._build_user_text("", "answer in Japanese", True)
    assert "answer in Japanese" in t and "follow this exactly" in t
    assert "attached image" in t


def test_build_user_text_text_only():
    t = explain._build_user_text("Hello", "", False)
    assert "Hello" in t and "User's request" not in t


def test_build_user_text_empty():
    assert explain._build_user_text("", "", False) == "Explain this."


# --- image extraction -----------------------------------------------------

async def test_extract_images_basic():
    src = FakeMessage(attachments=[FakeAttachment("image/png")])
    images = await explain._extract_images(src)
    assert len(images) == 1
    assert images[0][0] == "image/png"


async def test_extract_images_skips_non_images():
    src = FakeMessage(attachments=[FakeAttachment("text/plain"), FakeAttachment("image/jpeg")])
    images = await explain._extract_images(src)
    assert [m for m, _ in images] == ["image/jpeg"]


async def test_extract_images_unknown_type_coerced():
    src = FakeMessage(attachments=[FakeAttachment("image/tiff")])
    images = await explain._extract_images(src)
    assert images[0][0] == "image/png"   # unknown -> png


async def test_extract_images_read_failure_skipped():
    src = FakeMessage(attachments=[FakeAttachment("image/png", fail=True)])
    assert await explain._extract_images(src) == []


async def test_extract_images_cap(monkeypatch):
    monkeypatch.setattr(config, "MAX_IMAGES", 2)
    src = FakeMessage(attachments=[FakeAttachment("image/png") for _ in range(5)])
    assert len(await explain._extract_images(src)) == 2


async def test_gather_content_snapshot_fallback():
    snap = FakeMessage(content="forwarded text")
    replied = FakeMessage(content="", message_snapshots=[snap])
    text, images = await explain._gather_content(replied)
    assert text == "forwarded text"


# --- handle() flow --------------------------------------------------------

def _reply_setup(replied_text="hi there"):
    channel = FakeChannel(id=100)
    replied = FakeMessage(content=replied_text, id=5, channel=channel)
    channel._messages[5] = replied
    ref = FakeReference(message_id=5, channel_id=100, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=channel, reference=ref, author=FakeUser(1))
    return msg


async def test_handle_not_a_reply():
    msg = FakeMessage(content="!explain", reference=None)
    await explain.handle(FakeBot(), msg, "")
    assert len(msg.replies) == 1   # usage hint


async def test_handle_happy_path(monkeypatch):
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def fake_explain(user_text, images):
        return ("THE ANSWER", 42)
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup("explain me")
    await explain.handle(FakeBot(), msg, "")
    assert msg.replies[-1][0] == "THE ANSWER"
    # budget was charged the real amount
    assert budget._current()["tokens"] == 42


async def test_handle_budget_exhausted(monkeypatch):
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 0)   # always over cap

    called = {"n": 0}
    async def fake_explain(u, i):
        called["n"] += 1
        return ("x", 1)
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup()
    await explain.handle(FakeBot(), msg, "")
    assert called["n"] == 0                       # never called the LLM
    assert "github.com" in msg.replies[-1][0].lower() or "limit" in msg.replies[-1][0].lower()


async def test_handle_llm_failure_releases_budget(monkeypatch):
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def boom(u, i):
        raise RuntimeError("all providers failed")
    monkeypatch.setattr(llm, "explain", boom)

    msg = _reply_setup()
    await explain.handle(FakeBot(), msg, "")
    assert budget._current()["tokens"] == 0       # reservation released on failure


async def test_handle_consent_declined(monkeypatch):
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", True)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def declined(message):
        return False
    monkeypatch.setattr(consent, "confirm", declined)

    called = {"n": 0}
    async def fake_explain(u, i):
        called["n"] += 1
        return ("x", 1)
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup()
    await explain.handle(FakeBot(), msg, "")
    assert called["n"] == 0                        # consent declined -> no LLM call
    assert budget._current()["tokens"] == 0        # nothing reserved


# --- _resolve_replied branches --------------------------------------------

def _bare_discord_message(content="resolved text"):
    """A genuine discord.Message instance (bypassing __init__) so that the
    `isinstance(ref.resolved, discord.Message)` branch is taken."""
    m = object.__new__(discord.Message)
    m.content = content
    m.attachments = []
    return m


async def test_resolve_replied_resolved_is_discord_message():
    # ref.resolved is a real discord.Message -> returned directly (line 47-48),
    # without ever touching the channel.
    resolved = _bare_discord_message("from resolved")
    ref = FakeReference(message_id=5, channel_id=100, resolved=resolved)
    msg = FakeMessage(content="!explain", id=9, channel=FakeChannel(id=100), reference=ref)
    out = await explain._resolve_replied(FakeBot(), msg)
    assert out is resolved


async def test_resolve_replied_cross_channel_get_channel():
    # ref.channel_id differs from the current channel -> resolve via bot.get_channel.
    other = FakeChannel(id=200)
    replied = FakeMessage(content="cross-channel", id=7, channel=other)
    other._messages[7] = replied
    bot = FakeBot(channels={200: other})

    current = FakeChannel(id=100)
    ref = FakeReference(message_id=7, channel_id=200, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=current, reference=ref)

    out = await explain._resolve_replied(bot, msg)
    assert out is replied


async def test_resolve_replied_cross_channel_fetch_channel_fallback():
    # bot.get_channel returns None (not cached) -> falls back to bot.fetch_channel.
    other = FakeChannel(id=200)
    replied = FakeMessage(content="fetched-channel", id=7, channel=other)
    other._messages[7] = replied
    # get_channel(200) -> None because the channel isn't in get_channel's map,
    # but fetch_channel can still reach it.
    bot = FakeBot()
    bot._channels = {}                 # get_channel(200) -> None

    async def fetch_channel(cid):
        assert cid == 200
        return other
    bot.fetch_channel = fetch_channel

    current = FakeChannel(id=100)
    ref = FakeReference(message_id=7, channel_id=200, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=current, reference=ref)

    out = await explain._resolve_replied(bot, msg)
    assert out is replied


async def test_resolve_replied_same_channel_fetch():
    # ref.channel_id == current channel -> use message.channel.fetch_message.
    channel = FakeChannel(id=100)
    replied = FakeMessage(content="same-channel", id=5, channel=channel)
    channel._messages[5] = replied
    ref = FakeReference(message_id=5, channel_id=100, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=channel, reference=ref)

    out = await explain._resolve_replied(FakeBot(), msg)
    assert out is replied


async def test_resolve_replied_no_channel_id_uses_current():
    # ref.channel_id falsy -> use the current channel (else branch).
    channel = FakeChannel(id=100)
    replied = FakeMessage(content="no-channel-id", id=5, channel=channel)
    channel._messages[5] = replied
    ref = FakeReference(message_id=5, channel_id=None, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=channel, reference=ref)

    out = await explain._resolve_replied(FakeBot(), msg)
    assert out is replied


# --- handle() error / refusal paths ---------------------------------------

async def test_handle_resolve_raises_replies_fail(monkeypatch):
    # _resolve_replied raises (channel.fetch_message blows up) -> msg.fail, no LLM.
    channel = FakeChannel(id=100)

    async def boom_fetch(mid):
        raise RuntimeError("cannot fetch")
    channel.fetch_message = boom_fetch

    ref = FakeReference(message_id=5, channel_id=100, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=channel, reference=ref)

    called = {"n": 0}
    async def fake_explain(u, i):
        called["n"] += 1
        return ("x", 1)
    monkeypatch.setattr(llm, "explain", fake_explain)

    await explain.handle(FakeBot(), msg, "")
    assert called["n"] == 0
    assert msg.replies[-1][0] == messages.fail("en")
    assert budget._current()["tokens"] == 0


async def test_handle_resolve_raises_fail_lang_ru(monkeypatch):
    # The fail message language follows the question text (Cyrillic -> ru).
    channel = FakeChannel(id=100)

    async def boom_fetch(mid):
        raise RuntimeError("cannot fetch")
    channel.fetch_message = boom_fetch

    ref = FakeReference(message_id=5, channel_id=100, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=channel, reference=ref)

    await explain.handle(FakeBot(), msg, "объясни это")
    assert msg.replies[-1][0] == messages.fail("ru")


async def test_handle_nothing_to_explain(monkeypatch):
    # Replied resolves but has neither text nor images -> msg.nothing.
    channel = FakeChannel(id=100)
    replied = FakeMessage(content="", id=5, channel=channel)   # no text, no attachments
    channel._messages[5] = replied
    ref = FakeReference(message_id=5, channel_id=100, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=channel, reference=ref)

    called = {"n": 0}
    async def fake_explain(u, i):
        called["n"] += 1
        return ("x", 1)
    monkeypatch.setattr(llm, "explain", fake_explain)

    await explain.handle(FakeBot(), msg, "")
    assert called["n"] == 0
    assert msg.replies[-1][0] == messages.nothing("en")
    assert budget._current()["tokens"] == 0


async def test_handle_no_providers(monkeypatch):
    # llm.has_providers() False -> msg.fail, LLM never called, nothing reserved.
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(llm, "has_providers", lambda: False)

    called = {"n": 0}
    async def fake_explain(u, i):
        called["n"] += 1
        return ("x", 1)
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup("explain me")
    await explain.handle(FakeBot(), msg, "")
    assert called["n"] == 0
    assert msg.replies[-1][0] == messages.fail("en")
    assert budget._current()["tokens"] == 0


async def test_handle_no_providers_lang_from_replied_text(monkeypatch):
    # The refusal language follows the replied text (Cyrillic -> ru), not the question.
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(llm, "has_providers", lambda: False)

    msg = _reply_setup("это сообщение на русском")
    await explain.handle(FakeBot(), msg, "")
    assert msg.replies[-1][0] == messages.fail("ru")


async def test_handle_empty_answer_settles_and_fails(monkeypatch):
    # llm.explain returns ("", N) -> budget settled to N (not leaked) and msg.fail.
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def fake_explain(user_text, images):
        return ("", 37)
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup("explain me")
    await explain.handle(FakeBot(), msg, "")
    assert msg.replies[-1][0] == messages.fail("en")
    # reservation reconciled to the real token count, not left at the estimate.
    assert budget._current()["tokens"] == 37


# --- HARDENING -----------------------------------------------------------
# The tests below tighten the assertions of the new tests so that a real
# regression (not just a missing-coverage line) would make them fail.


def test_build_user_text_all_three_parts_ordered():
    # When question + text + image all present, the request comes first and the
    # text-to-explain second; the image clause is NOT added because real text exists.
    t = explain._build_user_text("ORIGINAL", "do X", True)
    assert t.index("User's request") < t.index("Message to explain")
    assert "ORIGINAL" in t
    # text present -> image fallback clause must NOT appear (elif branch skipped)
    assert "attached image" not in t


def test_build_user_text_text_blocks_image_clause():
    # has_image True but replied_text non-empty -> the "Explain what is shown"
    # image clause must be suppressed (the `elif has_image` is an elif, not an if).
    t = explain._build_user_text("some text", "", True)
    assert "Message to explain" in t and "attached image" not in t


async def test_extract_images_cap_stops_reading(monkeypatch):
    # MAX_IMAGES must break the loop early: a later attachment beyond the cap is
    # never .read() at all (not merely truncated from the result list).
    monkeypatch.setattr(config, "MAX_IMAGES", 2)
    reads = {"n": 0}

    class CountingAttachment(FakeAttachment):
        async def read(self):
            reads["n"] += 1
            return await super().read()

    src = FakeMessage(attachments=[CountingAttachment("image/png") for _ in range(5)])
    out = await explain._extract_images(src)
    assert len(out) == 2
    assert reads["n"] == 2          # stopped after the cap, didn't read all 5


async def test_extract_images_preserves_data_and_type():
    # The base64 payload must be the actual bytes of each attachment, and the
    # media_type must be carried through verbatim for an allowed type.
    import base64
    src = FakeMessage(attachments=[FakeAttachment("image/jpeg", data=b"\xff\xd8\xff\xe0JFIF")])
    images = await explain._extract_images(src)
    assert images[0][0] == "image/jpeg"
    assert base64.standard_b64decode(images[0][1]) == b"\xff\xd8\xff\xe0JFIF"


async def test_gather_content_snapshot_images():
    # A forward snapshot with no text but image attachments -> images flow through
    # from the snapshot (pins the `images = await _extract_images(snap)` branch).
    snap = FakeMessage(content="", attachments=[FakeAttachment("image/png")])
    replied = FakeMessage(content="", message_snapshots=[snap])
    text, images = await explain._gather_content(replied)
    assert text == ""
    assert len(images) == 1 and images[0][0] == "image/png"


async def test_gather_content_prefers_own_text_over_snapshot():
    # If the message itself has content, the snapshot fallback must NOT run.
    snap = FakeMessage(content="SNAPSHOT", attachments=[FakeAttachment("image/png")])
    replied = FakeMessage(content="OWN TEXT", message_snapshots=[snap])
    text, images = await explain._gather_content(replied)
    assert text == "OWN TEXT"
    assert images == []            # snapshot images not pulled in


async def test_resolve_replied_resolved_must_be_discord_message():
    # A `resolved` that is NOT a discord.Message (here a FakeMessage) must be
    # ignored and the target fetched from the channel instead. This pins the
    # `isinstance(..., discord.Message)` guard: a mutation to a bare truthiness
    # check would wrongly return the fake `resolved`.
    fake_resolved = FakeMessage(content="DO NOT USE ME", id=5)
    channel = FakeChannel(id=100)
    real = FakeMessage(content="from fetch", id=5, channel=channel)
    channel._messages[5] = real
    ref = FakeReference(message_id=5, channel_id=100, resolved=fake_resolved)
    msg = FakeMessage(content="!explain", id=9, channel=channel, reference=ref)

    out = await explain._resolve_replied(FakeBot(), msg)
    assert out is real
    assert out is not fake_resolved


async def test_resolve_replied_cross_channel_prefers_get_channel_over_fetch():
    # get_channel hit -> fetch_channel must NOT be called (short-circuit `or`).
    other = FakeChannel(id=200)
    replied = FakeMessage(content="cross", id=7, channel=other)
    other._messages[7] = replied
    bot = FakeBot(channels={200: other})

    async def fetch_channel_boom(cid):
        raise AssertionError("fetch_channel must not be called when get_channel hits")
    bot.fetch_channel = fetch_channel_boom

    current = FakeChannel(id=100)
    ref = FakeReference(message_id=7, channel_id=200, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=current, reference=ref)

    out = await explain._resolve_replied(bot, msg)
    assert out is replied


async def test_resolve_replied_cross_channel_fetches_from_resolved_channel():
    # The message is fetched from the *resolved* (other) channel, not the current
    # one. Make the current channel's fetch_message blow up to prove it's unused.
    other = FakeChannel(id=200)
    replied = FakeMessage(content="cross", id=7, channel=other)
    other._messages[7] = replied
    bot = FakeBot(channels={200: other})

    current = FakeChannel(id=100)

    async def current_fetch_boom(mid):
        raise AssertionError("must fetch from the cross-channel, not the current one")
    current.fetch_message = current_fetch_boom

    ref = FakeReference(message_id=7, channel_id=200, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=current, reference=ref)

    out = await explain._resolve_replied(bot, msg)
    assert out is replied


async def test_handle_happy_path_settles_to_actual_not_estimate(monkeypatch):
    # On success the budget must equal the REAL token count, not the worst-case
    # reservation estimate. With a long question the estimate is large; settling
    # to 7 proves reserve->settle reconciliation (not a leaked reservation).
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)
    monkeypatch.setattr(config, "OPENAI_MAX_OUTPUT_TOKENS", 6000)

    seen = {}

    async def fake_explain(user_text, images):
        seen["user_text"] = user_text
        return ("ANSWER", 7)
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup("explain me")
    long_question = "please " * 50
    await explain.handle(FakeBot(), msg, long_question)

    assert msg.replies[-1][0] == "ANSWER"
    assert budget._current()["tokens"] == 7          # actual, far below the >6000 estimate
    # the inline instruction was threaded into the LLM prompt
    assert long_question in seen["user_text"]
    assert "explain me" in seen["user_text"]          # replied text included too


async def test_handle_long_answer_is_chunked(monkeypatch):
    # An answer longer than MAX_REPLY_CHARS must be split: first chunk via reply,
    # the remainder via channel.send (pins the send_chunked wiring on the success path).
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)
    monkeypatch.setattr(config, "MAX_REPLY_CHARS", 100)

    answer = "A" * 250

    async def fake_explain(user_text, images):
        return (answer, 5)
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup("explain me")
    await explain.handle(FakeBot(), msg, "")

    # first 100 chars went to reply, the rest (150 chars) went to channel.send in 100+50
    assert msg.replies[-1][0] == answer[:100]
    assert msg.channel.sent == [answer[100:200], answer[200:250]]


async def test_handle_no_providers_skips_consent(monkeypatch):
    # When there are no providers, consent must NOT be requested (the no-providers
    # refusal happens before the consent gate). Also no LLM call, nothing reserved.
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", True)
    monkeypatch.setattr(llm, "has_providers", lambda: False)

    consent_calls = {"n": 0}

    async def spy_confirm(message):
        consent_calls["n"] += 1
        return True
    monkeypatch.setattr(consent, "confirm", spy_confirm)

    async def fake_explain(u, i):
        raise AssertionError("LLM must not be called without providers")
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup("explain me")
    await explain.handle(FakeBot(), msg, "")
    assert consent_calls["n"] == 0
    assert msg.replies[-1][0] == messages.fail("en")
    assert budget._current()["tokens"] == 0


async def test_handle_nothing_checked_before_providers(monkeypatch):
    # Empty content short-circuits with `nothing` even when providers exist and
    # consent would pass — proves the nothing-to-explain check precedes them.
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", True)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])

    async def spy_confirm(message):
        raise AssertionError("consent must not run when there's nothing to explain")
    monkeypatch.setattr(consent, "confirm", spy_confirm)

    channel = FakeChannel(id=100)
    replied = FakeMessage(content="", id=5, channel=channel)
    channel._messages[5] = replied
    ref = FakeReference(message_id=5, channel_id=100, resolved=None)
    msg = FakeMessage(content="!explain", id=9, channel=channel, reference=ref)

    await explain.handle(FakeBot(), msg, "")
    assert msg.replies[-1][0] == messages.nothing("en")


async def test_handle_consent_declined_replies_nothing_extra(monkeypatch):
    # On declined consent, handle() returns silently: it must NOT reserve budget,
    # NOT call the LLM, and NOT add any reply of its own (the consent prompt's own
    # reply lives on a different message object).
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", True)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def declined(message):
        return False
    monkeypatch.setattr(consent, "confirm", declined)

    async def fake_explain(u, i):
        raise AssertionError("LLM must not be called when consent is declined")
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup("explain me")
    await explain.handle(FakeBot(), msg, "")
    assert msg.replies == []                       # handle() added no reply itself
    assert budget._current()["tokens"] == 0


async def test_handle_consent_granted_proceeds(monkeypatch):
    # Granted consent -> the LLM is called and the answer is delivered.
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", True)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def granted(message):
        return True
    monkeypatch.setattr(consent, "confirm", granted)

    async def fake_explain(u, i):
        return ("GRANTED ANSWER", 9)
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup("explain me")
    await explain.handle(FakeBot(), msg, "")
    assert msg.replies[-1][0] == "GRANTED ANSWER"
    assert budget._current()["tokens"] == 9


async def test_handle_budget_exhausted_replies_limit_not_fail(monkeypatch):
    # Over cap -> the LIMIT message (with GitHub link), distinct from the generic
    # fail message. Pins that reserve() refusal routes to msg.limit, not msg.fail.
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 0)

    async def fake_explain(u, i):
        raise AssertionError("LLM must not be called when the budget is exhausted")
    monkeypatch.setattr(llm, "explain", fake_explain)

    msg = _reply_setup("explain me")
    await explain.handle(FakeBot(), msg, "")
    assert msg.replies[-1][0] == messages.limit("en")
    assert msg.replies[-1][0] != messages.fail("en")
    assert config.GITHUB_URL in msg.replies[-1][0]


async def test_handle_llm_failure_replies_fail_and_releases(monkeypatch):
    # LLM raises -> reservation fully released (back to 0) AND the generic fail
    # message is shown (not the limit message).
    monkeypatch.setattr(config, "EXPLAIN_REQUIRE_CONSENT", False)
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 100000)

    async def boom(u, i):
        raise RuntimeError("all providers failed")
    monkeypatch.setattr(llm, "explain", boom)

    msg = _reply_setup("explain me")
    await explain.handle(FakeBot(), msg, "")
    assert msg.replies[-1][0] == messages.fail("en")
    assert budget._current()["tokens"] == 0


async def test_handle_not_a_reply_no_message_id(monkeypatch):
    # A reference present but with no message_id is treated as "not a reply":
    # usage hint, no LLM, nothing reserved.
    async def fake_explain(u, i):
        raise AssertionError("LLM must not be called for a non-reply")
    monkeypatch.setattr(llm, "explain", fake_explain)

    ref = FakeReference(message_id=None, channel_id=100, resolved=None)
    msg = FakeMessage(content="!explain", id=9, reference=ref)
    await explain.handle(FakeBot(), msg, "")
    assert msg.replies[-1][0] == messages.usage("en")
    assert budget._current()["tokens"] == 0


async def test_handle_usage_lang_follows_question_ru():
    # On the non-reply path the usage hint language follows the question text
    # (Cyrillic -> ru), falling back to message.content when no question.
    msg = FakeMessage(content="!explain", reference=None)
    await explain.handle(FakeBot(), msg, "объясни")
    assert msg.replies[-1][0] == messages.usage("ru")
