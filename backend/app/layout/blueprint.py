"""Sketch-first spatial blueprint and pre-paint vision critique.

Two distinct outputs from the same Brief:
- for_critic=True: labeled spatial boxes (copy, CTA, logo, art + real asset
  previews) so the vision critic can catch layout collisions and 2D-vs-3D
  asset fusion mismatches BEFORE expensive image generation runs.
- for_critic=False: a clean painter reference (NO text, NO labels, NO sharp
  box outlines) with a soft tonal calm zone for copy and positioned brand art,
  so the painter respects the spatial layout without ghosting text or borders.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .. import llm, store
from ..compose.backing import ink_is_light
from ..models import Brief
from .canvas import canvas_size
from .rubric import numbered, vision_card

log = logging.getLogger("ica.blueprint")

_CRITIC_COLORS = {
    "text": (220, 38, 38),
    "image": (14, 165, 233),
    "shape": (16, 185, 129),
}

BLUEPRINT_CRITIC_SYSTEM = """You are a senior creative director reviewing a spatial blueprint BEFORE an image model paints the background.
You see:
1. The designer's plan (vision card).
2. The spatial blueprint image showing where copy, brand art, and the logo sit.

Check for THREE fatal flaws:
1. fusion_mismatch: Does the plan ask a flat 2D brand asset (e.g. a flame icon, logo, or badge) to physically replace or fuse into a 3D object's anatomy (like a person's head, a hot-air balloon, or an animal)? Because the real 2D asset is composited on top in code, fusion ideas look like flat stickers unless the asset sits on a clean, separable stage (card, screen, badge, sign, corner).
2. copy_collision: Do copy blocks overlap each other, the logo, or leave no room for the planned focal hero?
3. template_feel: Are all elements crammed into a rigid bar with no visual integration?

Answer ONLY JSON: {"ok": true|false, "fusion_mismatch": true|false, "issues": ["..."], "fixes": ["..."]}"""


def _copy_needs_dark_ground(brief: Brief) -> bool:
    inks = [str((p.style or {}).get("color") or "") for p in brief.placements or []
            if p.kind == "text" and (p.content or "").strip()]
    light_count = sum(1 for c in inks if ink_is_light(c))
    return light_count >= max(1, len(inks) // 2) and light_count > 0


def _draw_soft_copy_zone(im: Image.Image, brief: Brief, dark_ground: bool) -> None:
    """Paint a diffused tonal wash behind text rects (no sharp edges or pills)."""
    w, h = im.size
    texts = [p for p in brief.placements or [] if p.kind == "text" and (p.content or "").strip()]
    if not texts:
        return
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    tone = (28, 34, 48, 175) if dark_ground else (244, 246, 248, 190)
    x0 = min(p.rect[0] for p in texts)
    y0 = min(p.rect[1] for p in texts)
    x1 = max(p.rect[0] + p.rect[2] for p in texts)
    y1 = max(p.rect[1] + p.rect[3] for p in texts)
    pad_x, pad_y = int(0.05 * w), int(0.04 * h)
    draw.rounded_rectangle(
        [max(0, int(x0 * w) - pad_x), max(0, int(y0 * h) - pad_y),
         min(w, int(x1 * w) + pad_x), min(h, int(y1 * h) + pad_y)],
        radius=36,
        fill=tone,
    )
    blurred = overlay.filter(ImageFilter.GaussianBlur(radius=28))
    im.alpha_composite(blurred)


def _paste_asset(canvas: Image.Image, asset_path: Path, box: tuple[int, int, int, int], rotation: float = 0.0) -> None:
    px, py, pw, ph = box
    im = Image.open(asset_path).convert("RGBA")
    scale = min(pw / max(1, im.width), ph / max(1, im.height))
    nw, nh = max(1, int(im.width * scale)), max(1, int(im.height * scale))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    if rotation:
        im = im.rotate(-rotation, expand=True, resample=Image.Resampling.BICUBIC)
    ox = px + (pw - im.width) // 2
    oy = py + (ph - im.height) // 2
    canvas.alpha_composite(im, (ox, oy))


def render_blueprint(brief: Brief, out_path: Path | str, brand_id: str = "", for_critic: bool = True) -> str:
    """Render a spatial blueprint of `brief` to `out_path` and return its string path."""
    size = canvas_size(brief.ratio)
    w, h = size
    dark_ground = _copy_needs_dark_ground(brief)
    base_rgb = (212, 216, 222, 255) if for_critic else (188, 192, 198, 255)
    canvas = Image.new("RGBA", size, base_rgb)

    if not for_critic:
        _draw_soft_copy_zone(canvas, brief, dark_ground)

    # Draw brand assets / shapes
    for p in brief.placements or []:
        px, py, pw, ph = int(p.rect[0] * w), int(p.rect[1] * h), max(1, int(p.rect[2] * w)), max(1, int(p.rect[3] * h))
        if p.kind == "image" and brand_id and p.asset_id:
            asset = store.get_asset(brand_id, p.asset_id)
            ap = getattr(asset, "png", None) or getattr(asset, "path", None) if asset else None
            if ap and Path(ap).exists():
                try:
                    _paste_asset(canvas, Path(ap), (px, py, pw, ph),
                                 float((p.style or {}).get("rotation") or 0))
                except Exception as e:  # noqa: BLE001 - missing/corrupt asset falls back to box
                    log.debug("blueprint asset paste skipped (%s): %s", p.asset_id, e)

    if for_critic:
        draw = ImageDraw.Draw(canvas)
        for p in brief.placements or []:
            px, py, pw, ph = int(p.rect[0] * w), int(p.rect[1] * h), max(1, int(p.rect[2] * w)), max(1, int(p.rect[3] * h))
            color = _CRITIC_COLORS.get(p.kind, (100, 116, 139))
            draw.rectangle([px, py, px + pw, py + ph], outline=color, width=4)
            label = f"{p.kind.upper()}: {p.role}"
            draw.rectangle([px, max(0, py - 20), min(w, px + len(label) * 7 + 8), py], fill=color)
            draw.text((px + 4, max(0, py - 17)), label, fill=(255, 255, 255))

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out)
    return str(out)


def critique_blueprint(blueprint_path: str, brief: Brief, catalog: list | None = None) -> dict:
    """Fast pre-paint vision review of the spatial blueprint against the plan."""
    card = vision_card(brief, numbered(brief.placements))
    prompt = f"{card}\nReview this spatial blueprint before painting."
    parts = [{"type": "text", "text": prompt}, llm.img_part(blueprint_path)]
    try:
        raw = llm.chat_vision(BLUEPRINT_CRITIC_SYSTEM, parts, json_mode=True, attempts=2)
        data = llm.parse_json_reply(raw)
    except Exception as e:  # noqa: BLE001 - provider errors must not block the pipeline
        log.warning("blueprint critique skipped (%s)", str(e)[:80])
        return {"ok": True, "fusion_mismatch": False, "issues": [], "fixes": []}
    return {
        "ok": bool(data.get("ok", True)),
        "fusion_mismatch": bool(data.get("fusion_mismatch", False)),
        "issues": [str(x) for x in (data.get("issues") or []) if str(x).strip()],
        "fixes": [str(x) for x in (data.get("fixes") or []) if str(x).strip()],
    }
