"""Placement spec helpers — the layout-first canvas contract.

A design is a list of Placements (text / image / shape) on a blank canvas plus
BgFields (colour-control regions for the background fill). Text carries only a
font colour (never a box); readability is judged on the painted image by the
review pass (layout/refine.py). This module validates the planner's JSON into
placements and fields, and holds the colour helpers.
"""
from __future__ import annotations

import re

from ..models import Asset, BgField, CopyBlock, Placement

RATIO_SIZE = {"1:1": (1024, 1024), "4:5": (1024, 1280), "9:16": (1024, 1536), "16:9": (1536, 1024)}


# ---------- colour math (WCAG-ish) ----------


def _rgb(hexv: str) -> tuple[float, float, float] | None:
    try:
        h = (hexv or "").strip().lstrip("#")
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) < 6:
            return None
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return None


def rel_luminance(hexv: str) -> float | None:
    rgb = _rgb(hexv)
    if not rgb:
        return None
    def _ch(c: float) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (_ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: str, b: str) -> float:
    la, lb = rel_luminance(a), rel_luminance(b)
    if la is None or lb is None:
        return 0.0
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def is_dark(hexv: str) -> bool:
    lum = rel_luminance(hexv)
    return (lum if lum is not None else 1.0) < 0.35


def _intent_hex(intent: str, color: str = "") -> str | None:
    """Resolve a bg-field intent to a concrete hex when it names/holds one."""
    if color and _rgb(color):
        return color
    m = re.search(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})", intent or "")
    if m:
        return m.group(0)
    return None


def field_dark(field: BgField | None, default_light: bool = True) -> bool:
    """Is the planned field under an element dark?"""
    if not field:
        return not default_light
    hx = _intent_hex(field.intent, field.color)
    if hx:
        return is_dark(hx)
    words = (field.intent or "").lower()
    if any(w in words for w in ("dark", "navy", "black", "deep", "midnight", "charcoal", "shadow")):
        return True
    if any(w in words for w in ("light", "cream", "white", "pale", "soft", "pastel", "sky")):
        return False
    return not default_light


def field_for(rect: list[float], fields: list[BgField]) -> BgField | None:
    """The bg field with the most overlap over rect — ties go to the SMALLER
    (more specific) field, so a colour pool beats a full-canvas base field.
    Centre-point fallback."""
    x, y, w, h = [float(v) for v in rect]
    cx, cy = x + w / 2, y + h / 2
    best, best_area, best_size = None, 0.0, float("inf")
    for f in fields:
        fx, fy, fw, fh = [float(v) for v in f.rect]
        ox = max(0.0, min(x + w, fx + fw) - max(x, fx))
        oy = max(0.0, min(y + h, fy + fh) - max(y, fy))
        area = ox * oy
        size = fw * fh
        if area > best_area or (area == best_area and area > 0 and size < best_size):
            best, best_area, best_size = f, area, size
    if best:
        return best
    for f in fields:
        fx, fy, fw, fh = [float(v) for v in f.rect]
        if fx <= cx <= fx + fw and fy <= cy <= fy + fh:
            return f
    return None


# ---------- spec sanitizing + coordination ----------


_ROLES_TEXT = {"headline", "text_headline", "sub", "text_sub", "subhead", "body", "text_body", "cta", "footer", "legal"}


# Default type weight per text role when the planner gives none: display
# copy heavy, reading copy solid (a variable font otherwise renders at its
# default instance, which for many brand faces is Light or ExtraLight).
ROLE_WEIGHT = {"headline": 900, "stat": 900, "cta": 800, "sub": 700, "stat_label": 700, "body": 600, "source": 500}


from ..layout.charts import clean_chart  # noqa: E402
from ..layout.typeset import clean_treatments  # noqa: E402


def clean_text_style(style: dict) -> dict:
    """Planner styles are untrusted: CSS like 'clamp(2rem, 6vw, 3rem)' or
    'tight' in numeric fields crashed the layout system. Keep numbers, drop junk."""
    from ..fidelity.typo import as_weight

    out = dict(style)
    try:
        size = int(float(str(out.get("size", "")).strip().removesuffix("px")))
        out["size"] = size if 6 <= size <= 600 else None
    except ValueError:
        out["size"] = None
    if out.get("size") is None:
        out.pop("size", None)
    try:
        lh = float(str(out.get("lineHeight", "")).strip())
        out["lineHeight"] = lh if 0.8 <= lh <= 2.2 else None
    except ValueError:
        out["lineHeight"] = None
    if out.get("lineHeight") is None:
        out.pop("lineHeight", None)
    if out.get("weight") is not None:
        out["weight"] = as_weight(out["weight"])
    return out


def content_for(copy: CopyBlock, role: str, content: str = "") -> str:
    r = role.replace("text_", "")
    if r == "headline":
        return copy.headline
    if r in ("sub", "subhead"):
        return copy.sub
    if r == "body":
        return "\n".join(copy.body)
    if r == "cta":
        return copy.cta
    return content or ""


def _clamp_rect(r: list[float], bleed: bool = True) -> list[float] | None:
    try:
        x, y, w, h = [float(v) for v in r]
    except (TypeError, ValueError):
        return None
    # non-text pieces may bleed slightly past the edge (designed crop);
    # text always stays fully inside so glyphs never clip
    margin = 0.02 if bleed else 0.0
    x, y = max(-margin, min(1.0 + margin, x)), max(-margin, min(1.0 + margin, y))
    w, h = max(0.01, min(1.0 + margin - x, w)), max(0.01, min(1.0 + margin - y, h))
    return [x, y, w, h]


def _is_bg_fill(rect: list[float]) -> bool:
    """True when a shape is a full-canvas background band/split — it covers ≥35%
    of canvas area AND spans the full height or full width (within 5% tolerance).
    These belong in bg_fields, not as opaque shape layers on the canvas."""
    x, y, w, h = [float(v) for v in rect]
    area = w * h
    full_height = h >= 0.95
    full_width = w >= 0.95
    return area >= 0.35 and (full_height or full_width)


def sanitize_placements(raw: list, copy: CopyBlock, catalog: list[Asset]) -> tuple[list["Placement"], list[dict]]:
    """Validate LLM placement JSON into Placement models (drop junk).

    Returns (placements, promoted_bg_fills) — large background band shapes
    are promoted out of the layer stack into bg_fills so they never paint
    opaque rectangles over the generated background raster."""
    by_id = {a.id: a for a in catalog}
    out: list[Placement] = []
    promoted_bg: list[dict] = []   # shapes converted to bg_field dicts
    seen_assets: set[str] = set()
    seen_text: set[tuple[str, str]] = set()
    for p in raw or []:
        if not isinstance(p, dict):
            continue
        kind = str(p.get("kind") or "").lower()
        role = str(p.get("role") or "").strip()
        if kind not in ("text", "image", "shape") or not role:
            continue
        rect = _clamp_rect(p.get("rect") or [], bleed=kind != "text")
        if not rect:
            continue
        style = p.get("style") if isinstance(p.get("style"), dict) else {}
        content = str(p.get("content") or "")
        asset_id = str(p.get("asset_id") or "")
        if kind == "text":
            content = content_for(copy, role, content)
            if not content.strip():
                continue
            key = (role.replace("text_", ""), content)
            if key in seen_text:
                continue  # duplicate text piece (role variants both map to copy) — drop
            seen_text.add(key)
            style = clean_text_style(style)
            style = clean_treatments(style, content)  # display type: case, tracking, outline, highlight, tilt, stack
            if not style.get("weight"):
                style["weight"] = ROLE_WEIGHT.get(role.replace("text_", ""), 600)
        if kind == "image":
            a = by_id.get(asset_id)
            if not a or not a.png:
                continue
            if asset_id in seen_assets:
                continue  # never stamp the same asset twice in one design
            seen_assets.add(asset_id)
            if a.kind == "logo":  # layout rules key on the role: the brand's logo is the logo, whatever its story part
                role = "logo"
        if kind == "shape" and str(style.get("shape") or "").lower() == "chart":
            spec = clean_chart(style.get("chart"))
            if spec is None:
                continue  # a chart without valid numbers is not drawn at all
            style = {"shape": "chart", "chart": spec}
        elif kind == "shape":
            sh = str(style.get("shape") or "rect").lower()
            if sh not in ("rect", "circle", "pill"):
                style["shape"] = "rect"
            # Full-canvas background band/split → promote to bg_field so it is
            # painted by the image model (not as an opaque layer on top of it)
            if _is_bg_fill(rect):
                fill_color = str(style.get("fill") or "").strip()
                if fill_color.lower() not in ("none", "null", "transparent", ""):
                    promoted_bg.append({
                        "rect": rect,
                        "intent": f"{role} — {fill_color} background zone",
                        "color": fill_color,
                        "why": f"promoted from shape layer (area={rect[2]*rect[3]:.2f}, spans full {'height' if rect[3]>=0.95 else 'width'})",
                    })
                continue  # drop from shape layer stack regardless
        out.append(Placement(kind=kind, role=role, rect=rect, content=content, asset_id=asset_id, style=style,
                             why=str(p.get("why") or "")[:240]))
    # one logo per design: a second colourway of the same mark is a duplicate
    logos = [p for p in out if p.kind == "image" and "logo" in p.role]
    out = [p for p in out if p.kind != "image" or "logo" not in p.role or p is logos[0]]
    return out, promoted_bg


def sanitize_fields(raw: list) -> list[BgField]:
    out: list[BgField] = []
    for f in raw or []:
        if not isinstance(f, dict):
            continue
        rect = _clamp_rect(f.get("rect") or [])
        if not rect:
            continue
        out.append(
            BgField(
                rect=rect,
                intent=str(f.get("intent") or ""),
                color=str(f.get("color") or ""),
                why=str(f.get("why") or ""),
            )
        )
    return out


def _overlap_area(a: list[float], b: list[float]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ox = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    oy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    return ox * oy


def bg_hex_for(p: Placement, fields: list[BgField], placements: list[Placement]) -> tuple[str | None, bool]:
    """Concrete bg colour under a placement + whether that bg is dark.

    A shape sitting under the text IS its background (CTA pill) — otherwise the
    governing bg field. Returns (hex|None, dark).
    """
    best_shape, best_area = None, 0.0
    for s in placements:
        if s.kind != "shape" or s is p:
            continue
        area = _overlap_area(p.rect, s.rect)
        if area > best_area and area >= 0.4 * max(1e-6, p.rect[2] * p.rect[3]):
            best_shape, best_area = s, area
    if best_shape is not None:
        fill = str(best_shape.style.get("fill") or "")
        if _rgb(fill):
            return fill, is_dark(fill)
    f = field_for(p.rect, fields)
    hx = _intent_hex(f.intent, f.color) if f else None
    if hx:
        return hx, is_dark(hx)
    return None, field_dark(f, default_light=True)


def overlaps(a: list[float], b: list[float], pad: float = 0.0) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (
        ax + aw + pad <= bx or bx + bw + pad <= ax or ay + ah + pad <= by or by + bh + pad <= ay
    )
