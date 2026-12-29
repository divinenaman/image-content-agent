"""Layout on top of a painted background (background-first trajectory).

The painting comes first; the design is then set where the painting leaves
room for it. A busyness map (local edge energy) of the image tells where the
calm areas are:

- the copy block (text, its pills and cards) moves as ONE group — spacing
  kept — to the calmest position that fits it, preferring the zone the
  strategy reserved for copy;
- each art piece moves to the calmest spot that fits it and stays clear of
  the copy block;
- the logo is left to the design-system pass (a free corner).

`vision_place` is the first choice: a vision model looks at the painting and
places the units like an art director. The copy is one designed column
(system.copy_column); the model picks its spot from numbered candidates code
computes on the calm areas, never free coordinates. Art and logo answers that
are missing or clash fall back to the calm-area search per unit.

Sizes are kept: the design-system pass sets type and spacing afterwards.
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

from ..models import Brief, Placement
from .system import copy_column

BADGE_RATIO = 3.0  # a shape up to this many times its art's area is a badge, not a backdrop
MARGIN = 0.06
STEP = 0.02
ZONE_BIAS = 0.6  # the scene was painted to leave this zone open: trust it strongly
SPOTS = 5  # candidate spots for the copy column shown to the vision model
SPOT_APART = 0.15  # candidates differ by at least this (|dx| + |dy|), so each is a real choice


def busyness(bg_path: str, size: int = 160) -> np.ndarray:
    """0 (flat) .. 1 (busy) per cell: edge energy plus local colour variation
    (a smooth-shaded subject still has colour; an empty wall has neither)."""
    rgb = Image.open(bg_path).convert("RGB")
    rgb = rgb.resize((size, max(1, round(size * rgb.height / rgb.width))))
    grey = rgb.convert("L")
    edges = np.asarray(grey.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(3)), dtype=np.float32)
    arr = np.asarray(rgb, dtype=np.float32)
    mean = np.asarray(rgb.filter(ImageFilter.GaussianBlur(6)), dtype=np.float32)
    var = np.sqrt(((arr - mean) ** 2).sum(axis=2))
    var = np.asarray(Image.fromarray(np.clip(var, 0, 255).astype("uint8")).filter(ImageFilter.GaussianBlur(4)), dtype=np.float32)
    e = edges / max(1e-6, float(edges.max()))
    v = var / max(1e-6, float(var.max()))
    return 0.6 * e + 0.4 * v


def _mean(busy: np.ndarray, rect: list[float]) -> float:
    H, W = busy.shape
    x, y, w, h = rect
    x0, y0 = int(max(0, x) * W), int(max(0, y) * H)
    x1, y1 = max(x0 + 1, int(min(1, x + w) * W)), max(y0 + 1, int(min(1, y + h) * H))
    return float(busy[y0:y1, x0:x1].mean())


def _zone_score(rect: list[float], zone: str) -> float:
    """0 inside the reserved zone direction, up to 1 far from it."""
    if not zone:
        return 0.0
    cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    want_x = 0.25 if "left" in zone else 0.75 if "right" in zone else cx
    want_y = 0.25 if "top" in zone else 0.75 if "bottom" in zone else cy
    return min(1.0, abs(cx - want_x) + abs(cy - want_y))


def _overlap(a: list[float], b: list[float]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _bounds(ps: list[Placement]) -> list[float]:
    x0 = min(p.rect[0] for p in ps)
    y0 = min(p.rect[1] for p in ps)
    x1 = max(p.rect[0] + p.rect[2] for p in ps)
    y1 = max(p.rect[1] + p.rect[3] for p in ps)
    return [x0, y0, x1 - x0, y1 - y0]


def candidate_spots(busy: np.ndarray, w: float, h: float, zone: str = "", avoid: list[list[float]] = (),
                    k: int = SPOTS) -> list[list[float]]:
    """Up to k places for a w x h box inside the margins, calmest first (the
    reserved zone breaks near-ties), each at least SPOT_APART from the others
    and clear of `avoid`. Options for the vision model to choose from."""
    scored = []
    for y in np.arange(MARGIN, max(MARGIN, 1 - MARGIN - h) + 1e-9, STEP):
        for x in np.arange(MARGIN, max(MARGIN, 1 - MARGIN - w) + 1e-9, STEP):
            r = [float(x), float(y), w, h]
            if any(_overlap(r, a) for a in avoid):
                continue
            z = _zone_score(r, zone)
            scored.append((_mean(busy, r) * (1 + ZONE_BIAS * z) + 0.15 * z, r))
    scored.sort(key=lambda t: t[0])
    picked: list[list[float]] = []
    for _, r in scored:
        if all(abs(r[0] - q[0]) + abs(r[1] - q[1]) >= SPOT_APART for q in picked):
            picked.append(r)
            if len(picked) == k:
                break
    return picked


def _best_spot(busy: np.ndarray, w: float, h: float, zone: str = "", avoid: list[list[float]] = ()) -> list[float]:
    best, best_score = None, 1e9
    xs = np.arange(MARGIN, max(MARGIN, 1 - MARGIN - w) + 1e-9, STEP)
    ys = np.arange(MARGIN, max(MARGIN, 1 - MARGIN - h) + 1e-9, STEP)
    for y in ys:
        for x in xs:
            r = [float(x), float(y), w, h]
            if any(_overlap(r, a) for a in avoid):
                continue
            # the reserved zone wins among similarly calm spots, but a clearly
            # calmer area wins if the painter did not leave the zone open
            z = _zone_score(r, zone)
            score = _mean(busy, r) * (1 + ZONE_BIAS * z) + 0.15 * z
            if score < best_score:
                best, best_score = r, score
    return best or [MARGIN, MARGIN, w, h]


def _is_copy(p: Placement, copy_rects: list[list[float]]) -> bool:
    if p.kind == "text":
        return True
    if p.kind == "shape":  # pills and cards that hold copy travel with it
        return any(_overlap(p.rect, r) for r in copy_rects)
    return False


def _holds(shape: Placement, p: Placement) -> bool:
    x, y, w, h = p.rect
    sx, sy, sw, sh = shape.rect
    inter = max(0.0, min(x + w, sx + sw) - max(x, sx)) * max(0.0, min(y + h, sy + sh) - max(y, sy))
    return inter >= 0.6 * max(1e-9, w * h)


def place_prep(brief: Brief, apart: bool = False) -> list[Placement]:
    """A copy of the placements without planned backdrops (the painting is the
    backdrop), the copy set as one column (system.copy_column), or with `apart`
    as the blocks the plan drew (a CTA it set at the bottom stays a block)."""
    ps = [p.model_copy(deep=True) for p in brief.placements]
    # the painting replaces planned backdrops: a shape holding neither copy nor
    # art (a band, a colour block) would only cover the scene's subject
    content = [p for p in ps if p.kind in ("text", "image")]
    texts_now = [p for p in ps if p.kind == "text"]

    def keep(s: Placement) -> bool:
        if s.kind != "shape":
            return True
        if any(_holds(s, t) for t in texts_now):
            return True  # a card or pill holding copy
        art = [c for c in content if c.kind == "image" and _holds(s, c)]
        # a badge around art stays; a card many times the art's size is a backdrop
        return bool(art) and s.rect[2] * s.rect[3] <= BADGE_RATIO * sum(a.rect[2] * a.rect[3] for a in art)

    kept = [p for p in ps if keep(p)]
    cta_fill = next((str(r.get("hex") or "") for r in brief.palette_roles or []
                     if any(w in str(r.get("use") or "").lower() for w in ("cta", "button"))), "")
    return copy_column(kept, palette=list(brief.palette or []), cta_fill=cta_fill, apart=apart)


BUSY_COPY = 0.25  # copy on paint busier than this (0 flat .. 1 busiest) does not read as designed
CALMER = 0.5  # the copy moves only to a spot at most this busy relative to where it sits


def settle_copy(bg_path: str, brief: Brief) -> list[str]:
    """Layout-first, after painting: when the painter put busy detail under the
    copy, the copy block (text plus the pills and cards holding it) moves as one
    to the calmest open spot clear of the art and logo. Returns notes."""
    ps = brief.placements or []
    texts = [p.rect for p in ps if p.kind == "text" and (p.content or "").strip()]
    if not texts:
        return []
    copy = [p for p in ps if _is_copy(p, texts)]
    busy = busyness(bg_path)
    x, y, w, h = _bounds(copy)
    now = max(_mean(busy, p.rect) for p in copy if p.kind == "text")
    if now <= BUSY_COPY:
        return []
    avoid = [p.rect for p in ps if p.kind == "image"]
    nx, ny, _, _ = _best_spot(busy, w, h, avoid=avoid)
    dx, dy = nx - x, ny - y
    after = max(_mean(busy, [p.rect[0] + dx, p.rect[1] + dy, p.rect[2], p.rect[3]]) for p in copy if p.kind == "text")
    if after > CALMER * now or any(_overlap([nx, ny, w, h], a) for a in avoid):
        return []
    for p in copy:
        p.rect = [p.rect[0] + dx, p.rect[1] + dy, p.rect[2], p.rect[3]]
    return [f"copy moved off busy paint ({now:.2f} → {after:.2f}) to {nx:.2f},{ny:.2f}"]


def place(bg_path: str, brief: Brief) -> list[Placement]:
    busy = busyness(bg_path)
    ps = place_prep(brief)
    texts = [p.rect for p in ps if p.kind == "text"]
    copy = [p for p in ps if _is_copy(p, texts)]
    taken: list[list[float]] = []
    if copy:
        x, y, w, h = _bounds(copy)
        staged = [p.rect for p in ps if p.kind == "image" and str((p.style or {}).get("stage") or "").strip()]
        nx, ny, _, _ = _best_spot(busy, w, h, zone=brief.copy_zone, avoid=staged)
        for p in copy:
            p.rect = [p.rect[0] + nx - x, p.rect[1] + ny - y, p.rect[2], p.rect[3]]
        taken.append([nx, ny, w, h])
    for p in ps:
        if p.kind == "image" and "logo" not in p.role:
            if str((p.style or {}).get("stage") or "").strip():
                taken.append(p.rect)  # the scene was painted with its stage here: keep it
                continue
            holder = next((s for s in ps if s.kind == "shape" and s not in copy and _holds(s, p)), None)
            unit = [holder, p] if holder is not None else [p]
            x, y, w, h = _bounds(unit)
            nx, ny, _, _ = _best_spot(busy, w, h, avoid=taken)
            for q in unit:  # a card holding art travels with it
                q.rect = [q.rect[0] + nx - x, q.rect[1] + ny - y, q.rect[2], q.rect[3]]
            taken.append([nx, ny, w, h])
    return ps


# ── vision placement: an art director looks at the painting ──────────────────

VISION_SYSTEM = """You are a senior art director. You get a finished background illustration for a social
post (a faint grid marks positions: 0.0 is the left/top edge, 1.0 the right/bottom edge) and the design
units that will be laid on top of it. Place every unit ON this painting like a designer would:

- copy: the main text block, already designed. The painting shows numbered boxes, each a spot where
  the whole block fits. Pick the ONE spot where it reads best and the picture still tells its story: an
  even-toned area whose tone contrasts with its ink (dark ink on a light area, light ink on a dark
  area), never over a face, a person, the focal subject or busy detail, in balance with the subject.
- copy2, copy3, ...: copy the plan set apart from the main block (often the call to act). Place each
  where its "part" in the plan says (at the bottom for the thumb, beside the hero), on an even area
  where its words read, as x/y like art.
- art: brand illustrations. Put each where it belongs in the scene - on a surface, beside the subject,
  in open sky - near its painted stage if one is given. Never over a face or the copy. Never on an area
  of the same colour as the art, or it merges. A unit's "part" says what it does in the ad's story:
  place it where it plays that part (a payoff where the story ends, a proof beside what it proves).
- logo: where its "part" in the plan puts it (a corner it names), on a plain area that contrasts with
  the logo's colour; never touching a painted object of a similar colour.
- Units never overlap each other. Keep everything between 0.05 and 0.95.

Return JSON only: {"units": [{"id": "copy", "spot": <box number>, "why": "<short>"},
                             {"id": "<copy2.., art or logo unit id>", "x": <left 0..1>, "y": <top 0..1>, "why": "<short>"}]}
x and y are the unit's TOP-LEFT corner; its width and height stay as given."""


def _gridded(bg_path: str) -> str:
    """The painting with a faint labelled 0.1 grid, so positions can be read off."""
    from pathlib import Path

    from PIL import ImageDraw

    im = Image.open(bg_path).convert("RGB")
    im.thumbnail((768, 768))
    d = ImageDraw.Draw(im)
    W, H = im.size
    for k in range(1, 10):
        x, y = W * k / 10, H * k / 10
        d.line([(x, 0), (x, H)], fill=(255, 255, 255), width=1)
        d.line([(0, y), (W, y)], fill=(255, 255, 255), width=1)
        d.text((x + 2, 2), f"{k / 10:.1f}", fill=(255, 0, 255))
        d.text((2, y + 2), f"{k / 10:.1f}", fill=(255, 0, 255))
    out = Path(bg_path).with_name(Path(bg_path).stem + "_grid.jpg")
    im.save(out, quality=85)
    return str(out)


def _spotted(bg_path: str, spots: list[list[float]]) -> str:
    """The gridded painting with each candidate copy spot as a numbered box."""
    from pathlib import Path

    from PIL import ImageDraw, ImageFont

    im = Image.open(_gridded(bg_path)).convert("RGB")
    d = ImageDraw.Draw(im)
    W, H = im.size
    font = ImageFont.load_default(size=max(14, W // 24))
    for n, (x, y, w, h) in enumerate(spots, 1):
        box = [x * W, y * H, (x + w) * W, (y + h) * H]
        d.rectangle(box, outline=(255, 0, 255), width=3)
        d.text((box[0] + 6, box[1] + 4), str(n), fill=(255, 0, 255), font=font, stroke_width=2, stroke_fill=(0, 0, 0))
    out = Path(bg_path).with_name(Path(bg_path).stem + "_spots.jpg")
    im.save(out, quality=85)
    return str(out)


def _units(ps: list[Placement]) -> dict[str, list[Placement]]:
    """copy (texts + their pills/cards), each art piece (+ a badge holding it), the logo."""
    texts = [p.rect for p in ps if p.kind == "text"]
    copy = [p for p in ps if _is_copy(p, texts)]
    units: dict[str, list[Placement]] = {"copy": copy} if copy else {}
    n = 0
    for p in ps:
        if p.kind != "image":
            continue
        if "logo" in p.role:
            units["logo"] = [p]
            continue
        n += 1
        holder = next((s for s in ps if s.kind == "shape" and s not in copy and _holds(s, p)), None)
        units[f"art{n}"] = [holder, p] if holder is not None else [p]
    return units


def _describe(uid: str, unit: list[Placement], catalog: dict) -> dict:
    from ..compose.backing import ink_is_light

    x, y, w, h = _bounds(unit)
    d = {"id": uid, "w": round(w, 3), "h": round(h, 3), "planned_x": round(x, 3), "planned_y": round(y, 3)}
    if uid.startswith("copy"):
        head = next((p for p in unit if p.kind == "text"), None)
        ink = str((head.style or {}).get("color") or "") if head else ""
        d["ink"] = "light" if ink_is_light(ink) else "dark"
        d["text"] = " / ".join((p.content or "")[:40] for p in unit if p.kind == "text")
        part = "; ".join(dict.fromkeys(p.why.strip() for p in unit if p.kind == "text" and (p.why or "").strip()))
        if part:
            d["part"] = part[:160]  # what the plan means it to do and where
    else:
        art = next(p for p in unit if p.kind == "image")
        a = catalog.get(art.asset_id)
        d["what"] = (a.name if a else art.role).replace("_", " ")
        if a and a.colors:
            d["colours"] = a.colors[:3]
        stage = str((art.style or {}).get("stage") or "").strip()
        if stage:
            d["stage"] = stage
        if art.why:
            d["part"] = art.why[:120]  # its part in the story: placed where it plays it
    return d


def vision_place(
    bg_path: str, brief: Brief, catalog: list | None = None, sheet: str | None = None
) -> list[Placement] | None:
    """Ask the vision model to place the units on the painting. None when the
    answer is unusable (no copy position): the caller falls back to `place`."""
    import json

    from .. import llm

    from .refine import review_units

    ps = place_prep(brief, apart=True)
    units = review_units(ps)  # the main copy block, each copy block the plan set apart, art, the logo
    if "copy" not in units:
        return None
    cat = {a.id: a for a in (catalog or [])}
    desc = [_describe(uid, u, cat) for uid, u in units.items()]
    from pathlib import Path

    from .refine import plan_context

    busy = busyness(bg_path)
    _, _, cw, ch = _bounds(units["copy"])
    staged = [_bounds(u) for uid, u in units.items() if uid not in ("copy", "logo")
              and str((u[-1].style or {}).get("stage") or "").strip()]
    spots = candidate_spots(busy, cw, ch, zone=brief.copy_zone, avoid=staged)
    if not spots:
        return None
    listed = "; ".join(f"spot {n}: x {x:.2f}, y {y:.2f}" for n, (x, y, _, _) in enumerate(spots, 1))
    parts = [{"type": "text", "text": f"The creative plan:\n{plan_context(brief)}\nUnits:\n{json.dumps(desc)}\n"
                                      f"Copy column spots (numbered boxes on the painting, top-left corners): {listed}"},
             llm.img_part(_spotted(bg_path, spots))]
    if sheet and Path(sheet).exists():
        parts += [{"type": "text", "text": "The brand assets these units show:"}, llm.img_part(sheet)]
    raw = llm.chat_vision(VISION_SYSTEM, parts, json_mode=True, attempts=2)
    answer = {u.get("id"): u for u in (llm.parse_json_reply(raw).get("units") or []) if isinstance(u, dict)}
    try:
        n = int((answer.get("copy") or {})["spot"])
    except (KeyError, TypeError, ValueError):
        return None  # no usable spot: the caller falls back to the calm-area search
    if not 1 <= n <= len(spots):
        return None
    spot = spots[n - 1]
    answer["copy"] = {"x": spot[0], "y": spot[1]}
    taken: list[list[float]] = []
    blocks = [u for u in units if u.startswith("copy") and u != "copy"]
    order = (["copy"] + blocks + [u for u in units if not u.startswith("copy") and u != "logo"]
             + (["logo"] if "logo" in units else []))
    for uid in order:
        unit = units[uid]
        x, y, w, h = _bounds(unit)
        got = answer.get(uid) or {}
        try:
            nx = min(max(float(got["x"]), 0.05), max(0.05, 0.95 - w))
            ny = min(max(float(got["y"]), 0.05), max(0.05, 0.95 - h))
        except (KeyError, TypeError, ValueError):
            nx = ny = None
        if nx is None or any(_overlap([nx, ny, w, h], t) for t in taken):
            if uid == "copy":
                return None
            if uid in blocks and not any(_overlap([x, y, w, h], t) for t in taken):
                taken.append([x, y, w, h])  # no usable answer: the block keeps the plan's place
                continue
            if uid == "logo":
                continue  # the design-system pass finds the logo a free corner
            nx, ny, _, _ = _best_spot(busy, w, h, avoid=taken)  # unusable or clashing answer
        for q in unit:
            q.rect = [q.rect[0] + nx - x, q.rect[1] + ny - y, q.rect[2], q.rect[3]]
        taken.append([nx, ny, w, h])
    return ps
