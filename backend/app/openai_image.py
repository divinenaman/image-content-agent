"""OpenAI GPT image backend (IMAGE_BACKEND=openai), direct or through the Batch API.

OPENAI_IMAGE_MODE picks how a draw reaches OpenAI:

- ``direct``: one synchronous Images API call per draw (seconds).
- ``batch``: draws that arrive within OPENAI_BATCH_WINDOW_S of each other (the
  variants of one job run in parallel threads) are sent as ONE Batch API job,
  per endpoint. Batch pricing is about half, but OpenAI may take up to its 24 h
  completion window, and every caller waits until its result is in.

GPT image models draw at three sizes only (square, 3:2 landscape, 2:3
portrait); the answer is resized to the exact size the pipeline asked for.
The pipeline's edit mask uses alpha 255 = keep, alpha 0 = editable, which is
OpenAI's mask convention as well, so the mask is sent as-is.
"""
from __future__ import annotations

import base64
import json
import logging
import threading
import time
import uuid
from concurrent.futures import Future
from io import BytesIO
from pathlib import Path

from openai import OpenAI
from PIL import Image

from . import config

log = logging.getLogger(__name__)

MAX_PROMPT = 32000
DIRECT_TIMEOUT_S = 240.0
_MODES = ("direct", "batch")
_DONE = ("completed", "failed", "expired", "cancelled")
_REF_LINE = (
    "The first input image is the layout reference: keep its composition and the "
    "positions of everything in it."
)


def _client() -> OpenAI:
    if not config.OPENAI_IMAGE_KEY:
        raise RuntimeError("IMAGE_BACKEND=openai needs OPENAI_IMAGE_KEY")
    return OpenAI(
        api_key=config.OPENAI_IMAGE_KEY,
        base_url=config.OPENAI_IMAGE_BASE or None,
        timeout=DIRECT_TIMEOUT_S,
        max_retries=2,
    )


def _mode() -> str:
    mode = config.OPENAI_IMAGE_MODE
    if mode not in _MODES:
        raise RuntimeError(f"OPENAI_IMAGE_MODE must be one of {_MODES}, got {mode!r}")
    return mode


def parse_size(size: str) -> tuple[int, int]:
    try:
        w, h = (int(v) for v in size.lower().split("x"))
    except ValueError:
        w, h = 1024, 1024
    return w, h


def api_size(size: str) -> str:
    """Nearest size a GPT image model draws at, by aspect ratio."""
    w, h = parse_size(size)
    if w > h * 1.1:
        return "1536x1024"
    if h > w * 1.1:
        return "1024x1536"
    return "1024x1024"


def _fit(raw: bytes, size: str) -> bytes:
    w, h = parse_size(size)
    im = Image.open(BytesIO(raw))
    if im.size != (w, h):
        im = im.resize((w, h), Image.LANCZOS)
    out = BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def _mask_png(mask_path: Path, src: Path) -> bytes:
    """Mask at the source's size (OpenAI rejects a size mismatch)."""
    size = Image.open(src).size
    mask = Image.open(mask_path).convert("RGBA").resize(size)
    out = BytesIO()
    mask.save(out, format="PNG")
    return out.getvalue()


def _holes(im: Image.Image) -> Image.Image | None:
    """The alpha channel when the image has see-through pixels, else None."""
    if im.mode not in ("RGBA", "LA", "PA") and "transparency" not in im.info:
        return None
    alpha = im.convert("RGBA").getchannel("A")
    return alpha if alpha.getextrema()[0] < 255 else None


def _png(path: Path) -> bytes:
    """Any raster reference as PNG bytes (the API sniffs the declared type).

    See-through pixels are flattened onto white: a layout wireframe stores
    black under its transparent holes, and the model paints that black back
    as a dark smudge instead of reading it as empty space."""
    im = Image.open(path)
    alpha = _holes(im)
    if alpha is not None:
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im.convert("RGB"), mask=alpha)
        im = flat
    out = BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def _data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def _params(prompt: str, size: str, quality: str | None, background: str | None) -> dict:
    p = {
        "model": config.OPENAI_IMAGE_MODEL,
        "prompt": prompt[:MAX_PROMPT],
        "size": api_size(size),
        "quality": quality or config.IMAGE_QUALITY,
        "n": 1,
    }
    if background:
        p["background"] = background
    return p


def _b64_of(body: dict) -> bytes:
    data = body.get("data") or []
    b64 = data[0].get("b64_json") if data else None
    if not b64:
        raise RuntimeError("openai image answer carried no image")
    return base64.b64decode(b64)


# ── batch mode ──────────────────────────────────────────────────────────────


class _Batcher:
    """Collects concurrent draws per endpoint into one Batch API job."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queues: dict[str, list[tuple[str, dict, Future]]] = {}

    def submit(self, endpoint: str, body: dict) -> bytes:
        fut: Future = Future()
        with self._lock:
            queue = self._queues.setdefault(endpoint, [])
            queue.append((f"draw-{uuid.uuid4().hex}", body, fut))
            if len(queue) == 1:
                timer = threading.Timer(config.OPENAI_BATCH_WINDOW_S, self._flush, args=(endpoint,))
                timer.daemon = True
                timer.start()
        return fut.result()

    def _flush(self, endpoint: str) -> None:
        with self._lock:
            items = self._queues.pop(endpoint, [])
        if not items:
            return
        try:
            results = _run_batch(endpoint, [(cid, body) for cid, body, _ in items])
        except Exception as e:  # the whole job failed: every waiting draw fails with it
            log.error("openai batch on %s failed: %s", endpoint, e)
            for _, _, fut in items:
                fut.set_exception(e)
            return
        for cid, _, fut in items:
            res = results.get(cid)
            if isinstance(res, bytes):
                fut.set_result(res)
            else:
                fut.set_exception(RuntimeError(f"openai batch draw failed: {res or 'no result line'}"))


def _run_batch(endpoint: str, requests: list[tuple[str, dict]]) -> dict[str, bytes | str]:
    """Upload, start, wait for and read one batch. custom_id -> image bytes | error text."""
    client = _client()
    jsonl = "\n".join(
        json.dumps({"custom_id": cid, "method": "POST", "url": endpoint, "body": body})
        for cid, body in requests
    ).encode()
    upload = client.files.create(file=("images.jsonl", jsonl), purpose="batch")
    batch = client.batches.create(input_file_id=upload.id, endpoint=endpoint, completion_window="24h")
    log.info("openai batch %s started: %d draws on %s", batch.id, len(requests), endpoint)
    deadline = time.monotonic() + config.OPENAI_BATCH_TIMEOUT_S
    while batch.status not in _DONE:
        if time.monotonic() > deadline:
            client.batches.cancel(batch.id)
            raise RuntimeError(f"openai batch {batch.id} not done after {config.OPENAI_BATCH_TIMEOUT_S:.0f} s; cancelled")
        time.sleep(config.OPENAI_BATCH_POLL_S)
        prev = batch.status
        batch = client.batches.retrieve(batch.id)
        if batch.status != prev:
            log.info("openai batch %s: %s -> %s", batch.id, prev, batch.status)
    log.info("openai batch %s ended: %s", batch.id, batch.status)
    results: dict[str, bytes | str] = {}
    for file_id in (batch.output_file_id, batch.error_file_id):
        if file_id:
            results.update(_read_results(client, file_id))
    if not results and batch.status != "completed":
        raise RuntimeError(f"openai batch {batch.id} {batch.status}: {getattr(batch, 'errors', None)}")
    return results


def _read_results(client: OpenAI, file_id: str) -> dict[str, bytes | str]:
    out: dict[str, bytes | str] = {}
    for line in client.files.content(file_id).content.decode().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        cid = row.get("custom_id", "")
        resp = row.get("response") or {}
        if row.get("error") or resp.get("status_code") != 200:
            out[cid] = str(row.get("error") or (resp.get("body") or {}).get("error") or resp)[:300]
            continue
        try:
            out[cid] = _b64_of(resp.get("body") or {})
        except (RuntimeError, ValueError) as e:
            out[cid] = str(e)
    return out


_batcher = _Batcher()


# ── public API ──────────────────────────────────────────────────────────────


def generate(
    prompt: str,
    size: str = "1024x1024",
    refs: list[str | Path] | None = None,
    quality: str | None = None,
    background: str | None = None,
) -> bytes:
    """Text-to-image; with references it is an edit whose first image is the layout."""
    if refs:
        return _edit(f"{prompt}\n{_REF_LINE}", [Path(r) for r in refs], size, None, quality, background)
    params = _params(prompt, size, quality, background)
    if _mode() == "batch":
        return _fit(_batcher.submit("/v1/images/generations", params), size)
    resp = _client().images.generate(**params)
    return _fit(_b64_of(resp.model_dump()), size)


def edit(
    prompt: str,
    src: str | Path,
    size: str = "1024x1024",
    mask_path: str | Path | None = None,
    quality: str | None = None,
    background: str | None = None,
) -> bytes:
    mask = Path(mask_path) if mask_path and Path(mask_path).exists() else None
    return _edit(prompt, [Path(src)], size, mask, quality, background)


def _edit(
    prompt: str,
    images: list[Path],
    size: str,
    mask: Path | None,
    quality: str | None,
    background: str | None,
) -> bytes:
    params = _params(prompt, size, quality, background)
    mask_png = _mask_png(mask, images[0]) if mask else None
    if _mode() == "batch":
        body = {**params, "images": [{"image_url": _data_url(_png(p))} for p in images]}
        if mask_png:
            body["mask"] = {"image_url": _data_url(mask_png)}
        return _fit(_batcher.submit("/v1/images/edits", body), size)
    files = [(f"{p.stem}.png", _png(p), "image/png") for p in images]
    extra = {"mask": ("mask.png", mask_png, "image/png")} if mask_png else {}
    resp = _client().images.edit(image=files, **params, **extra)
    return _fit(_b64_of(resp.model_dump()), size)
