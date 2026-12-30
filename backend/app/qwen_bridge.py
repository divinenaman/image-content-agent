"""Qwen through a local bridge with OpenAI-style endpoints. Everything about
the bridge lives here, so dropping it means deleting this file and the few
``qwen`` hooks in llm.py and config.py.

- Images (IMAGE_BACKEND=qwen): POST /images/generations, or multipart POST
  /images/edits with 1 to 3 reference files, used in the order sent.
  QWEN_BRIDGE_IMAGE_MODEL picks the painter the bridge drives: "qwen"
  (default) or "flux" (FLUX on BFL's Image Studio).
- Text and vision (LLM_TEXT_BACKEND=qwen, or "qwen" in LLM_FALLBACKS):
  POST /chat/completions with up to 3 images as base64 data URLs.

The bridge answers one request at a time and an image takes minutes, so the
timeout covers the queue as well as the work. It picks the nearest aspect
ratio from ``size``; images are resized to the exact size asked for. It has
no masks (an edit sends the source as the reference and the prompt says what
to change) and no JSON mode (the prompt asks for JSON). Qwen stamps its mark
in the bottom-right corner, so the bottom strip of a Qwen image
(QWEN_WATERMARK_CROP of the height) is cut before the resize.

Settings: QWEN_BRIDGE_BASE, QWEN_BRIDGE_IMAGE_MODEL, QWEN_BRIDGE_KEY (falls back to
~/.qwen-bridge/api-key), QWEN_BRIDGE_TIMEOUT_S, QWEN_WATERMARK_CROP.
"""
from __future__ import annotations

import base64
import os
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image

from .openai_image import _fit

BASE = os.getenv("QWEN_BRIDGE_BASE", "http://127.0.0.1:8787/v1").rstrip("/")
KEY = os.getenv("QWEN_BRIDGE_KEY", "")
KEY_FILE = Path.home() / ".qwen-bridge" / "api-key"
IMAGE_MODEL = os.getenv("QWEN_BRIDGE_IMAGE_MODEL", "qwen").strip().lower()
TIMEOUT_S = float(os.getenv("QWEN_BRIDGE_TIMEOUT_S", "1800"))
# share of the height cut from the bottom to drop Qwen's mark (0 keeps it)
WATERMARK_CROP = float(os.getenv("QWEN_WATERMARK_CROP", "0.08"))
MAX_IMAGES = 3  # per edit and per chat message
_JSON_ASK = "Answer with one JSON object only, no prose and no code fences."


def _key_from_file() -> str:
    return KEY_FILE.read_text().strip() if KEY_FILE.exists() else ""


def available() -> bool:
    return bool(KEY or _key_from_file())


def api_key() -> str:
    key = KEY or _key_from_file()
    if not key:
        raise RuntimeError(f"the qwen bridge needs QWEN_BRIDGE_KEY or a key in {KEY_FILE}")
    return key


def _headers() -> dict:
    return {"Authorization": f"Bearer {api_key()}"}


def _ok(resp) -> dict:
    if resp.status_code != 200:
        raise RuntimeError(f"qwen bridge {resp.status_code}: {resp.text[:300]}")
    return resp.json() or {}


# ── images ──

def _image_of(resp) -> bytes:
    data = _ok(resp).get("data") or []
    b64 = data[0].get("b64_json") if data else None
    if not b64:
        raise RuntimeError("qwen bridge answer carried no image")
    return base64.b64decode(b64)


def unmark(raw: bytes) -> bytes:
    """Cut the bottom strip that carries Qwen's mark; the sides lose the same
    share (half each) so the aspect ratio holds and nothing stretches. Other
    models' images are kept whole."""
    if WATERMARK_CROP <= 0 or IMAGE_MODEL != "qwen":
        return raw
    im = Image.open(BytesIO(raw))
    w, h = im.size
    dw = round(w * WATERMARK_CROP / 2)
    im = im.crop((dw, 0, w - dw, h - round(h * WATERMARK_CROP)))
    out = BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def _edit_call(prompt: str, images: list[Path], size: str) -> bytes:
    files = [("image", (p.name, p.read_bytes(), "image/png")) for p in images[:MAX_IMAGES]]
    resp = httpx.post(
        f"{BASE}/images/edits",
        headers=_headers(),
        data={"prompt": prompt, "size": size, "model": IMAGE_MODEL, "response_format": "b64_json"},
        files=files,
        timeout=TIMEOUT_S,
    )
    return _fit(unmark(_image_of(resp)), size)


def generate(prompt: str, size: str = "1024x1024", refs: list[str | Path] | None = None) -> bytes:
    """A new image; with references (at most 3 are sent) it goes through the
    edit endpoint so the model sees them."""
    if refs:
        return _edit_call(prompt, [Path(r) for r in refs], size)
    resp = httpx.post(
        f"{BASE}/images/generations",
        headers=_headers(),
        json={"prompt": prompt, "size": size, "model": IMAGE_MODEL, "response_format": "b64_json"},
        timeout=TIMEOUT_S,
    )
    return _fit(unmark(_image_of(resp)), size)


def edit(prompt: str, src: str | Path, size: str = "1024x1024") -> bytes:
    return _edit_call(prompt, [Path(src)], size)


# ── text and vision ──

def _parts(user) -> list[dict]:
    """OpenAI content parts the bridge takes: text, and images as data URLs."""
    if isinstance(user, str):
        return [{"type": "text", "text": user}]
    out: list[dict] = []
    for p in user:
        if not isinstance(p, dict):
            out.append({"type": "text", "text": str(p)})
        elif p.get("type") == "text":
            if p.get("text"):
                out.append({"type": "text", "text": p["text"]})
        elif p.get("type") == "image_url":
            url = (p.get("image_url") or {}).get("url", "")
            if not url.startswith("data:"):
                raise RuntimeError("the qwen bridge takes images as base64 data URLs only")
            out.append({"type": "image_url", "image_url": {"url": url}})
    images = sum(1 for p in out if p["type"] == "image_url")
    if images > MAX_IMAGES:
        raise RuntimeError(f"the qwen bridge takes at most {MAX_IMAGES} images per message, got {images}")
    return out


def ask(system: str, user, json_mode: bool = False) -> str:
    """One text or vision question; raises when the bridge cannot answer."""
    parts = _parts(user)
    if json_mode:
        parts.append({"type": "text", "text": _JSON_ASK})
    content = parts[0]["text"] if len(parts) == 1 and parts[0]["type"] == "text" else parts
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]
    resp = httpx.post(f"{BASE}/chat/completions", headers=_headers(), json={"messages": msgs}, timeout=TIMEOUT_S)
    choices = _ok(resp).get("choices") or []
    text = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
    if not text.strip():
        raise RuntimeError("qwen bridge gave an empty answer")
    return text
