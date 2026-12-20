"""Display typography: the text treatments a type preset asks for.

A text placement whose style carries any treatment (case, tracking, stroke,
highlight, rotation, stack) is set here; plain text keeps the original path in
canvas._draw_text. The layout is computed once as runs (one per line, px
offsets inside the placement rect) so the composite, the manifest and the
editor all draw the same thing.

  case       upper | lower | title — applied when drawn; the content stays as written
  tracking   letter spacing in em
  stroke     outline colour (+ strokeWidth as a fraction of the size);
             color "none" makes the text outline-only
  highlight  a marker bar behind each line
  rotation   degrees, the whole piece (or one stack line) tilted about its centre
  stack      per-line styling for stacked display type: [{text, font, weight,
             color, scale, case, rotation}] — the lines are set at sizes
             relative to each other (scale) and never wrap
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from PIL import Image, ImageDraw

from ..fidelity.typo import as_weight, load_font, resolve_font_path

TREATMENTS = ("case", "tracking", "stroke", "highlight", "rotation", "stack")
CASES = ("upper", "lower", "title")
MAX_ROTATION = 12.0
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass
class Run:
    """One line of set type, px offsets relative to the placement rect."""
    text: str
    font: str
    font_path: str
    size: int
    weight: int
    color: str | None  # None = outline only
    x: float
    y: float
    w: float
    tracking: float = 0.0  # px
    stroke: str | None = None
    stroke_width: int = 0
    highlight: str | None = None
    rotation: float = 0.0  # this line's own tilt (stack lines)


def is_styled(style: dict | None) -> bool:
    return any((style or {}).get(k) for k in TREATMENTS)


def _hex(v) -> str | None:
    return v.upper() if isinstance(v, str) and _HEX.match(v) else None


def _num(v, lo: float, hi: float) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, f))


def _words(s: str) -> str:
    return " ".join(s.lower().split())


def clean_treatments(style: dict, content: str) -> dict:
    """Planner styles are untrusted: keep only treatments the renderer can draw,
    in range. A stack whose lines do not spell the content is dropped."""
    out = dict(style)
    if out.get("case") not in CASES:
        out.pop("case", None)
    for key, lo, hi in (("tracking", -0.05, 0.3), ("rotation", -MAX_ROTATION, MAX_ROTATION), ("strokeWidth", 0.01, 0.1)):
        val = _num(out.get(key), lo, hi) if key in out else None
        if val is None:
            out.pop(key, None)
        else:
            out[key] = val
    for key in ("stroke", "highlight"):
        if key in out and not _hex(out[key]):
            out.pop(key)
    if str(out.get("color", "")).lower() == "none" and not out.get("stroke"):
        out.pop("color")  # outline-only needs an outline
    stack = out.get("stack")
    if stack is not None:
        lines = [ln for ln in stack if isinstance(ln, dict) and str(ln.get("text") or "").strip()] if isinstance(stack, list) else []
        if lines and _words(" ".join(str(ln["text"]) for ln in lines)) == _words(content):
            out["stack"] = [_clean_line(ln) for ln in lines][:8]
        else:
            out.pop("stack")
    return out


def _clean_line(ln: dict) -> dict:
    line = {"text": str(ln["text"]).strip()}
    if isinstance(ln.get("font"), str) and ln["font"].strip():
        line["font"] = ln["font"].strip()
    if ln.get("weight") is not None:
        line["weight"] = as_weight(ln["weight"])
    if _hex(ln.get("color")) or str(ln.get("color", "")).lower() == "none":
        line["color"] = ln["color"]
    scale = _num(ln.get("scale"), 0.25, 3.0)
    if scale is not None:
        line["scale"] = scale
    if ln.get("case") in CASES:
        line["case"] = ln["case"]
    rot = _num(ln.get("rotation"), -MAX_ROTATION, MAX_ROTATION)
    if rot:
        line["rotation"] = rot
    return line


def _cased(text: str, case: str | None) -> str:
    if case == "upper":
        return text.upper()
    if case == "lower":
        return text.lower()
    if case == "title":
        return _title(text)
    return text


def _title_word(word: str) -> str:
    """A word with a capital already (AI, iOS, NEW) is written as the copy has
    it; otherwise its first letter is capitalised (str.title() made 'AI' 'Ai'
    and "don't" "Don'T")."""
    if any(c.isupper() for c in word):
        return word
    for i, c in enumerate(word):
        if c.isalpha():
            return word[:i] + c.upper() + word[i + 1:]
    return word


def _title(text: str) -> str:
    return re.sub(r"\S+", lambda m: _title_word(m.group(0)), text)


def _width(font, text: str, tracking_px: float) -> float:
    return font.getlength(text) + tracking_px * max(0, len(text) - 1)


def _wrap(font, text: str, max_w: float, tracking_px: float) -> list[str]:
    out: list[str] = []
    for para in text.split("\n"):
        line = ""
        for word in para.split():
            trial = f"{line} {word}".strip()
            if line and _width(font, trial, tracking_px) > max_w:
                out.append(line)
                line = word
            else:
                line = trial
        out.append(line)
    return [ln for ln in out if ln] or [""]


def _ink(color) -> str | None:
    return None if str(color or "").lower() == "none" else (color or "#111111")


def layout_runs(content: str, style: dict, w: float, h: float, font_path_for) -> list[Run]:
    """Set the text in a w x h box; font_path_for(name) -> a font file path."""
    st = style or {}
    lh = _num(st.get("lineHeight"), 0.8, 2.2) or 1.1
    weight = as_weight(st.get("weight"))
    tracking_em = _num(st.get("tracking"), -0.05, 0.3) or 0.0
    stroke = _hex(st.get("stroke"))
    stroke_frac = (_num(st.get("strokeWidth"), 0.01, 0.1) or 0.04) if stroke else 0.0
    highlight = _hex(st.get("highlight"))
    cap = int(_num(st.get("size"), 6, 600) or 0)
    base_font = str(st.get("font") or "")

    if st.get("stack"):
        specs = [{
            "text": _cased(ln["text"], ln.get("case") or st.get("case")),
            "font": ln.get("font") or base_font,
            "weight": as_weight(ln.get("weight", weight)),
            "color": ln.get("color", st.get("color")),
            "scale": ln.get("scale", 1.0),
            "rotation": ln.get("rotation", 0.0),
        } for ln in st["stack"]]
        # widths are linear in size: measure at 100px, then solve for the base size
        probe = []
        for s in specs:
            fp = font_path_for(s["font"])
            f = load_font(fp, 100, s["weight"])
            probe.append((fp, _width(f, s["text"], tracking_em * 100) / 100))
        by_w = min(w / max(1e-6, pw * s["scale"]) for (fp, pw), s in zip(probe, specs))
        by_h = h / max(1e-6, sum(s["scale"] * lh for s in specs) - (lh - 1) * specs[-1]["scale"])
        base = max(6.0, min(by_w, by_h, cap or 10_000))
        runs, y = [], 0.0
        sizes = [max(6, int(base * s["scale"])) for s in specs]
        block = sum(sz * lh for sz in sizes) - (lh - 1) * sizes[-1]
        y = max(0.0, (h - block) / 2)
        for (fp, pw), s, size in zip(probe, specs, sizes):
            f = load_font(fp, size, s["weight"])
            lw = _width(f, s["text"], tracking_em * size)
            runs.append(Run(s["text"], s["font"], fp or "", size, s["weight"], _ink(s["color"]), _x(st, w, lw), y, lw,
                            tracking_em * size, stroke, round(stroke_frac * size), highlight, s["rotation"]))
            y += size * lh
        return runs

    text = _cased(content, st.get("case"))
    fp = font_path_for(base_font)
    lo, hi, best = 6, max(6, int(min(h, cap or h))), None
    while lo <= hi:  # largest size whose wrapped block fits the box
        mid = (lo + hi) // 2
        f = load_font(fp, mid, weight)
        lines = _wrap(f, text, w, tracking_em * mid)
        block = mid * (1 + (len(lines) - 1) * lh)
        if block <= h and all(_width(f, ln, tracking_em * mid) <= w for ln in lines):
            best, lo = (mid, lines), mid + 1
        else:
            hi = mid - 1
    size, lines = best or (6, _wrap(load_font(fp, 6, weight), text, w, tracking_em * 6))
    f = load_font(fp, size, weight)
    block = size * (1 + (len(lines) - 1) * lh)
    y = max(0.0, (h - block) / 2)
    runs = []
    for ln in lines:
        lw = _width(f, ln, tracking_em * size)
        runs.append(Run(ln, base_font, fp or "", size, weight, _ink(st.get("color")), _x(st, w, lw), y, lw,
                        tracking_em * size, stroke, round(stroke_frac * size), highlight))
        y += size * lh
    return runs


def _x(st: dict, w: float, lw: float) -> float:
    align = str(st.get("align") or "left")
    if align == "center":
        return (w - lw) / 2
    if align == "right":
        return w - lw
    return 0.0


def _draw_run(layer: Image.Image, r: Run, ox: float, oy: float, mode: str = "") -> None:
    d = ImageDraw.Draw(layer)
    x, y = ox + r.x, oy + r.y
    if mode == "silhouette":  # solid footprint for keep-out masks
        d.rectangle([x, y, x + r.w, y + r.size * 1.05], fill=(0, 0, 0, 255))
        return
    if r.highlight and mode != "wireframe":
        pad = r.size * 0.18
        d.rectangle([x - pad, y + r.size * 0.05, x + r.w + pad, y + r.size * 1.12], fill=r.highlight)
    font = load_font(r.font_path or None, r.size, r.weight)
    ink = (0, 0, 0, 255) if mode == "wireframe" else (r.color or (0, 0, 0, 0))
    stroke = {"stroke_width": r.stroke_width, "stroke_fill": r.stroke} if (r.stroke and r.stroke_width and mode != "wireframe") else {}
    if r.color is None and stroke:
        # outline only: draw on a scratch layer so the hollow fill does not erase what is below
        scratch = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        _text(ImageDraw.Draw(scratch), x, y, r, font, (0, 0, 0, 0), stroke)
        layer.alpha_composite(scratch)
        return
    _text(d, x, y, r, font, ink, stroke)


def _text(d: ImageDraw.ImageDraw, x: float, y: float, r: Run, font, ink, stroke: dict) -> None:
    if not r.tracking:
        d.text((x, y), r.text, font=font, fill=ink, **stroke)
        return
    for ch in r.text:  # letter spacing: glyph by glyph
        d.text((x, y), ch, font=font, fill=ink, **stroke)
        x += font.getlength(ch) + r.tracking


def draw_runs(im: Image.Image, runs: list[Run], box: tuple[float, float, float, float], rotation: float = 0.0, mode: str = "") -> None:
    """Draw the runs into the px box (x, y, w, h) of `im`, tilted about its centre."""
    x, y, w, h = box
    pad = int(max(w, h) * 0.5) + 8  # room for strokes, highlight bars and tilt
    piece = Image.new("RGBA", (int(w) + 2 * pad, int(h) + 2 * pad), (0, 0, 0, 0))
    for r in runs:
        if abs(r.rotation) > 0.5:
            line = Image.new("RGBA", piece.size, (0, 0, 0, 0))
            _draw_run(line, r, pad, pad, mode)
            cx, cy = pad + r.x + r.w / 2, pad + r.y + r.size / 2
            line = line.rotate(-r.rotation, center=(cx, cy), resample=Image.BICUBIC)
            piece.alpha_composite(line)
        else:
            _draw_run(piece, r, pad, pad, mode)
    if abs(rotation) > 0.5:
        piece = piece.rotate(-rotation, resample=Image.BICUBIC)  # clockwise, about the centre
    im.alpha_composite(piece, (int(x) - pad, int(y) - pad))


def font_path_resolver(default_path: str | None):
    """name -> font file; an empty name is the piece's own font."""
    cache: dict[str, str | None] = {}

    def resolve(name: str) -> str | None:
        if not name:
            return default_path
        if name not in cache:
            cache[name] = resolve_font_path(name) or default_path
        return cache[name]

    return resolve


def runs_for_manifest(runs: list[Run]) -> list[dict]:
    """Runs as plain dicts for the editor (font_src lets the browser load the face)."""
    from pathlib import Path

    out = []
    for r in runs:
        d = asdict(r)
        d["font_src"] = "/files/fonts/" + Path(r.font_path).name if r.font_path and "/fonts/" in r.font_path else ""
        d.pop("font_path")
        out.append(d)
    return out
