"""The layout-first canvas renderer.

One drawing core, three outputs:
  proof    — white canvas + REAL pieces (brand font text, exact element PNGs,
             designed shapes) — what the layout judge perfects BEFORE any pixels;
  keepout  — the same layout as solid black silhouettes on white — the keep-out
             guide the image model fills AROUND (white = fill, black = never touch);
  composite— a finished background + the real pieces on top (gallery/preview).

Text has no box behind it — font colour only — so it is drawn directly on the
field the bg fill will paint. Image/shape pieces carry optional style
"rotation" in degrees CLOCKWISE (tilt is part of the composition vocabulary;
never on text) — rotated around the piece centre.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .. import brand_colors, store
from ..fidelity.typo import as_int, as_line_gap, as_weight, fit_asset_box, fit_text_block, load_font, resolve_font_path
from . import charts, typeset
from ..models import Brief, Placement

RATIO_SIZE = {"1:1": (1024, 1024), "4:5": (1024, 1280), "9:16": (1024, 1536), "16:9": (1536, 1024)}
DEFAULT_TEXT_COLOR = "#111111"  # neutral: planners set brand inks per piece


def canvas_size(ratio: str) -> tuple[int, int]:
    return RATIO_SIZE.get(ratio or "1:1", (1024, 1024))


def _brief_size(brief) -> tuple[int, int]:
    return canvas_size(getattr(brief, "ratio", None) or "1:1")


def _rect_px(rect: list[float], W: int, H: int) -> tuple[float, float, float, float]:
    x, y, w, h = [float(v) for v in rect]
    return x * W, y * H, w * W, h * H


def _font_path(brief: Brief, style: dict) -> str | None:
    src = str(style.get("font_src") or "")
    if src.startswith("/files/fonts/"):
        from .. import config

        p = config.WORKSPACE / "fonts" / src.split("/")[-1]
        if p.exists():
            return str(p)
    return resolve_font_path(str(style.get("font") or style.get("font_family") or ""))


def _dashed_rect(d: ImageDraw.ImageDraw, x0: float, y0: float, x1: float, y1: float, color, dash: float = 14.0, gap: float = 10.0, width: int = 3):
    import math

    plth = int(max(1, width))
    for (a, hor) in (((x0, y0, x1, y0), True), ((x1, y0, x1, y1), False), ((x1, y1, x0, y1), True), ((x0, y1, x0, y0), False)):
        (ax, ay, bx, by) = a
        from math import hypot
        length = hypot(bx - ax, by - ay)
        n = max(1, int(length // (dash + gap)))
        step = length / n
        u0, u1, v = (ax, bx, ay) if hor else (ay, by, ax)
        du = (step if u1 >= u0 else -step)
        for i in range(n):
            t0 = u0 + i * du
            t1 = t0 + (dash if u1 >= u0 else -dash)
            if hor:
                d.rectangle([min(t0, t1), v - plth / 2, max(t0, t1), v + plth / 2], fill=color)
            else:
                d.rectangle([v - plth / 2, min(t0, t1), v + plth / 2, max(t0, t1)], fill=color)


def _draw_rect(im: Image.Image, x: float, y: float, w: float, h: float, fill, stroke=None, radius=0, W: int = 0, H: int = 0):
    d = ImageDraw.Draw(im)
    if not fill and not stroke:
        return
    try:
        r = float(radius or 0)
    except Exception:
        r = 0.0
    if r >= min(w, h) / 2 or r >= 999:
        d.rounded_rectangle([x, y, x + w, y + h], radius=min(w, h) / 2, fill=fill, outline=stroke, width=2 if stroke else 0)
    elif r > 0:
        d.rounded_rectangle([x, y, x + w, y + h], radius=min(max(0, r), min(w, h) / 2), fill=fill)
    else:
        d.rectangle([x, y, x + w, y + h], fill=fill, outline=stroke, width=2 if stroke else 0)


def _draw_arrow(im: Image.Image, p: Placement, W: int, H: int, fill, silhouette: bool = False) -> None:
    """Draw a leader line / pointer arrow from style['from'] to style['to'] (normalized 0..1)."""
    import math

    st = p.style or {}
    f = st.get("from") or [p.rect[0], p.rect[1] + p.rect[3] / 2]
    t = st.get("to") or [p.rect[0] + p.rect[2], p.rect[1] + p.rect[3] / 2]
    x1, y1 = float(f[0]) * W, float(f[1]) * H
    x2, y2 = float(t[0]) * W, float(t[1]) * H
    rgb = brand_colors._rgb(str(st.get("color") or "")) if not silhouette else None
    color = (0, 0, 0, 255) if silhouette else ((rgb[0], rgb[1], rgb[2], 255) if rgb else fill)
    lw = max(2, int(round(float(st.get("width") or 3))))
    head = str(st.get("head") or "arrow").lower()
    d = ImageDraw.Draw(im)
    if st.get("elbow"):
        mx = x1 + (x2 - x1) * 0.45
        d.line([(x1, y1), (mx, y1), (x2, y2)], fill=color, width=lw)
        dx, dy = x2 - mx, y2 - y1
    else:
        d.line([(x1, y1), (x2, y2)], fill=color, width=lw)
        dx, dy = x2 - x1, y2 - y1
    if head == "dot":
        r = lw * 1.8
        d.ellipse([x2 - r, y2 - r, x2 + r, y2 + r], fill=color)
    elif head == "arrow":
        ang = math.atan2(dy, dx)
        hl = max(10, lw * 3.5)
        a1, a2 = ang + math.radians(150), ang - math.radians(150)
        d.polygon([(x2, y2), (x2 + hl * math.cos(a1), y2 + hl * math.sin(a1)),
                   (x2 + hl * math.cos(a2), y2 + hl * math.sin(a2))], fill=color)


def _draw_shape(im: Image.Image, p: Placement, W: int, H: int, fill, stroke=None, width=0, silhouette=False):
    x, y, w, h = _rect_px(p.rect, W, H)
    st = p.style or {}
    shape = str(st.get("shape") or "rect").lower()
    if shape == "chart":  # infographic data, drawn from exact numbers
        if st.get("chart"):
            charts.draw_chart(im, st["chart"], (x, y, w, h), silhouette=silhouette)
        return
    if shape == "arrow":
        _draw_arrow(im, p, W, H, fill, silhouette=silhouette)
        return
    rot = float(st.get("rotation") or 0)

    def _paint(d: ImageDraw.ImageDraw, x0: float, y0: float):
        if shape == "circle":
            d.ellipse([x0, y0, x0 + w, y0 + h], fill=fill, outline=stroke, width=width)
            return
        if shape == "pill":
            d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=h / 2, fill=fill, outline=stroke, width=width)
            return
        r = float(st.get("radius") or 0)
        if r > 0:
            d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=r, fill=fill, outline=stroke, width=width)
        else:
            d.rectangle([x0, y0, x0 + w, y0 + h], fill=fill, outline=stroke, width=width)

    if abs(rot) > 0.5:
        # draw on a scratch layer, tilt clockwise around the piece centre
        layer = Image.new("RGBA", (max(1, int(w) + 2), max(1, int(h) + 2)), (0, 0, 0, 0))
        _paint(ImageDraw.Draw(layer), 1, 1)
        layer = layer.rotate(-rot, expand=True, resample=Image.BICUBIC)
        im.alpha_composite(layer, (int(x + w / 2 - layer.width / 2), int(y + h / 2 - layer.height / 2)))
    else:
        _paint(ImageDraw.Draw(im), x, y)


def asset_paste_box(p: Placement, png: str, W: int, H: int) -> list[float]:
    """px box the asset image should occupy so its INK is aspect-fit centred in
    the placement rect (shared by the renderer and the manifest layer bbox)."""
    x, y, w, h = _rect_px(p.rect, W, H)
    try:
        asset = Image.open(png)
        sw, sh = asset.size
    except Exception:
        return [x, y, w, h]
    ax0, ay0, ax1, ay1 = fit_asset_box([0.0, 0.0, 1.0, 1.0], png)
    ink_w = max(1e-6, (ax1 - ax0) * sw)
    ink_h = max(1e-6, (ay1 - ay0) * sh)
    scale = min(w / ink_w, h / ink_h) if ink_w > 0 and ink_h > 0 else 1.0
    nw, nh = sw * scale, sh * scale
    ox = x + w / 2 - (ax0 + ax1) / 2 * nw
    oy = y + h / 2 - (ay0 + ay1) / 2 * nh
    return [ox, oy, nw, nh]


def paste_ghost(im: Image.Image, p: Placement, png: str, W: int, H: int, alpha: float = 0.30):
    """Asset rendered as a low-alpha ghost — palette reference for the model only."""
    asset = Image.new("RGBA", im.size, (0, 0, 0, 0))
    _paste_asset(asset, p, png, W, H)
    if asset.getbbox() is None:
        return
    a = asset.split()[3].point(lambda v: int(v * alpha))
    alpha_asset = asset.copy()
    alpha_asset.putalpha(a)
    im.alpha_composite(alpha_asset)


def _paste_asset(im: Image.Image, p: Placement, png: str, W: int, H: int, silhouette: bool = False):
    x, y, w, h = _rect_px(p.rect, W, H)
    if w < 2 or h < 2:
        return
    try:
        asset = Image.open(png).convert("RGBA")
    except Exception:
        return
    ox, oy, nw, nh = asset_paste_box(p, png, W, H)
    if nw < 1 or nh < 1:
        return
    asset = asset.resize((max(1, int(nw)), max(1, int(nh))), Image.LANCZOS)
    rot = float((p.style or {}).get("rotation") or 0)
    if abs(rot) > 0.5:
        cx, cy = ox + nw / 2, oy + nh / 2
        asset = asset.rotate(-rot, expand=True, resample=Image.BICUBIC)  # clockwise degrees
        ox, oy = cx - asset.width / 2, cy - asset.height / 2
    if silhouette:
        alpha = asset.split()[3]
        solid = Image.merge("RGBA", (Image.new("L", asset.size, 0),) * 3 + (alpha,))
        im.alpha_composite(solid, (int(ox), int(oy)))
        return
    asset, pad = outline_under(asset, (p.style or {}).get("outline"))
    _alpha_composite_clipped(im, asset, int(ox) - pad, int(oy) - pad)


def _alpha_composite_clipped(im: Image.Image, layer: Image.Image, x: int, y: int):
    """alpha_composite that accepts a layer hanging off the canvas edge."""
    sx, sy = max(0, -x), max(0, -y)
    if sx >= layer.width or sy >= layer.height:
        return
    if sx or sy:
        layer = layer.crop((sx, sy, layer.width, layer.height))
    im.alpha_composite(layer, (x + sx, y + sy))


OUTLINE_MAX_WIDTH = 16  # px: a sticker outline, never a slab


def outline_spec(outline) -> tuple[tuple[int, int, int], int] | None:
    """A valid style["outline"] ({"color": hex, "width": px}) as (rgb, width), else None."""
    from .. import brand_colors

    if not isinstance(outline, dict):
        return None
    rgb = brand_colors._rgb(str(outline.get("color") or ""))
    try:
        width = int(round(float(outline.get("width") or 0)))
    except (TypeError, ValueError):
        return None
    if rgb is None or width < 1:
        return None
    return rgb, min(width, OUTLINE_MAX_WIDTH)


def _dilate(alpha: Image.Image, width: int) -> Image.Image:
    """Morphological dilation by `width` px. Square dilations compose
    additively, so a few small MaxFilters equal one big one, ~3x faster."""
    left = width
    while left > 0:
        step = min(4, left)
        alpha = alpha.filter(ImageFilter.MaxFilter(2 * step + 1))
        left -= step
    return alpha


def outline_under(art: Image.Image, outline) -> tuple[Image.Image, int]:
    """The art with a sticker outline under it: its alpha silhouette dilated by
    `width` px (MaxFilter) in the outline colour. Returns (image, pad): the
    image grows by `pad` px on every side; pad is 0 and the art unchanged when
    there is no valid outline."""
    spec = outline_spec(outline)
    if spec is None:
        return art, 0
    rgb, width = spec
    art = art.convert("RGBA")
    padded = Image.new("RGBA", (art.width + 2 * width, art.height + 2 * width), (0, 0, 0, 0))
    padded.paste(art, (width, width))
    grown = _dilate(padded.split()[3], width)
    out = Image.new("RGBA", padded.size, rgb + (0,))
    out.putalpha(grown)
    out.alpha_composite(padded)
    return out, width


def _draw_text(im: Image.Image, p: Placement, brief: Brief, W: int, H: int, silhouette: bool = False, wireframe: bool = False):
    x, y, w, h = _rect_px(p.rect, W, H)
    st = p.style or {}
    if w < 4 or h < 4:
        return
    if typeset.is_styled(st):  # display treatments: case, tracking, stroke, highlight, tilt, stacked lines
        runs = typeset.layout_runs(p.content, st, w, h, typeset.font_path_resolver(_font_path(brief, st)))
        mode = "silhouette" if silhouette else "wireframe" if wireframe else ""
        typeset.draw_runs(im, runs, (x, y, w, h), float(st.get("rotation") or 0), mode)
        return
    fp = _font_path(brief, st)
    weight = as_weight(st.get("weight"))
    fit = fit_text_block(fp, p.content, w, h, multiline=True, weight=weight, line_gap=as_line_gap(st.get("lineHeight")))
    size = as_int(st.get("size"), 0) or fit["size"]
    if st.get("size"):
        fit = fit_text_block(fp, p.content, w, h, multiline=True, weight=weight, force_size=size)
        size = fit["size"]
    font = load_font(fp, size, weight)
    lines = fit["lines"]
    line_h = size * fit["line_gap"]
    block_h = (len(lines) - 1) * line_h + size * 1.05
    align = str(st.get("align") or "left")
    ty = y + max(0.0, (h - block_h) / 2)
    color = (0, 0, 0) if (silhouette or wireframe) else _rgb(st.get("color") or DEFAULT_TEXT_COLOR)
    d = ImageDraw.Draw(im)
    for ln in lines:
        lw = font.getlength(ln)
        if align == "center":
            tx = x + (w - lw) / 2
        elif align == "right":
            tx = x + w - lw
        else:
            tx = x
        if silhouette:
            # solid footprint bar (block-level keep-out, not glyph ink — the fill
            # must not sneak between letters)
            th = size * 1.05
            d.rectangle([x, ty, x + w, ty + th], fill=(0, 0, 0))
        else:
            d.text((tx, ty), ln, font=font, fill=color)
        ty += line_h


def _rgb(hexv: str) -> tuple[int, int, int]:
    h = (hexv or "#111111").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return (17, 17, 17)


def _paint_color(v, default=None):
    """Shape paint: 'none'/null/transparent = NO paint (never a black blob).
    Empty/missing falls back to default (the old grey fill behaviour)."""
    if v is None:
        return default
    s = str(v).strip().lower()
    if s in ("none", "null", "transparent"):
        return None
    if not s:
        return default
    return _rgb(s)


def _field_fill(f) -> tuple[int, int, int]:
    """Flat stand-in colour for a bg field on the proof (the colour contract)."""
    from ..brief.placements import field_dark, _intent_hex

    hx = _intent_hex(f.intent, f.color)
    if hx:
        return _rgb(hx)
    return (51, 65, 85) if field_dark(f) else (226, 232, 240)


def render_proof_from_manifest(manifest, out_path: Path | str) -> str:
    """Render every foreground layer at its final position over transparency."""
    from ..models import Manifest, Placement

    m = Manifest.model_validate(manifest)
    W = int(float(m.canvas.get("w") or 1024))
    H = int(float(m.canvas.get("h") or 1024))
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    screen = [
        l for l in m.layers
        if l.visible is not False and l.role not in ("background", "design")
    ]

    for l in screen:
        x, y, w, h = [float(v) for v in l.bbox]
        st = l.style or {}
        if l.type == "shape":
            _draw_shape(
                im,
                Placement(
                    kind="shape",
                    role=l.role,
                    rect=[x / W, y / H, w / W, h / H],
                    style=st,
                ),
                W,
                H,
                fill=_paint_color(st.get("fill", "#0b1a3a"), (11, 26, 58)),
                stroke=_paint_color(st.get("stroke")),
                width=as_int(st.get("strokeWidth"), 0),
            )
        elif l.type == "image" and l.src:
            try:
                art = Image.open(l.src).convert("RGBA").resize(
                    (max(1, int(w)), max(1, int(h))),
                    Image.LANCZOS,
                )
            except Exception:
                continue
            rot = float(st.get("rotation") or 0)
            if abs(rot) > 0.5:
                cx, cy = x + w / 2, y + h / 2
                art = art.rotate(-rot, expand=True, resample=Image.BICUBIC)
                x, y = cx - art.width / 2, cy - art.height / 2
            art, pad = outline_under(art, st.get("outline"))
            _alpha_composite_clipped(im, art, int(x) - pad, int(y) - pad)
        elif l.type == "text":
            placement = Placement(
                kind="text",
                role=l.role,
                rect=[x / W, y / H, w / W, h / H],
                content=l.content,
                style=st,
            )
            _draw_text(im, placement, None, W, H)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out)
    return str(out)


def render_layout(brief: Brief, out_path: Path | str, brand_id: str = "", mode: str = "proof") -> str:
    """mode='proof'   — every text, asset and shape at final position and colour
       over a transparent canvas;
       mode='keepout' — black silhouettes on white (edit-mask source)."""
    W, H = _brief_size(brief)
    catalog = {a.id: a for a in store.load_catalog(brand_id)} if brand_id else {}
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0) if mode == "proof" else (255, 255, 255, 255))

    silhouette = mode == "keepout"

    # Match the final composite's z-order: shapes → images → text.
    ordered = sorted(brief.placements, key=lambda p: {"shape": 0, "image": 1, "text": 2}.get(p.kind, 1))
    for p in ordered:
        if p.kind == "shape":
            if mode == "proof":
                st = p.style or {}
                _draw_shape(
                    im,
                    p,
                    W,
                    H,
                    fill=_paint_color(st.get("fill", "#0b1a3a"), (11, 26, 58)),
                    stroke=_paint_color(st.get("stroke")),
                    width=as_int(st.get("strokeWidth"), 0),
                )
            else:
                _draw_shape(
                    im,
                    p,
                    W,
                    H,
                    fill=(0, 0, 0) if silhouette else _paint_color((p.style or {}).get("fill"), (204, 204, 204)),
                    stroke=None if silhouette else _paint_color((p.style or {}).get("stroke")),
                    width=as_int((p.style or {}).get("strokeWidth"), 0),
                    silhouette=silhouette,
                )
        elif p.kind == "image":
            a = catalog.get(p.asset_id)
            if a and a.png:
                _paste_asset(im, p, a.png, W, H, silhouette=silhouette)
        elif p.kind == "text":
            _draw_text(im, p, brief, W, H, silhouette=silhouette)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if mode == "proof":
        im.save(out)  # PNG with alpha — preserves transparent bg for the model
    else:
        im.convert("RGB").save(out)
    return str(out)


def render_composite(bg_path: str, brief: Brief, out_path: Path | str, brand_id: str = "") -> str:
    """Finished background + the real pieces on top — the gallery/preview image."""
    W, H = _brief_size(brief)
    try:
        bg = Image.open(bg_path).convert("RGBA")
        if bg.size != (W, H):
            bg = bg.resize((W, H), Image.LANCZOS)
    except Exception:
        bg = Image.new("RGBA", (W, H), (128, 128, 128, 255))  # neutral grey fallback — not white
    catalog = {a.id: a for a in store.load_catalog(brand_id)} if brand_id else {}
    ordered = sorted(brief.placements, key=lambda p: {"shape": 0, "image": 1, "text": 2}.get(p.kind, 1))
    for p in ordered:
        if p.kind == "shape":
            _draw_shape(
                bg,
                p,
                W,
                H,
                fill=_paint_color((p.style or {}).get("fill", "#0b1a3a"), (11, 26, 58)),
                stroke=_paint_color((p.style or {}).get("stroke")),
                width=as_int((p.style or {}).get("strokeWidth"), 0),
            )
        elif p.kind == "image":
            a = catalog.get(p.asset_id)
            if a and a.png:
                _paste_asset(bg, p, a.png, W, H)
        elif p.kind == "text":
            _draw_text(bg, p, brief, W, H)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    bg.convert("RGB").save(out)
    return str(out)
