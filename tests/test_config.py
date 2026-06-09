import middleware.config as config


def test_csv_env(monkeypatch):
    monkeypatch.setenv("X_KEYS", " a , b ,,c ")
    assert config._csv_env("X_KEYS") == ["a", "b", "c"]
    monkeypatch.delenv("X_KEYS", raising=False)
    assert config._csv_env("X_KEYS") == []


def test_int_env_valid(monkeypatch):
    monkeypatch.setenv("X_INT", "4200")
    assert config._int_env("X_INT", 1) == 4200


def test_int_env_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("X_INT", "200k")
    assert config._int_env("X_INT", 999) == 999
    monkeypatch.setenv("X_INT", "-5")          # non-positive -> default
    assert config._int_env("X_INT", 999) == 999
    monkeypatch.setenv("X_INT", "")            # empty -> default
    assert config._int_env("X_INT", 999) == 999
    monkeypatch.delenv("X_INT", raising=False)  # missing -> default
    assert config._int_env("X_INT", 999) == 999


def test_bool_env(monkeypatch):
    for v in ("1", "true", "TRUE", "yes", "on"):
        monkeypatch.setenv("X_BOOL", v)
        assert config._bool_env("X_BOOL", False) is True
    for v in ("0", "false", "no", "off", "nonsense"):
        monkeypatch.setenv("X_BOOL", v)
        assert config._bool_env("X_BOOL", True) is False
    monkeypatch.delenv("X_BOOL", raising=False)
    assert config._bool_env("X_BOOL", True) is True


def test_defaults_present():
    # Sanity: the constants the rest of the app relies on exist and are sane.
    assert config.DAILY_TOKEN_LIMIT > 0
    assert config.PROVIDER_ORDER and isinstance(config.PROVIDER_ORDER, list)
    assert config.GEMINI_BASE_URL.endswith("/openai/")
    assert config.MAX_REPLY_CHARS <= 2000
