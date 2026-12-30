"""Layered manifest builder — layout-first.

The manifest is separation by construction:
  layer 0  raster  — the generated background (hole-filled, colour-controlled)
  layers…  shape   — designed geometry (pills, cards, bands)
  layers…  image   — exact brand element PNGs (colourway-coordinated)
  layers…  text    — exact copy in the brand font, font colour only (no box)

Nothing was ever baked into one raster and stripped back out — the pieces were
placed on the canvas, the fill painted around them, and the layers ARE those
pieces. Bboxes are px [x,y,w,h]; text style carries pre-fitted size/lines so
Konva renders what the layout proof judged.
"""
from __future__ import annotations

import logging
from pathlib import Path

from .. import store
from ..fidelity.typo import as_int, as_line_gap, as_weight, fit_text_block
from ..layout import typeset
from ..layout.canvas import DEFAULT_TEXT_COLOR, asset_paste_box, canvas_size
from ..models import Brief, Layer, Manifest, Placement

log = logging.getLogger("ica.manifest")

Z_ORDER = {"shape": 0, "image": 1, "text": 2}


def _font_style(p: Placement, W: int, H: int) -> dict:
    st = dict(p.style or {})
    font = str(st.get("font") or st.get("font_family") or "")
    fp = None
    from ..fidelity.typo import resolve_font_path

    src = str(st.get("font_src") or "")
    if src.startswith("/files/fonts/"):
        from .. import config

        cand = config.WORKSPACE / "fonts" / src.split("/")[-1]
        if cand.exists():
            fp = str(cand)
    if not fp:
        fp = resolve_font_path(font)
    out = {
        "font": font or (Path(fp).stem if fp else "Figtree"),
        "fallback": st.get("fallback", "system-ui, sans-serif"),
        "color": st.get("color", DEFAULT_TEXT_COLOR),
        "align": st.get("align", "left"),
        "weight": as_weight(st.get("weight")),
        "padding": as_int(st.get("padding"), 0),
        "draw_bg": False,  # policy: text never sits in a box — font colour only
        "placed_by": "layout",
    }
    if fp:
        out["font_src"] = "/files/fonts/" + Path(fp).name
        out["font_path"] = fp
    w_px = max(40.0, p.rect[2] * W)
    h_px = max(16.0, p.rect[3] * H)
    fit = fit_text_block(fp, p.content, w_px, h_px, weight=out["weight"], line_gap=as_line_gap(st.get("lineHeight")))
    if st.get("size"):
        fit = fit_text_block(fp, p.content, w_px, h_px, weight=out["weight"], force_size=as_int(st.get("size"), 0))
    out["size"] = fit["size"]
    out["lines"] = fit["lines"]
    out["lineGap"] = fit["line_gap"]
    out["lineHeight"] = fit["line_gap"]
    if typeset.is_styled(st):  # display type: the editor draws these runs exactly as the composite does
        runs = typeset.layout_runs(p.content, st, w_px, h_px, typeset.font_path_resolver(fp))
        out["runs"] = typeset.runs_for_manifest(runs)
        out["rotation"] = float(st.get("rotation") or 0)
        for key in ("case", "tracking", "stroke", "strokeWidth", "highlight", "stack"):
            if key in st:
                out[key] = st[key]
    return out


def _chart_png(bg_path: str, variant_id: str, index: int, spec: dict, bbox: list[float]) -> str:
    """The chart drawn to a PNG next to the background; "" when it cannot be."""
    from ..layout.charts import render_chart

    if not spec or not bg_path:
        return ""
    out = Path(bg_path).parent / f"{variant_id}_chart{index}.png"
    try:
        render_chart(spec, max(1, int(bbox[2])), max(1, int(bbox[3]))).save(out)
    except (OSError, ValueError, KeyError) as e:
        log.warning("chart layer not written for %s: %s", variant_id, e)
        return ""
    return str(out)


def build_manifest(brand_id: str, job_id: str, variant_id: str, bg_path: str, brief: Brief) -> Manifest:
    W, H = canvas_size(getattr(brief, "ratio", "1:1"))
    catalog = {a.id: a for a in store.load_catalog(brand_id)} if brand_id else {}
    layers: list[Layer] = [
        Layer(type="raster", role="background", src=bg_path, locked=False, bbox=[0, 0, float(W), float(H)], style={"placed_by": "fill"})
    ]
    ordered = sorted(brief.placements or [], key=lambda p: Z_ORDER.get(p.kind, 1))
    for p in ordered:
        x, y, w, h = [float(v) for v in p.rect]
        bbox = [x * W, y * H, w * W, h * H]
        st = dict(p.style or {})
        if p.kind == "shape" and st.get("shape") == "chart":
            src = _chart_png(bg_path, variant_id, len(layers), st.get("chart") or {}, bbox)
            if src:  # the editor shows the exact chart the composite drew
                layers.append(Layer(type="image", role=p.role, src=src, bbox=bbox, locked=False,
                                    style={"chart": st.get("chart"), "fit": "fill", "placed_by": "layout"}))
            continue
        if p.kind == "shape":
            shape_style = {
                "shape": str(st.get("shape") or "rect"),
                "fill": st.get("fill", "#0b1a3a"),
                "stroke": st.get("stroke", ""),
                "strokeWidth": as_int(st.get("strokeWidth"), 0),
                "radius": float(st.get("radius") or 0),
                "rotation": float(st.get("rotation") or 0),
                "placed_by": "layout",
            }
            if shape_style["shape"] == "arrow":
                for k in ("from", "to", "head", "width", "elbow", "color", "anchor_target"):
                    if k in st:
                        shape_style[k] = st[k]
            layers.append(
                Layer(
                    type="shape",
                    role=p.role,
                    bbox=bbox,
                    style=shape_style,
                    locked=False,
                )
            )
        elif p.kind == "image":
            a = catalog.get(p.asset_id)
            if not a or not a.png:
                continue
            paste = asset_paste_box(p, a.png, W, H)
            img_style = {"fit": st.get("fit", "contain"), "colorway": a.colorway, "rotation": float(st.get("rotation") or 0), "placed_by": "layout"}
            if isinstance(st.get("outline"), dict):  # sticker outline ({color, width px}): editor and preview draw it under the art
                img_style["outline"] = dict(st["outline"])
            layers.append(
                Layer(
                    type="image",
                    role=p.role,
                    src=a.png,
                    asset_id=a.id,
                    bbox=paste,
                    style=img_style,
                    locked=False,
                )
            )
        elif p.kind == "text":
            layers.append(
                Layer(
                    type="text",
                    role=p.role,
                    content=p.content,
                    bbox=bbox,
                    style=_font_style(p, W, H),
                    locked=False,
                )
            )
    return Manifest(
        job_id=job_id,
        variant_id=variant_id,
        canvas={"w": float(W), "h": float(H)},
        ratio=getattr(brief, "ratio", "1:1"),
        layers=layers,
        design_src=bg_path,
        pending_layers=False,
    )
