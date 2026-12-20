"""Find the planned copy painted into the background (deterministic, no model).

A painter shown the layout (or told about the copy) sometimes paints the
lettering itself. The real copy is composited on top at the planned place, so
painted lettering shows as doubled or ghosted text around it. Two signals, each
tuned on real clean paintings (none flagged) and on synthetic copies:
  shape — the paint's edges match the planned glyph outlines (a near copy,
          allowing a small shift); clean paintings stay below ~0.3;
  busy  — the lettering's own area is far busier than the paint just around it
          (the words repainted in another font); clean paintings stay below
          ~2.3, a dense pattern under the copy reaches that too.
Lettering below both (a heavy font, drifted far) is left to the vision review.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from ..models import Brief

log = logging.getLogger("crux.ghost")

SHIFT_PX = 6  # painted lettering this far off its planned place still counts
SHIFT_STEP = 2
CORR_MIN = 0.45  # shape match (Pearson) of paint edges to the glyph outlines: a near copy
BUSY_MIN = 3.0  # edge density on the lettering's area / the ring around it: repainted words
MIN_GLYPH_PX = 60  # a box with fewer glyph pixels is too small to judge


def _glyph_mask(brief: Brief, size: tuple[int, int], brand_id: str, workdir: Path) -> np.ndarray:
    """True on the planned lettering's pixels (text only, no shapes or art)."""
    from ..layout.canvas import render_layout

    texts = [p for p in brief.placements if p.kind == "text" and (p.content or "").strip()]
    only = brief.model_copy(update={"placements": [p.model_copy(deep=True) for p in texts]})
    out = Path(workdir) / f"{brief.job_id or 'brief'}_glyphs.png"
    # the proof draws the real glyphs (keepout draws whole text boxes)
    render_layout(only, out, brand_id=brand_id, mode="proof")
    alpha = Image.open(out).convert("RGBA").getchannel("A").resize(size)
    out.unlink(missing_ok=True)
    return np.asarray(alpha) >= 128


def _edges(im: Image.Image) -> np.ndarray:
    return np.asarray(im.convert("L").filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(1.5)),
                      dtype=np.float32)


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum()) / den if den > 1e-6 else 0.0


def match(paint_edges: np.ndarray, glyph_edges: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """Best shape match of the paint's edges to the glyph outlines inside
    `box`, over shifts of up to SHIFT_PX (painted lettering drifts a little)."""
    x0, y0, x1, y1 = box
    H, W = paint_edges.shape
    g = glyph_edges[y0:y1, x0:x1]
    best = 0.0
    for dy in range(-SHIFT_PX, SHIFT_PX + 1, SHIFT_STEP):
        for dx in range(-SHIFT_PX, SHIFT_PX + 1, SHIFT_STEP):
            if x0 + dx < 0 or y0 + dy < 0 or x1 + dx > W or y1 + dy > H:
                continue
            best = max(best, _corr(g, paint_edges[y0 + dy:y1 + dy, x0 + dx:x1 + dx]))
    return best


def busy_ratio(raw_edges: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """Edge density on the lettering's area over the ring of paint around it
    (ring width: half the lettering's height)."""
    H, W = raw_edges.shape
    x0, y0, x1, y1 = box
    r = max(8, (y1 - y0) // 2)
    ox0, oy0, ox1, oy1 = max(0, x0 - r), max(0, y0 - r), min(W, x1 + r), min(H, y1 + r)
    ring = raw_edges[oy0:oy1, ox0:ox1]
    outside = np.ones(ring.shape, dtype=bool)
    outside[y0 - oy0:y1 - oy0, x0 - ox0:x1 - ox0] = False
    if not outside.any():
        return 0.0
    return float(raw_edges[y0:y1, x0:x1].mean()) / (float(ring[outside].mean()) + 1.0)


def painted_copy(bg_path: str, brief: Brief, brand_id: str = "", workdir: Path | str | None = None) -> list[str]:
    """Roles of the copy blocks whose lettering is painted in the background."""
    paint = Image.open(bg_path).convert("RGB")
    W, H = paint.size
    glyphs = _glyph_mask(brief, (W, H), brand_id, Path(workdir or Path(bg_path).parent))
    glyph_edges = _edges(Image.fromarray((glyphs * 255).astype("uint8")))
    edges = _edges(paint)
    raw = np.asarray(paint.convert("L").filter(ImageFilter.FIND_EDGES), dtype=np.float32)
    found = []
    for p in brief.placements:
        if p.kind != "text" or not (p.content or "").strip():
            continue
        x, y, w, h = p.rect
        x0, y0 = max(0, int(x * W)), max(0, int(y * H))
        x1, y1 = min(W, int((x + w) * W)), min(H, int((y + h) * H))
        if x1 <= x0 or y1 <= y0 or glyphs[y0:y1, x0:x1].sum() < MIN_GLYPH_PX:
            continue
        # judge only around the lettering itself, not the empty rest of a wide box
        ys, xs = np.nonzero(glyphs[y0:y1, x0:x1])
        pad = 2 * SHIFT_PX
        box = (max(0, x0 + xs.min() - pad), max(0, y0 + ys.min() - pad),
               min(W, x0 + xs.max() + pad), min(H, y0 + ys.max() + pad))
        score = match(edges, glyph_edges, box)
        bx0, by0 = x0 + int(xs.min()), y0 + int(ys.min())
        busy = busy_ratio(raw, (bx0, by0, x0 + int(xs.max()) + 1, y0 + int(ys.max()) + 1))
        log.debug("painted copy? %s: shape match %.2f, busy %.2f", p.role, score, busy)
        if score >= CORR_MIN or busy >= BUSY_MIN:
            found.append(p.role)
            log.info("painted copy: %s (shape match %.2f, busy %.2f)", p.role, score, busy)
    return found
