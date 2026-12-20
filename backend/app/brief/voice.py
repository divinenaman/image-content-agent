"""The brand's design voice: how sober or expressive it designs, read from its imagery.

One vision call over up to six of the brand's own images (reference ads and
scenes first; the logo and elements when references are few). The answer is
kept on the grammar (`Grammar.design_voice`) and given to the creative
director, who moves its level up or down with each request.
"""
from __future__ import annotations

import logging
from pathlib import Path

from .. import llm, store
from ..models import Asset, Grammar

log = logging.getLogger("crux.voice")

MAX_IMAGES = 6
FEW_REFS = 3  # under this many references, the logo and elements show the voice too
LIST_KEYS = {"signature_devices": 6, "never": 8}
TEXT_KEYS = {"rendering": 300, "composition_habits": 400, "type_attitude": 300}
ITEM_CHARS = 160

VOICE_SYSTEM = """You are a senior brand designer. Study these images from ONE brand and describe how this brand designs, so another designer can make new work that feels unmistakably theirs.
Judge the design, not the subjects. Be specific and visual: name what you see (e.g. "hairline rules on a 12-column grid", "duotone photo cut-outs overlapping oversized type", "grainy risograph texture"), never generic words like "modern", "clean" or "engaging".

expressiveness is ONE integer on this scale:
1 = sober and restrained: a few elements, generous white space, a strict grid, quiet type, flat colour (e.g. Google, Apple product pages, Muji)
2 = calm with one confident accent
3 = balanced: one strong idea with clear support
4 = bold: big scale contrast, saturated colour, layered pieces, playful type
5 = expressive and maximal: layered intricate collage, unexpected crops, texture, rule-breaking type (e.g. Spotify Wrapped, Shopify editions)

Output ONLY JSON:
{"expressiveness": 1-5,
 "signature_devices": ["<2-6 recurring visual devices that make this brand recognisable>"],
 "rendering": "<the medium and rendering: flat vector, 3D clay, photo, grain, line weight, light>",
 "composition_habits": "<how pieces are arranged: grid, margins, density, scale contrast, crops, layering>",
 "type_attitude": "<how type behaves: weight, case, scale jumps, stacking, treatments>",
 "never": ["<things this brand never does, as they show in the images>"]}
No brand names and no copy from the images."""


def _text(value, limit: int) -> str:
    return str(value).strip()[:limit] if isinstance(value, str) else ""


def _items(value, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [s.strip()[:ITEM_CHARS] for s in value if isinstance(s, str) and s.strip()][:limit]


def _level(value) -> int | None:
    try:
        return max(1, min(5, int(round(float(value)))))
    except (TypeError, ValueError):
        return None


def clamp_voice(raw) -> dict:
    """The known keys only, typed and bounded; {} when there is no level."""
    if not isinstance(raw, dict):
        return {}
    level = _level(raw.get("expressiveness"))
    if level is None:
        return {}
    return {"expressiveness": level,
            **{k: _items(raw.get(k), n) for k, n in LIST_KEYS.items()},
            **{k: _text(raw.get(k), n) for k, n in TEXT_KEYS.items()}}


def voice_images(assets: list[Asset], limit: int = MAX_IMAGES) -> list[str]:
    """Reference images first; when there are few, the logo and then other
    elements fill up to `limit`. Only files that exist."""
    have = [a for a in assets if a.png and Path(a.png).exists()]
    refs = [a.png for a in have if a.cls == "reference"]
    if len(refs) >= FEW_REFS:
        return refs[:limit]
    extra = sorted((a for a in have if a.cls != "reference"), key=lambda a: (a.kind != "logo", a.id))
    return (refs + [a.png for a in extra])[:limit]


def _brand_note(grammar: Grammar) -> str:
    pal = ", ".join(f"{p.get('name', '')} {p.get('hex', '')}".strip() for p in (grammar.palette or [])[:8])
    return (f"Brand palette: {pal or 'unknown'}. Typography: {grammar.typography or {}}. "
            f"Art style: {grammar.art_style or 'unknown'}.")


def extract_design_voice(image_paths: list[str], grammar: Grammar) -> dict:
    """One vision call over up to six brand images; {} without images."""
    paths = [p for p in image_paths if p][:MAX_IMAGES]
    if not paths:
        return {}
    parts: list[dict] = [{"type": "text", "text": f"{len(paths)} images from one brand. {_brand_note(grammar)}"}]
    parts += [llm.img_part(p, detail="low") for p in paths]
    raw = llm.chat_vision(VOICE_SYSTEM, parts, model="pro", json_mode=True)
    return clamp_voice(llm.parse_json_reply(raw))


def ensure_design_voice(brand_id: str, grammar: Grammar, assets: list[Asset]) -> dict:
    """The brand's voice; read once from its images when the grammar has none,
    then saved. {} when there are no images or the call fails (never blocks)."""
    if grammar.design_voice:
        return grammar.design_voice
    paths = voice_images(assets)
    if not paths:
        return {}
    try:
        found = extract_design_voice(paths, grammar)
    except Exception as e:  # an enrichment: planning goes on without it
        log.warning("[voice] %s: design voice unavailable (%s)", brand_id, str(e)[:120])
        return {}
    if found:
        saved = store.load_grammar(brand_id)
        store.save_grammar(brand_id, saved.model_copy(update={"design_voice": found}))
        log.info("[voice] %s: expressiveness %s, devices %s", brand_id, found["expressiveness"],
                 found["signature_devices"][:3])
    return found
