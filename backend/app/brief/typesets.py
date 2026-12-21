"""Type presets: a brand picks one, a request can switch it.

A preset is a font pairing plus how to use it (case, leading, tracking, the
treatments that suit it). The planner gets the chosen preset as its type system
and writes the result into each text placement's style, which the renderer
draws exactly (layout/typeset.py).

"brand" means the brand kit's own fonts (grammar.typography).
"""
from __future__ import annotations

from ..models import Grammar

DEFAULT = "brand"

TYPESETS: dict[str, dict] = {
    "brand": {
        "label": "Brand fonts",
        "about": "The brand kit's own fonts.",
    },
    "poster_condensed": {
        "label": "Poster condensed",
        "about": "Tall condensed capitals for loud posters and campaigns.",
        "display": {"font": "Anton", "weight": 400, "case": "upper", "lineHeight": 0.95},
        "text": {"font": "Inter", "weight": 500},
        "use": "Headline in Anton capitals, stacked 1-3 words per line, set huge and tight (lineHeight 0.9-1.0); "
               "it may fill the width edge to edge. Small copy in Inter. Mix two colours across headline lines.",
    },
    "heavy_grotesk": {
        "label": "Heavy grotesk",
        "about": "Black-weight sans capitals: bold, modern, punchy.",
        "display": {"font": "Archivo Black", "weight": 400, "case": "upper", "lineHeight": 1.0, "tracking": -0.01},
        "text": {"font": "Inter", "weight": 500},
        "use": "Headline in Archivo Black capitals, short and stacked; a highlight bar behind one key line works well. "
               "Small copy in Inter, small labels in capitals with tracking 0.08.",
    },
    "editorial_serif": {
        "label": "Editorial serif",
        "about": "High-contrast display serif: premium, magazine-like.",
        "display": {"font": "DM Serif Display", "weight": 400, "lineHeight": 1.05},
        "text": {"font": "Inter", "weight": 400},
        "use": "Headline in DM Serif Display, sentence case, elegant and large; generous space around it. "
               "Small copy in Inter; tiny labels in capitals with tracking 0.12. One accent colour at most.",
    },
    "playful_rounded": {
        "label": "Playful rounded",
        "about": "Rounded, friendly, bouncy: social posts, kids, consumer apps.",
        "display": {"font": "Fredoka", "weight": 700, "lineHeight": 1.0},
        "text": {"font": "Nunito", "weight": 600},
        "use": "Headline in Fredoka bold, lower or sentence case, big; lines may tilt a few degrees and change colour "
               "line by line. Copy in Nunito.",
    },
    "script_pop": {
        "label": "Script pop",
        "about": "Heavy capitals with one hand-written script word.",
        "display": {"font": "Archivo Black", "weight": 400, "case": "upper", "lineHeight": 1.0},
        "accent": {"font": "Yellowtail", "weight": 400},
        "text": {"font": "Inter", "weight": 500},
        "use": "Headline as stacked lines: most in Archivo Black capitals, ONE emotional word in Yellowtail script "
               "(larger, tilted -6 to -10 degrees, overlapping its neighbours slightly). Copy in Inter.",
    },
    "vintage_slab": {
        "label": "Vintage slab",
        "about": "Chunky slab serif: retro, food, craft, Americana.",
        "display": {"font": "Alfa Slab One", "weight": 400, "case": "upper", "lineHeight": 1.0},
        "text": {"font": "Inter", "weight": 500},
        "use": "Headline in Alfa Slab One capitals; an outlined (stroke-only) echo line or a highlight bar suits it. "
               "Copy in Inter; small labels in capitals with tracking 0.1.",
    },
}


def options() -> list[dict]:
    """[{id, label, about}] for the dropdowns."""
    return [{"id": k, "label": v["label"], "about": v["about"]} for k, v in TYPESETS.items()]


def valid(typeset: str) -> str:
    return typeset if typeset in TYPESETS else DEFAULT


def type_system(typeset: str, grammar: Grammar) -> dict:
    """What the planner is told about type: the fonts, how to use them, and the
    style keys each text placement may carry."""
    preset = TYPESETS[valid(typeset)]
    if valid(typeset) == "brand":
        typo = grammar.typography or {}
        headline = typo.get("headline_font") or typo.get("headline") or ""
        body = typo.get("body_font") or typo.get("body") or headline
        system = {"preset": "brand fonts", "display": {"font": headline}, "text": {"font": body},
                  "use": typo.get("notes") or "Use the brand's headline font for display lines and its body font for copy."}
    else:
        system = {"preset": preset["label"], **{k: preset[k] for k in ("display", "accent", "text", "use") if k in preset}}
    system["style_keys"] = STYLE_KEYS
    return system


# the text style vocabulary the renderer draws (layout/typeset.py)
STYLE_KEYS = {
    "font": "family name from the type system",
    "weight": "100-900",
    "color": "#hex ink",
    "align": "left|center|right",
    "case": "upper|lower|title (the content stays as written)",
    "tracking": "letter spacing in em, -0.05 to 0.3",
    "lineHeight": "0.85-1.6",
    "rotation": "degrees, -12 to 12 (sparingly: one tilted piece at most)",
    "stroke": "#hex outline colour; with color 'none' the text is outline-only",
    "strokeWidth": "outline width as a fraction of the font size, 0.02-0.08",
    "highlight": "#hex marker bar behind each line (a label or a key phrase)",
    "stack": "per-line styling for stacked display type: [{text, font?, weight?, color?, scale?, case?, rotation?}] — "
             "the lines' texts joined by newlines must equal content; scale is relative line size (e.g. 0.5 for a "
             "small kicker line, 1.6 for the hero word)",
}
