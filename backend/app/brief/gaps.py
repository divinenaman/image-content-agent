"""Gaps: what a design needs that the curated shortlist lacks, resolved in order.

1. found: the library holds it after all (a poorly named asset): it joins the shortlist;
2. paint: it is not a brand asset (a scene object, a seasonal motif): the painter paints it;
3. ask: only the real thing will do (a product, a person, a partner logo): the user is asked.
"""
from __future__ import annotations

import logging

from .. import store
from ..models import Asset
from .fastplan import _tokens

log = logging.getLogger("crux.plan")

FOUND, PAINT, ASK = "found", "paint", "ask"


def _min_hits(n_words: int) -> int:
    """One shared word is not a find unless the need is one word."""
    return min(n_words, max(2, (n_words + 1) // 2))


def search_library(brand_id: str, need: str, exclude: set[str]) -> Asset | None:
    """The placeable library asset that best matches the need's words, or None."""
    pool = [a for a in store.query_assets(brand_id) if a.cls == "element" and a.kind != "doc" and a.id not in exclude]
    phrase = {a.id for a in store.query_assets(brand_id, q=need.strip())} if need.strip() else set()
    want = _tokens(need)
    best, best_hits = None, 0
    for a in pool:
        hits = len(want & _tokens(" ".join([a.name, a.semantic, *a.tags])))
        if a.id in phrase:
            hits = max(hits, len(want))
        if hits > best_hits:
            best, best_hits = a, hits
    return best if want and best_hits >= _min_hits(len(want)) else None


def route_gaps(brand_id: str, gaps: list[dict], shortlist: dict) -> tuple[list[dict], dict]:
    """(each gap with its resolution, the shortlist with found assets added);
    the given shortlist is not changed."""
    elements = list(shortlist.get("elements") or [])
    taken = {e["id"] for e in elements}
    routed = []
    for g in gaps:
        need, note = g["need"], g.get("note", "")
        hit = search_library(brand_id, need, taken)
        if hit is not None:
            taken.add(hit.id)
            elements.append({"id": hit.id, "name": hit.name, "why": f"fills the gap: {need}"[:200], "png": hit.png})
            routed.append({"need": need, "resolution": FOUND, "asset_id": hit.id, "note": f"found in the library: {hit.name}"})
        elif not g.get("must_be_real"):
            routed.append({"need": need, "resolution": PAINT, "note": note or "painted into the scene"})
        else:
            routed.append({"need": need, "resolution": ASK, "note": note or "only the real thing will do"})
    log.info("[curate] gaps: %s", [(r["need"], r["resolution"]) for r in routed])
    return routed, {**shortlist, "elements": elements}


def paint_list(routed: list[dict]) -> list[str]:
    """The needs the painter paints into the scene."""
    return [g["need"] for g in routed if g["resolution"] == PAINT]
