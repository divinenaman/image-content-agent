"""Gemini text runs on a list of models (GEMINI_TEXT_MODEL may be comma
separated): each model has its own daily quota, so one that is spent for the
day hands the question to the next. The caller's temperature reaches Gemini."""
from types import SimpleNamespace

import httpx
import pytest

from app import config, llm

QUOTA = '{"error": {"code": 429, "message": "You exceeded your current quota, please check your plan"}}'


def ok(text="answer"):
    return SimpleNamespace(status_code=200, text="", json=lambda: {"candidates": [{"content": {"parts": [{"text": text}]}}]})


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_KEY", "g")
    monkeypatch.setattr(config, "GEMINI_TEXT_MODELS", ["first", "second"])
    monkeypatch.setattr(llm, "_GEMINI_SPENT", set())
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        model = url.split("/models/")[1].split(":")[0]
        calls.append((model, json))
        return replies[model](json)

    replies = {}
    monkeypatch.setattr(httpx, "post", post)
    return SimpleNamespace(calls=calls, replies=replies)


def test_the_callers_temperature_reaches_gemini(gemini):
    gemini.replies["first"] = lambda body: ok()
    llm._gemini_ask("sys", "user", temperature=0.95)
    assert gemini.calls[0][1]["generationConfig"]["temperature"] == 0.95


def test_a_model_spent_for_the_day_hands_over_to_the_next_and_stays_skipped(gemini):
    gemini.replies["first"] = lambda body: SimpleNamespace(status_code=429, text=QUOTA)
    gemini.replies["second"] = lambda body: ok("from second")
    assert llm._gemini_ask("sys", "user") == "from second"
    first_tries = sum(1 for m, _ in gemini.calls if m == "first")
    assert first_tries == 1  # a spent day is not retried
    assert llm._gemini_ask("sys", "user") == "from second"
    assert sum(1 for m, _ in gemini.calls if m == "first") == first_tries


def test_a_busy_model_hands_over_but_is_tried_again_next_time(gemini):
    busy = iter([True, True, True, False])
    gemini.replies["first"] = lambda body: (SimpleNamespace(status_code=503, text="high demand")
                                           if next(busy) else ok("from first"))
    gemini.replies["second"] = lambda body: ok("from second")
    assert llm._gemini_ask("sys", "user") == "from second"
    assert llm._gemini_ask("sys", "user") == "from first"


def test_every_model_spent_raises(gemini):
    gemini.replies["first"] = gemini.replies["second"] = lambda body: SimpleNamespace(status_code=429, text=QUOTA)
    with pytest.raises(RuntimeError, match="quota"):
        llm._gemini_ask("sys", "user")


def test_the_model_setting_may_list_several(monkeypatch):
    monkeypatch.setenv("GEMINI_TEXT_MODEL", "gemini-a, gemini-b")
    assert config.gemini_text_models() == ["gemini-a", "gemini-b"]
