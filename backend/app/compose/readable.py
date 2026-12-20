"""Readability on the PAINTED background, enforced in code (deterministic).

After the image model paints, every piece composited on top must read:

  text  — WCAG contrast of its ink on the median paint under its box (4.5:1 for
          body, 3:1 for large type). A near miss is closed by toning the
          PAINT: a heavily feathered rounded vignette around the box, darkened
          (multiply) for light ink or lightened (screen) for dark ink, at the
          minimum strength that reaches target, and only as far as it stays
          invisible (tone_cap: 5% on flat paint, up to 15% on textured paint;
          a stronger tone showed as a smudge). Past that the ink is recoloured:
          a brand colour that reads, else white, else black.
          Text on a solid card or pill is measured on the card fill; only the
          ink can change there.
  art   — a non-logo element whose edge colour melts into the paint around it
          (CIE Lab ΔE below ART_MIN_DELTA_E) takes a colourway sibling that
          separates, else a thin sticker outline (style["outline"]).
  logo  — the colourway rule in backing.fit_logo_colorway (idempotent).

`enforce_readability` mutates the brief's placements (and slots) in place,
rewrites the background raster when it tone-shapes, and returns human notes.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .. import brand_colors
from ..layout.canvas import asset_paste_box, canvas_size
from ..models import Brief, Placement
from . import backing

log = logging.getLogger("crux.readable")

BODY_TARGET = 4.5  # WCAG AA, normal text
LARGE_TARGET = 3.0  # WCAG AA, large text
LARGE_ROLES = ("headline", "display")
LARGE_BOX_H = 0.06  # a text box this tall (fraction of canvas) is large type
# the paint under copy is only toned as far as it stays invisible: a darkened
# or lightened patch on flat paint reads as a smudge (it did at 28% on a pale
# wall). Flat paint takes at most FLAT_TONE; textured paint hides more, up to
# TONE_CAP at TEXTURE_FULL luminance spread. Past that the ink changes.
TONE_CAP = 0.15
FLAT_TONE = 0.05
TEXTURE_FULL = 0.12  # std of relative luminance (0..1) at which paint counts as fully textured
FEATHER = 0.35  # blur radius as a fraction of the box's short side
SEARCH_STEPS = 14  # binary-search steps over vignette strength
# a brand ink on a flat brand backing (green CTA on a white pill) is the
# brand's own pairing: short bold copy there reads at this ratio
BRAND_PAIR_TARGET = 2.0
BRAND_PAIR_ROLES = ("headline", "display", "cta", "button")
NEUTRALS = ("#FFFFFF", "#000000")
ART_MIN_DELTA_E = 18.0  # below this an element's edge melts into the paint


# ── colour science ─────────────────────────────────────────────────────────

def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """sRGB 0..255 (…, 3) → CIE Lab (D65)."""
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124564, 0.3575761, 0.1804375],
                  [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    L = 116 * f[..., 1] - 16
    a = 500 * (f[..., 0] - f[..., 1])
    b = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


# ── text: tone shaping, then ink ───────────────────────────────────────────

def text_target(p: Placement) -> float:
    role = (p.role or "").lower()
    large = any(r in role for r in LARGE_ROLES) or float(p.rect[3]) >= LARGE_BOX_H
    return LARGE_TARGET if large else BODY_TARGET


def _ink(p: Placement) -> str | None:
    st = p.style or {}
    color = str(st.get("color") or backing.DEFAULT_INK)
    if color.strip().lower() == "none":  # outline-only display type: the stroke is the ink
        color = str(st.get("stroke") or "")
    return color if brand_colors._rgb(color) else None


def _backdrop(p: Placement, placements: list[Placement]) -> str | None:
    """A solid colour the text sits on (its card/pill fill, or its marker highlight)."""
    card = backing._holder(p, placements)
    if card is not None:
        return str(card.style["fill"])
    hl = str((p.style or {}).get("highlight") or "")
    return hl if brand_colors._rgb(hl) else None


def _box(rect: list[float], W: int, H: int) -> tuple[int, int, int, int]:
    """px box exactly as backing._region slices it (so measurements agree)."""
    x, y, w, h = [float(v) for v in rect]
    return max(0, int(x * W)), max(0, int(y * H)), min(W, int((x + w) * W)), min(H, int((y + h) * H))


def _feather(box: tuple[int, int, int, int], W: int, H: int) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """A feathered rounded mask (0..1) around the box and the crop it covers."""
    x0, y0, x1, y1 = box
    r = max(2.0, FEATHER * min(x1 - x0, y1 - y0))
    margin = 2.0 * r
    reach = int(margin + 3.5 * r) + 2
    cx0, cy0, cx1, cy1 = max(0, x0 - reach), max(0, y0 - reach), min(W, x1 + reach), min(H, y1 + reach)
    shape = Image.new("L", (cx1 - cx0, cy1 - cy0), 0)
    ex0, ey0, ex1, ey1 = x0 - cx0 - margin, y0 - cy0 - margin, x1 - cx0 + margin, y1 - cy0 + margin
    radius = min(1.5 * margin, (ex1 - ex0) / 2, (ey1 - ey0) / 2)
    ImageDraw.Draw(shape).rounded_rectangle([ex0, ey0, ex1, ey1], radius=radius, fill=255)
    mask = np.asarray(shape.filter(ImageFilter.GaussianBlur(r)), dtype=np.float32) / 255.0
    return mask, (cx0, cy0, cx1, cy1)


def _shaped(crop: np.ndarray, mask: np.ndarray, strength: float, darken: bool) -> np.ndarray:
    """Luminance-only tone shift, hue kept: multiply toward black or screen toward white."""
    k = (strength * mask)[..., None]
    out = crop * (1.0 - k) if darken else 255.0 - (255.0 - crop) * (1.0 - k)
    return np.rint(out)


def _median_lum(rgb: np.ndarray) -> float:
    return float(np.median(backing._lum(rgb))) if rgb.size else 0.5


def tone_cap(rgb: np.ndarray) -> float:
    """The strongest tone that stays invisible on this paint: FLAT_TONE on an
    even surface, rising with its texture to TONE_CAP."""
    if not rgb.size:
        return min(FLAT_TONE, TONE_CAP)
    texture = min(1.0, float(np.std(backing._lum(rgb))) / TEXTURE_FULL)
    return min(TONE_CAP, FLAT_TONE + (TONE_CAP - FLAT_TONE) * texture)


def _tone_shape(arr: np.ndarray, box, ink: str, target: float) -> float | None:
    """Vignette the paint under `box` until `ink` reaches `target`; returns the
    strength used, or None (paint untouched) when the invisible cap for this
    paint (tone_cap) is not enough."""
    H, W = arr.shape[:2]
    mask, (cx0, cy0, cx1, cy1) = _feather(box, W, H)
    crop = arr[cy0:cy1, cx0:cx1]
    bx0, by0, bx1, by1 = box[0] - cx0, box[1] - cy0, box[2] - cx0, box[3] - cy0
    cap = tone_cap(crop[by0:by1, bx0:bx1])
    ink_l = brand_colors.luminance(ink)
    darken = ink_l > _median_lum(crop[by0:by1, bx0:bx1])

    def reads(s: float) -> bool:
        under = _median_lum(_shaped(crop[by0:by1, bx0:bx1], mask[by0:by1, bx0:bx1], s, darken))
        return backing.wcag_ratio(ink_l, under) >= target

    if not reads(cap):
        return None
    lo, hi = 0.0, cap
    for _ in range(SEARCH_STEPS):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if reads(mid) else (mid, hi)
    arr[cy0:cy1, cx0:cx1] = _shaped(crop, mask, hi, darken)
    return hi


def _same(a: str, b: str) -> bool:
    return brand_colors._rgb(a) is not None and brand_colors._rgb(a) == brand_colors._rgb(b)


def _brand_pair(p: Placement, ink: str, backdrop: str, palette: list[str]) -> bool:
    """Short bold copy where ink and backing are each a brand colour or white/
    black, and at least one is a brand colour (green on white, white on green)."""
    role = (p.role or "").lower()
    if not any(r in role for r in BRAND_PAIR_ROLES):
        return False
    brand = [c for c in palette or [] if not any(_same(c, n) for n in NEUTRALS)]

    def is_brand(c: str) -> bool:
        return any(_same(c, b) for b in brand)

    def allowed(c: str) -> bool:
        return is_brand(c) or any(_same(c, n) for n in NEUTRALS)

    return allowed(ink) and allowed(backdrop) and (is_brand(ink) or is_brand(backdrop))


def replacement_ink(under: float, palette: list[str], target: float) -> str:
    """The ink to use when the planned one cannot read: a brand colour that
    reaches `target` (the most contrasting), else white when it reaches it,
    else black when it does, else whichever of the two contrasts more."""
    def ratio(h: str) -> float:
        return backing.wcag_ratio(brand_colors.luminance(h), under)

    brand = [h for h in palette or [] if isinstance(h, str) and brand_colors._rgb(h)
             and not any(_same(h, n) for n in NEUTRALS)]
    good = [h for h in brand if ratio(h) >= target]
    if good:
        return max(good, key=ratio)
    for neutral in NEUTRALS:  # white first: a dark scene with white type reads as designed
        if ratio(neutral) >= target:
            return neutral
    return max(NEUTRALS, key=ratio)


def _fix_text(arr: np.ndarray, p: Placement, brief: Brief, palette: list[str]) -> list[str]:
    ink = _ink(p)
    if ink is None:
        return []
    target = text_target(p)
    inks = list(palette or [])
    backdrop = _backdrop(p, brief.placements)
    if backdrop is not None:  # a card: the paint is not behind the letters
        under = brand_colors.luminance(backdrop)
        if _brand_pair(p, ink, backdrop, inks):
            target = min(target, BRAND_PAIR_TARGET)
        if backing.wcag_ratio(brand_colors.luminance(ink), under) >= target:
            return []
        p.style = {**(p.style or {}), "color": replacement_ink(under, inks, target)}
        return [f"{p.role}: ink {ink} → {p.style['color']} to read on its {backdrop} backing"]
    H, W = arr.shape[:2]
    box = _box(p.rect, W, H)
    if box[2] <= box[0] or box[3] <= box[1]:
        return []
    under = _median_lum(arr[box[1]:box[3], box[0]:box[2]])
    if backing.wcag_ratio(brand_colors.luminance(ink), under) >= target:
        return []
    strength = _tone_shape(arr, box, ink, target)
    if strength is not None:
        return [f"{p.role}: paint toned {round(strength * 100)}% under the copy to reach {target}:1"]
    new_ink = replacement_ink(under, inks, target)
    p.style = {**(p.style or {}), "color": new_ink}
    notes = [f"{p.role}: ink {ink} → {new_ink} (an invisible tone could not reach {target}:1)"]
    if backing.wcag_ratio(brand_colors.luminance(new_ink), under) < target:
        strength = _tone_shape(arr, box, new_ink, target)
        if strength is not None:
            notes.append(f"{p.role}: paint toned {round(strength * 100)}% under the copy to reach {target}:1")
    return notes


# ── art: colourway sibling, else a sticker outline ────────────────────────

def _art_masks(png: str, w: int, h: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, int] | None:
    """(asset rgb padded, edge mask, ring mask, pad) at the placed size."""
    try:
        art = Image.open(png).convert("RGBA").resize((max(1, w), max(1, h)), Image.LANCZOS)
    except (OSError, ValueError) as e:
        log.warning("art separation skipped for %s: %s", png, e)
        return None
    band = int(min(6, max(2, round(0.03 * min(w, h)))))
    padded = Image.new("RGBA", (w + 2 * band, h + 2 * band), (0, 0, 0, 0))
    padded.paste(art, (band, band))
    alpha = padded.split()[3].point(lambda v: 255 if v >= 128 else 0)
    opaque = np.asarray(alpha) > 0
    inner = np.asarray(alpha.filter(ImageFilter.MinFilter(2 * band + 1))) > 0
    outer = np.asarray(alpha.filter(ImageFilter.MaxFilter(2 * band + 1))) > 0
    rgb = np.asarray(padded.convert("RGB"), dtype=np.float64)
    return rgb, opaque & ~inner, outer & ~opaque, band


def _separation(canvas_rgb: np.ndarray, p: Placement, png: str) -> tuple[float, float] | None:
    """(ΔE between the art's edge and the paint ring around it, ring luminance)."""
    H, W = canvas_rgb.shape[:2]
    ox, oy, nw, nh = asset_paste_box(p, png, W, H)
    masks = _art_masks(png, int(nw), int(nh))
    if masks is None:
        return None
    rgb, edge, ring, pad = masks
    x0, y0 = int(ox) - pad, int(oy) - pad
    cx0, cy0 = max(0, x0), max(0, y0)
    cx1, cy1 = min(W, x0 + ring.shape[1]), min(H, y0 + ring.shape[0])
    if cx1 <= cx0 or cy1 <= cy0:
        return None
    ring_sub = ring[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
    paint = canvas_rgb[cy0:cy1, cx0:cx1][ring_sub]
    if not edge.any() or paint.size == 0:
        return None
    de = float(np.linalg.norm(rgb_to_lab(rgb[edge]).mean(0) - rgb_to_lab(paint).mean(0)))
    return de, float(np.median(backing._lum(paint.astype(np.float32))))


def _swap_asset(brief: Brief, old_id: str, new_id: str, p: Placement) -> None:
    for s in brief.slots:  # the selected-assets sheet shows what actually ships
        if s.asset_id == old_id:
            s.asset_id = new_id
    p.asset_id = new_id


def _outline_width(p: Placement, W: int, H: int) -> int:
    short = min(float(p.rect[2]) * W, float(p.rect[3]) * H)
    return int(min(10, max(3, round(short * 0.025))))


def _fix_art(canvas_rgb: np.ndarray, p: Placement, brief: Brief, by_id: dict, catalog: list, palette: list[str]) -> list[str]:
    from ..ingest.groups import colorway_siblings

    a = by_id.get(p.asset_id)
    if a is None or not a.png or not Path(a.png).exists():
        return []
    sep = _separation(canvas_rgb, p, a.png)
    if sep is None or sep[0] >= ART_MIN_DELTA_E:
        return []
    scored = [(s_sep[0], s) for s in colorway_siblings(catalog, a)
              if s.id != a.id and s.png and Path(s.png).exists()
              and (s_sep := _separation(canvas_rgb, p, s.png)) is not None]
    if scored:
        de, best = max(scored, key=lambda x: x[0])
        if de >= ART_MIN_DELTA_E:
            _swap_asset(brief, a.id, best.id, p)
            return [f"{p.role}: {a.colorway or a.id} → {best.colorway or best.id} colourway (ΔE {sep[0]:.0f} → {de:.0f} on the paint)"]
    H, W = canvas_rgb.shape[:2]
    color = backing.best_ink(sep[1], list(palette or []))
    p.style = {**(p.style or {}), "outline": {"color": color, "width": _outline_width(p, W, H)}}
    return [f"{p.role}: sticker outline {color} (art ΔE {sep[0]:.0f} from the paint around it)"]


# ── entry point ────────────────────────────────────────────────────────────

def _save(arr: np.ndarray, bg_path: str) -> None:
    im = Image.fromarray(arr.astype(np.uint8))
    if Path(bg_path).suffix.lower() in (".jpg", ".jpeg"):
        im.save(bg_path, quality=95)
    else:
        im.save(bg_path)


def _canvas_rgb(arr: np.ndarray, brief: Brief) -> np.ndarray:
    W, H = canvas_size(getattr(brief, "ratio", None) or "1:1")
    if arr.shape[1] == W and arr.shape[0] == H:
        return arr.astype(np.float64)
    im = Image.fromarray(arr.astype(np.uint8)).resize((W, H), Image.LANCZOS)
    return np.asarray(im, dtype=np.float64)


def enforce_readability(bg_path: str, brief: Brief, catalog: list, palette: list[str]) -> list[str]:
    """Make every text, element and logo read on the painted background.
    Mutates brief placements/slots in place, rewrites `bg_path` when the paint
    is tone-shaped; returns one human note per action (empty: nothing needed)."""
    arr = np.asarray(Image.open(bg_path).convert("RGB"), dtype=np.float32).copy()
    original = arr.copy()
    notes: list[str] = []
    for p in brief.placements:
        if p.kind == "text" and (p.content or "").strip():
            notes += _fix_text(arr, p, brief, palette)
    if not np.array_equal(arr, original):
        _save(arr, bg_path)
    notes += backing.fit_logo_colorway(bg_path, brief, catalog)
    by_id = {a.id: a for a in catalog}
    canvas_rgb = _canvas_rgb(arr, brief)
    for p in brief.placements:
        if p.kind == "image" and "logo" not in (p.role or "") and not (p.style or {}).get("outline"):
            notes += _fix_art(canvas_rgb, p, brief, by_id, catalog, palette)
    for n in notes:
        log.info("readability: %s", n)
    return notes
