"""The curated shortlist, as the planner reads it.

Curation (brief/curate.py) chooses elements (each with why) and references
(each with what to borrow). The chat sets the shortlist around the planning
call (`using_curation`); `plan_cohorts_llm(curation=...)` passes it directly.
Without one the planner ranks the library itself, as before.
"""
from __future__ import annotations

import contextlib
import contextvars

from ..models import Asset

# {"elements": [{id, why}], "references": [{id, borrow}], "paint_in_scene": [str], "directions": [str]}
_CURATION: contextvars.ContextVar[dict | None] = contextvars.ContextVar("curation", default=None)

RECIPE_KEYS = ("format", "name", "device", "layout", "typography", "colour", "picture", "why")


@contextlib.contextmanager
def using_curation(curation: dict | None):
    """The shortlist for the plans made inside this block."""
    token = _CURATION.set(dict(curation) if curation else None)
    try:
        yield
    finally:
        _CURATION.reset(token)


def current_curation() -> dict | None:
    return _CURATION.get()


def element_entry(a: Asset) -> dict:
    """One placeable asset as the director sees it."""
    return {"id": a.id, "name": a.name, "kind": a.kind, "semantic": a.semantic, "tags": a.tags[:5],
            "colors": a.colors[:3], "colorway": a.colorway, "colorway_group": a.colorway_group, **asset_facts(a)}


def asset_facts(a: Asset) -> dict:
    """How the asset composites and looks (ingest/facts.py); only the known ones."""
    out = {"form": a.form, "bg_color": a.bg_color, "rendering": a.rendering, "outline": a.outline}
    out = {k: v for k, v in out.items() if v}
    if a.coverage is not None:
        out["coverage"] = a.coverage
    if a.brand_mark is not None:
        out["brand_mark"] = a.brand_mark
    return out


def element_pool(curation: dict, catalog: list[Asset]) -> list[dict]:
    """The shortlisted elements in full, each with the curator's why."""
    by_id = {a.id: a for a in catalog}
    out = []
    for e in curation.get("elements") or []:
        a = by_id.get(e.get("id"))
        if a is not None:
            out.append({**element_entry(a), "why": str(e.get("why") or "")})
    return out


def reference_pool(curation: dict, catalog: list[Asset]) -> list[dict]:
    """The shortlisted references as style cards with what to borrow."""
    by_id = {a.id: a for a in catalog}
    out = []
    for r in curation.get("references") or []:
        a = by_id.get(r.get("id"))
        if a is not None:
            out.append({"id": a.id, "name": a.name, "semantic": a.semantic, "colors": a.colors[:4],
                        "style_card": a.style_card or {}, "borrow": str(r.get("borrow") or "")})
    return out


def reference_recipes(curation: dict, catalog: list[Asset]) -> list[dict]:
    """Carded shortlisted references as recipes for the idea round."""
    out = []
    for r in reference_pool(curation, catalog):
        card = r["style_card"]
        if card.get("device"):
            out.append({**{k: card.get(k, "") for k in RECIPE_KEYS}, "id": f"lib_{r['id']}",
                        "library_reference": True, "borrow": r["borrow"]})
    return out


def extras(curation: dict | None) -> dict:
    """What the design and idea calls get besides the pools: scene objects to
    paint and the user's answers as direction."""
    if not curation:
        return {}
    out = {}
    paint = [str(p) for p in curation.get("paint_in_scene") or [] if str(p).strip()]
    if paint:
        out["paint_in_scene"] = paint
    directions = [str(d) for d in curation.get("directions") or [] if str(d).strip()]
    if directions:
        out["user_direction"] = directions
    return out
