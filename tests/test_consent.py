import discord

import middleware.config as config
import middleware.consent as consent
from middleware.consent import ConsentView, CONSENT_TEXT
from tests.fakes import FakeUser


class _Resp:
    def __init__(self):
        self.deferred = False
        self.sent = None

    async def defer(self):
        self.deferred = True

    async def send_message(self, content, ephemeral=False):
        self.sent = (content, ephemeral)


class _Interaction:
    def __init__(self, uid):
        self.user = type("U", (), {"id": uid})()
        self.response = _Resp()


def test_consent_text_is_bilingual():
    # Warning text mentions an external AI and is shown in both EN and JP.
    assert "external AI" in CONSENT_TEXT
    assert any(ord(ch) > 0x3000 for ch in CONSENT_TEXT)  # contains CJK characters


async def test_interaction_check_blocks_other_user():
    view = ConsentView(author_id=111, timeout=60)
    other = _Interaction(999)
    assert await view.interaction_check(other) is False
    assert other.response.sent is not None and other.response.sent[1] is True  # ephemeral


async def test_interaction_check_allows_author():
    view = ConsentView(author_id=111, timeout=60)
    assert await view.interaction_check(_Interaction(111)) is True


async def test_agree_sets_state():
    view = ConsentView(author_id=111, timeout=60)
    inter = _Interaction(111)
    await view.agree.callback(inter)
    assert view.agreed is True
    assert inter.response.deferred is True


async def test_cancel_sets_state():
    view = ConsentView(author_id=111, timeout=60)
    inter = _Interaction(111)
    await view.cancel.callback(inter)
    assert view.agreed is False
    assert inter.response.deferred is True


# --- confirm() coroutine -----------------------------------------------------

def _fake_view_factory(agreed):
    """Returns a ConsentView replacement whose wait() resolves instantly and
    whose .agreed is preset (no real button press needed)."""

    class _FakeView:
        def __init__(self, author_id, timeout):
            self.author_id = author_id
            self.timeout = timeout
            self.agreed = agreed
            self.waited = False

        async def wait(self):
            self.waited = True

    return _FakeView


class _FakePrompt:
    """A prompt object whose delete()/edit() can be made to raise."""

    def __init__(self, raise_on_delete=False, raise_on_edit=False):
        self.deleted = False
        self.edits = []
        self._raise_on_delete = raise_on_delete
        self._raise_on_edit = raise_on_edit

    async def delete(self):
        if self._raise_on_delete:
            raise discord.HTTPException(_FakeResponse(), "boom")
        self.deleted = True

    async def edit(self, content=None, view=None):
        if self._raise_on_edit:
            raise discord.HTTPException(_FakeResponse(), "boom")
        self.edits.append((content, view))


class _FakeResponse:
    """Minimal stand-in for the aiohttp response discord.HTTPException expects."""
    status = 400
    reason = "Bad Request"


class _ReplyMessage:
    """A message whose .reply() returns a caller-supplied prompt object."""

    def __init__(self, author_id=111, prompt=None):
        self.author = FakeUser(id=author_id)
        self.replies = []
        self._prompt = prompt if prompt is not None else _FakePrompt()

    async def reply(self, content, mention_author=False, view=None):
        self.replies.append((content, view))
        return self._prompt


async def test_confirm_agreed_returns_true(monkeypatch):
    monkeypatch.setattr(consent, "ConsentView", _fake_view_factory(True))
    monkeypatch.setattr(config, "CONSENT_TIMEOUT_SECONDS", 30)
    prompt = _FakePrompt()
    msg = _ReplyMessage(author_id=111, prompt=prompt)

    result = await consent.confirm(msg)

    assert result is True
    assert prompt.deleted is True
    assert prompt.edits == []
    assert msg.replies[0][0] == CONSENT_TEXT


async def test_confirm_cancelled_edits_prompt(monkeypatch):
    # Cancel -> confirm returns False, prompt edited (not deleted) with
    # view=None and a "Cancelled" message.
    monkeypatch.setattr(consent, "ConsentView", _fake_view_factory(False))
    monkeypatch.setattr(config, "CONSENT_TIMEOUT_SECONDS", 30)
    prompt = _FakePrompt()
    msg = _ReplyMessage(author_id=111, prompt=prompt)

    result = await consent.confirm(msg)

    assert result is False
    assert prompt.deleted is False
    assert len(prompt.edits) == 1
    content, view = prompt.edits[0]
    assert view is None
    assert "Cancelled" in content


async def test_confirm_swallows_http_exception_on_delete(monkeypatch):
    # Agree path, but delete() raises HTTPException -> confirm still returns True.
    monkeypatch.setattr(consent, "ConsentView", _fake_view_factory(True))
    monkeypatch.setattr(config, "CONSENT_TIMEOUT_SECONDS", 30)
    prompt = _FakePrompt(raise_on_delete=True)
    msg = _ReplyMessage(author_id=111, prompt=prompt)

    result = await consent.confirm(msg)

    assert result is True
    assert prompt.deleted is False  # delete raised before flipping the flag


async def test_confirm_swallows_http_exception_on_edit(monkeypatch):
    # Cancel path, but edit() raises HTTPException -> confirm still returns False.
    monkeypatch.setattr(consent, "ConsentView", _fake_view_factory(False))
    monkeypatch.setattr(config, "CONSENT_TIMEOUT_SECONDS", 30)
    prompt = _FakePrompt(raise_on_edit=True)
    msg = _ReplyMessage(author_id=111, prompt=prompt)

    result = await consent.confirm(msg)

    assert result is False
    assert prompt.edits == []  # edit raised before recording


async def test_confirm_passes_author_id_and_timeout(monkeypatch):
    # ConsentView is constructed with the invoker's id and the configured timeout.
    captured = {}

    def factory(author_id, timeout):
        captured["author_id"] = author_id
        captured["timeout"] = timeout

        class _V:
            def __init__(self):
                self.agreed = True

            async def wait(self):
                pass

        return _V()

    monkeypatch.setattr(consent, "ConsentView", factory)
    monkeypatch.setattr(config, "CONSENT_TIMEOUT_SECONDS", 77)
    prompt = _FakePrompt()
    msg = _ReplyMessage(author_id=4242, prompt=prompt)

    await consent.confirm(msg)

    assert captured["author_id"] == 4242
    assert captured["timeout"] == 77


# --- hardening: catch regressions the smoke tests above let slip ------------


class _RecordingReplyMessage:
    """Like _ReplyMessage but records the full reply kwargs (view + mention)."""

    def __init__(self, author_id=111, prompt=None):
        self.author = FakeUser(id=author_id)
        self.replies = []  # [(content, view, mention_author), ...]
        self._prompt = prompt if prompt is not None else _FakePrompt()

    async def reply(self, content, mention_author=False, view=None):
        self.replies.append((content, view, mention_author))
        return self._prompt


def _wait_tracking_view_factory(agreed, log):
    """ConsentView replacement that records the order of operations into `log`
    and only flips `.agreed` to its final value *during* wait() — so a confirm()
    that reads `.agreed` before awaiting wait() would observe the wrong value.
    """

    class _FakeView:
        def __init__(self, author_id, timeout):
            self.author_id = author_id
            self.timeout = timeout
            self.agreed = None          # not yet decided
            self.waited = False
            log.append(("construct", author_id, timeout))

        async def wait(self):
            self.waited = True
            self.agreed = agreed        # decision only known after waiting
            log.append(("wait",))

    return _FakeView


async def test_confirm_posts_the_actual_view_object(monkeypatch):
    # The view passed to reply() must be the same object confirm() awaits on,
    # and reply must be made without pinging the author. Catches a regression
    # that drops view= (no buttons shown) or pings the user.
    created = {}

    def factory(author_id, timeout):
        class _V:
            def __init__(self):
                self.agreed = True

            async def wait(self):
                pass

        v = _V()
        created["view"] = v
        return v

    monkeypatch.setattr(consent, "ConsentView", factory)
    monkeypatch.setattr(config, "CONSENT_TIMEOUT_SECONDS", 30)
    msg = _RecordingReplyMessage(author_id=111)

    await consent.confirm(msg)

    content, view, mention_author = msg.replies[0]
    assert content == CONSENT_TEXT
    assert view is created["view"]      # the awaited view is the posted view
    assert mention_author is False      # consent prompt must not ping


async def test_confirm_waits_before_reading_agreed(monkeypatch):
    # confirm() must await view.wait() and read .agreed only afterwards.
    # The fake view decides .agreed inside wait(); if confirm skipped wait()
    # it would read None (falsy) and wrongly cancel instead of deleting.
    log = []
    monkeypatch.setattr(consent, "ConsentView", _wait_tracking_view_factory(True, log))
    monkeypatch.setattr(config, "CONSENT_TIMEOUT_SECONDS", 30)
    prompt = _FakePrompt()
    msg = _ReplyMessage(author_id=111, prompt=prompt)

    result = await consent.confirm(msg)

    assert ("wait",) in log              # wait() was actually awaited
    assert result is True
    assert prompt.deleted is True        # agree branch (reads post-wait value)
    assert prompt.edits == []


async def test_agree_callback_stops_the_view():
    # The real agree button must stop() the view so confirm()'s view.wait()
    # returns. Removing self.stop() would hang until timeout in production.
    view = ConsentView(author_id=111, timeout=60)
    assert view.is_finished() is False
    await view.agree.callback(_Interaction(111))
    assert view.agreed is True
    assert view.is_finished() is True


async def test_cancel_callback_stops_the_view():
    view = ConsentView(author_id=111, timeout=60)
    assert view.is_finished() is False
    await view.cancel.callback(_Interaction(111))
    assert view.agreed is False
    assert view.is_finished() is True


async def test_view_defaults_to_not_agreed():
    # A freshly constructed view must default to NOT agreed: if wait() returns
    # on timeout (no button pressed) confirm() must treat that as a refusal.
    view = ConsentView(author_id=111, timeout=60)
    assert view.agreed is False
    assert view.author_id == 111
    assert view.timeout == 60


async def test_interaction_check_block_message_and_no_defer():
    # Wrong user: returns False, sends an ephemeral notice, and never defers
    # (defer would ack the interaction as if it were valid).
    view = ConsentView(author_id=111, timeout=60)
    other = _Interaction(999)

    allowed = await view.interaction_check(other)

    assert allowed is False
    content, ephemeral = other.response.sent
    assert ephemeral is True
    assert "isn't for you" in content
    assert other.response.deferred is False


async def test_interaction_check_allow_sends_nothing():
    # Author: returns True without sending any ephemeral block notice.
    view = ConsentView(author_id=111, timeout=60)
    author = _Interaction(111)

    allowed = await view.interaction_check(author)

    assert allowed is True
    assert author.response.sent is None


async def test_confirm_cancelled_edit_content_is_the_cancel_string(monkeypatch):
    # Pin the exact cancel text + that view is cleared, so a regression that
    # blanks the message or leaves stale buttons attached is caught.
    monkeypatch.setattr(consent, "ConsentView", _fake_view_factory(False))
    monkeypatch.setattr(config, "CONSENT_TIMEOUT_SECONDS", 30)
    prompt = _FakePrompt()
    msg = _ReplyMessage(author_id=111, prompt=prompt)

    result = await consent.confirm(msg)

    assert result is False
    content, view = prompt.edits[0]
    assert content == "✖ Cancelled / キャンセルされました"
    assert view is None
    assert prompt.deleted is False
