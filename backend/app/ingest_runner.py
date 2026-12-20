"""Background brand-kit ingest: one run per brand at a time, from allowed
folders only, with uploads saved safely (size cap, no silent overwrite)."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from . import config, flow

log = logging.getLogger("crux.ingest")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".svg")
_state: dict[str, dict] = {}
_lock = threading.Lock()


class IngestBusy(RuntimeError):
    """An ingest is already running for the brand."""


class BadRoot(ValueError):
    """The folder is outside the allowed roots, missing or too large."""


def state(brand_id: str) -> dict | None:
    return _state.get(brand_id)


def is_running(brand_id: str) -> bool:
    return bool((_state.get(brand_id) or {}).get("running"))


def check_root(root: str) -> Path:
    """The resolved folder, if it lies inside an allowed root and holds at most
    INGEST_MAX_FILES images; BadRoot otherwise."""
    p = Path(root).expanduser().resolve()
    allowed = [r.resolve() for r in config.ingest_roots()]
    if not any(p == r or p.is_relative_to(r) for r in allowed):
        raise BadRoot("root must be inside the brand kit, the uploads folder or the workspace")
    if not p.is_dir():
        raise BadRoot("root is not a folder")
    n = 0
    for f in p.rglob("*"):
        if f.suffix.lower() in IMAGE_EXTS:
            n += 1
            if n > config.INGEST_MAX_FILES:
                raise BadRoot(f"too many images under root (max {config.INGEST_MAX_FILES})")
    return p


def start(brand_id: str, root: str) -> None:
    """Mark the brand running and start the ingest thread (atomically: a second
    start while one runs raises IngestBusy)."""
    with _lock:
        if is_running(brand_id):
            raise IngestBusy("an ingest is already running for this brand")
        st = {"running": True, "root": root, "log": [], "result": None, "error": "", "started": time.time()}
        _state[brand_id] = st
    threading.Thread(target=_run, args=(brand_id, root, st), daemon=True).start()


def _run(brand_id: str, root: str, st: dict) -> None:
    def on_log(m):
        log.info("[%s] %s", brand_id, m)
        st["log"].append(str(m))

    log.info("[%s] ingest started from %s", brand_id, root)
    try:
        st["result"] = flow.ingest(brand_id, root, on_log=on_log)
        log.info("[%s] ingest finished", brand_id)
    except Exception as e:
        log.exception("[%s] ingest failed", brand_id)
        st["error"] = str(e)
    st["finished"] = time.time()
    st["running"] = False


def start_when_free(brand_id: str, root: str, wait_s: float | None = None, poll_s: float = 0.5) -> None:
    """Queue an ingest behind the running one, giving up after wait_s."""
    limit = config.INGEST_WAIT_S if wait_s is None else wait_s

    def chain():
        t0 = time.time()
        while time.time() - t0 < limit:
            try:
                start(brand_id, root)
                return
            except IngestBusy:
                time.sleep(poll_s)
        log.error("[%s] queued ingest of %s dropped: the running ingest did not finish in %.0fs",
                  brand_id, root, limit)

    try:
        start(brand_id, root)
    except IngestBusy:
        threading.Thread(target=chain, daemon=True).start()


def unique_name(dest: Path, name: str) -> Path:
    """dest/name, or dest/name-1.ext, -2 … when that file already exists."""
    p = dest / name
    stem, ext, i = p.stem, p.suffix, 1
    while p.exists():
        p = dest / f"{stem}-{i}{ext}"
        i += 1
    return p
