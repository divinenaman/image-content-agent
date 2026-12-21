"""The chat's conversation with the agent, kept across replies.

chat["agent"] = {"log": [...], "synced": "<message id>"} holds the OpenAI-format
message array (llm_messages): every user turn, tool call, tool result and
answer so far. Each reply sends
  - that log (trimmed to whole turns),
  - one user turn with what happened since `synced`: the user's messages with
    their images (style references go as pictures) and app events (pipeline
    notices), never the agent's own cards or answers (they are in the log),
  - the live card state (proposals, variants) in the system prompt, since
    cards change after they are posted.
The log and `synced` move on only when the reply succeeds, so a failed reply
loses nothing.
"""
from __future__ import annotations

import contextlib
import contextvars

from .llm_messages import image_ref, storable, trim

MAX_LOG = 80  # messages kept (older whole turns drop)
MAX_LEGACY = 30  # an old chat without a log starts from its newest messages

_TURN = contextvars.ContextVar("agent_turn", default=False)


@contextlib.contextmanager
def agent_turn():
    """Messages posted inside are the agent's own (already in its log)."""
    token = _TURN.set(True)
    try:
        yield
    finally:
        _TURN.reset(token)


def by_agent() -> bool:
    return _TURN.get()


def _parts(m: dict) -> list[dict]:
    parts = [{"type": "text", "text": m["text"]}] if m.get("text") else []
    return parts + [image_ref(i["path"], i.get("caption", "")) for i in m.get("images") or [] if i.get("path")]


def _event(m: dict) -> list[dict]:
    if m["role"] == "user":
        return _parts(m)
    text = f"{m.get('step') + ': ' if m.get('step') else ''}{m.get('text') or ''}".strip()
    return [{"type": "text", "text": f"[app] {text[:400]}"}] if m.get("text") else []


def _since(chat: dict) -> tuple[list[dict], bool]:
    msgs = chat.get("messages", [])
    synced = (chat.get("agent") or {}).get("synced")
    if synced is None:
        return [m for m in msgs[-MAX_LEGACY:] if not m.get("by_agent")], True
    ids = [m["id"] for m in msgs]
    start = ids.index(synced) + 1 if synced in ids else 0
    return [m for m in msgs[start:] if not m.get("by_agent")], False


def history(chat: dict) -> tuple[list[dict], str]:
    """(the messages to send, the id of the newest chat message they cover)."""
    log = list((chat.get("agent") or {}).get("log") or [])
    events, legacy = _since(chat)
    turn: list[dict] = []
    for m in events:
        if legacy and m["role"] == "assistant" and m.get("text"):
            turn.append({"role": "assistant", "content": m["text"]})
            continue
        parts = _event(m)
        if not parts:
            continue
        if turn and turn[-1]["role"] == "user":
            turn[-1]["content"].extend(parts)
        else:
            turn.append({"role": "user", "content": parts})
    if not turn or turn[-1]["role"] != "user":
        turn.append({"role": "user", "content": [{"type": "text", "text": "[app] continue"}]})
    msgs = chat.get("messages", [])
    return [*trim(log, MAX_LOG), *turn], (msgs[-1]["id"] if msgs else "")


def updated(sent: list[dict], added: list[dict], synced: str) -> dict:
    """The chat's agent record after a successful reply."""
    return {"log": trim(storable([*sent, *added]), MAX_LOG), "synced": synced}


def state(chat: dict) -> str:
    """The cards as they are now: proposals and variants (newest last)."""
    lines = []
    msgs = chat.get("messages", [])
    for m in [m for m in msgs if m.get("kind") == "proposal"][-2:]:
        bits = [f"proposal {m['id']}: {m.get('status', '?')}", f"{m.get('variants')} variants at {m.get('ratio')}",
                f"brief: {str(m.get('brief') or '')[:200]}"]
        if m.get("references"):
            bits.append(f"{len(m['references'])} style reference(s)")
        for key in ("ref_warning", "error"):
            if m.get(key):
                bits.append(str(m[key])[:200])
        lines.append(" · ".join(bits))
    for m in [m for m in msgs if m.get("variant")][-4:]:
        lines.append(f"variant {m['variant']}: {'ready' if m.get('final') else m.get('status') or 'in progress'}")
    pending = (chat.get("context") or {}).get("pending_refs") or []
    if pending:
        lines.append(f"style references waiting for the next design: {', '.join(r.get('name', '') for r in pending)}")
    return "\n".join(lines) or "nothing yet"
