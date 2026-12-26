"""Fixing what the layout rubric (rubric.py) found: the model picks from a menu.

For each box with failed checks code builds the menu of fixes it can apply
exactly: move to one of a few calm spots it computes (shown as lettered
boxes), one step smaller (art, logo), drop (art only), recolour the copy to
the ink that reads best on its paint, or keep. The model sees the ad, the
problems and the menu, and picks one. A crowded ad gets a menu over the art
and the logo.

After a round of fixes the ad is rendered and checked again; the round is
kept only when fewer checks fail, otherwise every placement goes back to how
it was. Code never chooses a fix and never scores a layout.
"""
from __future__ import annotations

import logging
import string
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import config, llm
from ..compose.backing import best_ink, under_luminance
from ..models import Brief, Placement
from .onbg import MARGIN, _bounds, _describe, busyness, candidate_spots
from .refine import ReviewNotes
from .rubric import PAINT_FLAGS, by_box, check, kind_of, layout_failures, marked, numbered

log = logging.getLogger("ica.rubric")

MOVE_SPOTS = 3
NEAR = 0.08  # a spot this close (|dx| + |dy|) to where the unit is now is no move
SMALLER = 0.8

PROBLEMS = {
    "covers_subject": "it covers a face, a person or the main subject",
    "floats": "it floats with nothing in the scene holding it",
    "belongs": "it does not belong in the scene's world",
    "reads": "its words do not read at a glance",
    "logo_clear": "the logo is hard to see against the paint",
    "overlaps": "it overlaps another piece (measured)",
    "off_canvas": "it runs past the canvas edge (measured)",
    "low_contrast": "its text has low contrast on the paint under it (measured)",
    "crowded": "the pieces crowd the picture, so its main subject no longer stands out",
}

FIX_SYSTEM = """You are a senior art director fixing a social ad. The first image is the ad with the
piece to fix in a numbered magenta box; lettered magenta boxes, when shown, are places that piece could
move to at the same size. You get the problems a check found and a menu of fixes.

Pick the ONE option that best fixes the problems while the ad still tells its story and the picture's
main subject stays the star. Pick "keep" only when every other option makes the ad worse.
Return JSON only: {"choice": "<option id>", "why": "<short>"}"""


@dataclass
class Option:
    id: str
    label: str
    action: str  # move, scale, drop, ink, keep
    box: int = 0
    rect: list[float] = field(default_factory=list)


def _alive(boxes: dict, placements: list[Placement]) -> dict:
    here = {id(p) for p in placements}
    return {n: (uid, u) for n, (uid, u) in boxes.items() if all(id(p) in here for p in u)}


def _what(uid: str, unit: list[Placement], cat: dict) -> str:
    return "the copy column" if kind_of(uid) == "copy" else f"{kind_of(uid)}: {_describe(uid, unit, cat)['what']}"


def unit_options(n: int, uid: str, unit: list[Placement], problems: list[str], others: list[list[float]],
                 busy) -> list[Option]:
    """The fixes code can apply to one unit."""
    x, y, w, h = _bounds(unit)
    spots = [s for s in candidate_spots(busy, w, h, avoid=others, k=MOVE_SPOTS + 1)
             if abs(s[0] - x) + abs(s[1] - y) >= NEAR][:MOVE_SPOTS]
    opts = [Option(L, f"move it to box {L}", "move", n, s) for L, s in zip(string.ascii_uppercase, spots)]
    kind = kind_of(uid)
    if kind != "copy":
        opts.append(Option("smaller", "make it one step smaller, centred where it is", "scale", n))
    if kind == "art":
        opts.append(Option("drop", "take it out of the ad", "drop", n))
    if kind == "copy" and {"reads", "low_contrast"} & set(problems):
        opts.append(Option("ink", "recolour its text to the ink that reads best on the paint under it", "ink", n))
    return opts + [Option("keep", "leave it as it is", "keep")]


def ad_options(boxes: dict) -> list[Option]:
    """The fixes for a crowded ad: smaller art or logo, or an art piece dropped."""
    opts = []
    for n, (uid, _) in boxes.items():
        if kind_of(uid) == "copy":
            continue
        opts.append(Option(f"smaller {n}", f"make box {n} one step smaller", "scale", n))
        if kind_of(uid) == "art":
            opts.append(Option(f"drop {n}", f"take box {n} out of the ad", "drop", n))
    return opts + [Option("keep", "leave the ad as it is", "keep")]


def choose(preview: str, target: str, problems: list[str], opts: list[Option], boxes: dict, cat: dict) -> Option:
    """The model's pick; "keep" when the answer names no option."""
    if target == "ad":
        drawn = {n: _bounds(u) for n, (_, u) in boxes.items()}
        head = "The whole ad (every piece is in a numbered box)."
    else:
        uid, unit = boxes[int(target)]
        drawn = {int(target): _bounds(unit), **{o.id: o.rect for o in opts if o.action == "move"}}
        head = f"Box {target} holds {_what(uid, unit, cat)}."
    text = (f"{head}\nProblems: {'; '.join(PROBLEMS.get(p, p) for p in problems)}.\nOptions:\n"
            + "\n".join(f"- {o.id}: {o.label}" for o in opts))
    parts = [{"type": "text", "text": text}, llm.img_part(marked(preview, drawn, suffix=f"fix_{target}"))]
    by_id = {o.id.lower(): o for o in opts}
    try:
        reply = llm.parse_json_reply(llm.chat_vision(FIX_SYSTEM, parts, json_mode=True, attempts=2))
    except Exception as e:  # noqa: BLE001 - provider errors vary; no answer keeps the unit as it is
        log.warning("rubric fix for %s unanswered (%s)", target, str(e)[:80])
        return by_id["keep"]
    return by_id.get(str(reply.get("choice") or "").strip().lower(), by_id["keep"])


def _move(unit: list[Placement], nx: float, ny: float, scale: float = 1.0) -> None:
    x, y, _, _ = _bounds(unit)
    for q in unit:
        qx, qy, qw, qh = q.rect
        q.rect = [nx + (qx - x) * scale, ny + (qy - y) * scale, qw * scale, qh * scale]


def apply(brief: Brief, bg_path: str, boxes: dict, opt: Option) -> str:
    """Apply one picked option to the brief's placements; a note for the job log ("" for keep)."""
    if opt.action == "keep" or opt.box not in _alive(boxes, brief.placements):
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
    elif opt.action == "drop":
        gone = {id(p) for p in unit}
        brief.placements = [p for p in brief.placements if id(p) not in gone]
    elif opt.action == "ink":
        for p in unit:
            if p.kind == "text":
                ink = best_ink(under_luminance(bg_path, p, brief.placements), list(brief.palette or []))
                p.style = {**(p.style or {}), "color": ink}
    return f"rubric: {uid} {opt.label}"


def fix_round(bg_path: str, brief: Brief, preview: str, failed: list[str], cat: dict) -> list[str]:
    """One fix per failing box (the crowded ad last), each picked by the model."""
    busy = busyness(bg_path)
    boxes = numbered(brief.placements)
    notes = []
    for target, problems in sorted(by_box(failed).items(), key=lambda t: (t[0] == "ad", t[0])):
        live = _alive(boxes, brief.placements)
        if target == "ad":
            opts = ad_options(live)
        elif int(target) in live:
            n = int(target)
            uid, unit = live[n]
            others = [_bounds(u) for m, (_, u) in live.items() if m != n]
            opts = unit_options(n, uid, unit, problems, others, busy)
        else:
            continue
        if len(opts) < 2:
            continue
        note = apply(brief, bg_path, boxes, choose(preview, target, problems, opts, live, cat))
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
    """Check, fix, check again; a round stays only when fewer checks fail. Notes
    for the job log; `.flags` carry the painting's own checks (lettering, artefacts)."""
    rounds = config.MAX_JUDGE_ROUNDS if rounds is None else rounds
    cat = {a.id: a for a in catalog or []}
    notes = ReviewNotes()
    preview = Path(workdir) / f"{vid}_rubric0.png"
    render(bg_path, brief, preview)
    try:
        verdict = check(str(preview), bg_path, brief)
    except Exception as e:  # noqa: BLE001 - an unusable judge keeps the layout as it stands
        notes.append(f"rubric: judge unavailable ({str(e)[:60]})")
        return notes
    notes.flags = {k: bool(verdict.get(k)) for k in PAINT_FLAGS}
    if any(notes.flags.values()):
        notes.append("rubric: painting flagged (" + ", ".join(k for k, v in notes.flags.items() if v) + ")")
    for r in range(1, rounds + 1):
        failed = layout_failures(verdict)
        if not failed:
            notes.append(f"rubric round {r}: every check passed")
            break
        notes.append(f"rubric round {r}: failed {', '.join(failed)}")
        saved = [p.model_copy(deep=True) for p in brief.placements]
        applied = fix_round(bg_path, brief, str(preview), failed, cat)
        if not applied:
            notes.append(f"rubric round {r}: every unit kept as it is")
            break
        preview = Path(workdir) / f"{vid}_rubric{r}.png"
        render(bg_path, brief, preview)
        try:
            after = check(str(preview), bg_path, brief)
        except Exception as e:  # noqa: BLE001 - unverified fixes are not kept
            brief.placements = saved
            notes.append(f"rubric round {r}: recheck unavailable, fixes reverted ({str(e)[:60]})")
            break
        now = layout_failures(after)
        if len(now) >= len(failed):
            brief.placements = saved
            notes.append(f"rubric round {r}: reverted ({len(now)} checks failed after, {len(failed)} before)")
            break
        notes += applied
        verdict = after
    return notes
