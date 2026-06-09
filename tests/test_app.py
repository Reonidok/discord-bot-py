"""Tests for app.py — the thin entry point that dispatches Discord events to the
right middleware handler.

app.py exposes its coroutine event handlers as module attributes (on_message,
on_reaction_add, on_ready) plus `bot`. We exercise the dispatch logic directly by
calling those coroutines with fake Discord objects and spying on the handlers.

`handle_explain` is bound at import time (`from middleware.explain import handle as
handle_explain`), so it is a NAME ON THE app MODULE — monkeypatch app.handle_explain.
`translate` is imported as a module, so its functions are patched as
app.translate.handle_command / app.translate.handle_flag_reaction. process_commands
is patched on app.bot.
"""
import app
import middleware.config as config
from tests.fakes import FakeMessage, FakeUser, FakeReaction


def _spy(calls, name):
    """Return an async function that records (name, args, kwargs) into `calls`."""
    async def _fn(*args, **kwargs):
        calls.append((name, args, kwargs))
    return _fn


def _install_spies(monkeypatch):
    """Patch every dispatch target on app with a recording spy; return the call log."""
    calls = []
    monkeypatch.setattr(app, "handle_explain", _spy(calls, "explain"))
    monkeypatch.setattr(app.translate, "handle_command", _spy(calls, "translator"))
    monkeypatch.setattr(app.translate, "handle_flag_reaction", _spy(calls, "flag"))
    monkeypatch.setattr(app.bot, "process_commands", _spy(calls, "process"))
    return calls


# --- on_message: bot author short-circuit -----------------------------------

async def test_on_message_ignores_bot_authors(monkeypatch):
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!explain do it", author=FakeUser(bot=True))
    await app.on_message(msg)
    assert calls == []  # nothing dispatched at all


# --- on_message: !explain dispatch -------------------------------------------

async def test_on_message_explain_dispatches_with_stripped_question(monkeypatch):
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!explain please explain this", author=FakeUser(bot=False))
    await app.on_message(msg)

    explain_calls = [c for c in calls if c[0] == "explain"]
    assert len(explain_calls) == 1
    name, args, kwargs = explain_calls[0]
    # handle_explain(bot, message, question)
    assert args[0] is app.bot
    assert args[1] is msg
    assert args[2] == "please explain this"
    # no other handler ran
    assert [c[0] for c in calls] == ["explain"]


async def test_on_message_explain_leading_ws_and_mixed_case(monkeypatch):
    calls = _install_spies(monkeypatch)
    # leading whitespace + mixed case still matches (^\s* and re.IGNORECASE)
    msg = FakeMessage(content="  !Explain", author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["explain"]
    _, args, _ = calls[0]
    assert args[2] == ""  # nothing after !explain -> empty question


# --- on_message: !translator dispatch ----------------------------------------

async def test_on_message_translator_dispatches_with_arg(monkeypatch):
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!translator llm", author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["translator"]
    name, args, kwargs = calls[0]
    # translate.handle_command(message, arg)
    assert args[0] is msg
    assert args[1] == "llm"


async def test_on_message_translator_no_arg(monkeypatch):
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!translator", author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["translator"]
    _, args, _ = calls[0]
    assert args[1] == ""


# --- on_message: plain text -> process_commands ------------------------------

async def test_on_message_plain_text_goes_to_process_commands(monkeypatch):
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="hello world", author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["process"]
    name, args, kwargs = calls[0]
    assert args[0] is msg


async def test_on_message_empty_content_goes_to_process_commands(monkeypatch):
    # content may be None on some events; app uses `message.content or ""`.
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content=None, author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["process"]


# --- on_message: word-boundary edge cases (true regex semantics) -------------

async def test_on_message_explainable_does_not_match_explain(monkeypatch):
    # "!explainable" — no \b after "explain" (n followed by a), so NOT an !explain
    # command. It is also not !translator, so it falls through to process_commands.
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!explainable", author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["process"]


async def test_on_message_explain_dash_foo_matches(monkeypatch):
    # "!explain-foo" — \b sits between "n" and "-", so it DOES match; the captured
    # tail is "-foo", stripped to "-foo".
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!explain-foo", author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["explain"]
    _, args, _ = calls[0]
    assert args[2] == "-foo"


# --- on_reaction_add ---------------------------------------------------------

async def test_on_reaction_add_dispatches_to_flag_handler(monkeypatch):
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="bonjour", author=FakeUser(bot=False))
    reaction = FakeReaction(emoji="\U0001F1EB\U0001F1F7", message=msg)  # 🇫🇷
    user = FakeUser(id=42, bot=False)
    await app.on_reaction_add(reaction, user)

    flag_calls = [c for c in calls if c[0] == "flag"]
    assert len(flag_calls) == 1
    name, args, kwargs = flag_calls[0]
    assert args[0] is reaction
    assert args[1] is user


# --- on_ready (prints only; must run to completion) --------------------------

class _PrintableUser:
    def __str__(self):
        return "TestBot#0001"


async def test_on_ready_with_providers(monkeypatch):
    # bot.user is a read-only property on commands.Bot; replace the class-level
    # descriptor so `bot.user` yields a printable stand-in for the f-string.
    monkeypatch.setattr(app.bot.__class__, "user", _PrintableUser(), raising=False)
    monkeypatch.setattr(app.llm, "has_providers", lambda: True)
    monkeypatch.setattr(app.llm, "provider_summary", lambda: ["X"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 200000)
    # Should print the "!explain enabled" branch and return without raising.
    assert await app.on_ready() is None


async def test_on_ready_without_providers(monkeypatch):
    monkeypatch.setattr(app.bot.__class__, "user", _PrintableUser(), raising=False)
    monkeypatch.setattr(app.llm, "has_providers", lambda: False)
    # provider_summary must NOT be called on this branch; make it explode if it is.
    def _boom():
        raise AssertionError("provider_summary should not be called when no providers")
    monkeypatch.setattr(app.llm, "provider_summary", _boom)
    # Should print the "!explain disabled" branch and return without raising.
    assert await app.on_ready() is None


# === HARDENING TESTS (appended) ==============================================
# The tests above prove dispatch happens; the ones below pin down *exactly what*
# is dispatched/printed so a real regression (wrong branch, missing return,
# swallowed exception, forwarded-by-copy instead of identity) makes them FAIL.


# --- on_message: trailing whitespace is also stripped from the question ------

async def test_on_message_explain_strips_trailing_whitespace(monkeypatch):
    # group(1).strip() must trim BOTH ends, not just the leading command ws.
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!explain   the middle text   ", author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["explain"]
    _, args, kwargs = calls[0]
    assert args[2] == "the middle text"   # leading+trailing ws gone, inner kept
    assert kwargs == {}                    # dispatched positionally, no stray kwargs


# --- on_message: !explain wins outright; nothing else runs even with noise ---

async def test_on_message_explain_suppresses_translator_and_process(monkeypatch):
    # A line that starts with !explain but also literally contains "!translator"
    # must still go ONLY to explain (the early `return` short-circuits the rest).
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!explain now run !translator llm too",
                      author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["explain"]   # exactly one dispatch
    _, args, _ = calls[0]
    assert args[2] == "now run !translator llm too"


# --- on_message: !translator does not fall through to process_commands -------

async def test_on_message_translator_suppresses_process(monkeypatch):
    # The translator branch must `return` before process_commands.
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!Translator  API ", author=FakeUser(bot=False))
    await app.on_message(msg)

    assert [c[0] for c in calls] == ["translator"]  # process NOT in the log
    name, args, kwargs = calls[0]
    assert args[0] is msg
    assert args[1] == "API"     # mixed-case command, inner arg trimmed
    assert kwargs == {}


# --- on_message: bot short-circuit returns BEFORE reading .content -----------

async def test_on_message_bot_author_does_not_touch_content(monkeypatch):
    # The `if message.author.bot: return` must fire before `message.content`
    # is read. We make .content explode to prove the early return wins.
    calls = _install_spies(monkeypatch)

    class _ExplodingContent:
        # Minimal message stand-in: only .author should be read for a bot.
        def __init__(self):
            self.author = FakeUser(bot=True)

        @property
        def content(self):
            raise AssertionError("content read despite bot author short-circuit")

    msg = _ExplodingContent()
    await app.on_message(msg)
    assert calls == []


# --- on_message: a !translator emitted by a BOT is ignored -------------------

async def test_on_message_bot_translator_command_ignored(monkeypatch):
    # Even a perfectly-matching command from a bot author dispatches nothing.
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="!translator llm", author=FakeUser(bot=True))
    await app.on_message(msg)
    assert calls == []


# --- on_message: handler exceptions propagate (no silent try/except) ---------

async def test_on_message_propagates_handler_exception(monkeypatch):
    # If a wrapping try/except were ever added around the dispatch, this would
    # stop failing — so it guards against that regression.
    async def _raise(*a, **k):
        raise RuntimeError("boom from explain")
    monkeypatch.setattr(app, "handle_explain", _raise)

    msg = FakeMessage(content="!explain x", author=FakeUser(bot=False))
    raised = None
    try:
        await app.on_message(msg)
    except RuntimeError as e:
        raised = e
    assert raised is not None
    assert str(raised) == "boom from explain"


# --- on_reaction_add: forwards the SAME objects and dispatches nothing else --

async def test_on_reaction_add_forwards_exact_objects_only(monkeypatch):
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="bonjour", author=FakeUser(bot=False))
    reaction = FakeReaction(emoji="\U0001F1EB\U0001F1F7", message=msg)
    user = FakeUser(id=99, bot=False)
    await app.on_reaction_add(reaction, user)

    # ONLY the flag handler — not explain!translator/process.
    assert [c[0] for c in calls] == ["flag"]
    _, args, kwargs = calls[0]
    assert args == (reaction, user)   # exact identity + order, nothing extra
    assert args[0] is reaction
    assert args[1] is user
    assert kwargs == {}


async def test_on_reaction_add_does_not_filter_bot_users(monkeypatch):
    # on_reaction_add has no bot-author guard (unlike on_message); the dispatch
    # to translate must happen even for a bot user, leaving any filtering to the
    # handler. A regression adding a guard here would break this.
    calls = _install_spies(monkeypatch)
    msg = FakeMessage(content="hi", author=FakeUser(bot=False))
    reaction = FakeReaction(emoji="\U0001F1FA\U0001F1F8", message=msg)
    bot_user = FakeUser(id=7, bot=True)
    await app.on_reaction_add(reaction, bot_user)

    assert [c[0] for c in calls] == ["flag"]
    _, args, _ = calls[0]
    assert args[1] is bot_user


# --- on_ready: assert the ACTUAL printed branch content, not just None -------

async def test_on_ready_with_providers_prints_summary(monkeypatch, capsys):
    monkeypatch.setattr(app.bot.__class__, "user", _PrintableUser(), raising=False)
    monkeypatch.setattr(app.translate, "get_engine", lambda: "api")
    monkeypatch.setattr(app.llm, "has_providers", lambda: True)
    monkeypatch.setattr(app.llm, "provider_summary", lambda: ["gemini", "anthropic"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 123456)

    await app.on_ready()
    out = capsys.readouterr().out

    # Header + engine line.
    assert "TestBot#0001" in out
    assert "translation engine: api" in out
    # The "enabled" branch: providers joined by " → " and the live budget number.
    assert "!explain enabled" in out
    assert "gemini → anthropic" in out
    assert "daily budget 123456 tokens" in out
    # The disabled message must NOT appear.
    assert "!explain disabled" not in out


async def test_on_ready_engine_line_reflects_get_engine(monkeypatch, capsys):
    # The engine line must come from translate.get_engine(), not a hardcoded string.
    monkeypatch.setattr(app.bot.__class__, "user", _PrintableUser(), raising=False)
    monkeypatch.setattr(app.translate, "get_engine", lambda: "llm")
    monkeypatch.setattr(app.llm, "has_providers", lambda: True)
    monkeypatch.setattr(app.llm, "provider_summary", lambda: ["openai"])
    monkeypatch.setattr(config, "DAILY_TOKEN_LIMIT", 200000)

    await app.on_ready()
    out = capsys.readouterr().out
    assert "translation engine: llm" in out


async def test_on_ready_without_providers_prints_disabled(monkeypatch, capsys):
    monkeypatch.setattr(app.bot.__class__, "user", _PrintableUser(), raising=False)
    monkeypatch.setattr(app.translate, "get_engine", lambda: "api")
    monkeypatch.setattr(app.llm, "has_providers", lambda: False)

    def _boom():
        raise AssertionError("provider_summary should not be called when no providers")
    monkeypatch.setattr(app.llm, "provider_summary", _boom)

    await app.on_ready()
    out = capsys.readouterr().out

    assert "!explain disabled" in out
    assert "GEMINI_API_KEY" in out
    # The enabled branch must NOT have printed.
    assert "!explain enabled" not in out


async def test_on_ready_consults_has_providers(monkeypatch):
    # has_providers() must actually be called to choose the branch.
    monkeypatch.setattr(app.bot.__class__, "user", _PrintableUser(), raising=False)
    monkeypatch.setattr(app.translate, "get_engine", lambda: "api")
    seen = {"called": False}

    def _hp():
        seen["called"] = True
        return False
    monkeypatch.setattr(app.llm, "has_providers", _hp)
    monkeypatch.setattr(app.llm, "provider_summary", lambda: ["x"])

    await app.on_ready()
    assert seen["called"] is True
