"""Design planning: an LLM creative director invents each variant.

`plan_cohorts_llm` makes one call per variant (in parallel). The director gets
the user's request verbatim, today's date, the brand kit (palette, typography)
and the pool of real brand assets, and has full creative freedom inside the
brand and what the user asked for. It returns the concept, the copy, every
placed piece and the painter's prompt (`list[Cohort]`).

The only fixed rules are the ones the machinery needs: fractional rects, real
asset ids, no text overlaps, and no lettering in the painted scene.
"""
import contextlib
import contextvars
import json
import logging
import random
import re
from datetime import date
from pathlib import Path

from .. import llm, store
from . import critic, progress
from . import shortlist as shortlist_mod
from .typesets import type_system
from .voice import ensure_design_voice
from ..models import Cohort, CopyBlock, Expressiveness, Grammar, SlotFill
from .placements import sanitize_fields, sanitize_placements

log = logging.getLogger("ica.plan")

# a nudge per variant so parallel calls (which cannot see each other) spread out;
# the director may depart from it
ANGLES = [
    "witty_pain_point",
    "aspirational_gain",
    "social_proof",
    "playful_metaphor",
    "bold_contrast",
    "warm_reassurance",
]


def _is_element(a) -> bool:
    """Placeable elements only (logos, charms, shapes, cards) — never full
    ads/scenes. Full compositions must not be stamped into a new layout."""
    if a.cls != "element" or not a.directly_usable or a.kind in ("doc", "template", "photo-scene"):
        return False
    return True


def _parse(text: str) -> dict:
    """The director's JSON answer; {} (no usable design) when there is none."""
    try:
        return llm.parse_json_reply(text)
    except ValueError as e:
        log.warning("planner answer carried no JSON (%s)", str(e)[:80])
        return {}


DESIGN_SYSTEM = """You are the creative director for this brand. Design ONE ad for the user's request on a blank canvas.
You have full creative freedom inside two limits: the brand (its palette, typography, tone and real assets) and what the user asked for. Whatever the user asks for explicitly wins over your own taste.
The design must feel personal to this brand and this request, never a template.

Expressiveness: design_voice is how this brand designs (expressiveness 1 sober .. 5 expressive, its signature_devices, rendering, composition_habits, type_attitude, and what it never does); when it is empty, read the voice from the palette, type_system and reference_pool. Set a target expressiveness for THIS design: start from the brand's level and move it with the request (bold, launch, festival, celebration, party, youth culture: up; corporate, report, B2B, finance, compliance, formal notice: down). An explicit direction from the user wins over both. Then design to that level:
- 1-2, restraint done with craft (Google-like): few elements, generous negative space, a precise grid, ONE confident visual, quiet type hierarchy with exact spacing; every detail deliberate.
- 3, balanced: one strong idea, a clear hero and quiet support.
- 4-5, bold and layered (Spotify- or Shopify-like): a layered, intricate composition, unexpected crops and scale jumps, overlapping planes, texture and rich rendering, type that plays with the picture.
At every level the picture is crafted and deliberate: a specific rendering style, a named light, real texture and depth, a designed composition. Never a generic stock scene, a pale gradient, soft glow spots or bokeh blobs. Use the brand's signature devices and never do what its "never" list forbids.

Design like an interior designer furnishing one room: fix one design language first, then derive every element from it. One motif (a shape or object idea) recurs across the painted scene, the shapes and the type treatment; one material family and one light are shared by the scene and by the setting each placed asset sits in, so the brand art belongs to the room instead of floating on it. Think as the brand manager too: the ad sells one thing, and its story (the assigned concept's setup, turn and payoff) must read in the finished picture in 2 seconds. Every piece plays a part in that story (hero, proof, payoff, signature, call to act); a piece with no part is cut.

Today is {today}. The request is the user's own words. Words meant for the VIEWER (a headline or line they wrote, offers, prices, codes, dates, names) appear in the copy exactly as written. Instructions about the design (colours, fonts, illustration style, mascot, logo rules, layout, number of variants) are instructions to you, never copy.

If the request names an occasion or season (New Year, Diwali, Black Friday, summer), the picture shows it at a glance (e.g. fireworks, diyas, snow) unless the user says otherwise; an offer, launch or announcement stays the hero.

This is variant {k} of {n}. {direction} If the request gives a line or direction for a specific variant number, use the one for variant {k}.

How it gets made: your placed pieces (text, real brand assets, shapes) are composited in code on top of a background that an image model paints from your bg_prompt; then a vision reviewer checks placement and readability against your image_plan.

When element_pool entries carry a "why", an art director chose them for this request; reference_pool entries are the brand's style references with a style_card and what to "borrow" (their craft, never their content). If paint_in_scene lists things, bg_prompt paints each of them into the scene (they are not brand assets). user_direction holds the user's own answers to questions about this design: follow them.

Hard limits (the machinery needs them):
- rect = fractions [x, y, w, h] of the canvas. Text stays inside the canvas and never overlaps other text. Text size comes from its box: give big type a big box.
- placements are exactly what image_plan shows: picture the finished ad first, then place only the pieces that picture holds. A piece added for safety (a second body line, an extra icon, a badge, a decorative shape) is clutter the eye has to skip; if it is not in image_plan it is not placed.
- kind "text": role headline|sub|body|cta (or stat|stat_label|source); content = the exact final string; style.color = font colour (hex), it must read on what is under it. Text has no box unless you place a shape under it (e.g. role "cta_pill").
- Data is drawn by code, never painted: for any number worth showing as a picture use kind "shape" with style {{"shape": "chart", "chart": {{...}}}}:
  donut {{"type": "donut", "value": 0-100, "color": hex, "track": hex}} (put its number as a text piece in the ring's centre);
  progress {{"type": "progress", "value": 0-100, "color", "track"}} (a thin wide rect);
  bars {{"type": "bars", "values": [numbers], "colors": [hex], "direction": "vertical"|"horizontal"}};
  dots {{"type": "dots", "value": k, "total": n<=40, "color", "track"}} (k of n people, days...).
  The numbers are exact; labels and values are separate text pieces beside the chart, never on bars or dots. An infographic should show most of its stats as charts, not only as big numbers.
- Typography is a design tool, not a label: follow type_system. Set style.font on every text piece from it, and use its treatments (type_system.style_keys: case, tracking, stroke, highlight, rotation, stack) where they make the idea land: a stacked headline with one huge word, a two-colour line, an outlined echo, a highlighted label. Display type can be enormous; small copy stays quiet. A feed ad is read at thumb size: after the hero, the headline is the loudest thing, its rect spanning at least half the canvas width at a size that reads in a phone thumbnail; sub, body and CTA each step clearly down (the CTA label never outsizes the headline); body is one short line or left out.
- kind "image": asset_id = an exact id from element_pool, each asset at most once; use an asset only when it carries the idea (few or none is fine). Place one only when you can name both a job in the story AND a painted place for it: the thing in bg_prompt it rests on, sits in, is held by or shows on (a screen, a shelf, a hand, a hearth), painted where its rect is and sized for it. A piece added to decorate, fill space or repeat the brand is left out: the logo already signs the ad. Each element_pool entry says how it composites and looks: form (cutout = transparent around it, sits anywhere; plain_bg = it brings its own bg_color box, so place it only on that colour or on a card, else leave it out; scene = a whole picture, never a piece on top), rendering and outline, and brand_mark. A brand_mark is placed for real: make the scene's look and its setting suit its rendering and outline. A piece with brand_mark false is better painted into the scene in the scene's own material and light (name it in bg_prompt, leave it out of placements) unless its exact look matters. A mascot, logo or product the user wants is its REAL asset from the pool; if the pool has none, leave it out. Every image except the logo carries style.stage: the setting it sits in within the painted scene (what it rests on or is framed by), without naming the asset, so it never floats in empty space; size it to that setting (a flame in a hearth fills the hearth opening, not the room).
- kind "shape": style {{"shape": "rect"|"circle"|"pill"|"arrow", "fill": "#hex", "stroke": "#hex", "strokeWidth": n, "radius": n}}; small pieces on top of the scene (a pill, a card, a ring), never a full-canvas background. For pointer/callout breakdowns, use style {{"shape": "arrow", "from": [x1, y1], "to": [x2, y2], "color": "#hex", "width": 3, "head": "arrow"|"dot", "elbow": true, "anchor_target": "<exact part on the painted product, e.g. heel air cushion>"}} — after painting, code snaps `to` onto that exact part.
- subject_refs (optional): list of product asset ids or image paths from the request when the user wants a real physical product (shoe, watch, clothing, bottle, gear) rendered natively by the painter in 3D, worn on a model, or staged in a lifestyle/review scene (instead of pasted as a flat 2D sticker).
- bg_prompt = the complete, standalone prompt for the painter: scene, art style, palette by colour name, light and mood, and where it stays calm for the copy (light behind dark text, dark behind light text), with a setting at each image's position. The painter sees ONLY bg_prompt (never image_plan), so the visual idea must be in it: name the hero subject that carries the concept (the object, metaphor or scene), how big it is and where it sits, as the first sentence. A pale wash, soft glow or empty gradient is not a picture; calm zones behind copy are fine, but the hero must be painted. Leave the hero out only when a placed brand asset is the hero. The hero and its detail sit beside the copy, never under a text piece's rect: the copy's places stay calm. Describe shapes and proportions, never pixel or point sizes or fonts. Name ONE look the painter knows by name that serves the story and carries the design language's material and light, a medium plus its kind or era (a risograph print, a paper-cut diorama, a claymation still, a 35mm film photograph, a 1990s anime film frame, an isometric 3D toy world), then 3-5 visible signature details of it, each with a limit ("a soft blush wash across both cheeks, never round pink circles"). Say what is there, never what is not: a word the prompt names is a thing the painter tends to draw. Critic words (organic, gouache-like, painterly haze, premium) do not draw anything; name the visible thing instead. A flat vector scene from the painter reads as clip art beside the brand's real art: keeping to design_voice's never list (a brand that never does photorealism can still be a soft 3D toy render or a paper-cut diorama in its own colours), choose a look with real material, depth and light (a soft 3D toy render, a paper-cut diorama, a claymation set, felt and wool craft, a film photograph of a built miniature) and render the brand's colours in that material. The brand's flat art then sits in it like a sticker, a sign or a lit object, on a surface the scene gives it. The copy_zone is a real part of the scene (copy_ground), plain and even there, never a blank box. The painter cannot write: no lettering, numbers, signs, screens, labels or symbol-shaped confetti anywhere, and nothing that exists to hold words (labelled chips or tags, captioned cards, speech bubbles with text), never the brand's assets, logo or characters (the real ones go on top; a brand character with no asset in element_pool is left out of the picture, never painted), and nothing already placed (a placed flame means no painted flames).

The user reads your plan and may edit it before anything is made, so disclose the whole design: the design language, what each colour does, how the pieces are arranged and why each piece is where it is.

Output ONLY JSON:
{{"name": str, "idea": str, "insight": str, "trend": str, "focal": str,
 "expressiveness": {{"level": 1-5, "why": "<one line: the brand's level and how this request moves it>"}},
 "design_language": {{"motif": "<the one shape or object idea that recurs across scene, shapes and type>", "material_light": "<the one material family and light the scene and every asset's setting share>", "mood": "<the feeling, in a sentence>", "typography": "<fonts, weights, scale and contrast between levels>", "shapes": "<corner radii, pills, cards, lines: the shape vocabulary>", "imagery": "<illustration or photo style, rendering, light, texture>"}},
 "composition": "<3-5 sentences: how the pieces are arranged on the canvas, the reading order, balance, alignment and where space is left open>",
 "palette_roles": [{{"hex": "#hex", "use": "<what this colour does: background, headline ink, CTA, accent>"}}],
 "copy_zone": "top"|"bottom"|"left"|"right"|"top left"|"top right"|"bottom left"|"bottom right",
 "copy_ground": "<what in the scene itself fills the copy_zone, plain and even: a clear dusk sky, a bare plaster wall, a linen tablecloth, deep shadow>",
 "image_plan": "<5-8 sentences, written before any placement: the finished ad as the viewer sees it in a feed, every piece it holds (the picture, each line of copy, each asset, the logo, the CTA), where the eye goes, and why each piece is where it is>",
 "bg_prompt": str, "palette": ["#hex"],
 "copy": {{"headline": str, "sub": str, "body": [str], "cta": str}},
 "placements": [{{"kind": "text"|"image"|"shape", "role": str, "rect": [x, y, w, h], "content": str, "asset_id": str, "style": {{}}, "why": "<one line: its part in the story (hero, proof, payoff, signature, call to act), then why here, at this size>"}}],
 "palette_refs": [str]}}
{format}"""


def _design_one(use_case: str, elements: list[dict], refs: list[dict], angle: str, grammar: Grammar,
                k: int, n: int, layout: tuple[str, str] | None = None, today: str = "", ratio: str = "",
                typeset: str = "brand", concept: dict | None = None, voice: dict | None = None,
                extra: dict | None = None) -> dict:
    """One variant's concept; asked again when the answer is unusable. `extra`
    (paint_in_scene, user_direction) joins the payload."""
    payload = {
        "request": use_case,
        "canvas_ratio": ratio or "1:1",  # width:height — rects are fractions of this canvas
        "brand": grammar.brand,
        "design_voice": voice if voice is not None else grammar.design_voice,
        "palette": grammar.palette or [],
        "type_system": type_system(typeset, grammar),
        "element_pool": elements,
        "reference_pool": refs,
        **(extra or {}),
    }
    fmt = ""
    if layout:
        fmt = "\n" + INFOGRAPHIC_COMPOSITION.replace("{comp_name}", layout[0]).replace("{comp_desc}", layout[1])
    if concept:  # the idea round chose this concept: build it
        payload["assigned_concept"] = concept
        if (concept.get("recipe") or {}).get("user_reference"):
            direction = ("Build the assigned_concept: its device, the picture, its shot (the camera and the moment, carried into bg_prompt) and the type move. Its recipe is the "
                         "user's own style reference: design in its design language and carry it into bg_prompt in "
                         "concrete words (its lighting, camera and focus, composition and crop, colour grade, texture, "
                         "props, setting and mood), applied to this concept and request. Not a replica, the same feel.")
        else:
            direction = ("Build the assigned_concept: its device, the picture, its shot (the camera and the moment, carried into bg_prompt) and the type move. Its recipe is a craft "
                         "reference (layout, type treatment, colour strategy), not something to copy.")
    else:
        direction = (f'Variants are designed separately, so commit to your own idea; as a nudge away from the obvious, '
                     f'lean toward "{angle.replace("_", " ")}" (depart from it if the request calls for something else).')
    system = DESIGN_SYSTEM.format(today=today or date.today().isoformat(), k=k, n=n, direction=direction, format=fmt)
    for attempt in range(DESIGN_ATTEMPTS):
        raw = llm.chat_text(
            system,
            json.dumps(payload, ensure_ascii=False),
            model="pro",
            json_mode=True,
            temperature=0.85,  # creative core: brave ideas, not tidy defaults
        )
        design = _parse(raw) if raw else {}
        if _usable(design):
            return design
        log.warning("[plan] variant %d attempt %d unusable (%d chars); asking again", k, attempt + 1, len(raw or ""))
    return {}


DESIGN_ATTEMPTS = 2


def _usable(design: dict) -> bool:
    """A concept the pipeline can build: a headline and placed pieces."""
    copy = design.get("copy") if isinstance(design, dict) else None
    return bool(isinstance(copy, dict) and str(copy.get("headline") or "").strip() and design.get("placements"))


# Infographic layouts: the data is the hero, so clarity replaces rule-breaking.
INFOGRAPHIC_LAYOUTS = [
    (
        "stat_grid",
        "STAT GRID — title band on top; a 2x2 (or 3-row) grid of stat cards below, each card = rounded shape + icon + huge numeral + short label; logo and source line in a footer band.",
    ),
    (
        "big_number_hero",
        "BIG NUMBER HERO — one giant headline stat fills 40-55% of the canvas width with its label beneath; 2-3 supporting stats in a row underneath, each with an icon; title above, logo footer.",
    ),
    (
        "vertical_steps",
        "VERTICAL STEPS — a numbered path running top to bottom (or a zig-zag): 3-5 steps, each = icon + numeral/step number + one-line label, joined by a connector band or dots; title at the top, logo at the end of the path.",
    ),
    (
        "comparison_split",
        "COMPARISON SPLIT — two unequal columns (before/after, without/with, you/everyone): matching stats face each other across a divider band; the winning side is louder (brand colour); title on top, logo footer.",
    ),
]

INFOGRAPHIC_COMPOSITION = """FORMAT — INFOGRAPHIC. Assigned layout: {comp_name}. {comp_desc}
7. INFOGRAPHIC RULES (they replace ad composition rules):
   - 3-5 stats, no more. Each stat = a text piece role "stat" (content = the numeral or short figure ONLY, e.g. "34M", "5 min", "92%") + a text piece role "stat_label" (<= 7 words) directly under or beside it + ideally one icon image from element_pool beside it.
   - The numbers come from the use_case. If it gives none, use clearly plausible, rounded, brand-typical figures and add a text piece role "source" (tiny, bottom) saying "Illustrative figures".
   - Title = the headline (<= 8 words, what the numbers mean). Optional "sub" one line. A CTA only if the use_case asks for one.
   - Stats read in a clear order (rows left-to-right, or top-to-bottom); align them on a grid: equal card sizes, shared baselines, consistent gaps. No tilt, no bleed on text, no overlaps.
   - Stat numerals are the biggest type after the title (or bigger for BIG NUMBER HERO); labels 3-4x smaller.
   - Cards: rounded shapes (radius 24+) in light tints or brand colours; each stat's text colour must read on its card. Text and icons sit INSIDE their card with >= 0.03 inset from every card edge; an icon never overlaps a numeral or label (give it its own spot: top-right corner or left of the figure).
   - The painted background stays simple: a soft brand-colour scene or gentle illustration around the edges; the stat area stays calm.
8. Set "archetype" to the layout name."""


def is_infographic(use_case: str) -> bool:
    return bool(re.search(r"\b(infographic|info-graphic|stats?|statistics|data viz|by the numbers|facts and figures)\b", use_case, re.I))


IDEATE_SYSTEM = """You are the creative director for this brand. Pitch ideas for the user's request before anything is designed.
Today is {today}. Canvas ratio {ratio}. The request is the user's own words: honour every fact and direction in it.
The recipes are craft from great ads and infographics: borrow their devices (a visual metaphor, a hero object doing double duty, type as image, a bold split) and adapt them to this brand and request. Never copy their content.
Recipes marked "library_reference": true are the brand's own references an art director chose for this request, with what to "borrow": lean on their craft.
Recipes marked "user_reference": true come from images the user gave as style references: pitch at least one idea on each of them in its design language (its composition, lighting, camera and focus, colour grade, texture, props, setting and mood, with its device, layout and type treatment), made for this request and brand. Not a replica: a new picture that clearly belongs with the reference. Never copy its words or logos.
Think first as the brand manager who must sell this, then as the art director who makes it seen. Every idea starts from a selling truth: the one thing the viewer should believe or do (sell) and the real feeling or problem in their life it answers (tension). Then the story, told in ONE frame and read in 2 seconds without the headline: a setup, a turn and a payoff, each visible in the picture. The device is how the picture tells that story: the object that becomes something else (a streak flame that is a calendar, a phone that is a passport), a scale surprise, a before/after split, type that is the picture. A clever picture that sells nothing is not an idea; a topic or a mood is not a story. The picture must be paintable by an image model with no lettering and without the brand's own characters (those are placed on top as real assets).
Fit the brand's design_voice (expressiveness 1 sober .. 5 expressive), moved by the request: up for bold, launch, festival or celebration; down for corporate, report or formal; an explicit direction from the user wins. Sober ideas win by restraint and precision (one confident visual, generous space); expressive ideas by layered, intricate, unexpected pictures. Every idea promises a crafted image (a specific rendering, light and texture), never a generic stock scene or a pale gradient.
Before pitching, list in cliches the 6 pictures every brand would post for this request: the first props, scenes and symbols anyone reaches for. They make an ad look like every other ad, so no idea uses one as its hero unless the picture visibly subverts it (the cliche doing something impossible, at a wrong scale, or made of something unexpected).
Each picture catches ONE moment: someone or something mid-action with a feeling the viewer reads (reaching, falling, melting, bursting, mid-leap), never objects arranged on a surface. Name the shot: where the camera is (worm's-eye, overhead, macro, through or inside an object, extreme wide) and the instant it catches.
Pitch {pitch} DIFFERENT ideas: brave, instantly readable, on brand, on brief, and as different from each other as possible. A safe "nice scene with the headline on top" is not an idea.

Output ONLY JSON: {{"cliches": ["<an obvious picture for this request>"], "ideas": [{{"idea": "<one line: the concept>", "sell": "<the one thing the viewer should believe or do>",
 "tension": "<the viewer's real feeling or problem it answers>", "story": "<setup, turn, payoff: what the viewer sees happen in the one frame>",
 "device": "<the visual idea that makes it work>",
 "picture": "<what the painted image shows; it carries the concept>", "shot": "<camera position and the moment it catches>", "type_move": "<how the typography works: scale, stack, treatment>",
 "recipe_id": "<id of the recipe it borrows from, or empty>"}}]}}"""

RECIPES_PATH = Path(__file__).with_name("recipes.json")
PITCH = 8
RECIPE_SAMPLE = 14
MAX_USER_REFS = 4
MAX_LIBRARY_REFS = 4

# style references the user gave for this plan (chat.py sets them around the
# planning call; plan_cohorts_llm(references=...) passes them directly)
_USER_REFERENCES: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar("user_references", default=None)


@contextlib.contextmanager
def using_references(refs: list[dict] | None):
    """User style references for the plans made inside this block."""
    token = _USER_REFERENCES.set(list(refs) if refs else None)
    try:
        yield
    finally:
        _USER_REFERENCES.reset(token)


def current_user_references() -> list[dict] | None:
    return _USER_REFERENCES.get()


def recipes_for(use_case: str, rng: random.Random | None = None) -> list[dict]:
    """A sample of recipes in the request's format (infographic, or ad and social)."""
    try:
        recipes = json.loads(RECIPES_PATH.read_text())
    except (OSError, ValueError) as e:
        log.warning("[plan] recipes unavailable: %s", e)
        return []
    want = ("infographic",) if is_infographic(use_case) else ("ad", "social")
    pool = [r for r in recipes if r.get("format") in want] or recipes
    return (rng or random.Random()).sample(pool, min(RECIPE_SAMPLE, len(pool)))


def _pitch_choice(data: dict, ideas: list[dict]) -> list[int]:
    """The pitch's own "chosen" indices (fallback when the critic fails), then the rest in order."""
    picked = []
    for k in data.get("chosen") or []:
        if isinstance(k, int) and 0 <= k < len(ideas) and k not in picked:
            picked.append(k)
    return picked + [i for i in range(len(ideas)) if i not in picked]


def _critic_choice(ideas: list[dict], use_case: str, grammar: Grammar, voice: dict, n: int,
                   cliches: list[str] | None = None, elements: list[dict] | None = None) -> tuple[list[int], dict]:
    """The critic's top n and its scores; ([], {}) when it fails."""
    assets = [f"{e.get('name')} ({e.get('kind')})" for e in elements or [] if e.get("name")]
    try:
        scores = critic.score_ideas(ideas, use_case, grammar, voice, cliches=cliches, brand_assets=assets)
    except Exception as e:  # the critic is a boost, never a blocker
        log.warning("[plan] critic failed: %s", str(e)[:120])
        return [], {}
    if not scores:
        return [], {}
    for i in sorted(scores, key=lambda i: -scores[i]["total"]):
        log.info(f"[plan] critic %2d/{10 * len(critic.CRITERIA)} %s — %s", scores[i]["total"], ideas[i]["idea"][:50], scores[i]["reason"][:80])
    return critic.choose(ideas, scores, n), scores


def _with_user_refs(order: list[int], ideas: list[dict], user_refs: list[dict] | None, n: int) -> list[int]:
    """The chosen order, with the best idea built on each of the user's style
    references among the first n: the user asked for that look, so the critic
    may rank the rest but cannot drop it."""
    ref_ids = [r.get("id") for r in user_refs or [] if r.get("id")]
    must = []
    for rid in ref_ids:
        on_ref = [i for i in order if ideas[i].get("recipe_id") == rid]
        if on_ref and not any(i in order[:n] for i in on_ref):
            must.append(on_ref[0])
    if not must:
        return order
    keep = n - min(len(must), n)
    head = [i for i in order if i not in must][:keep] + must[:n]
    return head + [i for i in order if i not in head]


def ideate(use_case: str, grammar: Grammar, elements: list[dict], n: int, today: str, ratio: str = "",
           rng: random.Random | None = None, voice: dict | None = None,
           user_refs: list[dict] | None = None, extra: dict | None = None) -> list[dict]:
    """The idea round: pitch PITCH concepts from matching recipes (the user's
    style references first), then a separate critic call keeps the n
    strongest. Each chosen concept carries its recipe. [] when the pitch fails
    (the variants then fall back to angle nudges)."""
    voice = grammar.design_voice if voice is None else voice
    recipes = list(user_refs or [])[:MAX_USER_REFS + MAX_LIBRARY_REFS] + recipes_for(use_case, rng)
    payload = {"request": use_case, "brand": grammar.brand, "palette": grammar.palette or [],
               "art_style": grammar.art_style, "design_voice": voice or {},
               "assets": [e["name"] for e in elements], "recipes": recipes, **(extra or {})}
    system = IDEATE_SYSTEM.format(today=today, ratio=ratio or "1:1", pitch=max(PITCH, n + 2))
    progress.report("pitching ideas")
    try:
        raw = llm.chat_text(system, json.dumps(payload, ensure_ascii=False), model="pro", json_mode=True, temperature=0.95)
        data = _parse(raw) if raw else {}
    except Exception as e:  # ideas are a boost, never a blocker
        log.warning("[plan] idea round failed: %s", str(e)[:120])
        return []
    ideas = [i for i in (data.get("ideas") or []) if isinstance(i, dict) and i.get("idea")]
    if not ideas:
        return []
    progress.report(f"picking the strongest of {len(ideas)} ideas")
    cliches = [str(c) for c in data.get("cliches") or [] if str(c).strip()][:8]
    if cliches:
        log.info("[plan] cliches to get past: %s", cliches)
    picked, scores = _critic_choice(ideas, use_case, grammar, voice or {}, n, cliches=cliches, elements=elements)
    order = _with_user_refs(picked + [i for i in _pitch_choice(data, ideas) if i not in picked], ideas, user_refs, n)
    by_id = {r.get("id"): r for r in recipes}
    out = [{**ideas[i], "recipe": by_id.get(ideas[i].get("recipe_id")), **({"critic": scores[i]} if i in scores else {})}
           for i in order[:n]]
    log.info("[plan] idea round: %d pitched, chose %s", len(ideas), [c["idea"][:50] for c in out])
    return out


STOPWORDS = {"the", "and", "for", "with", "our", "your", "from", "that", "this", "make", "new", "about", "into", "are"}
ELEMENT_POOL = 28


def _tokens(text: str) -> set[str]:
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w
            for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()) if w not in STOPWORDS}


def rank_elements(assets: list, use_case: str, limit: int = ELEMENT_POOL) -> list:
    """Logos first, then by how many request words the asset's name, meaning
    and tags share, then by id; the first `limit`."""
    want = _tokens(use_case)

    def hits(a) -> int:
        return len(want & _tokens(" ".join([a.name, a.semantic, *a.tags])))

    return sorted(assets, key=lambda a: (a.kind != "logo", -hits(a), a.id))[:limit]


def _expressiveness(raw) -> Expressiveness | None:
    """The director's {"level", "why"}, level clamped to 1-5; None when unreadable."""
    if not isinstance(raw, dict):
        return None
    try:
        level = max(1, min(5, int(round(float(raw.get("level"))))))
    except (TypeError, ValueError):
        return None
    return Expressiveness(level=level, why=str(raw.get("why") or "").strip()[:240])


DESIGN_LANGUAGE_KEYS = ("motif", "material_light", "mood", "typography", "shapes", "imagery")


def _design_language(raw) -> dict[str, str]:
    """The director's design language, strings only, known keys only."""
    if not isinstance(raw, dict):
        return {}
    return {k: str(raw[k]).strip()[:600] for k in DESIGN_LANGUAGE_KEYS if isinstance(raw.get(k), str) and raw[k].strip()}


def _palette_roles(raw) -> list[dict[str, str]]:
    """[{hex, use}] with a real hex; anything else is dropped."""
    out = []
    for r in raw if isinstance(raw, list) else []:
        if isinstance(r, dict) and re.fullmatch(r"#[0-9A-Fa-f]{6}", str(r.get("hex") or "")):
            out.append({"hex": r["hex"].upper(), "use": str(r.get("use") or "")[:160]})
    return out[:8]


def _with_shortlisted(brand_id: str, catalog: list, cur: dict | None) -> list:
    """The catalog plus shortlisted assets it leaves out (a chat-only upload)."""
    if not cur:
        return catalog
    have = {a.id for a in catalog}
    want = {e.get("id") for e in [*(cur.get("elements") or []), *(cur.get("references") or [])]} - have
    if not want:
        return catalog
    return catalog + [a for a in store.load_catalog(brand_id) if a.id in want and a.kind != "doc"]


def _pools(use_case: str, catalog: list, ref_ids: set, cur: dict | None) -> tuple[list[dict], list[dict]]:
    """(element_pool, reference_pool): the curated shortlist when there is
    one, else the word-ranked elements and the palette references."""
    if cur:
        elements = shortlist_mod.element_pool(cur, catalog)
        if elements:
            return elements, shortlist_mod.reference_pool(cur, catalog)
        log.warning("[plan] the shortlist named no known element; ranking the library instead")
    # placeable pool: true elements first; thin catalogs fall back to whatever
    # is stampable (same pool as the deterministic planner) instead of bailing
    placeable = [a for a in catalog if _is_element(a)] or [a for a in catalog if a.kind != "doc"]
    elements = [shortlist_mod.element_entry(a) for a in rank_elements(placeable, use_case)]
    refs = [
        {"id": a.id, "name": a.name, "semantic": a.semantic, "colors": a.colors[:4]}
        for a in catalog
        if a.cls == "reference" and (a.id in ref_ids or not ref_ids)
    ][:8]
    return elements, refs


def job_curation(use_case: str, grammar: Grammar, catalog: list) -> dict | None:
    """The art director's shortlist for a job planned without one (the chat
    curates before it plans); None when curation fails (the library is ranked)."""
    from . import curate as curate_mod  # curate imports this module

    try:
        return curate_mod.curate(use_case, grammar, catalog)
    except Exception as e:  # a shortlist is a boost, never a blocker
        log.warning("[plan] curation failed, ranking the library: %s", str(e)[:120])
        return None


def plan_cohorts_llm(
    brand_id: str,
    use_case: str,
    grammar: Grammar,
    n: int = 4,
    seed: int | None = None,
    folder: str = "",
    trajectories: list[str] | None = None,
    ratio: str = "",
    typeset: str = "brand",
    references: list[dict] | None = None,
    curation: dict | None = None,
) -> list[Cohort]:
    """One Cohort per usable variant. `references` are the user's style
    references as recipes (default: the ones set by `using_references`);
    `curation` is the curated shortlist (default: the one set by
    `shortlist.using_curation`; none: the library is ranked here)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    # a brand with no kit yet still designs: type, shapes and a painted scene
    catalog = [a for a in store.query_assets(brand_id, folder=folder) if a.kind != "doc"]
    cur = curation if curation is not None else shortlist_mod.current_curation()
    if cur is None and catalog:
        cur = job_curation(use_case, grammar, catalog)
    catalog = _with_shortlisted(brand_id, catalog, cur)
    ref_ids = set(grammar.palette_refs or [])
    elements, refs = _pools(use_case, catalog, ref_ids, cur)
    if cur:  # the director may name a shortlisted reference as a palette example
        ref_ids |= {r["id"] for r in refs}
    extra = shortlist_mod.extras(cur)
    library_refs = shortlist_mod.reference_recipes(cur, catalog)[:MAX_LIBRARY_REFS] if cur else []
    angles = ANGLES[:]
    layouts = INFOGRAPHIC_LAYOUTS[:] if is_infographic(use_case) else []
    rng = random.Random(seed)
    rng.shuffle(angles)
    rng.shuffle(layouts)
    chosen = [angles[i % len(angles)] for i in range(n)]
    chosen_layout = [layouts[i % len(layouts)] if layouts else None for i in range(n)]
    today = date.today().isoformat()
    voice = ensure_design_voice(brand_id, grammar, catalog)
    user_refs = references if references is not None else current_user_references()
    user_refs = list(user_refs or [])[:MAX_USER_REFS] + library_refs
    concepts = ideate(use_case, grammar, elements, n, today, ratio, voice=voice, user_refs=user_refs or None,
                      extra=extra)

    # one compact design call per concept — run them concurrently
    ideas: dict[int, dict] = {}
    progress.report(f"designing {n} concept{'s' if n > 1 else ''}")
    with ThreadPoolExecutor(max_workers=max(1, n)) as ex:
        futs = {
            ex.submit(_design_one, use_case, elements, refs, chosen[i], grammar, i + 1, n, chosen_layout[i], today, ratio, typeset,
                      concepts[i] if i < len(concepts) else None, voice, extra): i
            for i in range(n)
        }
        for fut in as_completed(futs):
            i = futs[fut]
            try:
                ideas[i] = fut.result()
            except Exception as e:  # one failed variant must not sink the others
                log.warning("[plan] variant %d failed: %s", i + 1, str(e)[:120])
                ideas[i] = {}
            if len(ideas) < n:
                progress.report(f"designed {len(ideas)} of {n} concepts")

    out: list[Cohort] = []
    for i in range(n):
        c = ideas.get(i) or {}
        try:
            copy = CopyBlock.model_validate(c.get("copy") or {})
        except ValueError as e:
            log.warning("[plan] variant %d: copy unreadable (%s); dropped", i + 1, str(e)[:80])
            continue
        placements, promoted_bg = sanitize_placements(c.get("placements") or [], copy, catalog)
        if not copy.headline or not any(p.kind == "text" for p in placements):
            log.warning("[plan] variant %d: no usable design after %d attempts; dropped", i + 1, DESIGN_ATTEMPTS)
            continue
        # a full-canvas band the director placed as a shape becomes a background field
        fields = sanitize_fields(promoted_bg)

        # honour per-concept colourway picks + de-dupe placed assets across concepts
        slots = [
            SlotFill(role=p.role, asset_id=p.asset_id, why=str(p.style.get("fit") or "placed"), placement=f"{p.kind} at {[round(v,2) for v in p.rect]}")
            for p in placements
            if p.kind == "image" and p.asset_id
        ]
        palette_refs = [r for r in (c.get("palette_refs") or []) if isinstance(r, str) and r in ref_ids] or grammar.palette_refs or []
        bg_prompt = str(c.get("bg_prompt") or "")
        idea = str(c.get("idea") or "")
        out.append(
            Cohort(
                id=f"idea_{i+1}",
                name=str(c.get("name") or f"design {i+1}"),
                angle=str(c.get("angle") or chosen[i]),
                story=str(c.get("insight") or ""),
                idea=idea,
                color_story=str(c.get("color_story") or ""),
                recipe_id="",
                boldness=c.get("boldness") if c.get("boldness") in ("bold", "balanced", "simple") else "balanced",
                copy=copy,
                slots=slots,
                placements=placements,
                bg_fields=fields,
                bg_story=bg_prompt,
                palette_refs=palette_refs,
                insight=str(c.get("insight") or ""),
                trend=str(c.get("trend") or ""),
                copy_zone=str(c.get("copy_zone") or ""),
                copy_ground=str(c.get("copy_ground") or ""),
                image_plan=str(c.get("image_plan") or ""),
                bg_prompt=bg_prompt,
                focal=str(c.get("focal") or ""),
                expressiveness=_expressiveness(c.get("expressiveness")),
                palette=[h for h in (c.get("palette") or []) if isinstance(h, str) and h.startswith("#")][:5],
                design_language=_design_language(c.get("design_language")),
                composition=str(c.get("composition") or "")[:2000],
                palette_roles=_palette_roles(c.get("palette_roles")),
                trajectory=(trajectories or ["layout"])[i % len(trajectories or ["layout"])],
                inspiration=concepts[i]["recipe"]["name"] if i < len(concepts) and concepts[i].get("recipe") else "",
            )
        )
    return out


