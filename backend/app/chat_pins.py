"""Pins: library items (or chat-only uploads) the user wants in this chat's designs.

The chat's context carries `pins` = [{id, name, cls, png}]; a chat-only upload
adds {id, path, name, kind: "upload"} too. Curation always puts pinned items
in the shortlist. A chat-only upload is an asset with `chat_id` set: designs
can place it, but the library never lists it.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from pathlib import Path

from . import chat, store
from .ingest.roles import is_extracted
from .models import Asset

log = logging.getLogger("crux.chat")

MAX_PINS = 12


class PinError(LookupError):
    """No such asset in this chat's library."""


def entry(a: Asset) -> dict:
    return {"id": a.id, "name": a.name, "cls": a.cls, "png": a.png}


def pins_of(chat_doc: dict) -> list[dict]:
    return list((chat_doc.get("context") or {}).get("pins") or [])


def _add(brand_id: str, chat_id: str, entries: list[dict]) -> list[dict]:
    out: list[dict] = []

    def apply(doc):
        ctx = doc.setdefault("context", {})
        pins = [p for p in ctx.get("pins", []) if p.get("id") not in {e["id"] for e in entries}]
        ctx["pins"] = (pins + entries)[-MAX_PINS:]
        out.extend(ctx["pins"])

    chat._update(brand_id, chat_id, apply)
    return out


def pin(brand_id: str, chat_id: str, asset_id: str) -> list[dict]:
    """Pin one library asset (or this chat's own upload); PinError when unknown."""
    a = next((a for a in store.library(store.load_catalog(brand_id), chat_id) if a.id == asset_id), None)
    if a is None:
        raise PinError(asset_id)
    return _add(brand_id, chat_id, [entry(a)])


def unpin(brand_id: str, chat_id: str, asset_id: str) -> list[dict]:
    out: list[dict] = []

    def apply(doc):
        ctx = doc.setdefault("context", {})
        ctx["pins"] = [p for p in ctx.get("pins", []) if p.get("id") != asset_id]
        out.extend(ctx["pins"])

    chat._update(brand_id, chat_id, apply)
    return out


def uploads_dir(brand_id: str, chat_id: str) -> Path:
    """Where the chat's own (unsaved) asset uploads live."""
    return chat._dir(brand_id) / "uploads" / chat._path(brand_id, chat_id).stem


def save_chat_upload(brand_id: str, chat_id: str, files: list[tuple[str, str, bytes]]) -> list[dict]:
    """Checked images (name, ext, bytes) kept with the chat as placeable assets
    under fresh ids, and pinned; returns the new pins."""
    folder = uploads_dir(brand_id, chat_id)
    folder.mkdir(parents=True, exist_ok=True)
    assets, entries = [], []
    for name, ext, data in files:
        aid = f"chat_{uuid.uuid4().hex[:12]}"
        path = folder / f"{aid}{ext}"
        path.write_bytes(data)
        assets.append(Asset(id=aid, name=name, kind="single", png=str(path), source=str(path), brand_id=brand_id,
                            cls="element", role_lock="user", chat_id=chat_id, usage="Uploaded in chat for this chat's designs."))
        entries.append({"id": aid, "path": str(path), "name": name, "kind": "upload", "cls": "element", "png": str(path)})
    store.upsert_assets(brand_id, assets)
    _add(brand_id, chat_id, entries)
    chat.post(brand_id, chat_id, "user", f"Asset{'s' if len(entries) > 1 else ''} for this chat: "
              + ", ".join(e["name"] for e in entries)[:200], [{"path": e["path"], "caption": e["name"]} for e in entries])
    return entries


def pin_ingested(brand_id: str, chat_id: str, folder: Path) -> list[dict]:
    """Pin the uploaded files (not pieces extracted from them) ingested from `folder`."""
    root = Path(folder).resolve()
    hits = []
    for a in store.load_catalog(brand_id):
        try:
            inside = bool(a.source) and Path(a.source).resolve().is_relative_to(root)
        except (OSError, ValueError):
            inside = False
        if inside and not is_extracted(a):
            hits.append(entry(a))
    return _add(brand_id, chat_id, hits) if hits else []


def _wait_ingest(brand_id: str, folder: Path, state_of, limit_s: float) -> bool:
    """True once the ingest of `folder` has finished without an error."""
    t0 = time.time()
    while time.time() - t0 < limit_s:
        st = state_of() or {}
        if st.get("root") == str(folder) and not st.get("running"):
            return not st.get("error")
        time.sleep(max(chat.POLL_S, 0.05))
    log.warning("[%s] gave up waiting for the ingest of %s", brand_id, folder.name)
    return False


def pin_after_ingest(brand_id: str, chat_id: str, folder: Path, state_of, on_done=None) -> None:
    """In the background: when the upload is ingested, pin its files, then on_done()."""

    def run():
        if _wait_ingest(brand_id, folder, state_of, chat.WATCH_LIMIT_S):
            pinned = pin_ingested(brand_id, chat_id, folder)
            log.info("[%s] pinned %d saved uploads", chat_id, len(pinned))
        if on_done is not None:
            on_done()

    threading.Thread(target=run, daemon=True).start()
