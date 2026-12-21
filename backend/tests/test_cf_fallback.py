"""On LLM_TEXT_BACKEND=cloudflare, a failed Cloudflare call (the free plan's
daily allowance used up, an outage) is answered by NVIDIA when its keys are
set, instead of failing the plan or silently dropping a style reference."""
from types import SimpleNamespace

import pytest

from app import config, llm

QUOTA = RuntimeError("cf transient 429: you have used up your daily free allocation of 10,000 neurons")


def nv_reply(text):
    msg = SimpleNamespace(content=text, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")])


@pytest.fixture
def cf_out(monkeypatch):
    monkeypatch.setattr(config, "LLM_TEXT_BACKEND", "cloudflare")
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "acc")
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "tok")
    monkeypatch.setattr(config, "NVIDIA_API_KEYS", ["k"])

    def cf_down(*a, **k):
        raise QUOTA

    monkeypatch.setattr(llm, "_cf_ask", cf_down)
    roles = []
    monkeypatch.setattr(llm, "_nv_complete", lambda role, model, **kw: roles.append(role) or nv_reply(f"nv {role}"))
    return roles


def test_vision_falls_back_to_nvidia_when_cloudflare_is_out(cf_out):
    assert llm.chat_vision("judge", [{"type": "text", "text": "x"}]) == "nv vision"
    assert cf_out == ["vision"]


def test_text_falls_back_to_nvidia_when_cloudflare_is_out(cf_out):
    assert llm.chat_text("plan", "x") == "nv text"
    assert cf_out == ["text"]


def test_without_nvidia_keys_the_cloudflare_error_stands(cf_out, monkeypatch):
    monkeypatch.setattr(config, "NVIDIA_API_KEYS", [])
    with pytest.raises(RuntimeError, match="daily free allocation"):
        llm.chat_text("plan", "x")
