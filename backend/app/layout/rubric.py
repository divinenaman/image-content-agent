"""Layout rubric: atomic yes/no checks on a finished ad; code tallies, the model looks.

The judge measures the result against the plan. The vision card (code only
formats it) carries the designer's idea, treatment, focal point, reading order,
the ground the copy rests on, and each piece's reason and stage. Questions are
written from the plan's own words: does box 2 sit in "the white hearth"? A
piece the plan says nothing about gets the generic question for its kind. Each
vote also names the single biggest gap between the plan and the ad.

The ad is shown with every unit (the copy column, each art piece, the logo) in
a numbered box. The vision model answers short yes/no questions about each box,
phrased relative to the scene (never left/right), VOTES times; the majority
answer per question counts. Code measures only facts it can measure exactly:
a unit past the canvas edge, copy contrast on its paint. Overlap is not one of
them: text or a logo over a painted element can be design, so whether it hides
the story is the model's question.

`better` compares the ad before and after a round of fixes; the fixes stay
only when most votes prefer the after layout.

A check fails when the majority answer is the question's bad answer. The fix
step (rubric_fix.py) works from the failed checks; nothing here scores or
weighs them.
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .. import llm
from ..compose.backing import text_contrasts
from ..models import Brief, Placement
from .onbg import _bounds, _units

log = logging.getLogger("ica.rubric")

VOTES = 3
MIN_CONTRAST = 3.0  # WCAG: below this a text is hard to read on its paint
EDGE = 0.03  # a unit past this inset from the canvas edge is off the canvas
BOX_RGB = (255, 0, 255)


@dataclass(frozen=True)
class Question:
    key: str
    applies: tuple[str, ...]  # unit kinds it is asked of: copy, art, logo (empty: asked once)
    text: str  # "{n}" is the box number
    bad: str  # the answer that fails the check


UNIT_QUESTIONS = (
    # overlap alone is no fault: a piece layered over an element on purpose, with what
    # matters still visible, is design
    Question("hides_story", ("copy", "art", "logo"),
             "Does box {n} hide something the viewer needs to see to get the picture's story: a face, "
             "a hand, the main object or what it is doing? A piece over a calm part of the scene, or "
             "layered over an element with its key part still in view, does not hide it.", "yes"),
    Question("floats", ("art",),
             "Does the object in box {n} hang in the air with nothing in the scene under it, behind it "
             "or holding it?", "yes"),
    Question("reads", ("copy",),
             "Can every word inside box {n} be read at a glance, standing out clearly from the paint "
             "behind it?", "no"),
    Question("logo_clear", ("logo",),
             "Is the logo in box {n} easy to see, standing apart from painted things of a similar "
             "colour?", "no"),
)
PAINT_QUESTIONS = (
    Question("lettering", (), "Does the second image (the painting alone) show any letters, numbers, "
                              "words, signs or labels anywhere, even tiny or garbled?", "yes"),
    Question("artefacts", (), "Does the second image show stray blobs, smudges, halo or glow patches, "
                              "or two copies of the same object?", "yes"),
)
PAINT_FLAGS = tuple(q.key for q in PAINT_QUESTIONS) + ("shows_scene",)  # noted, never fixed by moving pieces

RUBRIC_SYSTEM = """You check a finished social ad against the plan its designer made: a painting with
design pieces laid on top. On the first image each piece sits inside a numbered magenta box (the boxes
are only markers, not part of the ad). The second image is the painting alone, before the pieces were
placed.

Answer every question with "yes" or "no" by looking at the images. Judge only what each question asks.
Then name the single biggest gap between the plan and this ad in one sentence, as a designer would
("the CTA sits at the top; the plan puts it at the bottom"), or "" when the ad matches the plan.
Return JSON only: {"answers": {"<question id>": "yes" or "no"}, "gap": "<one sentence or empty>"}"""


def kind_of(uid: str) -> str:
    return "copy" if uid.startswith("copy") else "logo" if uid == "logo" else "art"


def _centre(r: list[float]) -> tuple[float, float]:
    return r[0] + r[2] / 2, r[1] + r[3] / 2


def _inside(pt: tuple[float, float], r: list[float]) -> bool:
    return r[0] <= pt[0] <= r[0] + r[2] and r[1] <= pt[1] <= r[1] + r[3]


def piece_units(placements: list[Placement]) -> dict[str, list[Placement]]:
    """Every copy piece is its own unit (copy, copy2, ... top to bottom): the plan gives
    each one its own reason and place. A shape travels with the words it backs (a pill
    under its CTA), else with the nearest words. Art and the logo as `_units` has them."""
    units = _units(placements)
    copy = units.pop("copy", [])
    texts = sorted((p for p in copy if p.kind == "text"), key=lambda p: (p.rect[1], p.rect[0]))
    groups = [[t] for t in texts]
    for shape in (p for p in copy if p.kind != "text"):
        if not groups:
            groups.append([shape])
            continue
        home = next((g for g in groups if _inside(_centre(g[0].rect), shape.rect)), None)
        if home is None:
            cx, cy = _centre(shape.rect)
            home = min(groups, key=lambda g: abs(_centre(g[0].rect)[0] - cx) + abs(_centre(g[0].rect)[1] - cy))
        home.append(shape)
    named = {("copy" if i == 0 else f"copy{i + 1}"): g for i, g in enumerate(groups)}
    return {**named, **units}


def numbered(placements: list[Placement]) -> dict[int, tuple[str, list[Placement]]]:
    """Box number -> (unit id, its placements): each copy piece first, then art, then the logo."""
    return {n: (uid, unit) for n, (uid, unit) in enumerate(piece_units(placements).items(), 1)}


GENERIC = {q.key: q for q in UNIT_QUESTIONS}


def _stage(unit: list[Placement]) -> str:
    return next((str((p.style or {}).get("stage") or "").strip() for p in unit
                 if str((p.style or {}).get("stage") or "").strip()), "")


def _why(unit: list[Placement]) -> str:
    return "; ".join(dict.fromkeys(p.why.strip() for p in unit if (p.why or "").strip()))


def _first_sentence(text: str) -> str:
    return (text or "").strip().split(". ")[0].strip().rstrip(".")


def _unit_questions(n: int, uid: str, unit: list[Placement], brief: Brief | None) -> dict[str, Question]:
    """The plan's question where the plan says something about this unit, else the generic one."""
    kind, stage, why = kind_of(uid), _stage(unit), _why(unit)
    ground = (brief.copy_ground or "").strip() if brief else ""
    out = {}
    def add(key, text, bad):
        out[f"{n}.{key}"] = Question(key, (kind,), text, bad)
    if kind == "copy":
        add("reads", GENERIC["reads"].text, "no")
        if ground:
            add("on_ground", f'Does the text in box {{n}} rest on {ground}, as the plan says?', "no")
    if kind == "art":
        if stage:
            add("on_stage", f'Does the piece in box {{n}} sit on or in {stage}, as the plan says?', "no")
        else:
            add("floats", GENERIC["floats"].text, "yes")
    if kind == "logo":
        add("logo_clear", GENERIC["logo_clear"].text, "no")
    if why:
        add("as_planned", f'The plan says box {{n}} is: "{why}". Does it sit where and how that plan means?', "no")
    elif not (kind == "copy" and ground):
        add("hides_story", GENERIC["hides_story"].text, "yes")
    return out


def questions_for(boxes: dict[int, tuple[str, list[Placement]]], brief: Brief | None = None) -> dict[str, Question]:
    """Question id -> question: "<box>.<key>" per unit, the key alone for the whole ad and the painting."""
    out = {}
    for n, (uid, unit) in boxes.items():
        out.update(_unit_questions(n, uid, unit, brief))
    if brief and (brief.focal or "").strip():
        out["focal_first"] = Question("focal_first", (), f"Is this the first thing the eye lands on in the ad: "
                                                         f"{brief.focal.strip()}?", "no")
    if brief and (brief.composition or "").strip():
        out["reading_order"] = Question("reading_order", (), f"Does the ad read in the order the plan gives: "
                                                             f"{brief.composition.strip()}?", "no")
    scene = _first_sentence(brief.bg_prompt) if brief else ""
    if scene:
        out["shows_scene"] = Question("shows_scene", (), f"Does the second image (the painting alone) show "
                                                         f"what the plan asked the painter for: {scene}?", "no")
    out.update({q.key: q for q in PAINT_QUESTIONS})
    return out


def vision_card(brief: Brief, boxes: dict[int, tuple[str, list[Placement]]]) -> str:
    """The plan as the designer wrote it, for every judge call: what the ad should be."""
    lines = ["THE PLAN (what the designer meant this ad to be):"]
    for label, value in (("Idea", brief.idea), ("Story", brief.story), ("Treatment", brief.image_plan),
                         ("Focal point", brief.focal), ("Composition and reading order", brief.composition),
                         ("The copy rests on", brief.copy_ground)):
        if (value or "").strip():
            lines.append(f"- {label}: {value.strip()}")
    for n, (uid, unit) in boxes.items():
        what = " / ".join(p.content for p in unit if p.kind == "text" and p.content)[:120] or uid
        bits = [f"Box {n} ({kind_of(uid)}: {what})"]
        if _why(unit):
            bits.append(f"meant as: {_why(unit)}")
        if _stage(unit):
            bits.append(f"sits on: {_stage(unit)}")
        lines.append("- " + "; ".join(bits))
    return "\n".join(lines)


def marked(preview: str, boxes: dict[int, list[float]], suffix: str = "boxes") -> str:
    """The ad with each rect outlined and numbered (the tag sits just outside the box)."""
    im = Image.open(preview).convert("RGB")
    im.thumbnail((1024, 1024))
    d = ImageDraw.Draw(im)
    W, H = im.size
    font = ImageFont.load_default(size=max(14, W // 28))
    for label, (x, y, w, h) in boxes.items():
        box = [x * W, y * H, (x + w) * W, (y + h) * H]
        d.rectangle(box, outline=BOX_RGB, width=3)
        ty = box[1] - font.size - 6 if box[1] > font.size + 8 else box[3] + 2
        d.text((box[0] + 2, ty), str(label), fill=BOX_RGB, font=font, stroke_width=2, stroke_fill=(0, 0, 0))
    out = Path(preview).with_name(f"{Path(preview).stem}_{suffix}.jpg")
    im.save(out, quality=88)
    return str(out)


def _answer(v) -> str | None:
    s = str(v).strip().lower()
    return s if s in ("yes", "no") else None


def tally(votes: list[dict], qs: dict[str, Question]) -> dict[str, bool]:
    """Question id -> failed, by majority of the usable answers (a tie or no answer passes)."""
    out = {}
    for qid, q in qs.items():
        said = [a for a in (_answer(v.get(qid)) for v in votes) if a]
        bad = sum(a == q.bad for a in said)
        out[qid] = bad * 2 > len(said)
    return out


def ask(preview: str, bg_path: str, boxes: dict[int, tuple[str, list[Placement]]], brief: Brief | None = None,
        votes: int = VOTES) -> tuple[dict[str, bool], list[str]]:
    """The model's checks, VOTES answers each, and the gaps the votes name.
    Raises RuntimeError when no answer is usable."""
    qs = questions_for(boxes, brief)
    listed = "\n".join(f"{qid}: {q.text.replace('{n}', qid.split('.')[0])}" for qid, q in qs.items())
    card = vision_card(brief, boxes) + "\n\n" if brief else ""
    parts = [{"type": "text", "text": f"{card}Questions (id: question):\n{listed}"},
             llm.img_part(marked(preview, {n: _bounds(u) for n, (_, u) in boxes.items()})),
             {"type": "text", "text": "The painting alone:"}, llm.img_part(bg_path, detail="low")]
    def vote(i: int) -> dict | None:
        try:
            reply = llm.parse_json_reply(llm.chat_vision(RUBRIC_SYSTEM, parts, json_mode=True, attempts=2))
        except Exception as e:  # noqa: BLE001 - provider errors vary; one lost vote, the others still count
            log.warning("rubric vote %d failed (%s)", i + 1, str(e)[:80])
            return None
        return reply if isinstance(reply.get("answers"), dict) else None

    with ThreadPoolExecutor(max_workers=max(1, votes)) as ex:  # the votes are independent: ask at once
        got = [r for r in ex.map(vote, range(votes)) if r is not None]
    if not got:
        raise RuntimeError("rubric: no usable answer from the vision model")
    gaps = list(dict.fromkeys(str(r.get("gap") or "").strip() for r in got if str(r.get("gap") or "").strip()))
    return tally([r["answers"] for r in got], qs), gaps


def measured(bg_path: str, placements: list[Placement], boxes: dict[int, tuple[str, list[Placement]]]) -> dict[str, bool]:
    """Facts code measures, as failed checks: off_canvas, low_contrast (copy)."""
    rects = {n: _bounds(u) for n, (_, u) in boxes.items()}
    contrast = text_contrasts(bg_path, placements)
    index = {id(p): i for i, p in enumerate(placements)}
    out = {}
    for n, (uid, unit) in boxes.items():
        x, y, w, h = rects[n]
        out[f"{n}.off_canvas"] = x < EDGE or y < EDGE or x + w > 1 - EDGE or y + h > 1 - EDGE
        if kind_of(uid) == "copy":
            cs = [contrast[index[id(p)]] for p in unit if id(p) in index and contrast[index[id(p)]] is not None]
            out[f"{n}.low_contrast"] = bool(cs) and min(cs) < MIN_CONTRAST
    return out


def check(preview: str, bg_path: str, brief: Brief, votes: int = VOTES) -> tuple[dict[str, bool], list[str]]:
    """Every check on the ad as it stands (the model's and the measured ones), and the plan gaps."""
    boxes = numbered(brief.placements)
    verdict, gaps = ask(preview, bg_path, boxes, brief, votes)
    return {**verdict, **measured(bg_path, brief.placements, boxes)}, gaps


def layout_failures(verdict: dict[str, bool]) -> list[str]:
    """Failed checks that a layout fix can address (the painting's own flags excluded)."""
    return sorted(k for k, v in verdict.items() if v and k not in PAINT_FLAGS)


def by_box(failed: list[str]) -> dict[int, list[str]]:
    """"2.floats" -> {2: ["floats"]}."""
    out: dict[int, list[str]] = {}
    for k in failed:
        box, _, key = k.partition(".")
        if box.isdigit():
            out.setdefault(int(box), []).append(key)
    return out


COMPARE_SYSTEM = """You are a senior art director choosing between two layouts of the same social ad:
the same painting, the same words and brand pieces, placed differently. When the designer's plan is
given, pick the layout closer to that plan that also works as a finished ad.

Pick the layout that works better as a finished ad: every word reads at a glance, nothing hides what the
picture is about, and every piece looks placed on purpose as part of the composition (resting on, framed
by or layered with the scene), not dropped on or crowded. Overlap is fine when it looks intended.
Return JSON only: {"better": "1" or "2", "why": "<short>"}"""


def better(before: str, after: str, card: str = "", votes: int = VOTES) -> bool:
    """True when most votes prefer the after layout. The two are shown in swapped order
    on alternate votes, so a judge that always names one position cannot win it; a tie,
    a lost vote or no answer keeps the before layout."""
    def vote(i: int) -> str | None:
        first, second = (after, before) if i % 2 else (before, after)
        parts = [{"type": "text", "text": (card + "\n\n" if card else "") + "Layout 1:"}, llm.img_part(first),
                 {"type": "text", "text": "Layout 2:"}, llm.img_part(second)]
        try:
            reply = llm.parse_json_reply(llm.chat_vision(COMPARE_SYSTEM, parts, json_mode=True, attempts=2))
        except Exception as e:  # noqa: BLE001 - provider errors vary; one lost vote, the others still count
            log.warning("compare vote %d failed (%s)", i + 1, str(e)[:80])
            return None
        said = str(reply.get("better") or "").strip()
        return {"1": first, "2": second}.get(said)

    with ThreadPoolExecutor(max_workers=max(1, votes)) as ex:
        picks = list(ex.map(vote, range(votes)))
    for_after = sum(p == after for p in picks)
    return for_after * 2 > votes


def summary(verdict: dict[str, bool]) -> str:
    return json.dumps(layout_failures(verdict))
