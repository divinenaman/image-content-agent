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


def test_art_gets_moves_smaller_and_keep_while_copy_never_shrinks_and_nothing_is_dropped(tmp_path):
    busy = np.zeros((64, 64))
    b = brief()
    boxes = rubric.numbered(b.placements)
    art = rubric_fix.unit_options(2, *boxes[2], ["floats"], [], busy)
    assert {o.action for o in art} == {"move", "scale", "keep"}
    assert all(abs(o.rect[0] - 0.6) + abs(o.rect[1] - 0.6) >= rubric_fix.NEAR for o in art if o.action == "move")
    # art belongs on a painted thing, not in calm space: it is offered points over the whole picture
    points = [o for o in art if o.action == "move"]
    assert len(points) > rubric_fix.MOVE_SPOTS and all("point" in o.label for o in points)
    copy = rubric_fix.unit_options(1, *boxes[1], ["hides_story"], [], busy)
    assert {o.action for o in copy} == {"move", "keep"}
    unreadable = rubric_fix.unit_options(1, *boxes[1], ["low_contrast"], [], busy)
    assert "ink" in {o.action for o in unreadable}


def test_an_answer_that_names_no_option_keeps_the_unit(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    boxes = rubric.numbered(b.placements)
    opts = rubric_fix.unit_options(2, *boxes[2], ["floats"], [], np.zeros((64, 64)))
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps({"choice": "Z"}))
    assert rubric_fix.choose(bg, 2, ["floats"], opts, boxes, {}).action == "keep"
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps({"choice": "Smaller"}))
    assert rubric_fix.choose(bg, 2, ["floats"], opts, boxes, {}).action == "scale"


def test_apply_moves_shrinks_and_recolours(tmp_path):
    bg = painting(tmp_path)
    b = brief()
    boxes = rubric.numbered(b.placements)
    rubric_fix.apply(b, bg, boxes, rubric_fix.Option("A", "move", "move", 2, [0.1, 0.5, 0.2, 0.2]))
    assert b.placements[1].rect == pytest.approx([0.1, 0.5, 0.2, 0.2])
    rubric_fix.apply(b, bg, boxes, rubric_fix.Option("smaller", "s", "scale", 3))
    assert b.placements[2].rect[2] == pytest.approx(0.2 * rubric_fix.SMALLER)
    rubric_fix.apply(b, bg, boxes, rubric_fix.Option("ink", "i", "ink", 1))
    assert b.placements[0].style["color"] == "#000000"  # the brand green does not read on light paint
    assert rubric_fix.apply(b, bg, boxes, rubric_fix.Option("keep", "k", "keep")) == ""


def _judge(monkeypatch, verdicts, choice, after_better=True):
    seq = iter(verdicts)
    monkeypatch.setattr(rubric_fix, "check", lambda *a, **k: (next(seq), []))
    monkeypatch.setattr(rubric_fix, "better", lambda before, after, **k: after_better)
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps({"choice": choice}))


def test_a_round_the_model_prefers_is_kept(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    _judge(monkeypatch, [{"2.hides_story": True, "lettering": True}, {"2.hides_story": False}], "A")
    notes = rubric_fix.rubric_review(bg, b, [], tmp_path, "v1", render, rounds=2)
    assert b.placements[1].rect != [0.6, 0.6, 0.2, 0.2] and len(b.placements) == 3
    assert notes.flags == {"lettering": True, "artefacts": False, "shows_scene": False}
    assert any("art1" in n and "point A" in n for n in notes)
    assert any("every check passed" in n for n in notes)


def test_a_round_the_model_finds_worse_is_reverted_even_with_fewer_failures(monkeypatch, tmp_path):
    """Fewer failed answers is no proof: the before/after comparison decides."""
    bg = painting(tmp_path)
    b = brief()
    before = [list(p.rect) for p in b.placements]
    _judge(monkeypatch, [{"2.floats": True}, {"2.floats": False}], "A", after_better=False)
    notes = rubric_fix.rubric_review(bg, b, [], tmp_path, "v1", render, rounds=2)
    assert [list(p.rect) for p in b.placements] == before and len(b.placements) == 3
    assert any("reverted" in n for n in notes)


def test_an_unavailable_judge_keeps_the_layout(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    monkeypatch.setattr(rubric_fix, "check", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("quota")))
    notes = rubric_fix.rubric_review(bg, b, [], tmp_path, "v1", render)
    assert len(b.placements) == 3 and "judge unavailable" in notes[0]
    assert notes.flags == {"lettering": False, "artefacts": False, "shows_scene": False}
    assert Path(tmp_path / "v1_rubric0.png").exists()


# ── the fixer and the vote work toward the plan ──

def test_the_fixer_reads_the_plan_and_the_gap(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    boxes = rubric.numbered(b.placements)
    opts = rubric_fix.unit_options(2, *boxes[2], ["on_stage"], [], np.zeros((64, 64)))
    seen = []
    monkeypatch.setattr(llm, "chat_vision", lambda system, parts, **k: seen.append(parts) or json.dumps({"choice": "keep"}))
    rubric_fix.choose(bg, 2, ["on_stage"], opts, boxes, {}, card="PLAN: the flame burns in the hearth",
                      gaps=["the flame sits beside the hearth"])
    text = seen[0][0]["text"]
    assert "PLAN: the flame burns in the hearth" in text and "the flame sits beside the hearth" in text


def test_the_vote_compares_both_layouts_against_the_plan(monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "img_part", lambda path, **k: {"type": "image_url", "image_url": {"url": str(path)}})
    monkeypatch.setattr(llm, "chat_vision", lambda system, parts, **k: seen.append(parts) or json.dumps({"better": "1"}))
    rubric.better("before.png", "after.png", card="PLAN: CTA at the bottom")
    assert all("PLAN: CTA at the bottom" in parts[0]["text"] for parts in seen)


def test_a_painting_that_misses_the_plan_is_noted_not_shuffled(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    before = [list(p.rect) for p in b.placements]
    _judge(monkeypatch, [{"shows_scene": True}], "A")
    notes = rubric_fix.rubric_review(bg, b, [], tmp_path, "v1", render, rounds=2)
    assert [list(p.rect) for p in b.placements] == before
    assert notes.flags["shows_scene"] is True
    assert any("painting" in n and "shows_scene" in n for n in notes)


def test_a_painting_gap_is_kept_for_the_repaint(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = brief()
    seq = iter([({"shows_scene": True}, ["the bridge is grey; the plan wants it Fox-orange"])])
    monkeypatch.setattr(rubric_fix, "check", lambda *a, **k: next(seq))
    notes = rubric_fix.rubric_review(bg, b, [], tmp_path, "v1", render, rounds=2)
    assert notes.paint_gaps == ["the bridge is grey; the plan wants it Fox-orange"]


def test_scrim_option_offered_for_unreadable_copy_and_adds_backing_shape(tmp_path):
    bg = painting(tmp_path)
    b = brief()
    opts = rubric_fix.unit_options(1, "copy", [b.placements[0]], ["reads"], [], rubric_fix.busyness(bg))
    assert any(o.action == "scrim" for o in opts)
    scrim_opt = next(o for o in opts if o.action == "scrim")
    boxes = rubric_fix.numbered(b.placements)
    before = len(b.placements)
    note = rubric_fix.apply(b, bg, boxes, scrim_opt)
    assert "backing panel" in note
    assert len(b.placements) == before + 1
    backing = b.placements[0]
    assert backing.kind == "shape"
    assert backing.role == "scrim"
    assert backing.style.get("fill")
