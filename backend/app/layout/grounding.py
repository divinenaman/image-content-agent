"""Post-paint vision grounding for product spec callouts and pointer arrows.

When a brief includes placements with `style["anchor_target"]` (e.g. "heel air
cushion", "breathable mesh upper", "watch bezel"), we inspect the painted
product image with a vision model and snap each arrow's `to` endpoint to the
actual normalized (x, y) position of that part on the painted subject.
"""
from __future__ import annotations

import json
import logging

from .. import llm
from ..models import Brief, Placement

log = logging.getLogger("ica.grounding")

GROUND_SYSTEM = """You are locating exact product features on a painted product image so callout arrows point accurately.
Given the image and a list of feature descriptions (`target`), return the normalized (x, y) coordinates (0.0 to 1.0, where 0,0 is top-left and 1,1 is bottom-right) of the exact point on the product for each target.
Output ONLY JSON: {"anchors": [{"target": "<exact target string>", "x": 0.0..1.0, "y": 0.0..1.0}]}"""


def _clamp01(v: float) -> float:
    f = float(v)
    if f > 1.0:
        f = f / 1000.0 if f > 100.0 else f / 100.0
    return round(min(max(f, 0.03), 0.97), 4)


def _callout_targets(placements: list[Placement]) -> list[str]:
    seen: list[str] = []
    for p in placements or []:
        t = str((p.style or {}).get("anchor_target") or "").strip()
        if t and t not in seen:
            seen.append(t)
    return seen


def ground_callouts(bg_path: str, brief: Brief) -> list[str]:
    """Locate each `anchor_target` on `bg_path` and snap matching arrow `to` endpoints."""
    targets = _callout_targets(brief.placements)
    if not targets:
        return []
    parts = [
        {"type": "text", "text": "Locate these product features on the image:\n" + json.dumps(targets)},
        llm.img_part(bg_path),
    ]
    try:
        raw = llm.chat_vision(GROUND_SYSTEM, parts, json_mode=True, attempts=2)
        data = llm.parse_json_reply(raw)
    except Exception as e:  # noqa: BLE001 - grounding failure keeps planned coordinates
        log.warning("callout grounding skipped (%s)", str(e)[:80])
        return []

    coords: dict[str, list[float]] = {}
    for row in data.get("anchors") or []:
        if not isinstance(row, dict):
            continue
        t = str(row.get("target") or "").strip()
        if t and "x" in row and "y" in row:
            try:
                coords[t] = [_clamp01(row["x"]), _clamp01(row["y"])]
            except (TypeError, ValueError):
                continue

    notes: list[str] = []
    for p in brief.placements or []:
        if p.kind == "shape" and str((p.style or {}).get("shape") or "").lower() == "arrow":
            t = str((p.style or {}).get("anchor_target") or "").strip()
            if t in coords:
                p.style = {**(p.style or {}), "to": coords[t]}
                notes.append(f"grounded {p.role} -> {t} at {coords[t]}")
    return notes
