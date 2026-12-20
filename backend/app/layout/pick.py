"""Pick the strongest variant the way a creative director would: by looking.

All finished composites go to the vision model in one call, numbered; it scores
each on a rubric (idea, distinctiveness, brand fit, craft, readability) and the
best total wins. With no usable answer the designs are measured instead
(copy on calm paint that reads, copy not stacked on art or logo) and the best
measure wins (never blocks delivery). A design whose painting failed (a flat fallback canvas) or whose
painting the review flagged (lettering, artefacts) never wins while a clean
one exists.
"""
from __future__ import annotations

import base64
import io
import logging
from pathlib import Path

from PIL import Image

from .. import llm
from ..models import Variant

log = logging.getLogger("crux.pick")

RUBRIC = ("idea", "distinctiveness", "brand_fit", "craft", "readability")

PICK_SYSTEM = """You are a creative director choosing which social design to publish.
You see several finished designs, numbered in order. Score every design 0-10 on each criterion:
- idea: a clear, relevant concept that stops the thumb, with one focal point that carries it;
- distinctiveness: it looks made for this brand and this brief, not a generic template or stock scene;
- brand fit: colours, logo, type and art style feel like the brand;
- craft: alignment, spacing, hierarchy, a polished painting with no painted letters, blobs, spots or
  doubled artwork;
- readability: every word reads at a glance on what is behind it; the CTA is obvious; nothing cut off,
  overlapping or crammed.
Reply ONLY JSON: {"scores": [{"design": <number>, "idea": n, "distinctiveness": n, "brand_fit": n,
"craft": n, "readability": n}, ...one per design], "why": "one line on why the winner wins"}"""

THUMB = 640  # long side sent to the judge: enough to read, small enough to be fast


def _part(path: str) -> dict:
    im = Image.open(path).convert("RGB")
    im.thumbnail((THUMB, THUMB))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}}


def _total(row: dict) -> float:
    return sum(float(row.get(k) or 0) for k in RUBRIC)


def _best(data: dict, n: int) -> int:
    """1-based number of the winning design: the best rubric total (first on a
    tie), or the first of a plain ranking."""
    rows = [r for r in data.get("scores") or [] if isinstance(r, dict)]
    if rows:
        best = max(rows, key=_total)  # max keeps the first of equal totals
        first = int(best["design"])
    else:
        first = int(data["ranking"][0])
    if not 1 <= first <= n:
        raise ValueError(f"design number out of range: {first}")
    return first


def _flagged(v: Variant, flags: dict | None) -> bool:
    return any(bool(x) for x in ((flags or {}).get(v.id) or {}).values())


def _candidates(variants: list[Variant], flags: dict | None) -> list[Variant]:
    """Clean designs (painted, unflagged) first; a flat fallback canvas or a
    flagged painting only competes when nothing clean exists."""
    ok = [v for v in variants if v.image]
    painted = [v for v in ok if not v.fill_error]
    clean = [v for v in painted if not _flagged(v, flags)]
    return clean or painted or ok


# ── measured fallback: no judge ─────────────────────────────────────────

W_READ, W_CALM, W_CLEAR = 0.45, 0.35, 0.20


def _bg_path(v: Variant) -> str | None:
    """The clean painting under the live layers (what build_manifest uses)."""
    cands = [v.history[0]] if v.history else []
    if v.image:
        cands.append(str(Path(v.image).parent / f"{v.id}_bg.png"))
    return next((c for c in cands if c and Path(c).is_file()), None)


def _overlap_area(a: list[float], b: list[float]) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def measure(v: Variant) -> float:
    """0..1: how well the copy reads (contrast against its target), how calm
    the paint under it is, and how clear it is of the placed art and logo."""
    from ..compose import backing, readable
    from . import onbg

    bg = _bg_path(v)
    ps = list(v.brief.placements) if v.brief else []
    texts = [p for p in ps if p.kind == "text" and (p.content or "").strip()]
    if not bg or not texts:
        return 0.0
    try:
        busy = onbg.busyness(bg)
        ratios = backing.text_contrasts(bg, ps)
    except (OSError, ValueError) as e:
        log.warning("could not measure %s: %s", v.id, e)
        return 0.0
    reads = [min(1.0, r / readable.text_target(p)) for p, r in zip(ps, ratios) if r is not None]
    calm = [1.0 - min(1.0, onbg._mean(busy, p.rect)) for p in texts]
    art = [p.rect for p in ps if p.kind == "image"]
    stacked = [sum(_overlap_area(t.rect, a) for a in art) / max(1e-9, t.rect[2] * t.rect[3]) for t in texts]
    clear = [1.0 - min(1.0, x) for x in stacked]
    mean = lambda xs: sum(xs) / len(xs) if xs else 0.0  # noqa: E731
    return W_READ * mean(reads) + W_CALM * mean(calm) + W_CLEAR * mean(clear)


def _measured_winner(ok: list[Variant], why: str) -> tuple[Variant, str]:
    scores = [measure(v) for v in ok]
    i = max(range(len(ok)), key=lambda k: scores[k])  # first of equal scores
    return ok[i], f"judge unavailable ({why[:60]}); measured best ({scores[i]:.2f}: copy contrast, calm, clear of art)"


def pick_winner(variants: list[Variant], use_case: str = "", flags: dict | None = None) -> tuple[Variant, str]:
    """`flags`: per variant id, the review's painting flags (lettering, artefacts)."""
    ok = _candidates(variants, flags)
    if len(ok) <= 1:
        return (ok or variants)[0], "only design"
    parts: list[dict] = [{"type": "text", "text": f"Brief: {use_case}\n{len(ok)} designs follow, numbered 1..{len(ok)}."}]
    for i, v in enumerate(ok, start=1):
        parts += [{"type": "text", "text": f"Design {i}:"}, _part(v.image)]
    try:
        raw = llm.chat_vision(PICK_SYSTEM, parts, json_mode=True)
        data = llm.parse_json_reply(raw)
        return ok[_best(data, len(ok)) - 1], str(data.get("why") or "")
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, RuntimeError) as e:
        return _measured_winner(ok, str(e))
