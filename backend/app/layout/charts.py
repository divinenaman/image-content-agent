"""Infographic building blocks drawn in code from exact numbers.

A chart is a shape placement with style.shape = "chart" and style.chart:
  {"type": "donut",    "value": 68, "color": "#58CC02", "track": "#E5E5E5", "thickness": 0.22}
  {"type": "progress", "value": 40, "color": "#1CB0F6", "track": "#E5E5E5"}
  {"type": "bars",     "values": [3, 5, 8], "colors": ["#58CC02"], "track": ""}
  {"type": "dots",     "value": 7, "total": 10, "color": "#FF9600", "track": "#E5E5E5"}
Numbers and labels are separate text placements: the chart draws only the
data, so it stays exact (an image model cannot be trusted with a chart).
"""
from __future__ import annotations

import math
import re

from PIL import Image, ImageDraw

TYPES = ("donut", "progress", "bars", "dots")
MAX_BARS = 12
MAX_DOTS = 40
DEFAULT_COLOR = "#58CC02"
DEFAULT_TRACK = "#E5E5E5"
SS = 4  # supersampling: PIL draws hard edges, so draw large and scale down
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _hex(v, default: str | None) -> str | None:
    v = str(v or "").strip()
    return v if _HEX.match(v) else default


def _num(v, lo: float, hi: float) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else min(max(f, lo), hi)


def clean_chart(raw) -> dict | None:
    """A valid chart spec from the planner's, or None (then the piece is dropped)."""
    if not isinstance(raw, dict) or raw.get("type") not in TYPES:
        return None
    kind = raw["type"]
    out = {"type": kind, "color": _hex(raw.get("color"), DEFAULT_COLOR),
           "track": _hex(raw.get("track"), DEFAULT_TRACK if kind != "bars" else None)}
    if kind == "bars":
        vals = [v for v in (_num(x, 0, 1e12) for x in (raw.get("values") or [])[:MAX_BARS]) if v is not None]
        if not vals or max(vals) <= 0:
            return None
        cols = [c for c in (_hex(c, None) for c in (raw.get("colors") or [])) if c]
        out.update(values=vals, colors=cols or [out["color"]],
                   direction="horizontal" if raw.get("direction") == "horizontal" else "vertical")
        return out
    if kind == "dots":
        total = _num(raw.get("total"), 1, MAX_DOTS)
        value = _num(raw.get("value"), 0, total or 0) if total else None
        if total is None or value is None:
            return None
        out.update(total=int(total), value=value)
        return out
    value = _num(raw.get("value"), 0, 100)
    if value is None:
        return None
    out["value"] = value
    if kind == "donut":
        out["thickness"] = _num(raw.get("thickness"), 0.08, 0.5) or 0.22
    return out


def _rgb(h: str | None):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) + (255,) if h else None


def render_chart(spec: dict, w: int, h: int) -> Image.Image:
    """The chart on a transparent w x h image."""
    W, H = max(1, int(w)) * SS, max(1, int(h)) * SS
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    color, track = _rgb(spec.get("color")), _rgb(spec.get("track"))
    kind = spec.get("type")
    if kind == "donut":
        s = min(W, H)
        x0, y0 = (W - s) / 2, (H - s) / 2
        t = max(SS, int(s * spec.get("thickness", 0.22) / 2))
        box = [x0, y0, x0 + s - 1, y0 + s - 1]
        if track:
            d.ellipse(box, outline=track, width=t)
        if spec["value"] > 0:
            d.arc(box, -90, -90 + 360 * spec["value"] / 100, fill=color, width=t)
    elif kind == "progress":
        r = H / 2
        if track:
            d.rounded_rectangle([0, 0, W - 1, H - 1], radius=r, fill=track)
        fw = W * spec["value"] / 100
        if fw > 0:
            d.rounded_rectangle([0, 0, max(fw, H) - 1, H - 1], radius=r, fill=color)
    elif kind == "bars":
        vals, cols = spec["values"], [_rgb(c) for c in spec["colors"]]
        n, top = len(vals), max(spec["values"])
        horizontal = spec.get("direction") == "horizontal"
        span = H if horizontal else W
        slot = span / n
        thick = slot * 0.7
        for i, v in enumerate(vals):
            c = cols[i % len(cols)]
            a = i * slot + (slot - thick) / 2
            if horizontal:
                if track:
                    d.rounded_rectangle([0, a, W - 1, a + thick], radius=thick / 4, fill=track)
                d.rounded_rectangle([0, a, max(thick / 2, W * v / top), a + thick], radius=thick / 4, fill=c)
            else:
                if track:
                    d.rounded_rectangle([a, 0, a + thick, H - 1], radius=thick / 4, fill=track)
                d.rounded_rectangle([a, H - max(thick / 2, H * v / top), a + thick, H - 1], radius=thick / 4, fill=c)
    elif kind == "dots":
        total, value = spec["total"], spec["value"]
        cols = max(1, min(total, round(math.sqrt(total * W / max(1, H)))))
        rows = math.ceil(total / cols)
        cell = min(W / cols, H / rows)
        r = cell * 0.38
        ox, oy = (W - cols * cell) / 2, (H - rows * cell) / 2
        for i in range(total):
            cx, cy = ox + (i % cols + 0.5) * cell, oy + (i // cols + 0.5) * cell
            fill = color if i + 1 <= value else track
            if fill:
                d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill)
            if i < value < i + 1:  # a part dot: fill its left share
                part = Image.new("RGBA", im.size, (0, 0, 0, 0))
                ImageDraw.Draw(part).ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)
                im.alpha_composite(part.crop((0, 0, int(cx - r + 2 * r * (value - i)), H)), (0, 0))
    return im.resize((max(1, int(w)), max(1, int(h))), Image.LANCZOS)


def draw_chart(im: Image.Image, spec: dict, box: tuple[float, float, float, float], silhouette: bool = False) -> None:
    """Draw the chart into box (x, y, w, h px) of im; silhouette = solid black ink."""
    x, y, w, h = box
    chart = render_chart(spec, int(w), int(h))
    if silhouette:
        black = Image.new("RGBA", chart.size, (0, 0, 0, 255))
        black.putalpha(chart.getchannel("A"))
        chart = black
    im.alpha_composite(chart, (int(x), int(y)))
