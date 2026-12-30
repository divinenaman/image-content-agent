"""Asset facts are read once at ingest and stored in the catalog, so the
planner decides place / paint / leave out from text alone: how the PNG
composites (form, bg_color, coverage: from its pixels) and how it looks
(rendering, outline, brand_mark: from the ingest vision call)."""
import json

import pytest

from PIL import Image, ImageDraw

from app import llm, store
from app.brief import fastplan, shortlist
from app.ingest import classify, facts
from app.models import Asset


def _png(path, mode, bg, noisy=False):
    im = Image.new(mode, (100, 100), bg)
    d = ImageDraw.Draw(im)
    d.ellipse([30, 30, 70, 70], fill=(255, 120, 0, 255) if mode == "RGBA" else (255, 120, 0))
    if noisy:
        for x in range(0, 100, 3):
            d.line([(x, 0), (99 - x, 99)], fill=((x * 7) % 255, (x * 13) % 255, (x * 29) % 255))
    im.save(path)
    return str(path)


def test_a_transparent_png_is_a_cutout(tmp_path):
    f = facts.pixel_facts(_png(tmp_path / "a.png", "RGBA", (0, 0, 0, 0)))
    assert f["form"] == "cutout" and f["bg_color"] == ""
    assert 0.1 < f["coverage"] < 0.2  # the circle fills about 13% of the canvas


def test_an_opaque_png_on_one_colour_is_plain_bg_with_that_colour(tmp_path):
    f = facts.pixel_facts(_png(tmp_path / "b.png", "RGB", (250, 240, 230)))
    assert f["form"] == "plain_bg" and f["bg_color"] == "#faf0e6"
    assert 0.1 < f["coverage"] < 0.2


def test_an_opaque_png_with_busy_edges_is_a_scene(tmp_path):
    f = facts.pixel_facts(_png(tmp_path / "c.png", "RGB", (20, 90, 200), noisy=True))
    assert f["form"] == "scene" and f["coverage"] == 1.0


def test_the_ingest_vision_call_is_asked_for_the_look_facts_and_they_are_kept():
    for field in ('"rendering"', '"outline"', '"brand_mark"'):
        assert field in classify.CLASSIFY_SYSTEM
    a = classify.item_to_asset({"name": "flame", "tags": ["icon"], "rendering": "flat vector icon",
                                "outline": "thick navy", "brand_mark": True}, "x.png", "flame")
    assert (a.rendering, a.outline, a.brand_mark) == ("flat vector icon", "thick navy", True)
    b = classify.item_to_asset({"name": "cup"}, "x.png", "cup")
    assert b.brand_mark is None and b.rendering == ""


def test_backfill_fills_missing_facts_once_and_skips_known_ones(tmp_path, monkeypatch):
    p1, p2 = _png(tmp_path / "a.png", "RGBA", (0, 0, 0, 0)), _png(tmp_path / "b.png", "RGB", (255, 255, 255))
    cat = [Asset(id="a", name="flame", kind="charm", png=p1),
           Asset(id="b", name="cup", kind="charm", png=p2, rendering="flat", outline="none", brand_mark=False,
                 form="plain_bg", bg_color="#ffffff", coverage=0.1)]
    saved = {}
    monkeypatch.setattr(store, "load_catalog", lambda b: cat)
    monkeypatch.setattr(store, "save_catalog", lambda b, assets: saved.setdefault("assets", assets))
    asked = []

    def vision(system, parts, **k):
        asked.append([p.get("text") for p in parts if p.get("type") == "text"])
        return json.dumps({"items": [{"id": "a", "rendering": "flat vector icon", "outline": "thick navy",
                                      "brand_mark": True}]})

    monkeypatch.setattr(llm, "chat_vision", vision)
    n = facts.backfill("duo")
    by = {a.id: a for a in saved["assets"]}
    assert by["a"].form == "cutout" and by["a"].rendering == "flat vector icon" and by["a"].brand_mark is True
    assert by["b"].rendering == "flat"  # known facts are kept, never asked again
    assert len(asked) == 1 and not any("b" == t.split(": ")[-1] for t in asked[0] if t)
    assert n == 1


def test_the_director_and_curator_see_the_facts():
    a = Asset(id="a", name="flame", kind="charm", png="x.png", form="cutout", rendering="flat vector icon",
              outline="thick navy", brand_mark=True)
    entry = shortlist.element_entry(a)
    assert {entry[k] for k in ("form", "rendering", "outline")} == {"cutout", "flat vector icon", "thick navy"}
    assert entry["brand_mark"] is True
    from app.brief import curate
    row = curate.library_index([a])[0]
    assert row["form"] == "cutout" and row["brand_mark"] is True


def test_the_director_decides_place_or_paint_from_the_facts():
    system = fastplan.DESIGN_SYSTEM
    assert "brand_mark" in system and "plain_bg" in system and "rendering" in system


@pytest.mark.job_curation
def test_the_job_path_curates_when_nothing_is_curated(monkeypatch):
    seen = []
    from app.brief import curate
    monkeypatch.setattr(curate, "curate", lambda use_case, grammar, catalog, pins=None:
                        seen.append(use_case) or {"elements": [], "references": [], "gaps": []})
    assert fastplan.job_curation("Christmas post", None, [Asset(id="a", name="x", kind="charm", png="x")]) == \
        {"elements": [], "references": [], "gaps": []}
    assert seen == ["Christmas post"]
