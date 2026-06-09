"""Test fixtures. No real network calls are made anywhere in the suite: LLM
providers, the translation API and Discord objects are all faked/mocked. Config
values are read at call time, so tests set them via monkeypatch (auto-restored);
mutable module state is reset between tests here.
"""
import pytest

import middleware.config as config
import middleware.budget as budget
import middleware.llm as llm
import middleware.translate as translate


@pytest.fixture(autouse=True)
def _reset_state(tmp_path, monkeypatch):
    # Fresh, isolated usage file + clean in-memory state for every test.
    monkeypatch.setattr(config, "USAGE_FILE", tmp_path / "usage.json")
    budget._usage = None
    llm._cooldowns.clear()
    translate.translated_cache.clear()
    translate._engine = "api"
    yield
