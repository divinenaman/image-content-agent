"""Ids that reach the filesystem (brand, job, draft, chat) are checked here."""
from __future__ import annotations

import re

from fastapi import HTTPException

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def is_valid_id(value: str) -> bool:
    return bool(ID_RE.match(value or ""))


def validate_id(value: str, name: str = "id") -> str:
    """The id itself, or 400 — path separators, dots and anything long are refused."""
    if not is_valid_id(value):
        raise HTTPException(400, f"invalid {name}")
    return value


def validate_optional_id(value: str, name: str = "id") -> str:
    """Empty means 'use the default'; anything else must be a valid id."""
    return validate_id(value, name) if value else value


# asset ids are longer than other ids (folder + file stem + extraction suffix)
ASSET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def is_asset_id(value: str) -> bool:
    return bool(ASSET_ID_RE.match(value or ""))


def validate_asset_id(value: str) -> str:
    """The asset id itself, or 400."""
    if not is_asset_id(value):
        raise HTTPException(400, "invalid asset_id")
    return value
