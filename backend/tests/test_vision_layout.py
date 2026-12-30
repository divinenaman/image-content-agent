"""Background-first: a vision art director places the design on the painting;
the layout-first guide shows copy zones as tonal hazes; cards show live steps."""
import json

import numpy as np
import pytest
from PIL import Image

from app import chat, llm
from app.compose import fill
from app.layout import onbg, system
from app.models import Brief, CopyBlock, Placement


def T(role, rect, content, color="#111111"):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": color})


def brief():
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="h"), placements=[
        T("headline", [0.1, 0.1, 0.4, 0.1], "New year"),
        T("sub", [0.1, 0.22, 0.4, 0.06], "Start today"),
        Placement(kind="image", role="hero", rect=[0.6, 0.6, 0.2, 0.2], asset_id="flame"),
        Placement(kind="image", role="logo", rect=[0.06, 0.88, 0.2, 0.05], asset_id="logo")])


def painting(tmp_path):
    p = tmp_path / "bg.png"
    Image.fromarray(np.full((256, 256, 3), 200, dtype=np.uint8)).save(p)
    return str(p)


def answer(monkeypatch, units):
    seen = {}

    def chat_vision(system, parts, **kw):
        seen["parts"] = parts
        return json.dumps({"units": units})

    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    return seen


SPOTS = [[0.06, 0.06, 0.4, 0.18], [0.5, 0.55, 0.4, 0.18], [0.06, 0.7, 0.4, 0.18]]


def fixed_spots(monkeypatch):
    monkeypatch.setattr(onbg, "candidate_spots", lambda busy, w, h, **k: [[x, y, w, h] for x, y, _, _ in SPOTS])


def test_the_art_director_picks_a_numbered_spot_for_the_copy_column(monkeypatch, tmp_path):
    fixed_spots(monkeypatch)
    seen = answer(monkeypatch, [{"id": "copy", "spot": 2}, {"id": "art1", "x": 0.1, "y": 0.1},
                                {"id": "logo", "x": 0.74, "y": 0.06}])
    out = {p.role: p.rect for p in onbg.vision_place(painting(tmp_path), brief())}
    assert out["headline"][:2] == pytest.approx([0.5, 0.55])
    rhythm = system.GAP * system.GAP_AFTER["headline"]  # the copy is one column: the rhythm gap
    assert out["sub"][1] - out["headline"][1] == pytest.approx(0.1 + rhythm)  # headline height + gap
    assert out["hero"][:2] == pytest.approx([0.1, 0.1]) and out["logo"][:2] == pytest.approx([0.74, 0.06])
    assert any(p.get("type") == "image_url" for p in seen["parts"])  # it saw the painting
    asked = " ".join(p.get("text", "") for p in seen["parts"] if p.get("type") == "text")
    assert "spot 2" in asked  # the candidates are listed by number


def test_candidate_spots_are_calm_distinct_and_inside_the_margins():
    busy = np.ones((100, 80), dtype=np.float32)
    busy[:, 40:] = 0.0  # the right half is calm
    spots = onbg.candidate_spots(busy, 0.3, 0.2, k=4)
    assert 1 <= len(spots) <= 4
    assert spots[0][0] >= 0.48  # the calmest first
    for i, a in enumerate(spots):
        assert onbg.MARGIN - 1e-9 <= a[0] <= 1 - onbg.MARGIN - a[2] + 1e-9
        for b in spots[i + 1:]:
            assert abs(a[0] - b[0]) + abs(a[1] - b[1]) >= onbg.SPOT_APART - 1e-9


def test_a_clashing_art_answer_falls_back_to_a_free_calm_spot(monkeypatch, tmp_path):
    fixed_spots(monkeypatch)
    answer(monkeypatch, [{"id": "copy", "spot": 2}, {"id": "art1", "x": 0.52, "y": 0.57}])
    out = {p.role: p.rect for p in onbg.vision_place(painting(tmp_path), brief())}
    copy_box = [0.5, 0.55, 0.4, 0.18]
    assert not onbg._overlap(out["hero"], copy_box)


def test_no_usable_copy_spot_means_the_caller_falls_back(monkeypatch, tmp_path):
    fixed_spots(monkeypatch)
    answer(monkeypatch, [{"id": "art1", "x": 0.1, "y": 0.1}])
    assert onbg.vision_place(painting(tmp_path), brief()) is None
    for bad in (9, 0, "two"):
        answer(monkeypatch, [{"id": "copy", "spot": bad}])
        assert onbg.vision_place(painting(tmp_path), brief()) is None


def test_copy_zones_reach_the_painter_as_tone_words_not_hazes():
    b = brief()
    b.placements.append(T("cta", [0.55, 0.1, 0.35, 0.08], "Go", color="#FFFFFF"))
    lines = fill._copy_zone_lines(b)
    assert any("light copy sits there: keep it deep" in line for line in lines)
    assert not hasattr(fill, "_copy_haze")


def test_a_card_shows_the_step_the_variant_is_on(tmp_path):
    (tmp_path / "j_v1_stage.txt").write_text("painting the scene")
    assert chat.variant_progress(tmp_path, "j_v1")["status"] == "painting the scene"


def test_a_copy_block_the_plan_set_apart_is_placed_by_its_part(monkeypatch, tmp_path):
    """The CTA the plan put at the bottom is its own unit: the art director places it
    where its part says, the main copy goes on a numbered spot."""
    fixed_spots(monkeypatch)
    b = brief()
    b.placements.insert(2, T("cta", [0.35, 0.84, 0.3, 0.05], "Go"))
    b.placements[2].why = "the call to act, at the bottom centre for the thumb"
    seen = answer(monkeypatch, [{"id": "copy", "spot": 1}, {"id": "copy2", "x": 0.35, "y": 0.86},
                                {"id": "art1", "x": 0.6, "y": 0.5}, {"id": "logo", "x": 0.06, "y": 0.9}])
    ps = onbg.vision_place(painting(tmp_path), b)
    pill = next(p for p in ps if p.role == "cta_pill")  # the CTA got its pill: the unit's top-left
    head = next(p for p in ps if p.role == "headline")
    assert pill.rect[:2] == pytest.approx([0.35, 0.86])
    assert head.rect[1] < 0.3  # the main copy on spot 1
    units = seen["parts"][0]["text"]
    assert '"copy2"' in units and "bottom centre for the thumb" in units
