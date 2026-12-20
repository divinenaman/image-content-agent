"""Vision calls fail over fast when NVIDIA vision is down: a model outage
hands over at once (no waiting), a failed model cools down so later calls
skip it, and when every NVIDIA vision model fails the call goes to
Cloudflare vision (never to the image-only OpenAI key)."""
from types import SimpleNamespace

import pytest

from app import config, llm


def reply(content="ok"):
    msg = SimpleNamespace(content=content, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


class Fake:
    def __init__(self):
        self.calls, self.script = [], []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw["model"])
        out = self.script.pop(0) if self.script else reply()
        if isinstance(out, Exception):
            raise out
        return out


SAFETY = RuntimeError("Error code: 503 - content safety screening is temporarily unavailable")


@pytest.fixture
def nv(monkeypatch):
    monkeypatch.setattr(config, "LLM_TEXT_BACKEND", "nvidia")
    monkeypatch.setattr(config, "NVIDIA_API_KEYS", ["k1", "k2"])
    monkeypatch.setattr(config, "NVIDIA_VISION_MODELS", ["big/vl", "small/vl"])
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "")
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "")
    sleeps: list[float] = []
    monkeypatch.setattr(llm.time, "sleep", lambda s: sleeps.append(s))
    fake = Fake()
    fake.sleeps = sleeps
    monkeypatch.setattr(llm, "_nv_client", lambda key: fake)
    llm.reset_model_cooldowns()
    yield fake
    llm.reset_model_cooldowns()


def test_a_safety_outage_hands_over_to_the_next_model_without_waiting(nv):
    nv.script.extend([SAFETY, reply("second")])
    assert llm.chat_vision("sys", [{"type": "text", "text": "look"}]) == "second"
    assert nv.calls == ["big/vl", "small/vl"]
    assert nv.sleeps == []


def test_a_model_that_failed_is_skipped_by_the_next_call(nv, monkeypatch):
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "acc")  # a fallback exists
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "tok")
    nv.script.extend([RuntimeError("Request timed out."), reply("a")])  # one model's own outage
    llm.chat_vision("sys", [{"type": "text", "text": "1"}])
    nv.calls.clear()
    assert llm.chat_vision("sys", [{"type": "text", "text": "2"}]) == "ok"
    assert nv.calls == ["small/vl"]


def test_every_nvidia_vision_model_down_goes_to_cloudflare_vision(nv, monkeypatch):
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "acc")
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "tok")
    seen = {}

    def cf(system, user, size_notes="", json_mode=False, vision=False):
        seen["vision"] = vision
        return '{"from": "cf"}'

    monkeypatch.setattr(llm, "_cf_ask", cf)
    nv.script.extend([SAFETY, SAFETY])
    assert llm.chat_vision("sys", [{"type": "text", "text": "look"}], json_mode=True) == '{"from": "cf"}'
    assert seen["vision"] is True


def test_without_cloudflare_an_all_down_chain_still_raises(nv):
    nv.script.extend([SAFETY, SAFETY])
    with pytest.raises(RuntimeError):
        llm.chat_vision("sys", [{"type": "text", "text": "look"}])


def test_rate_limits_still_wait_instead_of_cooling_the_model(nv):
    nv.script.extend([RuntimeError("Error code: 429"), RuntimeError("Error code: 429"), reply("after wait")])
    assert llm.chat_vision("sys", [{"type": "text", "text": "look"}]) == "after wait"
    assert nv.sleeps  # waited
    nv.calls.clear()
    llm.chat_vision("sys", [{"type": "text", "text": "again"}])
    assert nv.calls == ["big/vl"]  # not cooled


def test_a_cloudflare_json_mode_object_reply_comes_back_as_real_json():
    """In JSON mode Workers AI returns `response` already parsed: it must be
    serialised as JSON, not as a Python repr the parser cannot read."""
    payload = {"result": {"response": {"scores": [{"design": 1, "idea": 8}], "why": "it's bold"}}}
    text = llm._cf_json_fields(payload)
    assert llm.parse_json_reply(text) == {"scores": [{"design": 1, "idea": 8}], "why": "it's bold"}


def test_the_edit_agent_has_no_fallback_so_it_still_tries_cooled_models(nv, monkeypatch):
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "acc")
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "tok")
    monkeypatch.setattr(llm, "_cf_ask", lambda *a, **k: "{}")
    nv.script.extend([SAFETY, SAFETY])
    llm.chat_vision("sys", [{"type": "text", "text": "look"}])  # cools both models
    nv.calls.clear()
    llm.chat_agent("sys", "edit", tools=[], dispatch=lambda n, a: "")
    assert nv.calls and nv.calls[0] == "big/vl"


def test_a_safety_outage_goes_straight_to_cloudflare(nv, monkeypatch):
    """NVIDIA's image screening is shared by every vision model: once it is
    down, the rest of the chain would only fail the same way (or hang), so
    the call hands over to Cloudflare at once and later calls skip NVIDIA."""
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "acc")
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "tok")
    monkeypatch.setattr(llm, "_cf_ask", lambda *a, **k: "from cf")
    nv.script.extend([SAFETY])
    assert llm.chat_vision("sys", [{"type": "text", "text": "look"}]) == "from cf"
    assert nv.calls == ["big/vl"]
    nv.calls.clear()
    assert llm.chat_vision("sys", [{"type": "text", "text": "again"}]) == "from cf"
    assert nv.calls == []
