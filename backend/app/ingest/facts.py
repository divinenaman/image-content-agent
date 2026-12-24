"""Asset facts, read once and stored in the catalog, so the planner decides
from text alone whether a piece is placed for real, painted into the scene in
its material, or left out.

- pixel facts (code, exact): form (cutout / plain_bg / scene), bg_color, coverage.
  A vision model sees images flattened, so it cannot tell a cutout from an
  icon on white; the alpha channel can.
- look facts (the ingest vision call): rendering, outline, brand_mark.

`backfill(brand_id)` fills both for a catalog ingested before these existed;
assets that already have them are never asked again.

    python -m app.ingest.facts <brand_id>
"""
from __future__ import annotations

import json
import logging
import sys

import numpy as np
from PIL import Image

from .. import llm, store
from ..imutil import ensure_raster
from ..models import Asset

log = logging.getLogger("ica.ingest")

ALPHA_SEEN = 10  # alpha above this is part of the picture
CUTOUT_EDGE = 0.6  # share of see-through border pixels that makes a cutout
PLAIN_EDGE_STD = 12.0  # border colour spread (per channel) of one flat background
SUBJECT_DIST = 40.0  # colour distance from the background that counts as subject
LOOK_BATCH = 6

LOOK_SYSTEM = """You are a brand-asset librarian. For each numbered image (with its id) describe how it looks, for a designer deciding whether to place it as-is or have an image model paint its kind of object into a scene.
- rendering: the visual style in a few words (flat vector icon, flat vector illustration, soft 3D render, photo, line art, paper cut, clay, hand drawn).
- outline: "none", or its weight and colour (e.g. "thick navy", "thin black").
- brand_mark: true when only the real one will do (a logo or wordmark, the brand's mascot or character, a signature icon the brand is known for); false for a generic object any image model could paint (a trophy, a book, a gift).
Output ONLY JSON: {"items": [{"id": str, "rendering": str, "outline": str, "brand_mark": bool}]}"""


def _hex(rgb) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(int(round(v)) for v in rgb[:3]))


def _border(a: np.ndarray) -> np.ndarray:
    return np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])


def pixel_facts(path: str) -> dict:
    """{"form", "bg_color", "coverage"} from the PNG's pixels; {} when unreadable."""
    try:
        with Image.open(ensure_raster(path)) as im:
            rgba = np.asarray(im.convert("RGBA"), dtype=np.float32)
    except Exception as e:
        log.warning("[facts] %s unreadable: %s", path, str(e)[:80])
        return {}
    alpha = rgba[:, :, 3]
    edge = _border(rgba)
    if (edge[:, 3] <= ALPHA_SEEN).mean() >= CUTOUT_EDGE:
        return {"form": "cutout", "bg_color": "", "coverage": round(float((alpha > ALPHA_SEEN).mean()), 3)}
    rgb = edge[edge[:, 3] > ALPHA_SEEN][:, :3]
    if rgb.size and float(rgb.std(axis=0).max()) <= PLAIN_EDGE_STD:
        bg = np.median(rgb, axis=0)
        dist = np.sqrt(((rgba[:, :, :3] - bg) ** 2).sum(axis=2))
        return {"form": "plain_bg", "bg_color": _hex(bg), "coverage": round(float((dist > SUBJECT_DIST).mean()), 3)}
    return {"form": "scene", "bg_color": "", "coverage": 1.0}


def with_pixel_facts(asset: Asset) -> Asset:
    """The asset with its pixel facts, read when missing."""
    if asset.form or not asset.png:
        return asset
    return asset.model_copy(update=pixel_facts(asset.png))


def look_fields(item: dict) -> dict:
    """rendering, outline and brand_mark from a vision reply item; unknown stays unset."""
    mark = item.get("brand_mark")
    return {"rendering": str(item.get("rendering") or "").strip()[:80],
            "outline": str(item.get("outline") or "").strip()[:40],
            "brand_mark": mark if isinstance(mark, bool) else None}


def _ask_looks(assets: list[Asset]) -> dict[str, dict]:
    parts: list[dict] = [{"type": "text", "text": f"Describe these {len(assets)} brand assets."}]
    for a in assets:
        parts.append({"type": "text", "text": f"id: {a.id}"})
        parts.append(llm.img_part(a.png, detail="low"))
    raw = llm.chat_vision(LOOK_SYSTEM, parts, json_mode=True, attempts=2)
    rows = llm.parse_json_reply(raw).get("items") or []
    return {str(r.get("id")): look_fields(r) for r in rows if isinstance(r, dict)}


def backfill(brand_id: str) -> int:
    """Fill missing facts in the brand's catalog; the number of assets whose look was read."""
    catalog = [with_pixel_facts(a) for a in store.load_catalog(brand_id)]
    todo = [a for a in catalog if a.kind != "doc" and a.png and not a.rendering]
    looks: dict[str, dict] = {}
    for i in range(0, len(todo), LOOK_BATCH):
        batch = todo[i:i + LOOK_BATCH]
        try:
            looks.update(_ask_looks(batch))
        except Exception as e:  # pixel facts are still saved; the look is asked next time
            log.warning("[facts] look batch failed: %s", str(e)[:120])
    out = [a.model_copy(update=looks[a.id]) if a.id in looks else a for a in catalog]
    store.save_catalog(brand_id, out)
    log.info("[facts] %s: %d assets, %d looks read", brand_id, len(out), len(looks))
    return len(looks)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(json.dumps({"looks_read": backfill(sys.argv[1])}))
