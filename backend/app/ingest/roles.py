"""The user's element/reference choice, kept through every ingest.

A chat upload saved to the library carries the user's choice in a small
sidecar file in its upload folder (`ROLES_FILE`); the ingest applies it to
the uploaded files (not to pieces extracted from them) and locks it
(`role_lock = "user"`). Re-ingest never overrides a locked class, and keeps a
reference's style card so it is not read again.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from ..models import Asset

log = logging.getLogger("crux.ingest")

ROLES_FILE = ".crux_roles.json"
CLASSES = ("element", "reference")


def write_forced(folder: Path, cls: str) -> None:
    """Record the user's class for every file uploaded into `folder`."""
    if cls not in CLASSES:
        raise ValueError(f"unknown class {cls!r}")
    (Path(folder) / ROLES_FILE).write_text(json.dumps({"cls": cls}))


def read_forced(folder: Path) -> str:
    """The forced class for this upload folder; "" when none (or unreadable)."""
    p = Path(folder) / ROLES_FILE
    if not p.is_file():
        return ""
    try:
        cls = json.loads(p.read_text()).get("cls")
    except (OSError, ValueError, AttributeError) as e:
        log.warning("[ingest] ignoring unreadable %s (%s)", p.name, str(e)[:80])
        return ""
    return cls if cls in CLASSES else ""


def is_extracted(a: Asset) -> bool:
    return (a.usage or "").lower().startswith("extracted") or "__e" in a.id


def apply_forced(assets: list[Asset], cls: str) -> None:
    """Lock the user's class on the uploaded files themselves."""
    if cls not in CLASSES:
        return
    for a in assets:
        if not is_extracted(a):
            a.cls, a.role_lock = cls, "user"


def keep_user_roles(assets: list[Asset], existing: list[Asset]) -> None:
    """Re-ingested assets keep a user-locked class, and a reference keeps its card."""
    prev = {a.id: a for a in existing}
    for a in assets:
        old = prev.get(a.id)
        if old is None:
            continue
        if old.role_lock == "user" and a.role_lock != "user":
            a.cls, a.role_lock = old.cls, "user"
        if not a.style_card and old.style_card and a.cls == old.cls == "reference":
            a.style_card = old.style_card
