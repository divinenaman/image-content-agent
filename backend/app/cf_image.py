"""Cloudflare Workers AI FLUX.2 [klein] image backend (free tier).

FLUX.2 takes a multipart body: ``prompt``, ``width``, ``height`` and up to four
``input_image_N`` references. This pipeline sends at most ONE reference: the
layout wireframe for background fills, or the source image for edits. FLUX.2
has no inpainting mask, so a masked edit is drawn whole and the original is
pasted back outside the editable window in code.

Several free accounts (10k neurons/day each, reset 00:00 UTC) rotate, each
call starting at the next account: an account out of its allocation for a model
rests (for that model) until the next UTC day and the call moves on. When every
account is spent on the configured model the cheaper FALLBACK_MODELS are tried;
when all are spent the call fails at once with a clear error (no flat canvas is
passed off as a painting).
"""
from __future__ import annotations

import base64
import itertools
import logging
import threading
import time
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image, ImageFilter

from . import config

API = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}"
TIMEOUT = 120.0  # a draw takes 5-30 s; a hung request must not stall a job
MAX_PROMPT = 6000
_ROTATE = (401, 403, 429)
_QUOTA_CODE = 4006  # "daily free allocation used"
_FLAGGED_CODE = 3030  # safety filter: another account would refuse it too
_REF_LINE = (
    "Input image 0 is the layout reference: keep its composition and the positions "
    "of everything in it."
)
# tried in order after config.CF_IMAGE_MODEL (smaller = fewer neurons per draw)
FALLBACK_MODELS = ("@cf/black-forest-labs/flux-2-klein-4b",)
_rested: dict[tuple[str, str], str] = {}  # (account, model) -> UTC day it ran out
_counter = itertools.count()
_counter_lock = threading.Lock()
log = logging.getLogger("crux.cf_image")


class QuotaExhausted(RuntimeError):
    """Every account has used its daily free allocation on every model."""


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _turn() -> int:
    """A rising number per call: calls start at different accounts (round robin)."""
    with _counter_lock:
        return next(_counter)


def _models() -> list[str]:
    return list(dict.fromkeys([config.CF_IMAGE_MODEL, *FALLBACK_MODELS]))


def _accounts(model: str, start: int = 0) -> list[tuple[str, str]]:
    """Accounts with allocation left today for this model, from `start` on."""
    creds = list(config.CLOUDFLARE_CREDENTIALS)
    if creds:
        k = start % len(creds)
        creds = creds[k:] + creds[:k]
    return [(t, a) for t, a in creds if _rested.get((a, model)) != _today()]


def _snap16(v: int) -> int:
    return max(256, min(1920, round(v / 16) * 16))


def parse_size(size: str) -> tuple[int, int]:
    try:
        w, h = (int(v) for v in size.lower().split("x"))
    except ValueError:
        w, h = 1024, 1024
    return w, h


def _error(resp) -> tuple[int, str]:
    try:
        err = (resp.json().get("errors") or [{}])[0]
        return int(err.get("code") or 0), str(err.get("message") or "")[:300]
    except (ValueError, AttributeError, TypeError):
        return 0, str(getattr(resp, "text", ""))[:300]


def _image_of(resp) -> bytes:
    if "json" in resp.headers.get("content-type", ""):
        img = (resp.json().get("result") or {}).get("image") or ""
        if not img:
            raise RuntimeError("cloudflare answer carried no image")
        return base64.b64decode(img)
    return resp.content


def _post(model: str, token: str, account: str, data: dict, files: dict):
    url = API.format(account=account, model=model)
    return httpx.post(url, headers={"Authorization": f"Bearer {token}"}, data=data, files=files, timeout=TIMEOUT)


def _draw_on(model: str, start: int, data: dict, files: dict) -> tuple[bytes | None, str]:
    """One model on every live account, two passes. (image, '') or (None, last error)."""
    last = ""
    for attempt in range(2):
        accounts = _accounts(model, start)
        if not accounts:
            return None, last or "daily free allocation used on every account"
        transient = False
        for token, account in accounts:
            try:
                r = _post(model, token, account, data, files)
            except httpx.HTTPError as e:
                last, transient = f"request failed: {e}", True
                continue
            if r.status_code == 200:
                return _image_of(r), ""
            code, msg = _error(r)
            last = f"HTTP {r.status_code} code {code}: {msg}"
            if code == _FLAGGED_CODE or "flagged" in msg:
                raise RuntimeError(f"cloudflare image flagged by the safety filter: {msg}")
            if code == _QUOTA_CODE or "allocation" in msg.lower():
                _rested[(account, model)] = _today()
                log.warning("cloudflare account %s spent on %s for today", account[-6:], model)
                continue
            if r.status_code in _ROTATE or r.status_code >= 500:
                transient = True
                continue
            raise RuntimeError(f"cloudflare image {last}")
        if attempt == 0 and transient:
            time.sleep(2)
    return None, last


def _draw(prompt: str, size: str, ref: Path | None) -> bytes:
    if not config.CLOUDFLARE_CREDENTIALS:
        raise RuntimeError("no Cloudflare account configured (CLOUDFLARE_API_TOKEN / CLOUDFLARE_ACCOUNT_ID)")
    w, h = parse_size(size)
    data = {"prompt": prompt[:MAX_PROMPT], "width": str(_snap16(w)), "height": str(_snap16(h))}
    files = {"input_image_0": ("ref.png", ref.read_bytes(), "image/png")} if ref else {}
    start, errors = _turn(), []
    for model in _models():
        img, last = _draw_on(model, start, data, files)
        if img is not None:
            return img
        errors.append(f"{model.rsplit('/', 1)[-1]}: {last}")
        log.warning("cloudflare image %s failed (%s); trying the next model", model, last[:120])
    if all(not _accounts(m) for m in _models()):
        raise QuotaExhausted(
            "cloudflare image: every account has used its daily free allocation on every model "
            "(resets 00:00 UTC)")
    raise RuntimeError(f"cloudflare image failed on every account and model: {'; '.join(errors)}")


def _fit(raw: bytes, size: str) -> bytes:
    """Exact requested pixels (snapping to 16 can shift a side by a few px)."""
    w, h = parse_size(size)
    im = Image.open(BytesIO(raw))
    if im.size != (w, h):
        im = im.convert("RGB").resize((w, h), Image.LANCZOS)
    out = BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def generate(prompt: str, size: str = "1024x1024", ref: str | Path | None = None) -> bytes:
    ref_path = Path(ref) if ref else None
    if ref_path:  # first: the prompt is cut from the end at MAX_PROMPT
        prompt = f"{_REF_LINE}\n{prompt}"
    return _fit(_draw(prompt, size, ref_path), size)


def _keep_outside(src: Path, edited: bytes, mask_path: Path) -> bytes:
    """Mask alpha 255 = keep the original; elsewhere take the edit (2 px feather)."""
    orig = Image.open(src).convert("RGBA")
    edt = Image.open(BytesIO(edited)).convert("RGBA").resize(orig.size)
    keep = Image.open(mask_path).convert("RGBA").resize(orig.size).split()[3].filter(ImageFilter.GaussianBlur(2))
    out = BytesIO()
    Image.composite(orig, edt, keep).convert("RGB").save(out, format="PNG")
    return out.getvalue()


def edit(prompt: str, src: str | Path, size: str = "1024x1024", mask_path: str | Path | None = None) -> bytes:
    src = Path(src)
    raw = generate(prompt, size=size, ref=src)
    if mask_path and Path(mask_path).exists():
        return _keep_outside(src, raw, Path(mask_path))
    return raw
