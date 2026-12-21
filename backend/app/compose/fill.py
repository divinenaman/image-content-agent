"""Background fill — the ONLY job the image model gets.

For a layout-first design the painter gets the planner's scene prompt plus
where each piece and copy block sits (and the tone each copy needs, in words).
Backends that respect a layout also get a reference (config.image_profile):
"art" — the brand art and logo at their final positions on white, never text;
"full" — the whole layout, copy included, on mid grey, and the painter returns
the clean plate behind it (compose/ghost.py catches lettering it copies).
The returned image is the finished background: the real pieces are pasted on top
in code at their recorded positions (canvas size == image size). Nothing to
strip, nothing to measure.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import Path

from .. import config, llm
from .. import brand_colors
from .backing import ink_is_light

LOGO_LIGHT = 0.6  # a logo lighter than this needs a dark area; any other a pale one
from ..models import Brief

_BG_FORBID = (
    "ABSOLUTE RULE — NO TEXT OF ANY KIND: zero letters, zero digits, zero words, zero brand names, "
    "zero logos, zero watermarks, zero signatures, zero UI labels, zero captions — not even one "
    "character anywhere in the image. The real copy is composited on top in code; any text you "
    "paint will collide with it and ruin the ad. Render ONLY pure visual scene — people, objects, "
    "textures, light, colour, abstract shapes. Never draw any brand's mascot or trademarked "
    "character (the real brand artwork is placed separately); invent generic people and objects. "
    "Leave out anything that normally carries writing — signs, shop fronts, carts, posters, book "
    "covers, screens, jerseys, plates — and never scatter letter- or symbol-shaped confetti."
)
# FLUX has no negative prompt: every thing a rule names ("no logos, no mascot")
# is a thing it tends to paint. It gets what to paint instead.
_BG_WORDLESS = (
    "A clean, wordless illustrated scene: only people, objects, textures, light and colour, "
    "with plain unmarked surfaces everywhere."
)


def _no_text_line() -> str:
    return _BG_WORDLESS if config.IMAGE_BACKEND == "cloudflare" else _BG_FORBID

log = logging.getLogger("crux.fill")


def _size_str(ratio: str) -> str:
    from .. import config

    base = {"1:1": (1024, 1024), "4:5": (1024, 1280), "9:16": (1024, 1536), "16:9": (1536, 1024)}.get(ratio or "1:1", (1024, 1024))
    s = config._res_scale()
    w, h = round(base[0] * s / 16) * 16, round(base[1] * s / 16) * 16
    return f"{w}x{h}"


TEXT_HOLDER_SHARE = 0.6  # a shape holds text when this share of a text's box lies inside it


def _inside_share(inner: list[float], outer: list[float]) -> float:
    ix, iy, iw, ih = inner
    ox, oy, ow, oh = outer
    w = max(0.0, min(ix + iw, ox + ow) - max(ix, ox))
    h = max(0.0, min(iy + ih, oy + oh) - max(iy, oy))
    return (w * h) / max(1e-9, iw * ih)


def holds_text(shape, placements) -> bool:
    """True when a text piece sits mostly inside this shape (a CTA pill, a copy
    card): the painter must not see it, or it paints an empty button."""
    return any(q.kind == "text" and (q.content or "").strip()
               and _inside_share(q.rect, shape.rect) >= TEXT_HOLDER_SHARE for q in placements or [])


def _reference_pieces(brief: Brief) -> list:
    """What the art reference shows: art, logo and free shapes (never text, a
    text holder or a chart, whose labels are glyphs), shapes first."""
    keep = []
    for p in brief.placements or []:
        if p.kind == "image":
            keep.append(p)
        elif p.kind == "shape" and str((p.style or {}).get("shape") or "").lower() != "chart" \
                and not holds_text(p, brief.placements):
            keep.append(p)
    return sorted(keep, key=lambda p: 0 if p.kind == "shape" else 1)


def art_reference(brief: Brief, out_path: Path | str, brand_id: str = "") -> str:
    """The layout reference for painters that respect one: the brand art and
    logo (and free decorative shapes) at their final positions, flattened on
    white. No text, no text holders, no tonal hints: models copy glyphs they are
    shown and reproduce soft blobs as spots. Copy zones go in the prompt."""
    from PIL import Image

    from .. import store
    from ..fidelity.typo import as_int
    from ..layout.canvas import _brief_size, _draw_shape, _paint_color, _paste_asset

    W, H = _brief_size(brief)
    im = Image.new("RGBA", (W, H), REFERENCE_CANVAS + (255,))
    catalog = {a.id: a for a in store.load_catalog(brand_id)} if brand_id else {}
    for p in _reference_pieces(brief):
        st = p.style or {}
        if p.kind == "shape":
            _draw_shape(im, p, W, H, fill=_paint_color(st.get("fill", "#0b1a3a"), (11, 26, 58)),
                        stroke=_paint_color(st.get("stroke")), width=as_int(st.get("strokeWidth"), 0))
            continue
        a = catalog.get(p.asset_id)
        if a and a.png:
            _paste_asset(im, p, a.png, W, H)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.convert("RGB").save(out)
    return str(out)


# words that name a colour or a generic idea, never one specific asset
_COMMON_WORDS = {"green", "white", "blue", "yellow", "red", "orange", "purple", "pink", "black", "dark", "light",
                 "gold", "grey", "gray", "brand", "icon", "illustration", "celebration", "happy", "small", "large"}


def asset_words(brief: Brief, brand_id: str = "") -> set[str]:
    """Words that name a placed asset (its catalog name and role), for scrubbing prompts."""
    import re

    from .. import store

    words: set[str] = set()
    for p in brief.placements or []:
        if p.kind != "image":
            continue
        a = store.get_asset(brand_id, p.asset_id) if brand_id and p.asset_id else None
        for src in ((a.name if a else ""), p.role.replace("_", " ")):
            words |= {w for w in re.findall(r"[a-z]+", src.lower()) if len(w) > 3}
    words.discard("logo")  # "logo" is a role word; the wordmark's own name still counts
    return (words - _COMMON_WORDS) | ({"logo", "wordmark"} if any("logo" in p.role for p in brief.placements or []) else set())


def strip_brand(story: str, brand: str) -> str:
    """Take the brand's name out of the scene, keeping what it describes:
    "a chilled Coca-Cola bottle" is a bottle to paint, not a logo."""
    import re

    tokens = re.findall(r"[A-Za-z0-9]+", brand or "")
    if not tokens:
        return story
    name = r"[\s-]*".join(map(re.escape, tokens))
    story = re.sub(rf"\b{name}(?:['\u2019]s)?\b\s*", "", story, flags=re.I)
    return re.sub(r"\s{2,}", " ", story).strip()


def scrub_story(story: str, words: set[str], brand: str = "") -> str:
    """Drop every clause of the scene text that mentions a placed asset: the
    painter paints what the prompt names ("a glow where the streak flame sits"
    became a second, painted flame). The brand's own name is only taken out
    (strip_brand): the logo's file name carries it, and its clause is often the
    scene's subject."""
    import re

    if brand:
        story = strip_brand(story, brand)
        words = words - {t.lower() for t in re.findall(r"[A-Za-z0-9]+", brand)}
    if not words:
        return story
    alts = "|".join(sorted(map(re.escape, words), key=len, reverse=True))
    colours = "|".join(c for c in _COMMON_WORDS)
    story = re.sub(rf"\b(?:{alts})\s+(?=(?:{colours})\b)", "", story, flags=re.I)  # "Duolingo green" is a colour
    pattern = re.compile(r"\b(" + alts + r")s?\b", re.I)
    keep = [c for c in re.split(r"(?<=[.;:,])\s+", story) if not pattern.search(c)]
    return re.sub(r"[,;:]\s*$", ".", " ".join(keep).strip())


_QUOTED = re.compile(r"(?:(?<=[\s(])|^)['\"\u2018\u201c][A-Za-z][^'\"\u2019\u201d\n]{0,40}['\"\u2019\u201d](?![A-Za-z])")
_LETTERING = re.compile(
    r"\b(?:reading|saying|labell?ed|captioned|titled|inscribed|spelling|texts?|fonts?|typefaces?|typography|"
    r"lettering|letters|captions?|headlines?)\b|\b\d+\s?pt\b", re.I)
_PX_PAREN = re.compile(r"\s*\([^()]*\b\d+(?:\s?x\s?\d+)?\s?px\b[^()]*\)", re.I)
# what a calm area is FOR: "(behind 'Learn a language')", "for dark typography"
_PURPOSE = re.compile(
    r"\s*\(?\b(?:for|behind|to accommodate)\b[^.;()]*?"
    r"(?:\btexts?\b|\btypography\b|\bheadlines?\b|\bcopy\b|\bcaptions?\b|\bCTA\b|\bsub-?copy\b|"
    r"['\"\u2018\u201c][^'\"\u2019\u201d]*['\"\u2019\u201d])[^.;(),]*\)?", re.I)
_PX = re.compile(r"\b\d+(?:\s?x\s?\d+)?\s?px\b\s?", re.I)
_NAMED_HEX = re.compile(r"\b([A-Z][\w-]*(?: [A-Z][\w-]*)?)\s*\((#[0-9A-Fa-f]{6})\)")


_NEGATED = re.compile(
    r"\b(?:no|without|never|zero|free of|nor)\s+(?:\w+\s+){0,2}?"
    r"(?:reading|texts?|fonts?|typefaces?|typography|lettering|letters|captions?|headlines?)\b"
    r"|\b(?:text|lettering)-free\b", re.I)


def _asks_for_lettering(sentence: str) -> bool:
    """True when the sentence asks for words to be painted ("no text" does not)."""
    return bool(_QUOTED.search(sentence) or _LETTERING.search(_NEGATED.sub("", sentence)))


def clean_scene_text(text: str, palette: list | None = None, drop_zones: bool = False) -> str:
    """The planner's scene, safe for a painter:
    - a sentence that asks for lettering goes whole (quoted words, "reading",
      "text", fonts, pt sizes): told "no text" too, the painter paints the
      blank chips or signs the words were meant for (a ring of empty pills);
    - what a calm area is FOR goes ("for dark typography", "(behind 'Sale')"),
      the area stays; with `drop_zones` (layout-first: the measured zone
      lines or the layout image are the truth, the planner's zones go stale
      once the layout is fitted) such a sentence goes whole;
    - pixel sizes go (meaningless to a painter);
    - a palette name on the wrong hex ("Polar (#4B4B4B)") takes the right one."""
    sentences = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    keep = []
    for s in sentences:
        if s and drop_zones and _PURPOSE.search(s):
            # the zone goes from its clause on; a one-sentence scene keeps its subject
            clauses = s.split(", ")
            cut = next(i for i, c in enumerate(clauses) if _PURPOSE.search(c) or i == len(clauses) - 1)
            s = ", ".join(clauses[:cut]).rstrip(",;: ") + "." if cut else ""
        if not s:
            continue
        s = _PURPOSE.sub("", s)
        if not _asks_for_lettering(s):
            keep.append(s)
    out = " ".join(keep)
    out = _PX.sub("", _PX_PAREN.sub("", out))
    by_hex = {str(p.get("hex", "")).upper(): str(p.get("name", "")) for p in palette or []
              if isinstance(p, dict) and p.get("name") and p.get("hex")}
    names = {n.lower() for n in by_hex.values()}

    def rename(m: re.Match) -> str:
        words, hx = m.group(1), m.group(2).upper()
        right = by_hex.get(hx)
        if not right:
            return m.group(0)
        for k in (2, 1):  # "Deep Polar" keeps "Deep", swaps the palette name
            parts = words.split(" ")
            tail = " ".join(parts[-k:]) if len(parts) >= k else ""
            if tail.lower() in names and tail.lower() != right.lower():
                head = " ".join(parts[:-k])
                return f"{head + ' ' if head else ''}{right} ({m.group(2)})"
        return m.group(0)

    out = _NAMED_HEX.sub(rename, out)
    out = re.sub(r"\s+([,.;:])", r"\1", out)
    return re.sub(r"\s{2,}", " ", out).strip()


def _brand_name(brand_id: str) -> str:
    """The brand's display name, for strip_brand ("" when unknown)."""
    from .. import store

    b = store.get_brand(brand_id) if brand_id else None
    return b.name if b else ""


def _scene_lines(brief: Brief, grammar=None, brand_id: str = "", drop_zones: bool = False) -> list[str]:
    """The planner's scene, cleaned (clean_scene_text). `drop_zones` for
    layout-first prompts, whose copy zones come from the fitted layout."""
    palette = list(getattr(grammar, "palette", None) or []) if grammar else []
    if brief.bg_prompt:  # the planner wrote the painting's prompt itself
        lines = [clean_scene_text(scrub_story(brief.bg_prompt, asset_words(brief, brand_id), _brand_name(brand_id)),
                                   palette, drop_zones)]
        if brief.palette:
            lines.append(f"Main colours: {', '.join(brief.palette)}.")
        return lines
    lines = []
    style = getattr(grammar, "art_style", "") if grammar else ""
    if style:
        lines.append(f"Art style: {style}.")
    story = clean_scene_text(scrub_story(brief.bg_story or "", asset_words(brief, brand_id), _brand_name(brand_id)),
                             palette, drop_zones)
    if story:
        lines.append(f"Scene: {story}")
    return lines


def _where(rect: list[float]) -> str:
    x, y, w, h = rect
    cx, cy = x + w / 2, y + h / 2
    v = "top" if cy < 0.36 else "bottom" if cy > 0.64 else "middle"
    hz = "left" if cx < 0.36 else "right" if cx > 0.64 else "centre"
    return "centre" if v == "middle" and hz == "centre" else f"{v} {hz}" if v != "middle" else f"middle {hz}"


def _logo_lines(brief: Brief, brand_id: str = "") -> list[str]:
    """Where the logo sits and the plain backdrop its planned colour needs, so
    the approved colourway reads on the painting and is kept."""
    from .. import store

    lines = []
    for p in brief.placements or []:
        if p.kind != "image" or "logo" not in p.role:
            continue
        a = store.get_asset(brand_id, p.asset_id) if brand_id else None
        ink = (a.colors or [""])[0] if a else ""
        tone = ("dark" if brand_colors.luminance(ink) > LOGO_LIGHT else "pale") if ink else "plain"
        lines.append(f"At the {_where(p.rect)}: the brand logo ({ink or 'its own colour'}) sits there: keep that "
                     f"area {tone}, even and uncluttered, never the logo's own hue, nothing painted behind it.")
    return lines


def _art_stage_lines(brief: Brief, brand_id: str = "") -> list[str]:
    """Each placed art piece's stage: an empty setting where it is added later."""
    from .. import store

    lines = []
    for p in brief.placements or []:
        if p.kind != "image" or "logo" in p.role:
            continue
        a = store.get_asset(brand_id, p.asset_id) if brand_id else None
        name = (a.name if a else p.role).replace("_", " ")
        size = round(p.rect[2] * p.rect[3] * 100)
        cols = ", ".join((a.colors or [])[:3]) if a else ""
        contrast = (f" Keep the colours right around that spot in strong contrast with {cols} (never the same hue).") if cols else ""
        lines.append(f"At the {_where(p.rect)} (about {size}% of the canvas): {stage_setting(p, name)}; the scene's "
                     f"light and mood lead toward it.{contrast}")
    return lines


def _foreground_lines(brief: Brief, brand_id: str = "") -> list[str]:
    """What is composited on top and where, so the scene can support it:
    calm under each piece, light and mood that relate to it."""
    from .. import store

    lines = _art_stage_lines(brief, brand_id)
    lines += _logo_lines(brief, brand_id)
    for p in brief.placements or []:
        if p.kind == "shape" and str((p.style or {}).get("fill") or "none").lower() not in ("none", "transparent", ""):
            # never name the card or button: told 'a white card sits here', the model paints one
            lines.append(f"Keep the {_where(p.rect)} plain, soft and low-detail.")
    lines += _copy_zone_lines(brief)
    return lines


_OPEN_REGIONS = (  # (name, rect): halves first, so a tie keeps the larger area
    ("top half", [0.0, 0.0, 1.0, 0.5]), ("bottom half", [0.0, 0.5, 1.0, 0.5]),
    ("left half", [0.0, 0.0, 0.5, 1.0]), ("right half", [0.5, 0.0, 0.5, 1.0]),
    ("top third", [0.0, 0.0, 1.0, 1 / 3]), ("bottom third", [0.0, 2 / 3, 1.0, 1 / 3]),
    ("left third", [0.0, 0.0, 1 / 3, 1.0]), ("right third", [2 / 3, 0.0, 1 / 3, 1.0]),
)


def _covered(region: list[float], rects: list[list[float]]) -> float:
    """Share of `region` the rects cover (overlaps counted once per rect)."""
    rx, ry, rw, rh = region
    area = 0.0
    for x, y, w, h in rects:
        ix = max(0.0, min(rx + rw, x + w) - max(rx, x))
        iy = max(0.0, min(ry + rh, y + h) - max(ry, y))
        area += ix * iy
    return area / max(1e-9, rw * rh)


def composition_line(brief: Brief) -> str:
    """Where the scene's focal subject lives: the part of the canvas the copy
    leaves most open (the logo breaks ties); the copy areas stay open background.
    Without it the painter puts its hero anywhere, often under the headline."""
    ps = brief.placements or []
    copy = [p.rect for p in ps if p.kind == "text" and (p.content or "").strip()]
    if not copy:
        return ""
    logos = [p.rect for p in ps if p.kind == "image" and "logo" in p.role]
    # copy decides; a small logo corner only breaks ties (a subject sits beside it fine)
    name, _ = min(_OPEN_REGIONS, key=lambda r: _covered(r[1], copy) + 0.25 * _covered(r[1], logos))
    copy_at = ", ".join(sorted({_where(r) for r in copy}))
    return (f"Composition: the scene's focal subject and its richest detail live in the {name} of the canvas. "
            f"Behind the copy ({copy_at}) is open background of the same scene: no object, figure or pattern there.")


_ZONE_TONE = {
    "dark": "light copy sits there: keep it deep, even and uncluttered",
    "light": "dark copy sits there: keep it light, even and uncluttered",
    "calm": "copy sits there: keep it calm, even and uncluttered",
}


def copy_tone(ink: str) -> str:
    """The paint a copy's ink needs under it: "dark", "light" or "calm" (no ink)."""
    return ("dark" if ink_is_light(ink) else "light") if ink else "calm"


def _copy_zone_lines(brief: Brief) -> list[str]:
    """One plain tone line per place where copy sits: where it is and the paint
    its ink needs. Words only: a tonal patch in a reference comes back as a spot."""
    zones: dict[str, set[str]] = {}
    ps = brief.placements or []
    for p in ps:
        if p.kind != "text" or not (p.content or "").strip():
            continue
        if any(s.kind == "shape" and _filled(s) and _inside_share(p.rect, s.rect) >= 0.6 for s in ps):
            continue  # its card or pill backs it: the paint under it asks nothing
        zones.setdefault(_where(p.rect), set()).add(copy_tone(str((p.style or {}).get("color") or "")))
    # light and dark copy in one zone: one calm line, never two that contradict
    return [f"At the {where}: {_ZONE_TONE[needs.pop() if len(needs) == 1 else 'calm']}."
            for where, needs in sorted(zones.items())]


def _filled(shape) -> bool:
    return str((shape.style or {}).get("fill") or "none").lower() not in ("none", "transparent", "")


_GLOW_WORDS = ("glowing", "glows", "glow", "radiating", "burning", "blazing", "flaming")


def stage_setting(p, asset_name: str = "") -> str:
    """The stage as an empty setting for an object added later. The asset is
    never named or described: diffusion models paint what a prompt names, even
    under 'never paint' (a named flame was painted as a second flame)."""
    import re

    stage = str((p.style or {}).get("stage") or "").strip()
    banned = {w for w in re.findall(r"[a-z]+", asset_name.lower()) if len(w) > 2} | set(_GLOW_WORDS)
    for w in sorted(banned, key=len, reverse=True):
        stage = re.sub(rf"\b{w}\b", "", stage, flags=re.I)
    stage = re.sub(r"\s{2,}", " ", stage).strip(" ,.-—")
    where = f"{stage} — " if stage else ""
    return (f"{where}an empty, uncluttered spot with a plain surface and soft even light, where a separate object is "
            "added later; leave the spot itself bare")


def _field_lines(brief: Brief) -> list[str]:
    """The planner's colour fields, one short line each: where and which colour."""
    from ..brief.placements import _intent_hex

    lines = []
    for f in brief.bg_fields or []:
        hx = _intent_hex(f.intent, f.color)
        what = ", ".join(v for v in ((f.intent or "").strip(), hx or "") if v)
        if what:
            lines.append(f"At the {_where(f.rect)}: a calm, even area of {what}.")
    return lines


_ART_REF_INTRO = (
    "BACKGROUND ONLY. The attached image shows only the brand artwork and logo at their final positions on a "
    "blank white canvas; the copy is added later in the places named below. The white is EMPTY, not a colour "
    "to keep: paint one coherent, polished, full-bleed scene across the whole canvas, edge to edge, with a "
    "natural setting where each shown piece sits. Never redraw, copy, restyle or duplicate the shown pieces: "
    "the application composites the exact pieces back on top."
)
_FULL_REF_INTRO = (
    "BACKGROUND PLATE. The attached image is this ad's finished layout on an empty mid-grey canvas: its copy, "
    "buttons, logo and artwork at their exact final positions, in their real colours. Design and paint the "
    "full-bleed scene that sits BEHIND this layout, edge to edge, and return it as the clean background plate, "
    "as if every overlay had been lifted off: the application composites each overlay back exactly where it "
    "is shown. So never paint the shown letters, words, buttons, cards, logo or artwork, nor any copy of them. "
    "Compose the scene for this layout the way a designer would: under each block of copy, paint the surface "
    "it will sit on in the tone its colour needs to read (deep under light copy, light under dark copy), and "
    "let the subject and its detail live around the copy, not under it. The copy sits straight on the scene: "
    "paint no frames, pills, panels, label slots or blank placeholder shapes for it to sit in. The grey is "
    "empty canvas, not a colour to keep."
)
_NO_REF_INTRO = (
    "BACKGROUND ONLY: paint one coherent, polished, full-bleed scene across the whole canvas, edge to edge. "
    "The real pieces are placed on top afterwards, in the places named below."
)


def bg_prompt(brief: Brief, grammar=None, brand_id: str = "", reference: bool | str = True) -> str:
    """The painter's prompt for a layout-first design: the planner's own scene,
    then where each piece and copy block sits and the tone it needs, no lettering.
    `reference`: True/"art" (art reference attached), False/"none" (prompt
    only) or "full" (the whole layout attached: the painter sees the copy, so it
    gets no composition rule and no zone-by-zone tone lines)."""
    mode = "full" if reference == "full" else "none" if reference in (False, "none") else "art"
    lines = _scene_lines(brief, grammar, brand_id, drop_zones=True)
    if mode == "full":
        lines.append(_FULL_REF_INTRO)
        lines += _field_lines(brief) + _art_stage_lines(brief, brand_id)
    else:
        lines.append(_ART_REF_INTRO if mode == "art" else _NO_REF_INTRO)
        comp = composition_line(brief)
        lines += ([comp] if comp else []) + _field_lines(brief) + _foreground_lines(brief, brand_id)
    if grammar and getattr(grammar, "palette", None):
        hexes = ", ".join(f"{p.get('name', '')} {p.get('hex', '')}".strip() for p in grammar.palette[:6])
        lines.append(f"Use the brand palette: {hexes}.")
    lines.append(_no_text_line())
    return "\n".join(lines)


def _load_grammar(brand_id: str):
    if not brand_id:
        return None
    try:
        from .. import store

        return store.load_grammar(brand_id)
    except Exception as e:  # the plan's own prompt still paints without the brand grammar
        log.warning("fill: brand grammar unavailable for %s (%s)", brand_id, str(e)[:80])
        return None


def full_reference(brief: Brief, out_path: Path | str, brand_id: str = "") -> str:
    """The whole layout (copy, shapes, art, logo) exactly as planned, flattened
    on mid grey: the reference for FILL_REFERENCE=full."""
    from ..layout.canvas import render_layout

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    render_layout(brief, out, brand_id=brand_id, mode="proof")
    flatten_reference(out, canvas=FULL_REFERENCE_CANVAS)
    return str(out)


def _paint(brief: Brief, out_path: Path, brand_id: str, workdir: Path, grammar,
           on_prepared: Callable[[str, str], None] | None, reference: str | None = None) -> tuple[bytes, str, str]:
    """(raw image, prompt, reference path or "") per the backend's profile, or
    per `reference` ("none" | "art" | "full") when given."""
    size = _size_str(getattr(brief, "ratio", "1:1"))
    mode = reference or config.image_profile()["reference"]
    if mode == "art" and not _reference_pieces(brief):
        mode = "none"  # nothing to show: a blank white guide says nothing, the zone lines do
    if mode == "none":
        prompt = bg_prompt(brief, grammar, brand_id, reference=False)
        if on_prepared:
            on_prepared(prompt, "")
        return llm.generate_image(prompt, size=size), prompt, ""
    guide = workdir / f"{out_path.stem}_guide.png"
    ref = full_reference(brief, guide, brand_id) if mode == "full" else art_reference(brief, guide, brand_id)
    prompt = bg_prompt(brief, grammar, brand_id, reference=mode)
    if on_prepared:
        on_prepared(prompt, ref)
    return llm.edit_image(prompt, ref, size=size, strength=0.8, background="opaque"), prompt, ref


def fill_background(
    brief: Brief,
    out_path: Path | str,
    brand_id: str = "",
    workdir: Path | None = None,
    on_prepared: Callable[[str, str], None] | None = None,
    reference: str | None = None,
) -> tuple[str, str, str]:
    """Paint the full scene behind the pieces: with the art reference, or from
    the prompt alone when the backend's profile says "none".

    Returns (bg_path, fill_prompt, reference_path or "")."""
    out = Path(out_path)
    workdir = Path(workdir) if workdir else out.parent
    workdir.mkdir(parents=True, exist_ok=True)
    raw, prompt, ref = _paint(brief, out, brand_id, workdir, _load_grammar(brand_id), on_prepared, reference)
    raw, holes = opaque_scene(raw)
    if holes:
        log.warning("fill: painter left %.0f%% of the canvas see-through; filled with the scene tone", holes * 100)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(raw)
    return str(out), prompt, ref


REFERENCE_CANVAS = (255, 255, 255)  # the blank the painter is told to paint over
# the full layout sits on mid grey: white copy on white is invisible to the painter
FULL_REFERENCE_CANVAS = (128, 128, 128)
SEE_THROUGH = 128  # alpha below this counts as a hole


def flatten_reference(path: Path | str, canvas: tuple[int, int, int] = REFERENCE_CANVAS) -> None:
    """Put the layout on a solid canvas. A see-through reference invites the
    painter to keep the see-through areas, which composite as black holes."""
    from PIL import Image

    im = Image.open(path).convert("RGBA")
    base = Image.new("RGBA", im.size, canvas + (255,))
    Image.alpha_composite(base, im).convert("RGB").save(path)


def opaque_scene(png: bytes) -> tuple[bytes, float]:
    """The painted scene with no see-through pixels, and the share that were.
    Holes are filled with a heavy blur of the scene around them, so they read
    as soft light rather than black."""
    from io import BytesIO

    from PIL import Image, ImageFilter

    im = Image.open(BytesIO(png)).convert("RGBA")
    alpha = im.getchannel("A")
    hist = alpha.histogram()
    holes = sum(hist[:SEE_THROUGH]) / (im.width * im.height)
    if holes == 0:
        return png, 0.0
    solid = alpha.point(lambda a: 255 if a >= SEE_THROUGH else 0)
    rgb = im.convert("RGB")
    opaque = [px for px, a in zip(rgb.resize((64, 64)).getdata(), solid.resize((64, 64)).getdata()) if a]
    tone = tuple(sum(c[i] for c in opaque) // len(opaque) for i in range(3)) if opaque else REFERENCE_CANVAS
    filler = Image.composite(rgb, Image.new("RGB", im.size, tone), solid)
    filler = filler.filter(ImageFilter.GaussianBlur(max(im.size) // 12))
    out = Image.composite(rgb, filler, solid)
    buf = BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue(), holes


def composite_back(src_path: Path | str, edited_png: bytes, mask_path: Path | str, out_path: Path | str) -> None:
    """Enforce 'everything outside the edit window pixel-identical' in code.

    The image model drifts whole-canvas even with a perfect mask — so we keep the
    original everywhere except inside the masked windows (2px feather)."""
    from io import BytesIO

    from PIL import Image, ImageFilter

    src = Image.open(src_path).convert("RGBA")
    edt = Image.open(BytesIO(edited_png)).convert("RGBA")
    if edt.size != src.size:
        edt = edt.resize(src.size)
    mask = Image.open(mask_path).convert("RGBA")
    keep = mask.split()[3].filter(ImageFilter.GaussianBlur(2))  # 255 = keep original
    out = Image.composite(src, edt, keep)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.convert("RGB").save(out_path)
