"""Turn reference screenshots (mood boards of finished ads and infographics)
into design recipes the creative director can draw on.

    .venv/bin/python scripts/extract_recipes.py ~/Desktop/refs

Each screenshot is cut into its columns; a vision model describes the craft of
every complete design it sees (the visual idea, layout, type, colour, what the
picture does) without brand names or copy. Output: app/brief/recipes.json.
"""
from __future__ import annotations

import json
import logging
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import llm  # noqa: E402

log = logging.getLogger("recipes")
OUT = Path(__file__).resolve().parent.parent / "app" / "brief" / "recipes.json"
COLUMNS = 6

SYSTEM = """You are a senior art director cataloguing design craft from a mood board strip.
For EVERY complete design visible (skip ones cut off at the edge), write a reusable recipe:
the technique, not the content. Never name a brand, product, person or the design's own words.

Output ONLY JSON: {"recipes": [{
 "format": "ad" | "infographic" | "social",
 "name": "<3-6 word name of the technique>",
 "device": "<the single visual idea that makes it work: the metaphor, the twist, the hero object doing double duty>",
 "layout": "<how the canvas is divided and where things sit; reading order>",
 "typography": "<type treatment: faces (condensed, serif, script...), case, scale contrast, stacking, colour, tilt, outline, highlight>",
 "colour": "<palette strategy: how many colours, which dominates, accent use>",
 "picture": "<what the image/illustration does and how text and picture interact>",
 "why": "<one line: why it stops the scroll>"}]}"""


def strips(path: Path, tmp: Path) -> list[Path]:
    im = Image.open(path).convert("RGB")
    w, h = im.size
    top = int(h * 0.05)  # the board's filter bar
    out = []
    for c in range(COLUMNS):
        crop = im.crop((int(c * w / COLUMNS), top, int((c + 1) * w / COLUMNS), h))
        p = tmp / f"{path.stem.replace(' ', '_')}_{c}.jpg"
        crop.save(p, quality=88)
        out.append(p)
    return out


def describe(strip: Path) -> list[dict]:
    try:
        raw = llm.chat_vision(SYSTEM, [{"type": "text", "text": "Catalogue the designs in this strip."}, llm.img_part(strip)],
                              json_mode=True)
        data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        return [r for r in data.get("recipes", []) if isinstance(r, dict) and r.get("device")]
    except Exception as e:  # one unreadable strip must not stop the catalogue
        log.warning("%s: %s", strip.name, str(e)[:120])
        return []


def main(folder: str) -> None:
    logging.basicConfig(level=logging.INFO)
    shots = sorted(Path(folder).expanduser().glob("*.png"))
    with tempfile.TemporaryDirectory() as tmp:
        parts = [s for shot in shots for s in strips(shot, Path(tmp))]
        with ThreadPoolExecutor(max_workers=8) as pool:
            found = [r for batch in pool.map(describe, parts) for r in batch]
    seen, recipes = set(), []
    for r in found:
        key = str(r.get("name", "")).lower().strip()
        if key and key not in seen:
            seen.add(key)
            recipes.append({"id": f"r{len(recipes) + 1}", **{k: str(r.get(k, ""))[:400] for k in
                            ("format", "name", "device", "layout", "typography", "colour", "picture", "why")}})
    OUT.write_text(json.dumps(recipes, indent=1, ensure_ascii=False))
    log.info("%d recipes from %d strips -> %s", len(recipes), len(parts), OUT)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "~/Desktop/refs")
