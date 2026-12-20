"""Style cards: each reference in the brand library read once as a design recipe.

One vision call per reference gives the `recipes.json` shape (format, name,
device, layout, typography, colour, picture, why) plus a mood and tags, saved
as `Asset.style_card`. Curation reads the cards to choose references, and the
idea round borrows their craft. Made at ingest (bounded) and backfilled
lazily when curation needs them.
"""
from __future__ import annotations

import logging
from pathlib import Path

from .. import llm, store
from ..models import Asset
from .references import clamp_reference

log = logging.getLogger("crux.plan")

INGEST_LIMIT = 24  # cards made per ingest; the rest are backfilled when needed
BACKFILL_LIMIT = 8  # cards made per curation call
MAX_TAGS = 8
TAG_LEN = 30

STYLE_CARD_SYSTEM = """You are a senior art director cataloguing a brand's reference library. Read this image as craft a designer can reuse for new designs: the visual device (the idea that makes it work), the layout, the typography treatment, the colour strategy and what the picture does (rendering, light, texture, depth), then its mood and a few tags (subject, style, occasion).
Do not quote any words written in the image.

Output ONLY JSON:
{"format": "ad"|"social"|"infographic", "name": "<2-5 words naming the recipe>", "device": str, "layout": str,
 "typography": str, "colour": str, "picture": str, "why": "<why it works, one line>",
 "mood": "<the feeling, a few words>", "tags": ["<lowercase tag>"]}"""


def clamp_style_card(raw) -> dict:
    """The recipe keys plus mood and tags, bounded; {} without a device or name."""
    base = clamp_reference(raw)
    if not base:
        return {}
    tags = [str(t).strip().lower() for t in (raw.get("tags") or []) if isinstance(t, (str, int))]
    tags = [t for t in tags if t and len(t) <= TAG_LEN][:MAX_TAGS]
    return {**base, "mood": str(raw.get("mood") or "").strip()[:160], "tags": tags}


def describe_style_card(path: str) -> dict:
    """The image as a style card; {} when the call fails."""
    try:
        parts = [{"type": "text", "text": "A reference image from the brand library."}, llm.img_part(path)]
        raw = llm.chat_vision(STYLE_CARD_SYSTEM, parts, model="pro", json_mode=True)
        return clamp_style_card(llm.parse_json_reply(raw))
    except Exception as e:  # a card is a boost, never a blocker
        log.warning("[plan] style card for %s failed (%s)", Path(path).name, str(e)[:120])
        return {}


def needs_card(a: Asset) -> bool:
    return a.cls == "reference" and not a.style_card and bool(a.png) and Path(store.resolve_workspace_path(a.png)).exists()


def ensure_style_cards(assets: list[Asset], limit: int = INGEST_LIMIT) -> int:
    """Give up to `limit` card-less references a card (in place); the number made."""
    made = 0
    for a in [a for a in assets if needs_card(a)][: max(0, limit)]:
        card = describe_style_card(store.resolve_workspace_path(a.png))
        if card:
            a.style_card = card
            made += 1
    return made


def backfill(brand_id: str, catalog: list[Asset], limit: int = BACKFILL_LIMIT) -> list[Asset]:
    """Cards for up to `limit` references in `catalog`, saved to the brand's
    catalog; returns `catalog` with the new cards."""
    todo = [a.model_copy() for a in catalog if needs_card(a)][: max(0, limit)]
    if not todo or not ensure_style_cards(todo, limit):
        return catalog
    cards = {a.id: a.style_card for a in todo if a.style_card}
    for aid, card in cards.items():
        store.update_asset(brand_id, aid, lambda a, c=card: setattr(a, "style_card", c))
    log.info("[plan] %s: backfilled %d style cards", brand_id, len(cards))
    return [a.model_copy(update={"style_card": cards[a.id]}) if a.id in cards else a for a in catalog]


def summary(card: dict) -> dict:
    """The card, compact, for an index the director reads."""
    if not card:
        return {}
    return {"name": card.get("name", ""), "device": str(card.get("device", ""))[:160],
            "mood": card.get("mood", ""), "tags": list(card.get("tags") or [])[:5]}
