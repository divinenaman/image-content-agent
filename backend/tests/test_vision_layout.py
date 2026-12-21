"""Background-first: a vision art director places the design on the painting;
the layout-first guide shows copy zones as tonal hazes; cards show live steps."""
import json

import numpy as np
import pytest
from PIL import Image

from app import chat, llm
from app.compose import fill
from app.layout import onbg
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


def test_the_art_director_moves_the_copy_block_as_one_and_places_each_unit(monkeypatch, tmp_path):
    seen = answer(monkeypatch, [{"id": "copy", "x": 0.5, "y": 0.55}, {"id": "art1", "x": 0.1, "y": 0.1},
                                {"id": "logo", "x": 0.74, "y": 0.06}])
    out = {p.role: p.rect for p in onbg.vision_place(painting(tmp_path), brief())}
    assert out["headline"][:2] == pytest.approx([0.5, 0.55])
    assert abs(out["sub"][1] - out["headline"][1] - 0.12) < 1e-9  # spacing inside the block kept
    assert out["hero"][:2] == pytest.approx([0.1, 0.1]) and out["logo"][:2] == pytest.approx([0.74, 0.06])
    assert any(p.get("type") == "image_url" for p in seen["parts"])  # it saw the painting


def test_a_clashing_answer_falls_back_to_a_free_calm_spot(monkeypatch, tmp_path):
    answer(monkeypatch, [{"id": "copy", "x": 0.5, "y": 0.55}, {"id": "art1", "x": 0.52, "y": 0.57}])
    out = {p.role: p.rect for p in onbg.vision_place(painting(tmp_path), brief())}
    copy_box = [0.5, 0.55, 0.4, 0.18]
    assert not onbg._overlap(out["hero"], copy_box)


def test_no_copy_position_means_the_caller_falls_back(monkeypatch, tmp_path):
    answer(monkeypatch, [{"id": "art1", "x": 0.1, "y": 0.1}])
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
