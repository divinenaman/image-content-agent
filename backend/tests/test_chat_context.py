"""The chat keeps one conversation with the agent: each reply sends the stored
message array (earlier tool calls, results and answers included) plus what
happened since — new user messages with their images, and app events — and
the card state (proposals, variants) rides in the system prompt."""
from pathlib import Path

import pytest
from PIL import Image

from app import chat, chat_context, config, llm, store


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BRANDS_DIR", tmp_path / "brands")
    (tmp_path / "brands").mkdir()
    store.create_brand("duo", "Duo")
    return tmp_path


def png(path: Path) -> str:
    Image.new("RGB", (8, 8), "white").save(path)
    return str(path)


def fake_agent(script, seen):
    """run_agent stand-in: records what it was sent, plays the scripted turn."""
    def run(system, history, tools, dispatch, **kw):
        seen.append({"system": system, "history": [dict(m) for m in history]})
        added = []
        for name, args in script.pop(0):
            if name == "answer":
                added.append({"role": "assistant", "content": args})
            else:
                added.append({"role": "assistant", "content": "", "tool_calls": [
                    {"id": f"c-{name}", "type": "function", "function": {"name": name, "arguments": "{}"},
                     "extra_content": {"google": {"thought_signature": "sig"}}}]})
                added.append({"role": "tool", "tool_call_id": f"c-{name}", "content": dispatch(name, args)})
        return added[-1]["content"], added
    return run


def test_the_second_reply_sees_the_first_turns_tool_calls_and_the_reference(ws, monkeypatch):
    c = chat.create_chat("duo")
    folder = chat.refs_dir("duo", c["id"])
    folder.mkdir(parents=True, exist_ok=True)
    ref = png(folder / "r.png")
    chat.add_references("duo", c["id"], [{"id": "r", "path": ref, "name": "poster.png"}])
    chat.post("duo", c["id"], "user", "make a similar post")
    seen = []
    monkeypatch.setattr(llm, "run_agent", fake_agent([
        [("propose_design", {"brief": "similar post"}), ("answer", "Check and approve.")],
        [("answer", "Sure, warmer.")]], seen))
    chat.reply("duo", c["id"], {})
    chat.post("duo", c["id"], "user", "make it warmer")
    chat.reply("duo", c["id"], {})

    first, second = seen[0]["history"], seen[1]["history"]
    parts = first[-1]["content"]
    assert any(p.get("type") == "image_ref" and p["path"] == ref for p in parts)  # the model gets the picture
    assert "make a similar post" in str(parts)
    calls = [m for m in second if m.get("tool_calls")]
    assert calls and calls[0]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "sig"
    assert second[-1] == {"role": "user", "content": [{"type": "text", "text": "make it warmer"}]}
    assert "Check and approve." in str(second)
    # the agent's own cards and answers are not sent back to it as new events
    assert "Design proposal" not in str(second[-1])


def test_card_state_rides_in_the_system_prompt(ws, monkeypatch):
    c = chat.create_chat("duo")
    chat.post("duo", c["id"], "step", "spring flyer", step="Design proposal", kind="proposal", brief="spring flyer",
              ratio="4:5", variants=2, status="planned", ref_warning="1 style reference could not be read")
    chat.post("duo", c["id"], "step", "", step="Variant v1", variant="v1", status="painting the background", final="")
    state = chat_context.state(chat.load_chat("duo", c["id"]))
    assert "planned" in state and "spring flyer" in state and "could not be read" in state
    assert "v1" in state and "painting the background" in state


def test_a_failed_reply_keeps_the_events_for_the_next_one(ws, monkeypatch):
    c = chat.create_chat("duo")
    chat.post("duo", c["id"], "user", "hello")
    monkeypatch.setattr(llm, "run_agent", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("503")))
    chat.reply("duo", c["id"], {})
    seen = []
    monkeypatch.setattr(llm, "run_agent", fake_agent([[("answer", "hi")]], seen))
    chat.post("duo", c["id"], "user", "again")
    chat.reply("duo", c["id"], {})
    assert "hello" in str(seen[0]["history"]) and "again" in str(seen[0]["history"])
    assert "couldn't reach" not in str(seen[0]["history"])  # our own error line is not news to the agent


def test_an_old_chat_without_a_log_starts_from_its_messages(ws):
    c = chat.create_chat("duo")
    chat.post("duo", c["id"], "user", "summer flyer")
    chat.post("duo", c["id"], "assistant", "Approve the proposal.")
    chat.post("duo", c["id"], "user", "bigger logo")
    msgs, _ = chat_context.history(chat.load_chat("duo", c["id"]))
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
