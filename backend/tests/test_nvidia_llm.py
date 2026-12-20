"""NVIDIA NIM text backend: role-based model chains with fallback."""
from types import SimpleNamespace

import pytest

from app import config, llm


def reply(content="ok", tool_calls=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


class FakeClient:
    def __init__(self, script):
        self.calls, self.script = [], script
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        out = self.script.pop(0) if self.script else reply()
        if isinstance(out, Exception):
            raise out
        return out


@pytest.fixture
def nv(monkeypatch):
    monkeypatch.setattr(config, "LLM_TEXT_BACKEND", "nvidia")
    monkeypatch.setattr(config, "NVIDIA_API_KEYS", ["nvapi-test"])
    monkeypatch.setattr(config, "NVIDIA_TEXT_MODELS", ["big/text", "small/text"])
    monkeypatch.setattr(config, "NVIDIA_VISION_MODELS", ["big/vl", "small/vl"])
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    fake = FakeClient([])
    monkeypatch.setattr(llm, "_nv_client", lambda key: fake)
    return fake


def test_text_uses_the_reasoning_model(nv):
    nv.script.append(reply('{"a": 1}'))
    assert llm.chat_text("sys", "hi", json_mode=True) == '{"a": 1}'
    call = nv.calls[0]
    assert call["model"] == "big/text"
    assert call["response_format"] == {"type": "json_object"}
    assert "reasoning_effort" not in call


def test_vision_uses_the_vision_model(nv):
    llm.chat_vision("sys", [{"type": "text", "text": "look"}])
    assert nv.calls[0]["model"] == "big/vl"


def test_agent_uses_the_vision_model_because_tools_return_images(nv):
    llm.chat_agent("sys", "edit", tools=[], dispatch=lambda n, a: "")
    assert nv.calls[0]["model"] == "big/vl"


def test_a_busy_model_falls_back_to_the_next(nv):
    nv.script.extend([RuntimeError("Error code: 503 - queue max_wait_ms limit reached"), reply("fallback")])
    assert llm.chat_text("sys", "hi") == "fallback"
    assert [c["model"] for c in nv.calls][-1] == "small/text"


def test_an_explicit_model_name_is_used_as_is(nv):
    llm.chat_text("sys", "hi", model="vendor/exact-model")
    assert nv.calls[0]["model"] == "vendor/exact-model"


def test_auto_picks_nvidia_when_only_its_key_is_set(monkeypatch):
    monkeypatch.setattr(config, "LLM_TEXT_BACKEND", "auto")
    monkeypatch.setattr(config, "LITELLM_KEY", "")
    monkeypatch.setattr(config, "GEMINI_KEY", "")
    monkeypatch.setattr(config, "NVIDIA_API_KEYS", ["nvapi-test"])
    assert config.resolve_text_backend() == "nvidia"


def test_a_hung_model_is_cut_off_and_the_sdk_does_not_retry_silently(nv, monkeypatch):
    monkeypatch.setattr(config, "NVIDIA_TIMEOUT_S", 90.0)
    monkeypatch.setattr(config, "NVIDIA_TEXT_TIMEOUT_S", 200.0)
    llm.chat_vision("sys", [{"type": "text", "text": "x"}], timeout=300.0)
    llm.chat_text("sys", "hi", timeout=300.0)
    assert [c["timeout"] for c in nv.calls] == pytest.approx([90.0, 200.0], abs=1.0)
    real = llm.OpenAI(base_url="http://x", api_key="k", max_retries=llm.NV_SDK_RETRIES)
    assert real.max_retries == 0


def test_vision_turns_nemotron_thinking_off_but_text_keeps_it(nv, monkeypatch):
    monkeypatch.setattr(config, "NVIDIA_VISION_MODELS", ["nvidia/nemotron-vl", "other/vl"])
    monkeypatch.setattr(config, "NVIDIA_TEXT_MODELS", ["nvidia/nemotron-ultra"])
    llm.chat_vision("judge", [{"type": "text", "text": "x"}])
    llm.chat_text("plan", "x")
    vision, text = nv.calls
    assert vision["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    assert "extra_body" not in text


def test_a_rate_limit_waits_and_retries_the_same_model(nv, monkeypatch):
    waits = []
    monkeypatch.setattr(llm.time, "sleep", lambda s: waits.append(s))
    nv.script.extend([RuntimeError("Error code: 429 - Too Many Requests")] * 2 + [reply("ok")])
    assert llm.chat_vision("judge", [{"type": "text", "text": "x"}]) == "ok"
    assert [c["model"] for c in nv.calls] == ["big/vl"] * 3
    assert sum(waits) >= 2 * config.NVIDIA_RATE_WAIT_S


def test_a_platform_outage_is_waited_out_too(nv, monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    nv.script.extend([RuntimeError("Error code: 503 - content safety screening is temporarily unavailable"),
                      RuntimeError("Connection error."), reply("ok")])
    assert llm.chat_text("plan", "x") == "ok"
    assert [c["model"] for c in nv.calls] == ["big/text"] * 3


def test_a_gateway_only_model_name_falls_back_to_the_role_chain(nv):
    llm.chat_vision("judge", [{"type": "text", "text": "x"}], model="kimi-latest")
    assert nv.calls[0]["model"] == "big/vl"
