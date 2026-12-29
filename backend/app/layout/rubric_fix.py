"""Fixing what the layout rubric (rubric.py) found: the model picks from a menu.

For each box with failed checks code builds the menu of fixes it can apply
exactly: copy moves to one of a few calm spots it computes (lettered boxes);
art and the logo move to any of a grid of lettered points over the picture,
since art belongs on a painted thing (a hearth, a shelf), not in calm space;
one step smaller (art, logo); recolour the copy to the ink that reads best on
its paint; or keep. The model sees the plan (the vision card), the gaps the
check named, the ad, the problems and the menu, and picks the option that
brings the ad closer to the plan. A painting that misses the plan is noted,
never answered by moving pieces. Nothing is dropped or added here: which pieces the ad holds is
the planner's call (its picture).

After a round of fixes the ad is rendered again and the model compares it with
the ad before the round (rubric.better); the round is kept only when most
votes prefer it, otherwise every placement goes back to how it was. A count of
failed answers is no proof that the ad got better. Code never chooses a fix
and never scores a layout.
"""
from __future__ import annotations

import logging
import string
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import config, llm
from ..compose.backing import best_ink, ink_is_light, under_luminance
from ..models import Brief, Placement
from .onbg import MARGIN, _bounds, _describe, busyness, candidate_spots
from .refine import ReviewNotes
from .rubric import PAINT_FLAGS, better, by_box, check, kind_of, layout_failures, marked, numbered, vision_card

log = logging.getLogger("ica.rubric")

MOVE_SPOTS = 3  # calm spots offered to copy
GRID = 5  # art and logo: GRID x GRID points over the picture
DOT = 0.02  # a point is drawn as a small lettered box
NEAR = 0.08  # a spot this close (|dx| + |dy|) to where the unit is now is no move
SMALLER = 0.8

PROBLEMS = {
    "hides_story": "it hides something the viewer needs to see to get the picture's story",
    "on_stage": "it is not on the painted thing the plan sets it on",
    "on_ground": "the copy does not rest on the ground the plan gives it",
    "as_planned": "it does not sit where and how the plan means it",
    "floats": "it floats with nothing in the scene holding it",
    "reads": "its words do not read at a glance",
    "logo_clear": "the logo is hard to see against the paint",
    "off_canvas": "it runs past the canvas edge (measured)",
    "low_contrast": "its text has low contrast on the paint under it (measured)",
}

FIX_SYSTEM = """You are a senior art director bringing a social ad closer to its designer's plan. The
first image is the ad with the piece to fix in a numbered magenta box; lettered magenta boxes are places
that piece could move to at the same size, and small lettered squares are points its centre could move
to. You get the plan, the gaps a check found, the problems with this piece and a menu of fixes.

Pick the ONE option that brings the ad closest to the plan (the piece on the thing the plan sets it on,
the reading order the plan gives) while the picture's main subject stays the star. Pick "keep" only
when every other option takes the ad further from the plan.
Return JSON only: {"choice": "<option id>", "why": "<short>"}"""


@dataclass
class Option:
    id: str
    label: str
    action: str  # move, scale, ink, keep
    box: int = 0
    rect: list[float] = field(default_factory=list)


def _what(uid: str, unit: list[Placement], cat: dict) -> str:
    return "the copy column" if kind_of(uid) == "copy" else f"{kind_of(uid)}: {_describe(uid, unit, cat)['what']}"


def unit_options(n: int, uid: str, unit: list[Placement], problems: list[str], others: list[list[float]],
                 busy) -> list[Option]:
    """The fixes code can apply to one unit."""
    x, y, w, h = _bounds(unit)
    kind = kind_of(uid)
    if kind == "copy":
        spots = [s for s in candidate_spots(busy, w, h, avoid=others, k=MOVE_SPOTS + 1)
                 if abs(s[0] - x) + abs(s[1] - y) >= NEAR][:MOVE_SPOTS]
        opts = [Option(L, f"move it to box {L}", "move", n, s) for L, s in zip(string.ascii_uppercase, spots)]
    else:
        opts = [Option(L, f"move its centre to point {L}", "move", n, s)
                for L, s in zip(string.ascii_uppercase, _grid_spots(x, y, w, h))]
    if kind != "copy":
        opts.append(Option("smaller", "make it one step smaller, centred where it is", "scale", n))
    if kind == "copy" and {"reads", "low_contrast"} & set(problems):
        opts.append(Option("ink", "recolour its text to the ink that reads best on the paint under it", "ink", n))
        opts.append(Option("scrim", "add a soft translucent backing panel behind the text so it reads cleanly", "scrim", n))
    return opts + [Option("keep", "leave it as it is", "keep")]


def _grid_spots(x: float, y: float, w: float, h: float) -> list[list[float]]:
    """The unit's rect re-centred on each grid point (kept on the canvas), its own spot left out."""
    out = []
    for j in range(GRID):
        for i in range(GRID):
            cx, cy = (i + 0.5) / GRID, (j + 0.5) / GRID
            nx = min(max(cx - w / 2, MARGIN), 1 - MARGIN - w)
            ny = min(max(cy - h / 2, MARGIN), 1 - MARGIN - h)
            if abs(nx - x) + abs(ny - y) >= NEAR and [nx, ny, w, h] not in out:
                out.append([nx, ny, w, h])
    return out


def _drawn(o: Option) -> list[float]:
    """A point option is drawn as a small square at the centre it moves to."""
    if not o.label.startswith("move its centre"):
        return o.rect
    x, y, w, h = o.rect
    return [x + w / 2 - DOT / 2, y + h / 2 - DOT / 2, DOT, DOT]


def choose(preview: str, n: int, problems: list[str], opts: list[Option], boxes: dict, cat: dict,
           card: str = "", gaps: list[str] | tuple = ()) -> Option:
    """The model's pick; "keep" when the answer names no option."""
    uid, unit = boxes[n]
    drawn = {n: _bounds(unit), **{o.id: _drawn(o) for o in opts if o.action == "move"}}
    plan = (card + "\n") if card else ""
    if gaps:
        plan += "Gaps between the plan and the ad: " + " | ".join(gaps) + "\n"
    text = (f"{plan}Box {n} holds {_what(uid, unit, cat)}.\nProblems: {'; '.join(PROBLEMS.get(p, p) for p in problems)}.\nOptions:\n"
            + "\n".join(f"- {o.id}: {o.label}" for o in opts))
    parts = [{"type": "text", "text": text}, llm.img_part(marked(preview, drawn, suffix=f"fix_{n}"))]
    by_id = {o.id.lower(): o for o in opts}
    try:
        reply = llm.parse_json_reply(llm.chat_vision(FIX_SYSTEM, parts, json_mode=True, attempts=2))
    except Exception as e:  # noqa: BLE001 - provider errors vary; no answer keeps the unit as it is
        log.warning("rubric fix for box %d unanswered (%s)", n, str(e)[:80])
        return by_id["keep"]
    return by_id.get(str(reply.get("choice") or "").strip().lower(), by_id["keep"])


def _move(unit: list[Placement], nx: float, ny: float, scale: float = 1.0) -> None:
    x, y, _, _ = _bounds(unit)
    for q in unit:
        qx, qy, qw, qh = q.rect
        q.rect = [nx + (qx - x) * scale, ny + (qy - y) * scale, qw * scale, qh * scale]


def apply(brief: Brief, bg_path: str, boxes: dict, opt: Option) -> str:
    """Apply one picked option to the brief's placements; a note for the job log ("" for keep)."""
    if opt.action == "keep":
        return ""
    uid, unit = boxes[opt.box]
    if opt.action == "move":
        _move(unit, opt.rect[0], opt.rect[1])
    elif opt.action == "scale":
        x, y, w, h = _bounds(unit)
        nw, nh = w * SMALLER, h * SMALLER
        nx = min(max(x + (w - nw) / 2, MARGIN), 1 - MARGIN - nw)
        ny = min(max(y + (h - nh) / 2, MARGIN), 1 - MARGIN - nh)
        _move(unit, nx, ny, SMALLER)
    elif opt.action == "ink":
        for p in unit:
            if p.kind == "text":
                ink = best_ink(under_luminance(bg_path, p, brief.placements), list(brief.palette or []))
                p.style = {**(p.style or {}), "color": ink}
    elif opt.action == "scrim":
        x, y, w, h = _bounds(unit)
        pad_x, pad_y = 0.025, 0.02
        sx = max(MARGIN, x - pad_x)
        sy = max(MARGIN, y - pad_y)
        sw = min(1 - MARGIN - sx, w + 2 * pad_x)
        sh = min(1 - MARGIN - sy, h + 2 * pad_y)
        inks = [str((p.style or {}).get("color") or "") for p in unit if p.kind == "text"]
        light_ink = any(ink_is_light(c) for c in inks)
        fill = "#0F172AB8" if light_ink else "#FFFFFFD9"
        scrim = Placement(
            kind="shape",
            role="scrim",
            rect=[sx, sy, sw, sh],
            why="soft backing panel so copy reads cleanly over textured background",
            style={"shape": "rect", "fill": fill, "radius": 18},
        )
        first_idx = min(brief.placements.index(p) for p in unit)
        brief.placements.insert(first_idx, scrim)
    return f"rubric: {uid} {opt.label}"


def fix_round(bg_path: str, brief: Brief, preview: str, failed: list[str], cat: dict,
              gaps: list[str] | tuple = ()) -> list[str]:
    """One fix per failing box, each picked by the model from its menu."""
    busy = busyness(bg_path)
    boxes = numbered(brief.placements)
    notes = []
    for n, problems in sorted(by_box(failed).items()):
        if n not in boxes:
            continue
        uid, unit = boxes[n]
        others = [_bounds(u) for m, (_, u) in boxes.items() if m != n]  # current spots: earlier fixes count
        opts = unit_options(n, uid, unit, problems, others, busy)
        if len(opts) < 2:
            continue
        card = vision_card(brief, boxes)
        note = apply(brief, bg_path, boxes, choose(preview, n, problems, opts, boxes, cat, card, gaps))
        if note:
            notes.append(note)
    return notes


def rubric_review(
    bg_path: str,
    brief: Brief,
    catalog: list,
    workdir: Path,
    vid: str,
    render: Callable[[str, Brief, Path], object],
    rounds: int | None = None,
) -> ReviewNotes:
    """Check, fix, compare; a round stays only when the model prefers it. Notes
    for the job log; `.flags` carry the painting's own checks (lettering, artefacts)."""
    rounds = config.MAX_JUDGE_ROUNDS if rounds is None else rounds
    cat = {a.id: a for a in catalog or []}
    notes = ReviewNotes(flags={k: False for k in PAINT_FLAGS})
    notes.paint_gaps = []
    preview = Path(workdir) / f"{vid}_rubric0.png"
    render(bg_path, brief, preview)
    try:
        verdict, gaps = check(str(preview), bg_path, brief)
    except Exception as e:  # noqa: BLE001 - an unusable judge keeps the layout as it stands
        notes.append(f"rubric: judge unavailable ({str(e)[:60]})")
        return notes
    notes.flags = {k: bool(verdict.get(k)) for k in PAINT_FLAGS}
    notes.paint_gaps = list(gaps) if verdict.get("shows_scene") else []  # what a repaint must get right
    if any(notes.flags.values()):
        notes.append("rubric: painting flagged (" + ", ".join(k for k, v in notes.flags.items() if v) + ")")
    for r in range(1, rounds + 1):
        failed = layout_failures(verdict)
        if not failed:
            notes.append(f"rubric round {r}: every check passed")
            break
        notes.append(f"rubric round {r}: failed {', '.join(failed)}")
        if gaps:
            notes.append(f"rubric round {r}: gaps: {' | '.join(gaps)}")
        saved = [p.model_copy(deep=True) for p in brief.placements]
        card = vision_card(brief, numbered(brief.placements))
        applied = fix_round(bg_path, brief, str(preview), failed, cat, gaps)
        if not applied:
            notes.append(f"rubric round {r}: every unit kept as it is")
            break
        fixed = Path(workdir) / f"{vid}_rubric{r}.png"
        render(bg_path, brief, fixed)
        if not better(str(preview), str(fixed), card=card):
            brief.placements = saved
            notes.append(f"rubric round {r}: reverted (the layout before the fixes reads better)")
            break
        notes += applied
        preview = fixed
        if r == rounds:
            break
        try:
            verdict, gaps = check(str(preview), bg_path, brief)
        except Exception as e:  # noqa: BLE001 - the kept fixes stand; no further round
            notes.append(f"rubric round {r + 1}: judge unavailable ({str(e)[:60]})")
            break
    return notes
