"""Rubric fixes: code offers a menu, the model picks, a round stays only when it helps."""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app import llm
from app.layout import rubric, rubric_fix
from app.models import Brief, CopyBlock, Placement


def T(role, rect, content, color="#111111"):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": color})


def brief():
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="h"), palette=["#58CC02"],
                 placements=[
                     T("headline", [0.1, 0.1, 0.4, 0.1], "New year"),
                     Placement(kind="image", role="hero", rect=[0.6, 0.6, 0.2, 0.2], asset_id="flame"),
                     Placement(kind="image", role="logo", rect=[0.06, 0.88, 0.2, 0.05], asset_id="logo")])


def painting(tmp_path):
    p = tmp_path / "bg.png"
    Image.fromarray(np.full((256, 256, 3), 230, dtype=np.uint8)).save(p)
    return str(p)


def render(bg, b, out):
    Image.open(bg).save(out)


def test_art_gets_moves_smaller_drop_and_keep_while_copy_never_shrinks_or_drops(tmp_path):
    busy = np.zeros((64, 64))
    b = brief()
    boxes = rubric.numbered(b.placements)
    art = rubric_fix.unit_options(2, *boxes[2], ["floats"], [], busy)
    assert {o.action for o in art} == {"move", "scale", "drop", "keep"}
    assert all(abs(o.rect[0] - 0.6) + abs(o.rect[1] - 0.6) >= rubric_fix.NEAR for o in art if o.action == "move")
    copy = rubric_fix.unit_options(1, *boxes[1], ["covers_subject"], [], busy)
    assert {o.action for o in copy} == {"move", "keep"}
    unreadable = rubric_fix.unit_options(1, *boxes[1], ["low_contrast"], [], busy)
    assert "ink" in {o.action for o in unreadable}


def test_a_crowded_ad_gets_a_menu_over_the_art_and_the_logo():
    ids = [o.id for o in rubric_fix.ad_options(rubric.numbered(brief().placements))]
    assert ids == ["smaller 2", "drop 2", "smaller 3", "keep"]


def test_an_answer_that_names_no_option_keeps_the_unit(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    boxes = rubric.numbered(b.placements)
    opts = rubric_fix.unit_options(2, *boxes[2], ["floats"], [], np.zeros((64, 64)))
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps({"choice": "Z"}))
    assert rubric_fix.choose(bg, "2", ["floats"], opts, boxes, {}).action == "keep"
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps({"choice": "Drop"}))
    assert rubric_fix.choose(bg, "2", ["floats"], opts, boxes, {}).action == "drop"


def test_apply_moves_shrinks_drops_and_recolours(tmp_path):
    bg = painting(tmp_path)
    b = brief()
    boxes = rubric.numbered(b.placements)
    rubric_fix.apply(b, bg, boxes, rubric_fix.Option("A", "move", "move", 2, [0.1, 0.5, 0.2, 0.2]))
    assert b.placements[1].rect == pytest.approx([0.1, 0.5, 0.2, 0.2])
    rubric_fix.apply(b, bg, boxes, rubric_fix.Option("smaller", "s", "scale", 3))
    assert b.placements[2].rect[2] == pytest.approx(0.2 * rubric_fix.SMALLER)
    rubric_fix.apply(b, bg, boxes, rubric_fix.Option("ink", "i", "ink", 1))
    assert b.placements[0].style["color"] == "#000000"  # the brand green does not read on light paint
    rubric_fix.apply(b, bg, boxes, rubric_fix.Option("drop", "d", "drop", 2))
    assert [p.role for p in b.placements] == ["headline", "logo"]
    assert rubric_fix.apply(b, bg, boxes, rubric_fix.Option("drop", "d", "drop", 2)) == ""  # already gone


def _judge(monkeypatch, verdicts, choice):
    seq = iter(verdicts)
    monkeypatch.setattr(rubric_fix, "check", lambda *a, **k: next(seq))
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps({"choice": choice}))


def test_a_round_that_lowers_the_failures_is_kept(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    _judge(monkeypatch, [{"2.covers_subject": True, "lettering": True}, {"2.covers_subject": False}], "drop")
    notes = rubric_fix.rubric_review(bg, b, [], tmp_path, "v1", render, rounds=2)
    assert [p.role for p in b.placements] == ["headline", "logo"]
    assert notes.flags == {"lettering": True, "artefacts": False}
    assert any("hero" not in n and "art1" in n and "out of the ad" in n for n in notes)
    assert any("every check passed" in n for n in notes)


def test_a_round_that_does_not_help_is_reverted(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    before = [list(p.rect) for p in b.placements]
    _judge(monkeypatch, [{"2.floats": True}, {"2.floats": False, "1.overlaps": True}], "drop")
    notes = rubric_fix.rubric_review(bg, b, [], tmp_path, "v1", render, rounds=2)
    assert [list(p.rect) for p in b.placements] == before and len(b.placements) == 3
    assert any("reverted" in n for n in notes)


def test_an_unavailable_judge_keeps_the_layout(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    monkeypatch.setattr(rubric_fix, "check", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("quota")))
    notes = rubric_fix.rubric_review(bg, b, [], tmp_path, "v1", render)
    assert len(b.placements) == 3 and "judge unavailable" in notes[0]
    assert notes.flags == {"lettering": False, "artefacts": False}
    assert Path(tmp_path / "v1_rubric0.png").exists()
