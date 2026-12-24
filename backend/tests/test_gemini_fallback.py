"""Google Gemini as a fallback provider: when the primary provider (NVIDIA by
default) cannot answer, text, vision and the chat agent go to the next one in
LLM_FALLBACKS (default nvidia, gemini, cloudflare) that has credentials."""
from types import SimpleNamespace

import pytest

from app import config, llm


def reply(content="", tool_calls=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")])


@pytest.fixture
def nv_down(monkeypatch):
    monkeypatch.setattr(config, "LLM_TEXT_BACKEND", "nvidia")
    monkeypatch.setattr(config, "NVIDIA_API_KEYS", ["k"])
    monkeypatch.setattr(config, "GEMINI_KEY", "g")
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "acc")
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "tok")
    monkeypatch.setattr(config, "LLM_FALLBACKS", ["nvidia", "gemini", "cloudflare"])

    def down(*a, **k):
        raise RuntimeError("all NVIDIA models failed: content safety screening is temporarily unavailable")

    monkeypatch.setattr(llm, "_nv_complete", down)
    seen = []
    monkeypatch.setattr(llm, "_gemini_ask", lambda system, user, json_mode=False, vision=False, **k:
                        seen.append(("gemini", vision)) or "from gemini")
    monkeypatch.setattr(llm, "_cf_ask", lambda *a, **k: seen.append(("cf", k.get("vision"))) or "from cf")
    return seen


def test_the_google_key_name_is_read_too(monkeypatch):
    monkeypatch.delenv("GEMINI_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_GENAI_KEY", "from-google-name")
    assert config.gemini_key() == "from-google-name"


def test_vision_goes_to_gemini_before_cloudflare(nv_down):
    assert llm.chat_vision("judge", [{"type": "text", "text": "x"}]) == "from gemini"
    assert nv_down == [("gemini", True)]


def test_text_goes_to_gemini_when_the_nvidia_chain_fails(nv_down):
    assert llm.chat_text("plan", "x") == "from gemini"
    assert nv_down == [("gemini", False)]


def test_gemini_down_too_goes_to_cloudflare(nv_down, monkeypatch):
    def gemini_down(*a, **k):
        raise RuntimeError("gemini transient 503: high demand")

    monkeypatch.setattr(llm, "_gemini_ask", gemini_down)
    assert llm.chat_vision("judge", [{"type": "text", "text": "x"}]) == "from cf"


def test_a_provider_without_credentials_is_skipped(nv_down, monkeypatch):
    monkeypatch.setattr(config, "GEMINI_KEY", "")
    assert llm.chat_text("plan", "x") == "from cf"


def test_every_provider_down_raises_the_last_error(nv_down, monkeypatch):
    monkeypatch.setattr(config, "LLM_FALLBACKS", ["nvidia"])
    with pytest.raises(RuntimeError, match="NVIDIA"):
        llm.chat_text("plan", "x")


def test_the_chat_agent_falls_back_to_gemini_tool_calls(nv_down, monkeypatch):
    monkeypatch.setattr(config, "GEMINI_AGENT_MODEL", "gemini-test")
    calls = []
    script = [reply(tool_calls=[SimpleNamespace(id="t1", function=SimpleNamespace(name="find_assets", arguments='{"query": "logo"}'))]),
              reply("done")]

    def create(**kw):
        calls.append(kw["model"])
        return script.pop(0)

    monkeypatch.setattr(llm, "_gemini_client", lambda: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    used = []
    out = llm.chat_agent("sys", "find the logo", [{"type": "function", "function": {"name": "find_assets"}}],
                         lambda n, a: used.append(n) or "wordmark")
    assert out == "done" and used == ["find_assets"] and calls == ["gemini-test", "gemini-test"]


def test_the_gemini_agent_sends_the_thought_signature_back(nv_down, monkeypatch):
    # Gemini 3 answers 400 when a tool call comes back without its thought signature
    sig = {"google": {"thought_signature": "sig-1"}}
    sent = []
    script = [reply(tool_calls=[SimpleNamespace(id="t1", extra_content=sig,
                                                function=SimpleNamespace(name="brand_info", arguments="{}"))]),
              reply("done")]

    def create(**kw):
        sent.append([dict(m) for m in kw["messages"]])
        return script.pop(0)

    monkeypatch.setattr(llm, "_gemini_client", lambda: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    llm.chat_agent("sys", "hi", [{"type": "function", "function": {"name": "brand_info"}}], lambda n, a: "brekka")
    call = next(m for m in sent[1] if m.get("tool_calls"))["tool_calls"][0]
    assert call["extra_content"] == sig


def test_gemini_takes_over_a_turn_nvidia_started(nv_down, monkeypatch):
    # NVIDIA made the tool call, then went down: Gemini needs a signature on it anyway
    nv = [reply(tool_calls=[SimpleNamespace(id="n1", function=SimpleNamespace(name="brand_info", arguments="{}"))])]

    def nv_once(*a, **k):
        if nv:
            return nv.pop(0)
        raise RuntimeError("all NVIDIA models failed: DEGRADED")

    monkeypatch.setattr(llm, "_nv_complete", nv_once)
    sent = []

    def create(**kw):
        sent.append(kw["messages"])
        return reply("done")

    monkeypatch.setattr(llm, "_gemini_client", lambda: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    answer, added = llm.run_agent("sys", [{"role": "user", "content": "hi"}],
                                  [{"type": "function", "function": {"name": "brand_info"}}], lambda n, a: "brekka")
    call = next(m for m in sent[0] if m.get("tool_calls"))["tool_calls"][0]
    assert call["extra_content"]["google"]["thought_signature"] == "skip_thought_signature_validator"
    assert answer == "done"
    assert [m["role"] for m in added] == ["assistant", "tool", "assistant"]  # the turn, for the stored log
