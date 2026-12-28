"""Layout rubric: atomic yes/no checks on a finished ad; code tallies, the model looks.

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
from .onbg import _bounds
from .refine import review_units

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
PAINT_FLAGS = tuple(q.key for q in PAINT_QUESTIONS)

RUBRIC_SYSTEM = """You check a finished social ad: a painting with design pieces laid on top. On the
first image each piece sits inside a numbered magenta box (the boxes are only markers, not part of the
ad). The second image is the painting alone, before the pieces were placed.

Answer every question with "yes" or "no" by looking at the images. Judge only what each question asks.
Return JSON only: {"answers": {"<question id>": "yes" or "no"}}"""


def kind_of(uid: str) -> str:
    return "copy" if uid.startswith("copy") else "logo" if uid == "logo" else "art"


def numbered(placements: list[Placement]) -> dict[int, tuple[str, list[Placement]]]:
    """Box number -> (unit id, its placements): copy first (copy spread over the canvas is
    one box per block), then art, then the logo."""
    return {n: (uid, unit) for n, (uid, unit) in enumerate(review_units(placements).items(), 1)}


def questions_for(boxes: dict[int, tuple[str, list[Placement]]]) -> dict[str, Question]:
    """Question id -> question: "<box>.<key>" per unit, the key alone for the painting."""
    out = {f"{n}.{q.key}": q for n, (uid, _) in boxes.items() for q in UNIT_QUESTIONS
           if kind_of(uid) in q.applies}
    out.update({q.key: q for q in PAINT_QUESTIONS})
    return out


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


def ask(preview: str, bg_path: str, boxes: dict[int, tuple[str, list[Placement]]], votes: int = VOTES) -> dict[str, bool]:
    """The model's checks, VOTES answers each. Raises RuntimeError when no answer is usable."""
    qs = questions_for(boxes)
    listed = "\n".join(f"{qid}: {q.text.format(n=qid.split('.')[0])}" for qid, q in qs.items())
    parts = [{"type": "text", "text": f"Questions (id: question):\n{listed}"},
             llm.img_part(marked(preview, {n: _bounds(u) for n, (_, u) in boxes.items()})),
             {"type": "text", "text": "The painting alone:"}, llm.img_part(bg_path, detail="low")]
    def vote(i: int) -> dict | None:
        try:
            reply = llm.parse_json_reply(llm.chat_vision(RUBRIC_SYSTEM, parts, json_mode=True, attempts=2))
        except Exception as e:  # noqa: BLE001 - provider errors vary; one lost vote, the others still count
            log.warning("rubric vote %d failed (%s)", i + 1, str(e)[:80])
            return None
        return reply["answers"] if isinstance(reply.get("answers"), dict) else None

    with ThreadPoolExecutor(max_workers=max(1, votes)) as ex:  # the votes are independent: ask at once
        got = [a for a in ex.map(vote, range(votes)) if a is not None]
    if not got:
        raise RuntimeError("rubric: no usable answer from the vision model")
    return tally(got, qs)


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


def check(preview: str, bg_path: str, brief: Brief, votes: int = VOTES) -> dict[str, bool]:
    """Every check on the ad as it stands: the model's and the measured ones."""
    boxes = numbered(brief.placements)
    return {**ask(preview, bg_path, boxes, votes), **measured(bg_path, brief.placements, boxes)}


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
the same painting, the same words and brand pieces, placed differently.

Pick the layout that works better as a finished ad: every word reads at a glance, nothing hides what the
picture is about, and every piece looks placed on purpose as part of the composition (resting on, framed
by or layered with the scene), not dropped on or crowded. Overlap is fine when it looks intended.
Return JSON only: {"better": "1" or "2", "why": "<short>"}"""


def better(before: str, after: str, votes: int = VOTES) -> bool:
    """True when most votes prefer the after layout. The two are shown in swapped order
    on alternate votes, so a judge that always names one position cannot win it; a tie,
    a lost vote or no answer keeps the before layout."""
    def vote(i: int) -> str | None:
        first, second = (after, before) if i % 2 else (before, after)
        parts = [{"type": "text", "text": "Layout 1:"}, llm.img_part(first),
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
