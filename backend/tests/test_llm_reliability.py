"""LLM transport reliability: one JSON parser, a per-call deadline on the NVIDIA
chain, keys tried before waiting, round-robin key start, unusable replies
handed to the next model."""
from types import SimpleNamespace

import pytest

from app import config, llm


def reply(content="ok", finish_reason="stop"):
    msg = SimpleNamespace(content=content, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=finish_reason)])


class Clients:
    """One fake OpenAI client per key; a shared script of answers."""

    def __init__(self):
        self.calls, self.script = [], []

    def __call__(self, key):
        def create(**kw):
            self.calls.append({"key": key, **kw})
            out = self.script.pop(0) if self.script else reply()
            if isinstance(out, Exception):
                raise out
            return out

        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


@pytest.fixture
def nv(monkeypatch):
    monkeypatch.setattr(config, "LLM_TEXT_BACKEND", "nvidia")
    monkeypatch.setattr(config, "NVIDIA_API_KEYS", ["k1", "k2"])
    monkeypatch.setattr(config, "NVIDIA_TEXT_MODELS", ["big/text", "small/text"])
    monkeypatch.setattr(config, "NVIDIA_VISION_MODELS", ["big/vl", "small/vl"])
    sleeps: list[float] = []
    monkeypatch.setattr(llm.time, "sleep", lambda s: sleeps.append(s))
    fake = Clients()
    monkeypatch.setattr(llm, "_nv_client", fake)
    monkeypatch.setattr(llm, "_nv_turn", iter(range(0, 10**6, 2)).__next__)  # always start at key 0
    fake.sleeps = sleeps
    return fake


# ── parse_json_reply ──────────────────────────────────────────────────────────

def test_parse_json_reply_strips_thinking_and_fences():
    raw = '<think>maybe {"no": 1}</think>\n```json\n{"ok": true, "n": {"a": [1, 2]}}\n```'
    assert llm.parse_json_reply(raw) == {"ok": True, "n": {"a": [1, 2]}}


def test_parse_json_reply_takes_the_first_balanced_object():
    raw = 'Here you go: {"a": "brace } in a string", "b": 2} and later {"c": 3}'
    assert llm.parse_json_reply(raw) == {"a": "brace } in a string", "b": 2}


@pytest.mark.parametrize("raw", ["", "no json here", "{broken", None, "[1, 2]"])
def test_parse_json_reply_raises_when_there_is_no_object(raw):
    with pytest.raises(ValueError):
        llm.parse_json_reply(raw)


# ── NVIDIA chain ──────────────────────────────────────────────────────────────

def rate_limited():
    return RuntimeError("Error code: 429 - Too Many Requests")


def test_a_rate_limit_moves_to_the_next_key_before_waiting(nv):
    nv.script.extend([rate_limited(), reply("from k2")])
    assert llm.chat_text("sys", "hi") == "from k2"
    assert [c["key"] for c in nv.calls] == ["k1", "k2"]
    assert nv.sleeps == []


def test_each_call_starts_at_the_next_key(nv, monkeypatch):
    turns = iter([0, 1])
    monkeypatch.setattr(llm, "_nv_turn", lambda: next(turns))
    llm.chat_text("sys", "a")
    llm.chat_text("sys", "b")
    assert [c["key"] for c in nv.calls] == ["k1", "k2"]


def test_the_nvidia_path_is_not_retried_from_the_outside(nv):
    nv.script.extend([RuntimeError("Error code: 503 - temporarily unavailable 429")] * 100)
    with pytest.raises(RuntimeError):
        llm.chat_text("sys", "hi", attempts=4)
    # 2 models x 2 keys x (1 + NV_RATE_RETRIES) rounds at most, never x4 for an outer retry
    assert len(nv.calls) <= 2 * 2 * (1 + llm.NV_RATE_RETRIES)


def test_the_chain_stops_at_the_deadline(nv, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: clock[0])

    def slow_fail(**kw):
        clock[0] += 100.0
        raise RuntimeError("Error code: 503 - queue max_wait_ms limit reached")

    monkeypatch.setattr(llm, "_nv_client", lambda key: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=slow_fail))))
    monkeypatch.setattr(llm, "NV_CALL_DEADLINE_S", 150.0)
    with pytest.raises(RuntimeError, match="deadline"):
        llm.chat_text("sys", "hi")
    assert clock[0] <= 200.0  # two attempts, then the deadline stops the chain


def test_an_empty_reply_moves_to_the_next_model(nv):
    nv.script.extend([reply(""), reply("real answer")])
    assert llm.chat_text("sys", "hi") == "real answer"
    assert nv.calls[-1]["model"] == "small/text"


def test_a_truncated_reply_moves_to_the_next_model(nv):
    nv.script.extend([reply('{"half": ', finish_reason="length"), reply('{"whole": 1}')])
    assert llm.chat_vision("sys", [{"type": "text", "text": "x"}]) == '{"whole": 1}'
    assert nv.calls[-1]["model"] == "small/vl"


def test_no_print_in_the_transport():
    import inspect

    assert "print(" not in inspect.getsource(llm)


def test_dead_cloudflare_helpers_are_gone():
    for name in ("_cf_run", "_cf_generate", "_cf_edit", "_cf_size", "_clamp_prompt", "_GLITCHY", "_fal_model", "image_client"):
        assert not hasattr(llm, name), name


def test_a_hung_first_model_leaves_time_for_the_rest_of_the_chain(nv, monkeypatch):
    """A model that hangs until its timeout must not eat the whole call
    deadline: each later model of the chain keeps a slice to answer in."""
    monkeypatch.setattr(config, "NVIDIA_TEXT_MODELS", ["big/text", "mid/text", "small/text"])
    clock = [0.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: clock[0])
    timeouts = []

    def create(**kw):
        timeouts.append((kw["model"], kw["timeout"]))
        if kw["model"] == "small/text":
            return reply("answer")
        clock[0] += kw["timeout"]  # hangs until cut off
        raise RuntimeError("Request timed out.")

    monkeypatch.setattr(llm, "_nv_client", lambda key: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    assert llm.chat_text("plan", "x") == "answer"
    assert [m for m, _ in timeouts] == ["big/text", "mid/text", "small/text"]
    assert timeouts[-1][1] >= llm.NV_MODEL_RESERVE_S


def test_the_default_text_chain_falls_back_to_inkling_minimax_then_glm():
    chain = config.NVIDIA_TEXT_MODELS if not __import__("os").getenv("NVIDIA_TEXT_MODELS") else None
    if chain is None:
        pytest.skip("NVIDIA_TEXT_MODELS is set in the environment")
    assert chain[1:4] == ["thinkingmachines/inkling-2-mini", "minimaxai/minimax-m3.1-flash", "z-ai/glm-5.3-flash"]
    assert len(chain) >= 4  # a small fast model last: it still answers when the big ones are down


def test_a_degraded_model_is_skipped_by_the_next_text_call(nv):
    """NIM answers 400 'DEGRADED function cannot be invoked' for a model that is
    down: the next call goes straight to a working model."""
    down = RuntimeError("Error code: 400 - Function id 'x': DEGRADED function cannot be invoked")
    nv.script.extend([down, reply("first")])
    assert llm.chat_text("plan", "x") == "first"
    nv.calls.clear()
    assert llm.chat_text("plan", "y") == "ok"
    assert [c["model"] for c in nv.calls] == ["small/text"]


def test_text_still_tries_cooled_models_when_every_model_is_cooling(nv):
    llm._cool("big/text")
    llm._cool("small/text")
    assert llm.chat_text("plan", "x") == "ok"
    assert nv.calls[0]["model"] == "big/text"


def test_text_calls_leave_reasoning_models_room_to_answer(nv):
    """A reasoning model can think for 8k tokens before writing a design spec:
    text calls ask for the configured, larger reply budget."""
    llm.chat_text("plan", "x")
    assert nv.calls[0]["max_tokens"] == config.NVIDIA_TEXT_MAX_TOKENS >= 16384


def test_a_long_chain_still_gives_the_first_model_half_the_deadline(nv, monkeypatch):
    monkeypatch.setattr(config, "NVIDIA_TEXT_MODELS", [f"m{i}/text" for i in range(6)])
    llm.chat_text("plan", "x")
    assert nv.calls[0]["timeout"] >= min(config.NVIDIA_TEXT_TIMEOUT_S, llm.NV_CALL_DEADLINE_S / 2) - 1


def test_the_default_vision_chain_tries_inkling_before_minimax():
    if __import__("os").getenv("NVIDIA_VISION_MODELS"):
        pytest.skip("NVIDIA_VISION_MODELS is set in the environment")
    chain = config.NVIDIA_VISION_MODELS
    assert chain.index("thinkingmachines/inkling-2-mini") < chain.index("minimaxai/minimax-m3.1-flash")
