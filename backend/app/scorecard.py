"""Scorecard: fixed briefs, generated end to end, graded against the reference bar.

Run it with scripts/scorecard.py. Each finished design is scored 1-10 by a
vision judge on the craft dimensions that separate a template from a designed
piece. When reference boards are given, the judge sees one as the 9-10 bar.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from . import llm

log = logging.getLogger("ica.scorecard")

DIMENSIONS = ("idea", "typography", "composition", "imagery", "brand", "overall")

BRIEFS = [
    {"id": "newyear_story", "ratio": "9:16", "brief": "New Year resolution Instagram story: Learn a language in 2027, 5 minutes a day"},
    {"id": "streak_poster", "ratio": "4:5", "brief": "Poster for the 30-day streak challenge: keep your streak alive every day in January, win a badge"},
    {"id": "stats_infographic", "ratio": "4:5", "brief": "Infographic: how people learn languages — 5 stats about daily learning habits"},
    {"id": "launch_ad", "ratio": "1:1", "brief": "Ad announcing a new feature: practice real conversations with an AI partner"},
    {"id": "summer_social", "ratio": "1:1", "brief": "Social post for summer: learn a language before your holiday, 15 minutes a day"},
    {"id": "banner_offer", "ratio": "16:9", "brief": "Web banner: 50% off the yearly plan this week only, code LEARN50"},
]

JUDGE_SYSTEM = """You are a demanding creative director grading a finished marketing design.
Score each dimension 1-10. Calibrate hard: 9-10 = the work of a top agency (like the reference board, if shown);
6-7 = competent but template-like; 3-4 = amateur; 1-2 = broken.
- idea: one clear visual idea that makes the message land, not just a nice scene with a headline on top
- typography: expressive, well set display type with clear hierarchy; no clashes, cramped or tiny text
- composition: strong focal point, balance, deliberate negative space, nothing colliding or floating
- imagery: quality and coherence of the picture and how text and art interact
- brand: feels like the brand (palette, tone, assets used well)
- overall: would this run as is
The brief: {brief}
Output ONLY JSON: {{"idea": n, "typography": n, "composition": n, "imagery": n, "brand": n, "overall": n,
 "best": "<one line: what works>", "worst": "<one line: the biggest problem>"}}"""


def score_design(image: str, brief: str, reference: str | None = None) -> dict:
    """{dimension: 1-10, best, worst} for one design; {} when the judge fails."""
    parts = [{"type": "text", "text": "The design to grade:"}, llm.img_part(image)]
    if reference:
        parts += [{"type": "text", "text": "Reference board (the 9-10 bar):"}, llm.img_part(reference, detail="low")]
    try:
        raw = llm.chat_vision(JUDGE_SYSTEM.format(brief=brief), parts, json_mode=True)
        data = json.loads(re.search(r"\{[\s\S]*\}", raw).group(0))
    except Exception as e:  # one unreadable answer must not sink the scorecard
        log.warning("judge failed for %s: %s", image, str(e)[:120])
        return {}
    out = {}
    for d in DIMENSIONS:
        try:
            out[d] = max(1.0, min(10.0, float(data.get(d))))
        except (TypeError, ValueError):
            out[d] = None
    out["best"], out["worst"] = str(data.get("best") or "")[:200], str(data.get("worst") or "")[:200]
    return out


def summarise(rows: list[dict]) -> dict:
    """Mean per dimension over the scored rows (None when nothing scored)."""
    means = {}
    for d in DIMENSIONS:
        vals = [r["scores"][d] for r in rows if r.get("scores", {}).get(d) is not None]
        means[d] = round(sum(vals) / len(vals), 2) if vals else None
    return means


def report(rows: list[dict], means: dict, label: str) -> str:
    """The scorecard as markdown."""
    head = "| brief | variant | " + " | ".join(DIMENSIONS) + " | worst |\n|" + "---|" * (len(DIMENSIONS) + 3)
    lines = [f"# Scorecard — {label}", "", "**Mean:** " + ", ".join(f"{d} {v}" for d, v in means.items()), "", head]
    for r in rows:
        s = r.get("scores") or {}
        cells = " | ".join(str(s.get(d, "")) for d in DIMENSIONS)
        lines.append(f"| {r['brief_id']} | [{r['variant']}]({r['image']}) | {cells} | {s.get('worst', r.get('error', ''))} |")
    return "\n".join(lines) + "\n"


def reference_strip(folder: str | Path, out: Path) -> str | None:
    """One column of the first reference board, as the judge's calibration image."""
    from PIL import Image

    boards = sorted(Path(folder).expanduser().glob("*.png"))
    if not boards:
        return None
    im = Image.open(boards[0]).convert("RGB")
    w, h = im.size
    im.crop((0, int(h * 0.05), w // 3, h)).save(out, quality=85)
    return str(out)
