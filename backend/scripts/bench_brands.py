"""Multi-brand capability benchmark: runs 1 variant across 3 distinct brand styles
(duolingo, cocacola, headspace) and builds a side-by-side comparison sheet."""
from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config, flow  # noqa: E402

logging.getLogger("ica.plan").setLevel(logging.INFO)
logging.getLogger("ica.plan").addHandler(logging.StreamHandler())

CASES = [
    ("duolingo", "New Year 2027 ad: keep your language streak alive through the holidays"),
    ("cocacola", "Summer rooftop golden hour gathering: share a cold Coca-Cola with friends"),
    ("headspace", "Morning calm reset: take 5 quiet minutes before the workday begins"),
    ("brekka", "Christmas and New Year Instagram post for a cafe with a festive greeting and warm wishes. Bold uppercase stacked typography, gritty textured photo background of coffee pour, edgy underground cafe vibe."),
]


def _make_sheet(rows: list[dict], out_path: Path) -> None:
    cols = []
    for r in rows:
        p = Path(r["image"]) if r.get("image") else None
        if p and p.exists():
            im = Image.open(p).convert("RGB").resize((512, 640), Image.Resampling.LANCZOS)
        else:
            im = Image.new("RGB", (512, 640), (40, 40, 40))
        draw = ImageDraw.Draw(im)
        draw.rectangle([0, 0, 512, 28], fill=(15, 23, 42))
        draw.text((10, 8), f"{r['brand']} ({r['trajectory']}-first, {r['secs']}s)", fill=(255, 255, 255))
        cols.append(im)
    sheet = Image.new("RGB", (512 * len(cols), 640))
    for i, c in enumerate(cols):
        sheet.paste(c, (512 * i, 0))
    sheet.save(out_path, quality=92)


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/crux-bench")
    out_dir.mkdir(parents=True, exist_ok=True)
    print("image:", config.IMAGE_BACKEND, config.image_model_label(), "| text:", config.resolve_text_backend(), flush=True)
    results = []
    for brand, brief in CASES:
        t = time.time()
        job = flow.create_job(brand, brief, "4:5", 1)
        job = flow.run_job(job.id, brand)
        v = job.variants[0] if job.variants else None
        row = {
            "brand": brand,
            "job_id": job.id,
            "status": job.status,
            "error": job.error,
            "secs": round(time.time() - t),
            "trajectory": v.trajectory if v else "",
            "image": v.image if v else "",
            "bg": getattr(v, "bg_image", "") if v else "",
            "model": v.fill_model if v else "",
        }
        print(json.dumps(row), flush=True)
        results.append(row)
    (out_dir / "bench.json").write_text(json.dumps(results, indent=2))
    _make_sheet(results, out_dir / "bench_sheet.jpg")
    print("sheet:", out_dir / "bench_sheet.jpg", flush=True)


if __name__ == "__main__":
    main()
