"""Generate the fixed briefs end to end and grade every design.

    .venv/bin/python scripts/scorecard.py --brand duolingo [--typeset poster_condensed]
        [--variants 1] [--only newyear_story,launch_ad] [--refs ~/Desktop/refs] [--workers 3]

Writes workspace/scorecards/<time>/report.md and scores.json. Each brief runs
the real pipeline (plan, paint, review, composite), so it costs image calls.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config, flow, logs, scorecard  # noqa: E402


def run_brief(brand: str, b: dict, args, reference: str | None) -> list[dict]:
    job = flow.create_job(brand, b["brief"], b["ratio"], args.variants, typeset=args.typeset)
    try:
        job = flow.run_job(job.id, brand)
    except Exception as e:
        return [{"brief_id": b["id"], "variant": "-", "image": "", "job": job.id, "error": str(e)[:200]}]
    rows = []
    for v in job.variants:
        if not v.image:
            rows.append({"brief_id": b["id"], "variant": v.id, "image": "", "job": job.id, "error": "failed"})
            continue
        rows.append({"brief_id": b["id"], "variant": v.id, "image": v.image, "job": job.id,
                     "typeset": job.typeset, "scores": scorecard.score_design(v.image, b["brief"], reference)})
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brand", required=True)
    ap.add_argument("--typeset", default="")
    ap.add_argument("--variants", type=int, default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--refs", default="~/Desktop/refs")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()
    logs.setup()
    briefs = [b for b in scorecard.BRIEFS if not args.only or b["id"] in args.only.split(",")]
    out = config.WORKSPACE / "scorecards" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    reference = scorecard.reference_strip(args.refs, out / "reference.jpg")
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        rows = [r for batch in pool.map(lambda b: run_brief(args.brand, b, args, reference), briefs) for r in batch]
    means = scorecard.summarise(rows)
    label = f"{args.brand} · typeset {args.typeset or 'brand default'} · {time.strftime('%Y-%m-%d %H:%M')}"
    (out / "scores.json").write_text(json.dumps({"label": label, "means": means, "rows": rows}, indent=1))
    (out / "report.md").write_text(scorecard.report(rows, means, label))
    logging.getLogger("ica.scorecard").info("mean %s -> %s", means, out / "report.md")


if __name__ == "__main__":
    main()
