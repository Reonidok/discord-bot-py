import types

import pytest

import middleware.config as config
import middleware.llm as llm


@pytest.fixture(autouse=True)
def _providers(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_KEYS", ["a"])
    monkeypatch.setattr(config, "OPENAI_KEYS", ["o"])
    monkeypatch.setattr(config, "GEMINI_KEYS", ["g"])
    monkeypatch.setattr(config, "PROVIDER_ORDER", ["gemini", "anthropic", "openai"])
    monkeypatch.setattr(config, "PAID_COOLDOWN_SECONDS", 9999)


def test_is_reasoning_model():
    assert llm._is_reasoning_model("gpt-5.5")
    assert llm._is_reasoning_model("o3-mini")
    assert not llm._is_reasoning_model("gpt-4o")
    assert not llm._is_reasoning_model("claude-opus-4-8")


def test_keys_for():
    assert llm._keys_for("gemini") == ["g"]
    assert llm._keys_for("nope") == []


def test_attempts_order_follows_provider_order(monkeypatch):
    assert [p for p, _ in llm._attempts()] == ["gemini", "anthropic", "openai"]
    monkeypatch.setattr(config, "PROVIDER_ORDER", ["openai", "gemini"])
    assert [p for p, _ in llm._attempts()] == ["openai", "gemini"]


def test_has_providers(monkeypatch):
    assert llm.has_providers() is True
    monkeypatch.setattr(config, "ANTHROPIC_KEYS", [])
    monkeypatch.setattr(config, "OPENAI_KEYS", [])
    monkeypatch.setattr(config, "GEMINI_KEYS", [])
    assert llm.has_providers() is False


def test_provider_summary_order():
    summary = llm.provider_summary()
    assert summary[0].startswith("Gemini")
    assert any(s.startswith("Anthropic") for s in summary)


def test_openai_style_content():
    content = llm._openai_style_content("hi", [("image/png", "B64")])
    assert content[0] == {"type": "text", "text": "hi"}
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"] == "data:image/png;base64,B64"


def test_usage_tokens():
    resp = types.SimpleNamespace(usage=types.SimpleNamespace(prompt_tokens=10, completion_tokens=5))
    assert llm._usage_tokens(resp) == 15
    assert llm._usage_tokens(types.SimpleNamespace(usage=None)) == 0


def test_translate_system_mentions_lang():
    sys = llm._translate_system("ja")
    assert "ja" in sys and "translation engine" in sys.lower()


def _mock_calls(monkeypatch, results):
    """results: dict provider -> ('ok', text) | ('fail', exc). Records call order."""
    calls = []

    def make(provider):
        async def fn(key, system, user_text, images):
            calls.append(provider)
            kind, payload = results[provider]
            if kind == "fail":
                raise RuntimeError(payload)
            return (payload, 7)
        return fn

    monkeypatch.setattr(llm, "_call_anthropic", make("anthropic"))
    monkeypatch.setattr(llm, "_call_openai", make("openai"))
    monkeypatch.setattr(llm, "_call_gemini", make("gemini"))
    return calls


async def test_explain_uses_first_provider(monkeypatch):
    calls = _mock_calls(monkeypatch, {
        "gemini": ("ok", "G"), "anthropic": ("ok", "A"), "openai": ("ok", "O"),
    })
    text, tokens = await llm.explain("x", [])
    assert text == "G" and tokens == 7
    assert calls == ["gemini"]   # gemini first, stops on success


async def test_explain_falls_through(monkeypatch):
    calls = _mock_calls(monkeypatch, {
        "gemini": ("fail", "g"), "anthropic": ("fail", "a"), "openai": ("ok", "O"),
    })
    text, _ = await llm.explain("x", [])
    assert text == "O"
    assert calls == ["gemini", "anthropic", "openai"]


async def test_paid_cooldown_skips_next_time(monkeypatch):
    calls = _mock_calls(monkeypatch, {
        "gemini": ("fail", "g"), "anthropic": ("fail", "a"), "openai": ("ok", "O"),
    })
    await llm.explain("x", [])
    assert llm._in_cooldown("a") and not llm._in_cooldown("g")  # gemini never cooled
    calls.clear()
    await llm.explain("x", [])
    assert calls == ["gemini", "openai"]   # anthropic skipped (cooldown)


async def test_all_fail_raises(monkeypatch):
    _mock_calls(monkeypatch, {
        "gemini": ("fail", "g"), "anthropic": ("fail", "a"), "openai": ("fail", "o"),
    })
    with pytest.raises(Exception):
        await llm.explain("x", [])


async def test_translate_calls_run_with_translation_prompt(monkeypatch):
    captured = {}

    async def fake_run(system, text, images):
        captured.update(system=system, text=text, images=images)
        return ("translated", 3)

    monkeypatch.setattr(llm, "_run", fake_run)
    out, tok = await llm.translate("hello", "ja")
    assert out == "translated" and tok == 3
    assert "ja" in captured["system"] and captured["text"] == "hello" and captured["images"] == []


# --- Provider call coroutines (exercise the real _call_* via injected fake SDKs) ---
import sys
import types as _types


def _fake_anthropic_module(captured, text="A reply", input_tokens=11, output_tokens=4):
    """A fake `anthropic` module: AsyncAnthropic(api_key=...).messages.create(**kwargs)."""
    class _Messages:
        async def create(self, **kwargs):
            captured["kwargs"] = kwargs
            return _types.SimpleNamespace(
                content=[
                    _types.SimpleNamespace(type="text", text=text),
                ],
                usage=_types.SimpleNamespace(
                    input_tokens=input_tokens, output_tokens=output_tokens
                ),
            )

    class _AsyncAnthropic:
        def __init__(self, api_key=None):
            captured["api_key"] = api_key
            self.messages = _Messages()

    mod = _types.ModuleType("anthropic")
    mod.AsyncAnthropic = _AsyncAnthropic
    return mod


def _fake_openai_module(captured, content="O reply", finish_reason="stop",
                        prompt_tokens=9, completion_tokens=6):
    """A fake `openai` module: AsyncOpenAI(api_key=..., base_url=...).chat.completions.create."""
    class _Completions:
        async def create(self, **kwargs):
            captured["kwargs"] = kwargs
            return _types.SimpleNamespace(
                choices=[
                    _types.SimpleNamespace(
                        message=_types.SimpleNamespace(content=content),
                        finish_reason=finish_reason,
                    )
                ],
                usage=_types.SimpleNamespace(
                    prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
                ),
            )

    class _Chat:
        def __init__(self):
            self.completions = _Completions()

    class _AsyncOpenAI:
        def __init__(self, api_key=None, base_url=None):
            captured["api_key"] = api_key
            captured["base_url"] = base_url
            self.chat = _Chat()

    mod = _types.ModuleType("openai")
    mod.AsyncOpenAI = _AsyncOpenAI
    return mod


# --- _call_anthropic ---

async def test_call_anthropic_passes_system_images_and_sums_tokens(monkeypatch):
    captured = {}
    monkeypatch.setitem(
        sys.modules, "anthropic",
        _fake_anthropic_module(captured, text="  hello there  ", input_tokens=11, output_tokens=4),
    )
    monkeypatch.setattr(config, "ANTHROPIC_MODEL", "claude-test-model")
    monkeypatch.setattr(config, "MAX_OUTPUT_TOKENS", 1234)

    text, tokens = await llm._call_anthropic(
        "key-A", "SYSTEM-PROMPT", "explain this", [("image/png", "B64DATA")]
    )

    # text is the concatenation of text blocks, .strip()'d
    assert text == "hello there"
    # tokens == input + output
    assert tokens == 15

    kwargs = captured["kwargs"]
    assert captured["api_key"] == "key-A"
    assert kwargs["model"] == "claude-test-model"
    assert kwargs["max_tokens"] == 1234
    assert kwargs["system"] == "SYSTEM-PROMPT"
    # the user message: text block + one image block in Anthropic shape
    content = kwargs["messages"][0]["content"]
    assert kwargs["messages"][0]["role"] == "user"
    assert content[0] == {"type": "text", "text": "explain this"}
    assert content[1] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "B64DATA"},
    }


async def test_call_anthropic_concatenates_multiple_text_blocks(monkeypatch):
    captured = {}
    mod = _fake_anthropic_module(captured)

    # Override create to return several blocks (text + non-text + text)
    class _Messages:
        async def create(self, **kwargs):
            captured["kwargs"] = kwargs
            return _types.SimpleNamespace(
                content=[
                    _types.SimpleNamespace(type="text", text="part1 "),
                    _types.SimpleNamespace(type="tool_use", text="IGNORED"),
                    _types.SimpleNamespace(type="text", text="part2"),
                ],
                usage=_types.SimpleNamespace(input_tokens=2, output_tokens=3),
            )

    class _AsyncAnthropic:
        def __init__(self, api_key=None):
            captured["api_key"] = api_key
            self.messages = _Messages()

    mod.AsyncAnthropic = _AsyncAnthropic
    monkeypatch.setitem(sys.modules, "anthropic", mod)

    text, tokens = await llm._call_anthropic("k", "S", "u", [])
    assert text == "part1 part2"  # only "text" blocks, joined, then .strip()
    assert tokens == 5
    # no images -> only the text block
    assert captured["kwargs"]["messages"][0]["content"] == [{"type": "text", "text": "u"}]


async def test_call_anthropic_handles_none_token_counts(monkeypatch):
    captured = {}

    class _Messages:
        async def create(self, **kwargs):
            captured["kwargs"] = kwargs
            return _types.SimpleNamespace(
                content=[_types.SimpleNamespace(type="text", text="x")],
                usage=_types.SimpleNamespace(input_tokens=None, output_tokens=None),
            )

    class _AsyncAnthropic:
        def __init__(self, api_key=None):
            self.messages = _Messages()

    mod = _types.ModuleType("anthropic")
    mod.AsyncAnthropic = _AsyncAnthropic
    monkeypatch.setitem(sys.modules, "anthropic", mod)

    text, tokens = await llm._call_anthropic("k", "S", "u", [])
    assert text == "x"
    assert tokens == 0  # (None or 0) + (None or 0)


# --- _call_openai ---

async def test_call_openai_reasoning_model_sets_effort_and_uses_max_completion(monkeypatch):
    captured = {}
    monkeypatch.setitem(
        sys.modules, "openai",
        _fake_openai_module(captured, content="  openai out  ", prompt_tokens=9, completion_tokens=6),
    )
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-5.5")  # reasoning model
    monkeypatch.setattr(config, "OPENAI_REASONING_EFFORT", "low")
    monkeypatch.setattr(config, "OPENAI_MAX_OUTPUT_TOKENS", 6000)

    text, tokens = await llm._call_openai(
        "key-O", "SYS", "explain", [("image/jpeg", "IMGB64")]
    )

    assert text == "openai out"  # stripped
    assert tokens == 15

    kwargs = captured["kwargs"]
    assert captured["api_key"] == "key-O"
    # OpenAI (non-Gemini) constructed WITHOUT a base_url override
    assert captured["base_url"] is None
    assert kwargs["model"] == "gpt-5.5"
    # uses max_completion_tokens, NOT max_tokens
    assert kwargs["max_completion_tokens"] == 6000
    assert "max_tokens" not in kwargs
    # reasoning_effort SET for a reasoning model when config truthy
    assert kwargs["reasoning_effort"] == "low"
    # system + user messages, image in OpenAI shape
    msgs = kwargs["messages"]
    assert msgs[0] == {"role": "system", "content": "SYS"}
    assert msgs[1]["role"] == "user"
    assert msgs[1]["content"][0] == {"type": "text", "text": "explain"}
    assert msgs[1]["content"][1]["type"] == "image_url"
    assert msgs[1]["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,IMGB64"


async def test_call_openai_non_reasoning_model_omits_effort(monkeypatch):
    captured = {}
    monkeypatch.setitem(sys.modules, "openai", _fake_openai_module(captured, content="ok"))
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-4o")  # NOT a reasoning model
    monkeypatch.setattr(config, "OPENAI_REASONING_EFFORT", "low")

    text, _ = await llm._call_openai("k", "SYS", "u", [])
    assert text == "ok"
    assert "reasoning_effort" not in captured["kwargs"]
    assert captured["kwargs"]["model"] == "gpt-4o"


async def test_call_openai_reasoning_effort_falsy_config_omits_effort(monkeypatch):
    captured = {}
    monkeypatch.setitem(sys.modules, "openai", _fake_openai_module(captured, content="ok"))
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-5.5")  # reasoning model
    monkeypatch.setattr(config, "OPENAI_REASONING_EFFORT", "")  # falsy -> omit

    await llm._call_openai("k", "SYS", "u", [])
    assert "reasoning_effort" not in captured["kwargs"]


async def test_call_openai_empty_and_length_raises(monkeypatch):
    captured = {}
    monkeypatch.setitem(
        sys.modules, "openai",
        _fake_openai_module(captured, content="", finish_reason="length"),
    )
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-5.5")

    with pytest.raises(RuntimeError, match="truncated"):
        await llm._call_openai("k", "SYS", "u", [])


async def test_call_openai_empty_content_but_not_length_returns_empty(monkeypatch):
    # Empty content with a non-"length" finish reason must NOT raise.
    captured = {}
    monkeypatch.setitem(
        sys.modules, "openai",
        _fake_openai_module(captured, content=None, finish_reason="stop"),
    )
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-4o")

    text, _ = await llm._call_openai("k", "SYS", "u", [])
    assert text == ""


# --- _call_gemini ---

async def test_call_gemini_uses_base_url_and_max_tokens_and_effort(monkeypatch):
    captured = {}
    monkeypatch.setitem(
        sys.modules, "openai",
        _fake_openai_module(captured, content="  gemini out  ", prompt_tokens=3, completion_tokens=2),
    )
    monkeypatch.setattr(config, "GEMINI_MODEL", "gemini-test")
    monkeypatch.setattr(config, "GEMINI_BASE_URL", "https://gem.example/openai/")
    monkeypatch.setattr(config, "GEMINI_MAX_OUTPUT_TOKENS", 8000)
    monkeypatch.setattr(config, "GEMINI_REASONING_EFFORT", "low")

    text, tokens = await llm._call_gemini(
        "key-G", "SYS-G", "explain", [("image/webp", "GIMG")]
    )

    assert text == "gemini out"
    assert tokens == 5

    kwargs = captured["kwargs"]
    assert captured["api_key"] == "key-G"
    # constructed with base_url == config.GEMINI_BASE_URL
    assert captured["base_url"] == "https://gem.example/openai/"
    assert kwargs["model"] == "gemini-test"
    # uses max_tokens, NOT max_completion_tokens
    assert kwargs["max_tokens"] == 8000
    assert "max_completion_tokens" not in kwargs
    # reasoning_effort set when config truthy
    assert kwargs["reasoning_effort"] == "low"
    msgs = kwargs["messages"]
    assert msgs[0] == {"role": "system", "content": "SYS-G"}
    assert msgs[1]["content"][1]["image_url"]["url"] == "data:image/webp;base64,GIMG"


async def test_call_gemini_falsy_effort_omits_it(monkeypatch):
    captured = {}
    monkeypatch.setitem(sys.modules, "openai", _fake_openai_module(captured, content="ok"))
    monkeypatch.setattr(config, "GEMINI_REASONING_EFFORT", "")  # falsy -> omit

    await llm._call_gemini("k", "S", "u", [])
    assert "reasoning_effort" not in captured["kwargs"]


async def test_call_gemini_empty_and_length_raises(monkeypatch):
    captured = {}
    monkeypatch.setitem(
        sys.modules, "openai",
        _fake_openai_module(captured, content="", finish_reason="length"),
    )
    monkeypatch.setattr(config, "GEMINI_REASONING_EFFORT", "low")

    with pytest.raises(RuntimeError, match="truncated"):
        await llm._call_gemini("k", "S", "u", [])


# --- line 164: unknown provider in the attempts list is skipped ---

async def test_run_skips_unknown_provider(monkeypatch):
    """An attempt whose provider isn't anthropic/openai/gemini hits the `continue`
    at line 164. _attempts() never yields one (unknown providers map to []), so we
    monkeypatch _attempts to inject a bogus provider before a working gemini one."""
    monkeypatch.setattr(llm, "_attempts", lambda: [("bogus", "k"), ("gemini", "g")])

    used = []

    async def fake_gemini(key, system, user_text, images):
        used.append(("gemini", key))
        return ("from-gemini", 5)

    monkeypatch.setattr(llm, "_call_gemini", fake_gemini)

    text, tokens = await llm._run("SYS", "u", [])
    # bogus was skipped (no error stamped, not paid), gemini was used
    assert text == "from-gemini" and tokens == 5
    assert used == [("gemini", "g")]


# --- Hardening: additional adversarial coverage ---


async def test_run_unknown_only_provider_raises_generic_and_stamps_no_cooldown(monkeypatch):
    """A bogus provider must NOT be treated as an error: dispatch falls through the
    `continue`, no real _call_* runs, no `last_error` is recorded, and no cooldown is
    stamped. With ONLY a bogus attempt, `_run` raises the *generic* fallback
    RuntimeError ("No LLM providers available") — distinct from a provider-failure
    error. Kills mutations that route an unknown provider into the except branch
    (which would re-raise its own error and/or stamp a cooldown)."""
    monkeypatch.setattr(llm, "_attempts", lambda: [("bogus", "k")])

    async def boom(*a, **k):
        raise AssertionError("a real _call_* must not run for a bogus provider")

    monkeypatch.setattr(llm, "_call_anthropic", boom)
    monkeypatch.setattr(llm, "_call_openai", boom)
    monkeypatch.setattr(llm, "_call_gemini", boom)

    with pytest.raises(RuntimeError, match="No LLM providers available"):
        await llm._run("SYS", "u", [])
    assert llm._cooldowns == {}  # bogus is not paid; nothing stamped


async def test_call_anthropic_multiple_images_each_block_distinct(monkeypatch):
    """Two images must produce two distinct Anthropic image blocks, in order, each
    carrying its own media_type/data. Kills a mutation that drops, reorders, or
    reuses image data."""
    captured = {}
    monkeypatch.setitem(sys.modules, "anthropic", _fake_anthropic_module(captured))

    await llm._call_anthropic(
        "k", "S", "txt",
        [("image/png", "AAA"), ("image/jpeg", "BBB")],
    )
    content = captured["kwargs"]["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "txt"}
    assert content[1] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "AAA"},
    }
    assert content[2] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg", "data": "BBB"},
    }
    assert len(content) == 3


async def test_call_openai_none_token_counts_sum_to_zero(monkeypatch):
    """Per-field None usage counts must coalesce to 0 through the real _call_openai
    path (exercises `prompt_tokens or 0` / `completion_tokens or 0` in _usage_tokens),
    not raise or return None."""
    captured = {}
    monkeypatch.setitem(
        sys.modules, "openai",
        _fake_openai_module(captured, content="hi", prompt_tokens=None, completion_tokens=None),
    )
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-4o")

    text, tokens = await llm._call_openai("k", "S", "u", [])
    assert text == "hi"
    assert tokens == 0


async def test_call_openai_non_empty_length_finish_is_returned_not_raised(monkeypatch):
    """The truncation guard fires ONLY on empty text. Non-empty content with
    finish_reason='length' is a legitimate capped reply and must be returned with its
    token count — not raised. Kills a mutation that drops the `not text` condition."""
    captured = {}
    monkeypatch.setitem(
        sys.modules, "openai",
        _fake_openai_module(captured, content="partial answer", finish_reason="length",
                            prompt_tokens=5, completion_tokens=5),
    )
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-5.5")

    text, tokens = await llm._call_openai("k", "S", "u", [])
    assert text == "partial answer"
    assert tokens == 10


async def test_call_gemini_none_token_counts_sum_to_zero(monkeypatch):
    captured = {}
    monkeypatch.setitem(
        sys.modules, "openai",
        _fake_openai_module(captured, content="hi", prompt_tokens=None, completion_tokens=None),
    )
    text, tokens = await llm._call_gemini("k", "S", "u", [])
    assert text == "hi"
    assert tokens == 0


async def test_call_gemini_empty_content_but_not_length_returns_empty(monkeypatch):
    """Mirror of the OpenAI case on the Gemini path: empty content with a non-'length'
    finish reason must NOT raise. Kills a mutation that drops the
    `finish_reason == 'length'` half of the guard in _call_gemini."""
    captured = {}
    monkeypatch.setitem(
        sys.modules, "openai",
        _fake_openai_module(captured, content="", finish_reason="stop"),
    )
    monkeypatch.setattr(config, "GEMINI_REASONING_EFFORT", "low")

    text, _ = await llm._call_gemini("k", "S", "u", [])
    assert text == ""


async def test_call_gemini_falsy_effort_still_sends_base_url_and_max_tokens(monkeypatch):
    """When reasoning_effort is omitted (falsy config), the OTHER Gemini-specific
    kwargs must still be present: the base_url override + max_tokens (never
    max_completion_tokens). Guards against a mutation that ties base_url/max_tokens
    to the reasoning_effort branch."""
    captured = {}
    monkeypatch.setitem(sys.modules, "openai", _fake_openai_module(captured, content="ok"))
    monkeypatch.setattr(config, "GEMINI_BASE_URL", "https://gem.example/openai/")
    monkeypatch.setattr(config, "GEMINI_MAX_OUTPUT_TOKENS", 7777)
    monkeypatch.setattr(config, "GEMINI_REASONING_EFFORT", "")  # falsy -> omit effort

    await llm._call_gemini("k", "S", "u", [])
    kwargs = captured["kwargs"]
    assert "reasoning_effort" not in kwargs
    assert captured["base_url"] == "https://gem.example/openai/"
    assert kwargs["max_tokens"] == 7777
    assert "max_completion_tokens" not in kwargs


async def test_explain_forwards_system_prompt_and_args_verbatim(monkeypatch):
    """`explain` must hand config.SYSTEM_PROMPT (NOT a translate system) plus the
    caller's text and images verbatim to `_run`, and return _run's result unchanged.
    Kills mutations that swap the system prompt, drop images, or reorder args."""
    captured = {}

    async def fake_run(system, text, images):
        captured.update(system=system, text=text, images=images)
        return ("expl", 42)

    monkeypatch.setattr(llm, "_run", fake_run)
    monkeypatch.setattr(config, "SYSTEM_PROMPT", "EXPLAIN-SYS-PROMPT")

    imgs = [("image/png", "ZZZ")]
    out, tok = await llm.explain("describe", imgs)
    assert out == "expl" and tok == 42
    assert captured["system"] == "EXPLAIN-SYS-PROMPT"
    assert captured["text"] == "describe"
    assert captured["images"] == imgs
