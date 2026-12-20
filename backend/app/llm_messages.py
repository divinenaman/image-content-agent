"""The agent's message array (OpenAI chat format) and how each provider gets it.

The chat keeps one array per conversation: user turns, the agent's tool calls,
tool results and answers. It is stored as plain OpenAI messages, with two
additions:
  - images the user gave are stored as {"type": "image_ref", "path", "caption"}
    and turned into pictures only when sent (the newest few; older ones become
    their caption, so a long chat stays within budget);
  - a tool call keeps the provider's extras (Gemini's extra_content with its
    thought signature), which Gemini requires back on the next request.

At send time for_gemini() gives every tool call a signature (Google's
placeholder for calls another model made) and for_openai() strips the extras
for the providers that follow the plain OpenAI spec (NVIDIA, Cloudflare,
litellm).
"""
from __future__ import annotations

import copy
from pathlib import Path

GEMINI_SKIP_SIGNATURE = "skip_thought_signature_validator"  # Google's documented value for foreign calls
MAX_IMAGES = 4  # pictures per request; older stored images go as captions


def image_ref(path: str, caption: str = "") -> dict:
    return {"type": "image_ref", "path": str(path), "caption": caption}


def _hydrate(msgs: list[dict], max_images: int) -> list[dict]:
    from .llm import img_part

    refs = [p for m in msgs if isinstance(m.get("content"), list) for p in m["content"] if p.get("type") == "image_ref"]
    newest = {id(p) for p in refs[-max_images:]} if max_images > 0 else set()
    out = []
    for m in msgs:
        if not isinstance(m.get("content"), list):
            out.append(m)
            continue
        parts = []
        for p in m["content"]:
            if p.get("type") != "image_ref":
                parts.append(p)
            elif not Path(p["path"]).exists():
                parts.append({"type": "text", "text": f"[image no longer available: {p.get('caption') or Path(p['path']).name}]"})
            elif id(p) in newest:
                parts.append(img_part(p["path"], detail="low"))
            else:
                parts.append({"type": "text", "text": f"[earlier image: {p.get('caption') or Path(p['path']).name}]"})
        out.append({**m, "content": parts})
    return out


def for_gemini(msgs: list[dict], max_images: int = MAX_IMAGES) -> list[dict]:
    """Gemini 3 answers 400 to a tool call without a thought signature."""
    out = copy.deepcopy(_hydrate(msgs, max_images))
    for m in out:
        for tc in m.get("tool_calls") or []:
            google = tc.setdefault("extra_content", {}).setdefault("google", {})
            google.setdefault("thought_signature", GEMINI_SKIP_SIGNATURE)
    return out


def for_openai(msgs: list[dict], max_images: int = MAX_IMAGES) -> list[dict]:
    """The plain OpenAI spec: provider extras removed."""
    out = []
    for m in _hydrate(msgs, max_images):
        if m.get("tool_calls"):
            m = {**m, "tool_calls": [{k: v for k, v in tc.items() if k != "extra_content"} for tc in m["tool_calls"]]}
        out.append(m)
    return out


def storable(msgs: list[dict]) -> list[dict]:
    """The array as it is saved: inline image data (a tool showing an asset)
    is replaced by a note; image_refs stay paths."""
    out = []
    for m in msgs:
        if isinstance(m.get("content"), list):
            m = {**m, "content": [
                {"type": "text", "text": "[an image was shown here]"}
                if p.get("type") == "image_url" and str((p.get("image_url") or {}).get("url", "")).startswith("data:")
                else p
                for p in m["content"]]}
        out.append(m)
    return out


def trim(msgs: list[dict], limit: int) -> list[dict]:
    """The newest `limit` messages at most, starting on a user turn so no tool
    result is left without its call."""
    if len(msgs) <= limit:
        return msgs
    tail = msgs[-limit:]
    start = next((i for i, m in enumerate(tail) if m.get("role") == "user"), len(tail))
    return tail[start:]
