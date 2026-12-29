"""The critic round: a separate, cool-headed call scores the pitched ideas.

The pitch call is hot (brave ideas); judging its own pitches in the same call
favoured the first or safest one. Here a second call scores every idea 1-10 on
seven criteria and the top n by total are built; ties go to the idea least like
those already chosen, so the variants spread out.
"""
from __future__ import annotations

import json
import logging
import re

from .. import llm
from ..models import Grammar

log = logging.getLogger("ica.plan")

CRITERIA = ("sells", "story", "originality", "brand_fit", "request_fit", "paintability", "visual_craft")
CRITIC_TEMPERATURE = 0.2

CRITIC_SYSTEM = """You are an exacting executive creative director judging pitched ideas for ONE brand and ONE request. You did not pitch them. Score every idea 1-10 on each criterion (10 = award-level; 5 = competent but forgettable; a safe "nice scene with the headline on top" scores at most 4 on originality and visual_craft):
- sells: the viewer gets the one thing to believe or do in 2 seconds, and it is this brand's promise, not any brand's; a clever picture with no message scores at most 3
- story: the picture alone shows a setup, a turn and a payoff that the viewer feels; a decorative scene or a lone object with nothing happening scores at most 4
- originality: a real visual twist (an object doing double duty, a scale surprise, type as picture), not the obvious first thought; an idea whose hero is one of the request's cliches (listed in cliches) scores at most 3 unless the picture visibly subverts it, and objects arranged on a surface with nothing happening score at most 4
- brand_fit: it feels like THIS brand: its design_voice (expressiveness level, signature devices, rendering, what it never does), palette and art style; the rendering may go beyond the art style (richer material, depth and light) while the ad stays recognisably this brand
- request_fit: it answers the request exactly: its facts, occasion, audience and any explicit direction from the user
- paintability: an image model can paint the picture convincingly with no lettering, numbers or the brand's own characters; a picture that only works with words in it (labelled chips or tags, signs, speech bubbles that say something) scores at most 3, and so does one whose hero must sit where the copy goes. The painter never draws the brand's characters: a picture that needs the brand's character or mascot (seen, worn, acting) scores at most 3 unless that character is one of brand_assets, the art that is placed for real. Also score at most 3 if the idea requires a flat 2D brand asset to physically replace or fuse into a 3D object's anatomy (e.g. a flame icon as a person's head or a hot-air balloon): the real 2D asset is composited on top in code, so it only looks right on a clean, separable stage (card, screen, badge, sign, corner)
- visual_craft: it promises a crafted, deliberate image (layered composition, a specific rendering, light, texture), never generic stock or a pale gradient
Be strict and use the whole scale. One short line of reason per idea.

Output ONLY JSON: {"scores": [{"index": <idea index>, "sells": n, "story": n, "originality": n, "brand_fit": n, "request_fit": n, "paintability": n, "visual_craft": n, "reason": "<one line>"}]}"""


def _score(value) -> int:
    try:
        return max(1, min(10, int(round(float(value)))))
    except (TypeError, ValueError):
        return 1


def clamp_scores(rows, n_ideas: int) -> dict[int, dict]:
    """{index: {criterion: 1-10, reason, total}} for rows naming a real idea."""
    out: dict[int, dict] = {}
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("index"), int) or not 0 <= r["index"] < n_ideas:
            continue
        row = {k: _score(r.get(k)) for k in CRITERIA}
        row["reason"] = str(r.get("reason") or "")[:200]
        row["total"] = sum(row[k] for k in CRITERIA)
        out.setdefault(r["index"], row)
    return out


def score_ideas(ideas: list[dict], use_case: str, grammar: Grammar, voice: dict,
                cliches: list[str] | None = None, brand_assets: list[str] | None = None) -> dict[int, dict]:
    """One low-temperature call over every idea; {} when nothing usable comes back.
    brand_assets: the brand art that can be placed ("name (kind)")."""
    payload = {"request": use_case, "brand": grammar.brand, "palette": grammar.palette or [],
               "art_style": grammar.art_style, "design_voice": voice or {}, "cliches": cliches or [],
               "brand_assets": brand_assets or [],
               "ideas": [{"index": i, **{k: v for k, v in idea.items() if k != "recipe"}} for i, idea in enumerate(ideas)]}
    raw = llm.chat_text(CRITIC_SYSTEM, json.dumps(payload, ensure_ascii=False), model="pro", json_mode=True,
                        temperature=CRITIC_TEMPERATURE)
    try:
        data = llm.parse_json_reply(raw)
    except ValueError:
        return {}
    return clamp_scores(data.get("scores"), len(ideas))


def _words(idea: dict) -> set[str]:
    text = " ".join(str(idea.get(k) or "") for k in ("idea", "device", "picture", "type_move"))
    return {w for w in re.findall(r"[a-z]{3,}", text.lower())}


def _similarity(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def choose(ideas: list[dict], scores: dict[int, dict], n: int) -> list[int]:
    """Indices of the n best scored ideas, best first; among equal totals, the
    one least like the ideas already chosen. Unscored ideas are never chosen."""
    words = {i: _words(ideas[i]) for i in scores}
    left = set(scores)
    chosen: list[int] = []
    while left and len(chosen) < n:
        top = max(scores[i]["total"] for i in left)
        tied = [i for i in sorted(left) if scores[i]["total"] == top]
        pick = min(tied, key=lambda i: max((_similarity(words[i], words[c]) for c in chosen), default=0.0))
        chosen.append(pick)
        left.discard(pick)
    return chosen
