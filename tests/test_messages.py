import middleware.config as config
from middleware import messages as msg

LEAK_TERMS = ["anthropic", "openai", "gemini", "claude", "gpt", "llm", "api", "token", "google"]


def test_lang_for():
    assert msg.lang_for("привет мир") == "ru"
    assert msg.lang_for("hello world") == "en"
    assert msg.lang_for("") == "en"        # image-only / empty
    assert msg.lang_for("123 !!!") == "en"
    assert msg.lang_for("hello Привет") == "ru"   # any Cyrillic -> ru


def test_limit_message_has_github_and_no_leak(monkeypatch):
    monkeypatch.setattr(config, "GITHUB_URL", "https://github.com/Reonidok/discord-bot-py")
    for lang in ("ru", "en"):
        m = msg.limit(lang)
        assert "github.com/Reonidok" in m
        low = m.lower()
        # the limit message must not reveal anything about the LLM/API
        for term in LEAK_TERMS:
            assert term not in low, f"limit({lang}) leaked '{term}': {m}"


def test_fail_and_nothing_no_leak():
    for fn in (msg.fail, msg.nothing, msg.usage):
        for lang in ("ru", "en"):
            low = fn(lang).lower()
            for term in LEAK_TERMS:
                assert term not in low, f"{fn.__name__}({lang}) leaked '{term}'"


def test_language_variants_differ():
    assert msg.fail("ru") != msg.fail("en")
    assert msg.usage("ru") != msg.usage("en")
