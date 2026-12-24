"""Qwen image backend (IMAGE_BACKEND=qwen): a local bridge with OpenAI-style
image endpoints (POST /images/generations, multipart POST /images/edits).

The bridge draws one image at a time and an image takes minutes, so the
timeout covers the queue as well as the draw. It picks the nearest aspect
ratio from ``size``; the answer is resized to the exact size asked for. It has
no masks: an edit sends the source as the reference and the prompt alone
says what to change. Qwen stamps its mark in the bottom-right corner, so the
bottom strip (QWEN_WATERMARK_CROP of the height) is cut before the resize.
"""
from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image

from . import config
from .openai_image import _fit

KEY_FILE = Path.home() / ".qwen-bridge" / "api-key"


def api_key() -> str:
    if config.QWEN_IMAGE_KEY:
        return config.QWEN_IMAGE_KEY
    if KEY_FILE.exists():
        key = KEY_FILE.read_text().strip()
        if key:
            return key
    raise RuntimeError(f"IMAGE_BACKEND=qwen needs QWEN_IMAGE_KEY or a key in {KEY_FILE}")


def _headers() -> dict:
    return {"Authorization": f"Bearer {api_key()}"}


def _image_of(resp) -> bytes:
    if resp.status_code != 200:
        raise RuntimeError(f"qwen bridge {resp.status_code}: {resp.text[:300]}")
    data = (resp.json() or {}).get("data") or []
    b64 = data[0].get("b64_json") if data else None
    if not b64:
        raise RuntimeError("qwen bridge answer carried no image")
    return base64.b64decode(b64)


def unmark(raw: bytes) -> bytes:
    """Cut the bottom strip that carries the mark; the sides lose the same
    share (half each) so the aspect ratio holds and nothing stretches."""
    share = config.QWEN_WATERMARK_CROP
    if share <= 0:
        return raw
    im = Image.open(BytesIO(raw))
    w, h = im.size
    dw = round(w * share / 2)
    im = im.crop((dw, 0, w - dw, h - round(h * share)))
    out = BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def generate(prompt: str, size: str = "1024x1024") -> bytes:
    resp = httpx.post(
        f"{config.QWEN_IMAGE_BASE}/images/generations",
        headers=_headers(),
        json={"prompt": prompt, "size": size, "response_format": "b64_json"},
        timeout=config.QWEN_IMAGE_TIMEOUT_S,
    )
    return _fit(unmark(_image_of(resp)), size)


def edit(prompt: str, src: str | Path, size: str = "1024x1024") -> bytes:
    src = Path(src)
    resp = httpx.post(
        f"{config.QWEN_IMAGE_BASE}/images/edits",
        headers=_headers(),
        data={"prompt": prompt, "size": size, "response_format": "b64_json"},
        files=[("image", (src.name, src.read_bytes(), "image/png"))],
        timeout=config.QWEN_IMAGE_TIMEOUT_S,
    )
    return _fit(unmark(_image_of(resp)), size)
