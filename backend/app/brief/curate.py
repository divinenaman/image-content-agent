"""Curation: the art director chooses what to work with, by reason, not rank.

One text call reads the request and a compact index of the WHOLE library
(elements, and references with their style cards) and returns the elements
that serve the request (each with why), 2-4 references (each with what to
borrow) and the gaps (what the design needs that the library lacks). A
second, vision call looks at the chosen references' pictures beside a few
alternates and confirms or swaps them. Pinned items are always in. When the
text call fails, the shortlist falls back to word ranking and the first
references (no gaps).
"""
from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

from .. import llm
from ..models import Asset, Grammar
from . import style_cards
from .contact import reference_sheet
from .shortlist import asset_facts
from .fastplan import _is_element, rank_elements

log = logging.getLogger("ica.plan")

MAX_INDEX = 400
MAX_ELEMENTS = 16
MAX_REFS = 4
MAX_GAPS = 4
MAX_LOGOS = 4
MAX_SHEET = 8
PINNED = "pinned by the user"

CURATE_SYSTEM = """You are the art director preparing ONE design for this brand. Before any idea is pitched, choose what to work with from the brand library, by reason, not by keyword.
- elements: the placeable assets (cls "element") that serve THIS request: the mascot, product, icon or motif that carries the message, and the logo. Each with why it serves the request. Fewer, well-chosen pieces beat many; leave out what does not help.
- references: 2-4 references (cls "reference") whose craft fits this request and this brand's voice. Read their style_card (device, mood, tags) and say what to borrow from each (a device, a layout, a colour strategy, a rendering), never their content.
- gaps: what the design needs that the library lacks (e.g. a photo of the product being announced, a partner's logo, a festival motif). must_be_real = true when only the real thing will do (a product, a person, a partner or brand logo, a specific screen); false when an image model can paint it into the scene (an object, a setting, a seasonal motif). No gaps is fine.
Use only ids from the library. Pinned ids are already chosen.

Output ONLY JSON: {"elements": [{"id": str, "why": str}], "references": [{"id": str, "borrow": str}],
 "gaps": [{"need": str, "must_be_real": bool, "note": str}]}"""

CHECK_SYSTEM = """You are the art director. The sheet shows numbered reference images from the brand library. For the request below, keep the 2-4 whose look (composition, colour, rendering, mood) fits it best; swap any chosen one that does not fit for a better alternate. Say what to borrow from each.

Output ONLY JSON: {"references": [{"n": <number on the sheet>, "borrow": str}]}"""


def library_index(catalog: list[Asset]) -> list[dict]:
    """Every library asset in a few words; references with their card."""
    out = []
    for a in catalog:
        if a.kind == "doc":
            continue
        row = {"id": a.id, "name": a.name, "kind": a.kind, "cls": a.cls, "semantic": a.semantic[:120],
               "tags": a.tags[:5], "colors": a.colors[:3], **asset_facts(a)}
        if a.cls == "reference" and a.style_card:
            row["style_card"] = style_cards.summary(a.style_card)
        out.append(row)
    return out[:MAX_INDEX]


def _element(a: Asset, why: str) -> dict:
    return {"id": a.id, "name": a.name, "why": why[:200], "png": a.png}


def _reference(a: Asset, borrow: str) -> dict:
    return {"id": a.id, "name": a.name, "borrow": borrow[:200], "png": a.png}


def _pinned(catalog: list[Asset], pins: list[dict]) -> tuple[list[dict], list[dict]]:
    by_id = {a.id: a for a in catalog}
    els, refs = [], []
    for p in pins or []:
        a = by_id.get(str(p.get("id") or ""))
        if a is None:
            continue
        if a.cls == "reference":
            refs.append(_reference(a, PINNED))
        else:
            els.append(_element(a, PINNED))
    return els, refs


def _with_logos(elements: list[dict], catalog: list[Asset]) -> list[dict]:
    """A design signs with the brand: the logos join when none was chosen."""
    by_id = {a.id: a for a in catalog}
    if any(by_id[e["id"]].kind == "logo" for e in elements if e["id"] in by_id):
        return elements
    logos = [a for a in catalog if a.kind == "logo" and a.cls == "element"][:MAX_LOGOS]
    return elements + [_element(a, "the brand's signature") for a in logos]


def _add(out: list[dict], entry: dict) -> None:
    if all(e["id"] != entry["id"] for e in out):
        out.append(entry)


def _gaps(rows) -> list[dict]:
    out = []
    for g in rows if isinstance(rows, list) else []:
        need = str(g.get("need") or "").strip() if isinstance(g, dict) else ""
        if need:
            out.append({"need": need[:160], "must_be_real": g.get("must_be_real") is True,
                        "note": str(g.get("note") or "")[:200]})
    return out[:MAX_GAPS]


def parse_curation(data: dict, catalog: list[Asset], pins: list[dict] | None = None) -> dict:
    """The curator's answer with real ids of the right class only, pins first
    and the logo added; gaps bounded."""
    by_id = {a.id: a for a in catalog}
    elements, references = _pinned(catalog, pins or [])
    for e in data.get("elements") or []:
        a = by_id.get(str(e.get("id") or "")) if isinstance(e, dict) else None
        if a is not None and a.cls == "element" and a.kind != "doc" and len(elements) < MAX_ELEMENTS:
            _add(elements, _element(a, str(e.get("why") or "")))
    for r in data.get("references") or []:
        a = by_id.get(str(r.get("id") or "")) if isinstance(r, dict) else None
        if a is not None and a.cls == "reference" and len(references) < MAX_REFS:
            _add(references, _reference(a, str(r.get("borrow") or "")))
    return {"elements": _with_logos(elements, catalog), "references": references, "gaps": _gaps(data.get("gaps"))}


def fallback(use_case: str, grammar: Grammar, catalog: list[Asset], pins: list[dict] | None = None) -> dict:
    """Today's mechanical pool: pins, then word-ranked elements and the palette references."""
    elements, references = _pinned(catalog, pins or [])
    placeable = [a for a in catalog if _is_element(a)] or [a for a in catalog if a.kind != "doc" and a.cls == "element"]
    for a in rank_elements(placeable, use_case):
        _add(elements, _element(a, ""))
    first = set(grammar.palette_refs or [])
    refs = sorted((a for a in catalog if a.cls == "reference"), key=lambda a: a.id not in first)
    for a in refs:
        if len(references) >= MAX_REFS:
            break
        _add(references, _reference(a, ""))
    return {"elements": elements, "references": references, "gaps": [], "fallback": True}


def _ask(use_case: str, grammar: Grammar, catalog: list[Asset], pins: list[dict]) -> dict:
    payload = {"request": use_case, "brand": grammar.brand, "design_voice": grammar.design_voice or {},
               "pinned": [str(p.get("id")) for p in pins], "library": library_index(catalog)}
    raw = llm.chat_text(CURATE_SYSTEM, json.dumps(payload, ensure_ascii=False), model="pro", json_mode=True, temperature=0.3)
    return llm.parse_json_reply(raw)


def check_references(use_case: str, chosen: list[dict], catalog: list[Asset]) -> list[dict]:
    """The chosen references, confirmed or swapped by looking at them beside
    alternates; the choice unchanged when the check fails. Pins stay."""
    pinned = [r for r in chosen if r["borrow"] == PINNED]
    free = [r for r in chosen if r["borrow"] != PINNED]
    if not free:
        return chosen
    by_id = {a.id: a for a in catalog}
    taken = {r["id"] for r in chosen}
    cells = [by_id[r["id"]] for r in free if r["id"] in by_id]
    cells += [a for a in catalog if a.cls == "reference" and a.id not in taken][: MAX_SHEET - len(cells)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            shown = reference_sheet(cells, Path(tmp) / "refs.png")
            if not shown:
                return chosen
            parts = [{"type": "text", "text": f"Request: {use_case}\nChosen now: "
                      + ", ".join(str(i + 1) for i, a in enumerate(shown) if a.id in taken)},
                     llm.img_part(Path(tmp) / "refs.png")]
            data = llm.parse_json_reply(llm.chat_vision(CHECK_SYSTEM, parts, model="pro", json_mode=True))
    except Exception as e:  # the check is a boost, never a blocker
        log.warning("[curate] reference check failed, keeping the choice: %s", str(e)[:120])
        return chosen
    out = list(pinned)
    for row in data.get("references") or []:
        n = row.get("n") if isinstance(row, dict) else None
        if isinstance(n, int) and 1 <= n <= len(shown) and len(out) < MAX_REFS:
            _add(out, _reference(shown[n - 1], str(row.get("borrow") or "")))
    return out if len(out) > len(pinned) else chosen


def curate(use_case: str, grammar: Grammar, catalog: list[Asset], pins: list[dict] | None = None) -> dict:
    """{"elements": [{id, name, why, png}], "references": [{id, name, borrow, png}],
    "gaps": [{need, must_be_real, note}]} for this request."""
    pins = list(pins or [])
    try:
        out = parse_curation(_ask(use_case, grammar, catalog, pins), catalog, pins)
    except Exception as e:  # curation is a boost: the plan still gets a pool
        log.warning("[curate] curation failed, ranking instead: %s", str(e)[:120])
        return fallback(use_case, grammar, catalog, pins)
    out["references"] = check_references(use_case, out["references"], catalog)
    log.info("[curate] %d elements, references %s, gaps %s", len(out["elements"]),
             [r["id"] for r in out["references"]], [g["need"] for g in out["gaps"]])
    return out
