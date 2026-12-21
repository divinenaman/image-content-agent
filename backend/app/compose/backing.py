"""The logo's colourway on the PAINTED background (a brand rule, in code).

A brand ships its logo in colourways (green on light, white on dark); after the
painting exists, each placed logo takes the sibling that contrasts most with the
pixels under it.

Text readability is measured here too (`text_contrasts`: the WCAG ratio of each
text's ink on the median paint under it) and handed to the review pass
(layout/refine.py), which decides; `ink_is_light` is the one rule every step
uses for "does this ink need a dark backdrop".
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from .. import brand_colors
from ..models import Brief, Placement


def _lum(rgb: np.ndarray) -> np.ndarray:
    c = rgb / 255.0
    c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * c[..., 0] + 0.7152 * c[..., 1] + 0.0722 * c[..., 2]


def _region(lum: np.ndarray, rect: list[float]) -> np.ndarray:
    H, W = lum.shape
    x, y, w, h = rect
    x0, y0 = max(0, int(x * W)), max(0, int(y * H))
    x1, y1 = min(W, int((x + w) * W)), min(H, int((y + h) * H))
    return lum[y0:y1, x0:x1]


# the luminance where an ink has equal contrast on black and on white (WCAG):
# above it an ink reads better on dark paint, below it on light paint
INK_CROSSOVER = 0.05 ** 0.5 * 1.05 ** 0.5 - 0.05
DEFAULT_INK = "#111111"  # the canvas draws text without a colour in this ink
READABLE = 4.5  # WCAG AA for body text: a palette ink must reach it to be chosen


def ink_is_light(hexv: str) -> bool:
    """True when the ink reads better on dark paint than on light paint (an
    unreadable colour string counts as the default dark ink)."""
    return brand_colors._rgb(str(hexv or "")) is not None and brand_colors.luminance(hexv) > INK_CROSSOVER


def wcag_ratio(l1: float, l2: float) -> float:
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _holder(t: Placement, placements: list[Placement]) -> Placement | None:
    """A filled card or pill the text sits on: its fill is the text's backdrop."""
    from ..layout.judge import _is_container

    return next((p for p in placements if p is not t and _is_container(p, t)), None)


def _paint_lum(bg_path: str) -> np.ndarray:
    return _lum(np.asarray(Image.open(bg_path).convert("RGB"), dtype=np.float32))


def _under(lum: np.ndarray, t: Placement, placements: list[Placement]) -> float:
    card = _holder(t, placements)
    if card is not None:
        return brand_colors.luminance(str(card.style["fill"]))
    region = _region(lum, t.rect)
    return float(np.median(region)) if region.size else 0.5


def under_luminance(bg_path: str, t: Placement, placements: list[Placement]) -> float:
    """Luminance of what is under a text: its card or pill, else the median paint."""
    return _under(_paint_lum(bg_path), t, placements)


def text_contrasts(bg_path: str, placements: list[Placement]) -> list[float | None]:
    """Per placement (None for non-text): the contrast of the text's ink on the
    median paint under its box, or on the card or pill it sits on."""
    lum = _paint_lum(bg_path)
    out: list[float | None] = []
    for t in placements:
        if t.kind != "text" or not (t.content or "").strip():
            out.append(None)
            continue
        ink = brand_colors.luminance(str((t.style or {}).get("color") or DEFAULT_INK))
        out.append(round(wcag_ratio(ink, _under(lum, t, placements)), 2))
    return out


def best_ink(under: float, palette: list[str]) -> str:
    """The brand palette colour with the most contrast on `under` when one
    reaches READABLE, else black or white, whichever reads."""
    scored = [(wcag_ratio(brand_colors.luminance(h), under), h) for h in palette or []
              if isinstance(h, str) and brand_colors._rgb(h)]
    good = [x for x in scored if x[0] >= READABLE]
    if good:
        return max(good)[1]
    return "#000000" if wcag_ratio(0.0, under) >= wcag_ratio(1.0, under) else "#FFFFFF"


LOGO_MIN_CONTRAST = 1.6  # below this the planned logo colour vanishes into the paint


def fit_logo_colorway(bg_path: str, brief: Brief, catalog: list) -> list[str]:
    """Each placed logo takes the colourway variant that contrasts most with
    the pixels actually painted under it (a green logo on green grass vanishes)."""
    from ..ingest.groups import colorway_siblings

    rgb = np.asarray(Image.open(bg_path).convert("RGB"), dtype=np.float32)
    lum = _lum(rgb)
    by_id = {a.id: a for a in catalog}
    notes = []
    for p in brief.placements:
        a = by_id.get(p.asset_id)
        if p.kind != "image" or "logo" not in p.role or a is None:
            continue
        sibs = [s for s in colorway_siblings(catalog, a) if s.colors]
        if len(sibs) < 2:
            continue
        under = float(np.median(_region(lum, p.rect))) if _region(lum, p.rect).size else 0.5

        def score(s) -> float:
            ls = brand_colors.luminance(s.colors[0])
            return (max(ls, under) + 0.05) / (min(ls, under) + 0.05)

        best = max(sibs, key=score)
        # the planned colourway is what the user approved: it changes only when it
        # cannot be seen on the painting (a brand-green mark on white is ~2:1, and fine)
        if best.id != a.id and score(a) < LOGO_MIN_CONTRAST and score(best) > score(a) * 1.2:
            for s in brief.slots:  # the selected-assets sheet shows what actually ships
                if s.asset_id == a.id:
                    s.asset_id = best.id
            p.asset_id = best.id
            notes.append(f"logo: {a.colorway or a.id} → {best.colorway or best.id} for the painted background")
    return notes
