"""Review on the painted background (both trajectories): placement and readability.

After the background is painted, the design is rendered, a vision judge compares
it with the creative plan and returns fixes (move, resize, drop) and recolours
(a text's ink, a pill's or card's fill); they are applied and the design is
rendered again, up to MAX_JUDGE_ROUNDS times. Each text's contrast on the paint
under it is measured in code and shown to the judge; when the judge is
unavailable and the readability pass (compose/readable.py) is missing, code
recolours an unreadable text (contrast < MIN_CONTRAST) itself, to the brand
colour (or black or white) that reads best. The first review also flags the
painting itself: painted lettering, and artefacts (blobs, spots, halo patches,
a doubled asset); the caller repaints a flagged variant.

The judge gets the whole plan (idea, insight, treatment, focal point, palette,
copy, each asset's planned stage) plus the selected-assets sheet, so it knows
what every piece looks like and where it was meant to live.

Limits that keep a bad answer from breaking a design:
- copy is never resized (type sizes come from the design system) and is locked
  in layout-first designs (the scene was painted around it, cards included),
  except to clear a face, a person or the focal subject the painter put under
  it (then it moves at most LAYOUT_FIRST_MAX_MOVE, like art);
- in layout-first designs art moves at most LAYOUT_FIRST_MAX_MOVE per round
  (its painted stage is where it was planned);
- a fix that leaves the canvas margins or overlaps another unit is skipped;
- only art can be dropped, never the copy or the logo.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Callable

from .. import config
from PIL import Image

from ..models import Brief, Placement
from .onbg import _bounds, _describe, _gridded, _overlap, _units

log = logging.getLogger("crux.refine")

MIN_SCALE, MAX_SCALE = 0.5, 1.5
MIN_LOGO_SCALE = 0.25  # a logo planned as a giant hero may need to become a sign-off
MARGIN = 0.03
LAYOUT_FIRST_MAX_MOVE = 0.2
# a locked copy unit may move when the fix clears what the painter put under it
MIN_CONTRAST = 3.0  # without a judge, a text below this on its paint is recoloured in code
CLEARS_SUBJECT = re.compile(r"\b(face|faces|person|people|subject|head|body|character|portrait|eyes)\b", re.I)

JUDGE_SYSTEM = """You are a senior art director reviewing a finished social post: a painted background
with the real design units (copy, brand art, logo) laid on top. A faint grid marks positions: 0.0 is the
left/top edge, 1.0 the right/bottom edge. You also get the creative plan and a sheet of the brand assets
used, so you know what each piece is and where the plan meant it to live.

Judge every unit against the plan and against craft:
- plan adherence: each art piece sits on its planned stage (on the surface, shelf, sky... it names), the
  focal point reads first, the eye path holds;
- relevance: a piece that has no believable place in this scene, or adds nothing to the idea, is dropped;
- visibility: nothing covers a face, a person or the focal subject; art does not merge with paint of the
  same colour;
- readability: every text reads at a glance on the pixels under it, a CTA label reads on its pill and the
  pill stands out from the scene. To fix it, prefer a recolour (a brand palette colour) over a move;
- scale and style: art is sized like an object in the scene (not huge, not lost); the logo is clear but
  not dominant unless the plan makes it the hero; nothing looks pasted on or floating.

User directions in the plan override the default craft rules above (e.g. a user who asked for a giant logo
gets a giant logo). When these conflict, this order wins: visibility (never over a face, a person or the focal subject) >
relevance > plan adherence > style. If the plan put a piece where the painting has a person, the plan
loses: shrink it or move it to real open space.

Hard limits (a fix that breaks one is refused): every unit stays inside 0.03..0.97 (nothing bleeds off the
canvas, even if the plan says so); units never overlap; copy keeps its size; units marked locked do not
move; art scales 0.5..1.5, the logo 0.25..1.5. When the painting has no room for a piece where the plan put
it, find the best real spot or shrink it; drop art only when it has no believable place at all.

Also inspect the painting itself, on the second image (the painting alone, before any unit was placed; when
it is missing, judge the painting around the units), never the placed units: text you see on the first image
that is a unit above (even small or rotated) is real copy, not painted lettering.
- lettering: any painted letters, numbers, words, signs, labels or sign-like marks anywhere in the painting
  (the real copy is placed on top; painted text is a defect even when it is garbled or tiny);
- artefacts: blobs, spots, smudges, halo or glow patches, blotchy light or dark patches, or a doubled copy of
  a placed asset (a second painted logo, character or object that repeats a unit).

Return JSON only:
{"ok": <true when nothing needs fixing>,
 "lettering": <true when the painting has any painted lettering or sign-like marks>,
 "artefacts": <true when the painting has blobs, spots, smudges, halo patches or a doubled asset>,
 "issues": ["<short>"],
 "fixes": [{"id": "<unit id>", "x": <new left 0..1>, "y": <new top 0..1>, "scale": <0.5..1.5, 1 = same>,
            "drop": <true to remove an art unit>, "why": "<short>"}],
 "recolor": [{"piece": "<a piece id listed in the units, e.g. p3>", "role": "<a unit role, for the logo or art>",
              "color": "<#hex ink, for text>",
              "fill": "<#hex, for a shape>", "colorway": "<one of the unit's colorways, for the logo or art>",
              "why": "<short>"}]}
x and y are the unit's new TOP-LEFT corner after scaling. Only list units that change. Recolours are
allowed on locked units too. Each text piece shows its measured contrast on the paint under it (WCAG ratio:
below 3 is hard to read, 4.5+ reads well); recolour a text by its piece id.{palette}"""


def plan_context(brief: Brief) -> str:
    """Everything the plan says about the finished image, as one prompt block."""
    copy = brief.copy
    lines = [
        ("Idea", brief.idea),
        ("Insight", brief.insight),
        ("Visual trend", brief.trend),
        ("Treatment (follow its intent)", brief.image_plan),
        ("Design language", "; ".join(f"{k}: {v}" for k, v in (brief.design_language or {}).items())),
        ("Composition", brief.composition),
        ("Focal point", brief.focal),
        ("Palette", ", ".join(brief.palette or [])),
        ("Headline", getattr(copy, "headline", "")),
        ("Scene", brief.bg_story),
        ("The user's request (what they ask for overrides default craft rules)", brief.use_case),
    ]
    return (
        "\n".join(f"{k}: {v}" for k, v in lines if v)
        + f"\nCanvas ratio: {brief.ratio}."
        + "\nNothing bleeds off the canvas: where the plan says a piece bleeds off an edge, it stays inside."
    )


COPY_BLOCK_GAP = 0.08  # copy pieces further apart than this (vertically) are separate blocks


def review_units(ps: list[Placement]) -> dict[str, list[Placement]]:
    """The units the judge moves: like `_units`, but copy spread over the canvas
    (a headline at the top, body and CTA at the bottom) is split into blocks
    copy, copy2, ... so one block can move without dragging the others."""
    units = _units(ps)
    copy = units.pop("copy", [])
    blocks: list[list[Placement]] = []
    for q in sorted(copy, key=lambda q: q.rect[1]):
        if blocks and q.rect[1] - _bounds(blocks[-1])[1] - _bounds(blocks[-1])[3] <= COPY_BLOCK_GAP:
            blocks[-1].append(q)
        else:
            blocks.append([q])
    out = {("copy" if i == 0 else f"copy{i + 1}"): b for i, b in enumerate(blocks)}
    return {**out, **units}


def _is_copy_unit(uid: str) -> bool:
    return uid.startswith("copy")


def piece_id(i: int) -> str:
    return f"p{i}"


def contrast_of(bg_path: str | None, brief: Brief) -> list[float | None]:
    """Per placement: its text's contrast on the painting (None when unknown)."""
    from ..compose.backing import text_contrasts

    if not bg_path or not Path(bg_path).exists():
        return [None] * len(brief.placements)
    try:
        return text_contrasts(bg_path, brief.placements)
    except (OSError, ValueError) as e:  # an unreadable painting: the judge looks for itself
        log.warning("refine: contrast not measured (%s)", str(e)[:80])
        return [None] * len(brief.placements)


def _piece_row(q: Placement, ref: str, contrast: float | None) -> dict:
    row = {"piece": ref, "role": q.role}
    if q.kind == "text":
        row["color"] = (q.style or {}).get("color")
        if contrast is not None:
            row["contrast"] = contrast
    else:
        row["fill"] = (q.style or {}).get("fill")
    return row


def _units_text(
    units: dict[str, list[Placement]], catalog: dict, locked: set[str],
    placements: list[Placement] | None = None, contrasts: list[float | None] | None = None,
) -> str:
    index = {id(p): i for i, p in enumerate(placements or [])}
    contrasts = contrasts or []
    rows = []
    for uid, unit in units.items():
        d = _describe(uid, unit, catalog)
        x, y, w, h = _bounds(unit)
        d.update({"x": round(x, 3), "y": round(y, 3), "w": round(w, 3), "h": round(h, 3)})
        d.pop("planned_x", None)
        d.pop("planned_y", None)
        pieces = []
        for q in unit:
            if q.kind not in ("text", "shape"):
                continue
            i = index.get(id(q))
            c = contrasts[i] if i is not None and i < len(contrasts) else None
            pieces.append(_piece_row(q, piece_id(i) if i is not None else q.role, c))
        if pieces:
            d["pieces"] = pieces
        img = next((q for q in unit if q.kind == "image"), None)
        a = catalog.get(img.asset_id) if img else None
        if a is not None:
            from ..ingest.groups import colorway_siblings

            ways = [s.colorway for s in colorway_siblings(list(catalog.values()), a) if s.colorway]
            if len(ways) > 1:
                d["role"], d["colorway"], d["colorways"] = img.role, a.colorway, ways
        if uid in locked:
            d["locked"] = ("position fixed: the scene was painted around it; it may move (at most "
                           f"{LAYOUT_FIRST_MAX_MOVE}) only to clear a face, a person or the focal subject, "
                           "and the fix's why must say so")
        rows.append(d)
    return json.dumps(rows)


def _move_unit(unit: list[Placement], nx: float, ny: float, scale: float) -> None:
    x, y, _, _ = _bounds(unit)
    for q in unit:
        qx, qy, qw, qh = q.rect
        q.rect = [nx + (qx - x) * scale, ny + (qy - y) * scale, qw * scale, qh * scale]


def apply_fixes(
    brief: Brief, fixes: list, trajectory: str, catalog: dict | None = None, refused: list[str] | None = None
) -> list[str]:
    """Apply the judge's fixes that stay within the limits; notes for the job log.

    Fixes are checked together, so a coordinated rearrangement works (shrink the
    logo, move the trophy into the space it freed): every valid proposal is laid
    out at once, then fixes that still overlap are reverted until none does.
    Each refused fix gets its reason appended to `refused`."""
    refused = refused if refused is not None else []
    units = review_units(brief.placements)
    locked = {u for u in units if _is_copy_unit(u)} if trajectory == "layout" else set()
    notes: list[str] = []
    dropped: set[int] = set()
    proposed: dict[str, tuple[list[float], float, str]] = {}  # uid -> (new bounds, scale, why)
    for fx in fixes or []:
        if not isinstance(fx, dict):
            continue
        uid = str(fx.get("id") or "")
        unit = units.get(uid)
        if not unit:
            continue
        why = str(fx.get("why") or "")[:80]
        if fx.get("drop"):
            if uid.startswith("art"):
                dropped.update(id(q) for q in unit)
                units.pop(uid)
                proposed.pop(uid, None)
                notes.append(f"refine: dropped {_name(uid, unit, catalog)} ({why})")
            continue
        if uid in locked and not CLEARS_SUBJECT.search(why):
            refused.append(f"{uid}: locked, it moves only to clear a face, a person or the focal subject")
            continue
        x, y, w, h = _bounds(unit)
        low = MIN_LOGO_SCALE if uid == "logo" else MIN_SCALE
        try:
            scale = 1.0 if _is_copy_unit(uid) else min(max(float(fx.get("scale") or 1), low), MAX_SCALE)
            nx, ny = float(fx.get("x", x)), float(fx.get("y", y))
        except (TypeError, ValueError):
            refused.append(f"{uid}: x, y and scale must be numbers")
            continue
        nw, nh = w * scale, h * scale
        if trajectory == "layout" and max(abs(nx - x), abs(ny - y)) > LAYOUT_FIRST_MAX_MOVE:
            refused.append(f"{uid}: moves at most {LAYOUT_FIRST_MAX_MOVE} (its stage was painted where it is)")
            continue
        if nw > 1 - 2 * MARGIN or nh > 1 - 2 * MARGIN:
            refused.append(f"{uid}: {nw:.2f} x {nh:.2f} is larger than the canvas inside its margins")
            continue
        # a position past the margin (a planned bleed) is pulled back inside
        nx = min(max(nx, MARGIN), 1 - MARGIN - nw)
        ny = min(max(ny, MARGIN), 1 - MARGIN - nh)
        if abs(nx - x) < 0.005 and abs(ny - y) < 0.005 and abs(scale - 1) < 0.02:
            continue
        proposed[uid] = ([nx, ny, nw, nh], scale, why)

    def layout() -> dict[str, list[float]]:
        return {k: proposed[k][0] if k in proposed else _bounds(u) for k, u in units.items()}

    while True:  # revert the worst clash until the proposed layout has none
        boxes = layout()
        clashes = {
            k: [o for o in boxes if o != k and _overlap(boxes[k], boxes[o])] for k in proposed
        }
        clashes = {k: v for k, v in clashes.items() if v}
        if not clashes:
            break
        worst = max(clashes, key=lambda k: len(clashes[k]))
        b = proposed.pop(worst)[0]
        refused.append(f"{worst}: [{b[0]:.2f}, {b[1]:.2f}, {b[2]:.2f}, {b[3]:.2f}] overlaps {', '.join(clashes[worst])}")
    for uid, (box, scale, why) in proposed.items():
        _move_unit(units[uid], box[0], box[1], scale)
        notes.append(f"refine: {_name(uid, units[uid], catalog)} moved/resized x{scale:.2f} ({why})")
    if dropped:
        brief.placements = [p for p in brief.placements if id(p) not in dropped]
    return notes


_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _swap_colorway(brief: Brief, role: str, want: str, catalog: list, why: str) -> list[str]:
    """An image (the logo, usually) switched to its sibling in the named colourway."""
    from ..ingest.groups import colorway_siblings

    by_id = {a.id: a for a in catalog or []}
    notes = []
    for p in [q for q in brief.placements if q.kind == "image" and q.role == role]:
        a = by_id.get(p.asset_id)
        sib = next((s for s in colorway_siblings(list(by_id.values()), a) if (s.colorway or "").lower() == want.lower()), None) if a else None
        if sib is None or sib.id == p.asset_id:
            continue
        for slot in brief.slots:  # the selected-assets sheet shows what ships
            if slot.asset_id == p.asset_id:
                slot.asset_id = sib.id
        p.asset_id = sib.id
        notes.append(f"refine: {role} colourway -> {want} ({why})")
    return notes


def _recolor_targets(brief: Brief, rc: dict) -> list[Placement]:
    """The one piece a recolour names by id; by role (every piece of it) only
    when the answer gives no usable piece id."""
    m = re.fullmatch(r"p(\d+)", str(rc.get("piece") or "").strip())
    if m and int(m.group(1)) < len(brief.placements):
        p = brief.placements[int(m.group(1))]
        return [p] if p.kind in ("text", "shape") else []
    role = str(rc.get("role") or "")
    return [p for p in brief.placements if p.role == role and p.kind in ("text", "shape")]


def apply_recolors(brief: Brief, recolors: list, catalog: list | None = None) -> list[str]:
    """A text's ink or a shape's fill (a real hex) by piece id (or role), or an
    image's colourway by role."""
    notes: list[str] = []
    for rc in recolors or []:
        if not isinstance(rc, dict):
            continue
        role = str(rc.get("role") or "")
        if rc.get("colorway"):
            notes += _swap_colorway(brief, role, str(rc["colorway"]), catalog or [], str(rc.get("why") or "")[:60])
            continue
        for p in _recolor_targets(brief, rc):
            role = p.role
            key = "color" if p.kind == "text" else "fill"
            hexv = str(rc.get(key) or "").strip()
            if not _HEX.match(hexv) or (p.style or {}).get(key) == hexv:
                continue
            p.style = {**(p.style or {}), key: hexv}
            notes.append(f"refine: {role} {key} -> {hexv} ({str(rc.get('why') or '')[:60]})")
    return notes


def fit_to_ink(brief: Brief, catalog: dict) -> None:
    """Shrink each asset box to the asset's visible ink, centred where it was.

    The renderer aspect-fits the ink inside the box, so the picture does not
    change; but a wide wordmark planned into a tall box no longer blocks the
    empty part of that box from the judge and the overlap checks."""
    from ..fidelity.typo import asset_ink_box
    from .canvas import _brief_size

    W, H = _brief_size(brief)
    for p in brief.placements:
        a = catalog.get(p.asset_id) if p.kind == "image" else None
        if not a or not getattr(a, "png", None) or (p.style or {}).get("rotation"):
            continue
        try:
            with Image.open(a.png) as im:
                sw, sh = im.size
            ax0, ay0, ax1, ay1 = asset_ink_box(a.png)
        except (OSError, ValueError):
            continue
        ink = ((ax1 - ax0) * sw) / max(1e-6, (ay1 - ay0) * sh)
        x, y, w, h = p.rect
        if ink <= 0 or w <= 0 or h <= 0:
            continue
        if (w * W) / (h * H) > ink:  # box wider than the ink
            nw = h * H * ink / W
            p.rect = [x + (w - nw) / 2, y, nw, h]
        else:
            nh = w * W / (ink * H)
            p.rect = [x, y + (h - nh) / 2, w, nh]


def _name(uid: str, unit: list[Placement], catalog: dict | None) -> str:
    art = next((p for p in unit if p.kind == "image"), None)
    a = (catalog or {}).get(art.asset_id) if art else None
    return f"{uid} ({a.name})" if a else uid


def judge(
    preview: str, brief: Brief, catalog: dict, trajectory: str, sheet: str | None, refused: list[str] = (),
    bg_path: str | None = None,
) -> dict:
    """The judge's answer. Raises (ValueError, RuntimeError) when there is no
    usable answer: the caller logs the judge as unavailable, never approved."""
    from .. import llm

    units = review_units(brief.placements)
    locked = {u for u in units if _is_copy_unit(u)} if trajectory == "layout" else set()
    text = (
        f"The creative plan:\n{plan_context(brief)}\n\n"
        f"Units now on the canvas (x, y = top-left; w, h = size; all 0..1):\n"
        f"{_units_text(units, catalog, locked, brief.placements, contrast_of(bg_path, brief))}"
    )
    if refused:
        text += "\n\nYour last fixes that were refused (propose a different fix for these):\n- " + "\n- ".join(refused)
    parts = [{"type": "text", "text": text}, llm.img_part(_gridded(preview))]
    if bg_path and Path(bg_path).exists():  # lettering and artefacts are judged on the paint alone
        parts += [{"type": "text", "text": "The painting alone, before the units were placed:"},
                  llm.img_part(bg_path, detail="low")]
    if sheet and Path(sheet).exists() and Path(sheet).stat().st_size:  # an old empty sheet is no image
        parts += [{"type": "text", "text": "The brand assets used in this design:"}, llm.img_part(sheet)]
    hexes = [h for h in (brief.palette or []) if isinstance(h, str)]
    palette = f"\nBrand palette for recolours: {', '.join(hexes)}." if hexes else ""
    raw = llm.chat_vision(JUDGE_SYSTEM.replace("{palette}", palette), parts, json_mode=True, attempts=2)
    return llm.parse_json_reply(raw)


PAINT_FLAGS = ("lettering", "artefacts")


class ReviewNotes(list):
    """Notes for the job log, plus `flags`: what the first review saw in the
    painting itself ({"lettering": bool, "artefacts": bool})."""

    def __init__(self, notes=(), flags: dict | None = None):
        super().__init__(notes)
        self.flags = dict(flags or {k: False for k in PAINT_FLAGS})


def _flag(v) -> bool:
    return v is True or (isinstance(v, str) and v.strip().lower() == "true")


def paint_flags(answer: dict) -> dict:
    """The judge's painting flags as real booleans (absent = False)."""
    return {k: _flag(answer.get(k)) for k in PAINT_FLAGS}


def _readable_available() -> bool:
    """True when the readability pass (compose/readable.py) exists: then it
    owns readability without a judge, and this module does not recolour."""
    import importlib.util

    return importlib.util.find_spec(f"{__package__.rsplit('.', 1)[0]}.compose.readable") is not None


def recolor_unreadable(bg_path: str, brief: Brief) -> list[str]:
    """Without a judge: each text below MIN_CONTRAST on its paint takes the
    brand colour (or black or white) that reads best there."""
    from ..compose.backing import best_ink, under_luminance

    notes = []
    for p, c in zip(brief.placements, contrast_of(bg_path, brief)):
        if c is None or c >= MIN_CONTRAST:
            continue
        ink = best_ink(under_luminance(bg_path, p, brief.placements), list(brief.palette or []))
        p.style = {**(p.style or {}), "color": ink}
        notes.append(f"refine: {p.role} ink -> {ink} (contrast {c:.1f} on the painting, no judge)")
    return notes


def refine(
    bg_path: str,
    brief: Brief,
    catalog: list,
    workdir: Path,
    vid: str,
    trajectory: str,
    render: Callable[[str, Brief, Path], object],
    sheet: str | None = None,
    rounds: int | None = None,
    fit: bool = True,
    refused_before: list[str] | None = None,
) -> ReviewNotes:
    """Render, judge, fix; at most `rounds` (MAX_JUDGE_ROUNDS) times. Notes for
    the job log; their `.flags` carry the first review's painting flags."""
    rounds = config.MAX_JUDGE_ROUNDS if rounds is None else rounds
    cat = {a.id: a for a in catalog or []}
    if fit:
        fit_to_ink(brief, cat)
    notes = ReviewNotes()
    refused: list[str] = list(refused_before or [])  # e.g. from the previous auto-fix on this draft
    for r in range(1, rounds + 1):
        preview = Path(workdir) / f"{vid}_refine{r}.png"
        render(bg_path, brief, preview)
        try:
            answer = judge(str(preview), brief, cat, trajectory, sheet, refused, bg_path=bg_path)
        except Exception as e:  # an unusable judge keeps the last placement
            notes.append(f"refine round {r}: judge unavailable ({str(e)[:60]})")
            if not _readable_available():  # else the readability pass owns it
                notes += recolor_unreadable(bg_path, brief)  # readability is still measured in code
            break
        if r == 1:
            notes.flags = paint_flags(answer)
            if any(notes.flags.values()):
                notes.append("refine round 1: painting flagged ("
                             + ", ".join(k for k, v in notes.flags.items() if v) + ")")
        issues = [str(i)[:80] for i in answer.get("issues") or []]
        if not (answer.get("fixes") or answer.get("recolor")):  # an "ok" with fixes still gets them
            notes.append(f"refine round {r}: approved" + (f" ({'; '.join(issues[:2])})" if issues else ""))
            break
        refused = []
        # recolours first: their piece ids index the placements before a drop
        applied = apply_recolors(brief, answer.get("recolor"), list(cat.values()))
        applied += apply_fixes(brief, answer.get("fixes"), trajectory, cat, refused)
        log.info("[%s] refine round %d: %d issues, %d fixes applied, %d refused", vid, r, len(issues), len(applied), len(refused))
        notes.append(f"refine round {r}: {'; '.join(issues[:3]) or 'fixes proposed'}")
        notes += applied + [f"refine: refused {x}" for x in refused]
        if not applied and not refused:
            break  # nothing usable and nothing to retry: another round sees the same design
    return notes


# ── on an edit draft (the layers manifest the editor works on) ──────────────

_MOVABLE = ("text", "image", "shape")


def refine_manifest(
    manifest: dict,
    plan: Brief | None,
    catalog: list,
    bg_path: str,
    workdir: Path,
    tag: str,
    trajectory: str,
    render: Callable[[dict, str, Path], object],
    sheet: str | None = None,
    rounds: int = 1,
    refused_before: list[str] | None = None,
) -> tuple[dict, list[str]]:
    """The same review on a draft's layers: layers in canvas px become placements,
    the judge's fixes come back as a new manifest (the input is not changed).

    Each layer keeps its own box: the fix (move + scale) found on the ink-tight
    box is applied to the layer's box, so a renderer that fits the whole file
    rather than its ink shows the same asset size as before."""
    W = float((manifest.get("canvas") or {}).get("w") or 1024)
    H = float((manifest.get("canvas") or {}).get("h") or 1024)
    layers = manifest.get("layers") or []
    idx = [
        i for i, l in enumerate(layers)
        if l.get("type") in _MOVABLE and l.get("visible") is not False
        and l.get("role") not in ("background", "design") and not l.get("locked")
    ]
    placements = []
    for i in idx:
        l = layers[i]
        x, y, w, h = (float(v) for v in l.get("bbox") or [0, 0, 0, 0])
        placements.append(Placement(
            kind=l["type"], role=str(l.get("role") or l["type"]), rect=[x / W, y / H, w / W, h / H],
            content=str(l.get("content") or ""), asset_id=str(l.get("asset_id") or ""), style=dict(l.get("style") or {}),
        ))
    ratio = str(manifest.get("ratio") or (plan.ratio if plan else "1:1"))
    if plan is not None:
        brief = plan.model_copy(update={"placements": placements, "ratio": ratio})
    else:
        from ..models import CopyBlock

        head = next((p.content for p in placements if p.kind == "text"), "")
        brief = Brief(job_id="", use_case="", ratio=ratio, copy=CopyBlock(headline=head), placements=placements)
    orig = [list(p.rect) for p in placements]
    fit_to_ink(brief, {a.id: a for a in catalog or []})
    base = [list(p.rect) for p in placements]
    keyed = list(zip(idx, placements, orig, base))

    def write(b: Brief) -> dict:
        alive = {id(p) for p in b.placements}
        new = dict(manifest)
        out_layers = [dict(l) for l in layers]
        gone = set()
        for i, p, o, bs in keyed:
            if id(p) not in alive:
                gone.add(i)
                continue
            s = p.rect[2] / bs[2] if bs[2] else 1.0
            nx = p.rect[0] + (o[0] - bs[0]) * s
            ny = p.rect[1] + (o[1] - bs[1]) * s
            out_layers[i]["bbox"] = [nx * W, ny * H, o[2] * s * W, o[3] * s * H]
            out_layers[i]["style"] = dict(p.style or {})  # recolours
        new["layers"] = [l for i, l in enumerate(out_layers) if i not in gone]
        return new

    notes = refine(
        bg_path, brief, catalog, workdir, tag, trajectory,
        render=lambda bg, b, out: render(write(b), bg, out), sheet=sheet, rounds=rounds, fit=False,
        refused_before=refused_before,
    )
    return write(brief), notes
