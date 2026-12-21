"""LLM_TEXT_BACKEND=cloudflare runs the whole chat on Cloudflare Workers AI,
the tool-calling agent included (through its OpenAI-compatible endpoint)."""
from types import SimpleNamespace

import pytest

from app import config, llm


def reply(content="", tool_calls=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")])


def call(name, args):
    return SimpleNamespace(id="t1", function=SimpleNamespace(name=name, arguments=args))


@pytest.fixture
def cf(monkeypatch):
    monkeypatch.setattr(config, "LLM_TEXT_BACKEND", "cloudflare")
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "acc")
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "tok")
    monkeypatch.setattr(config, "CF_LLM_VISION_MODEL", "@cf/test/vision")
    monkeypatch.setattr(config, "CF_LLM_AGENT_MODEL", "@cf/test/agent")
    calls, script = [], [reply(tool_calls=[call("find_assets", '{"query": "logo"}')]), reply("here is the logo")]

    def create(**kw):
        calls.append(kw)
        return script.pop(0)

    monkeypatch.setattr(llm, "_cf_client", lambda: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    return calls


def test_the_chat_agent_calls_tools_on_cloudflare(cf):
    used = []
    out = llm.chat_agent("sys", "find the logo", [{"type": "function", "function": {"name": "find_assets"}}],
                         lambda name, args: used.append((name, args)) or "wordmark (id logo)")
    assert out == "here is the logo"
    assert used == [("find_assets", {"query": "logo"})]
    # the agent has its own model: llama-4-scout (the judges' model) writes
    # tool calls as plain text instead of calling the tools
    assert {c["model"] for c in cf} == {"@cf/test/agent"}
