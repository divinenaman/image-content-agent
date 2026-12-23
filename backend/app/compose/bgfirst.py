"""Background-first trajectory: the scene is painted from the strategy alone
(no reference image, so nothing can be copied and the background is clean by
construction), deliberately leaving open space where the copy will go."""
from __future__ import annotations

import re

from .. import config
from ..models import Brief
from .. import store
from .fill import _no_text_line, _scene_lines, _where, copy_tone, stage_setting


_ZONE_TONE = {
    "dark": "a deep, dark, even, low-detail tone, because light copy goes there",
    "light": "a light, even, low-detail tone, because dark copy goes there",
    "calm": "an even, low-detail tone",
}
# a clause that only says what not to paint: "no text", "no letters, no numbers"
_NOT_PAINTED = re.compile(
    r"^\s*(?:and\s+)?(?:no|never|zero|without)\b[^,;]*\b(?:texts?|letters?|lettering|numbers?|digits?|"
    r"symbols?|words?|logos?|signs?|captions?|typography|watermarks?|photorealism)\b[^,;]*$", re.I)


def drop_not_painted(text: str) -> str:
    """The scene without its "no text, no letters" clauses. FLUX has no negative
    prompt, so every thing such a clause names is a thing it tends to paint."""
    keep = []
    for sentence in re.split(r"(?<=[.!?])\s+", (text or "").strip()):
        body = sentence.rstrip(".!? ")
        end = sentence[len(body):].strip()[:1] or "."
        clauses = [c for c in body.split(",") if c.strip() and not _NOT_PAINTED.match(c)]
        if clauses:
            keep.append(",".join(clauses).strip() + end)
    return " ".join(keep)


def _copy_need(brief: Brief) -> str:
    """The tone most of the copy's ink needs ("dark", "light" or "calm")."""
    needs = [copy_tone(str((p.style or {}).get("color") or "")) for p in brief.placements or []
             if p.kind == "text" and (p.content or "").strip()]
    needs = [n for n in needs if n != "calm"]
    return max(sorted(set(needs)), key=needs.count) if needs else "calm"


def scene_prompt(brief: Brief, grammar=None, brand_id: str = "") -> str:
    lines = _scene_lines(brief, grammar, brand_id)
    if config.IMAGE_BACKEND == "cloudflare":
        lines = [t for t in (drop_not_painted(line) for line in lines) if t]
    if brief.trend:
        lines.append(f"Visual trend: {brief.trend} — commit to it, make it feel current and scroll-stopping.")
    zone = brief.copy_zone or "top"
    ground = " ".join((brief.copy_ground or "").split()).rstrip(".")
    if ground:
        # the open space is a part of the scene (a dusk sky, a plaster wall), not
        # a blank box: told "leave an EMPTY area" the painter flattens the picture
        lines.append(
            f"Composition: the {zone} of the picture is {ground}, plain and even there, about 40% of the canvas. The focal subject sits on the opposite side, with depth and light leading the eye toward it."
        )
    else:
        lines.append(
            f"Composition: this is the background of a social ad. Leave a large, EMPTY area at the {zone} "
            f"(about 40% of the canvas): {_ZONE_TONE[_copy_need(brief)]}, where a headline will be added later. Put the "
            "focal subject on the opposite side with strong depth and light leading the eye toward that open area. "
            "Brand artwork will also be placed on top later, so keep one more small calm spot free."
        )
    for p in brief.placements or []:
        if p.kind != "image" or "logo" in p.role or not str((p.style or {}).get("stage") or "").strip():
            continue
        a = store.get_asset(brand_id, p.asset_id) if brand_id and p.asset_id else None
        lines.append(f"At the {_where(p.rect)}: {stage_setting(p, a.name if a else p.role.replace('_', ' '))}.")
    lines.append(_no_text_line())
    return "\n".join(lines)
