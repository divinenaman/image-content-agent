"""Layout rubric: yes/no questions per numbered box, majority votes, measured facts."""
import json

import numpy as np
import pytest
from PIL import Image

from app import llm
from app.layout import rubric
from app.models import Brief, CopyBlock, Placement


def T(role, rect, content, color="#111111"):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": color})


def brief(ink="#111111"):
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="h"), placements=[
        T("headline", [0.1, 0.1, 0.4, 0.1], "New year", ink),
        T("cta", [0.1, 0.22, 0.2, 0.06], "Start", ink),
        Placement(kind="image", role="hero", rect=[0.6, 0.6, 0.2, 0.2], asset_id="flame"),
        Placement(kind="image", role="logo", rect=[0.06, 0.88, 0.2, 0.05], asset_id="logo")])


def painting(tmp_path, tone=230):
    p = tmp_path / "bg.png"
    Image.fromarray(np.full((256, 256, 3), tone, dtype=np.uint8)).save(p)
    return str(p)


def test_each_box_is_asked_only_the_questions_for_its_kind():
    qs = rubric.questions_for(rubric.numbered(brief().placements))
    assert {"1.hides_story", "1.reads"} <= set(qs) and "1.floats" not in qs  # 1 = the copy column
    assert {"2.hides_story", "2.floats"} <= set(qs) and "2.reads" not in qs  # 2 = art, on its own stage
    assert not any("covers" in q for q in qs)  # overlap alone is no fault: hiding the story is
    assert "3.logo_clear" in qs and "3.floats" not in qs  # 3 = the logo
    assert {"lettering", "artefacts"} <= set(qs) and "crowded" not in qs  # piece count is the planner's


def test_no_question_asks_about_left_or_right():
    for q in rubric.UNIT_QUESTIONS + rubric.PAINT_QUESTIONS:
        assert " left" not in q.text and " right" not in q.text


def test_the_majority_answer_decides_and_a_tie_passes():
    q = {x.key: x for x in rubric.UNIT_QUESTIONS}
    qs = {"2.floats": q["floats"], "1.reads": q["reads"]}
    votes = [{"2.floats": "yes", "1.reads": "no"}, {"2.floats": "Yes", "1.reads": "yes"},
             {"2.floats": "no", "1.reads": "maybe"}]
    assert rubric.tally(votes, qs) == {"2.floats": True, "1.reads": False}  # reads: 1 no vs 1 yes


def test_ask_sends_the_boxed_ad_and_the_painting_and_counts_three_votes(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    replies = iter([{"answers": {"2.floats": "yes"}}, {"answers": {"2.floats": "yes"}},
                    {"answers": {"2.floats": "no"}}])
    seen = []

    def chat_vision(system, parts, **kw):
        seen.append(parts)
        return json.dumps(next(replies))

    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    out = rubric.ask(bg, bg, rubric.numbered(brief().placements))
    assert out["2.floats"] is True and out["1.reads"] is False
    assert len(seen) == 3 and sum(p.get("type") == "image_url" for p in seen[0]) == 2
    assert "2.floats:" in seen[0][0]["text"] and "box 2" in seen[0][0]["text"]


def test_lost_votes_are_skipped_and_no_answer_at_all_raises(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    calls = iter([RuntimeError("quota"), {"answers": {"1.hides_story": "yes"}}, ValueError("bad json")])

    def chat_vision(system, parts, **kw):
        c = next(calls)
        if isinstance(c, Exception):
            raise c
        return json.dumps(c)

    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    assert rubric.ask(bg, bg, rubric.numbered(brief().placements))["1.hides_story"] is True
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(RuntimeError):
        rubric.ask(bg, bg, rubric.numbered(brief().placements))


def test_measured_facts_flag_the_edge_and_low_contrast_but_never_overlap(tmp_path):
    """Text over an element can be design: whether an overlap works is the model's call."""
    b = brief(ink="#EEEEEE")  # light ink on light paint
    b.placements[2].rect = [0.05, 0.25, 0.3, 0.2]  # the art runs into the copy column
    b.placements[3].rect = [0.85, 0.9, 0.2, 0.05]  # the logo runs off the right edge
    out = rubric.measured(painting(tmp_path), b.placements, rubric.numbered(b.placements))
    assert not any(k.endswith("overlaps") for k in out)
    assert out["3.off_canvas"] and not out["1.off_canvas"]
    assert out["1.low_contrast"]
    dark = brief()
    assert not rubric.measured(painting(tmp_path), dark.placements, rubric.numbered(dark.placements))["1.low_contrast"]


def test_layout_failures_leave_the_paintings_own_flags_out():
    verdict = {"2.floats": True, "1.reads": False, "lettering": True, "3.off_canvas": True}
    assert rubric.layout_failures(verdict) == ["2.floats", "3.off_canvas"]
    assert rubric.by_box(["2.floats", "2.hides_story", "3.off_canvas"]) == {2: ["floats", "hides_story"], 3: ["off_canvas"]}


def test_the_marked_ad_keeps_the_picture_and_draws_the_boxes(tmp_path):
    bg = painting(tmp_path)
    out = rubric.marked(bg, {1: [0.1, 0.1, 0.3, 0.2]})
    im = np.asarray(Image.open(out).convert("RGB")).astype(int)
    assert im.shape[:2] == (256, 256)
    assert (np.abs(im - [255, 0, 255]).sum(axis=2) < 60).any()  # a magenta outline is drawn


def test_copy_spread_over_the_canvas_gets_one_box_per_block():
    b = brief()
    b.placements[1].rect = [0.1, 0.8, 0.2, 0.06]  # the CTA sits far below the headline
    boxes = rubric.numbered(b.placements)
    assert [uid for uid, _ in boxes.values()] == ["copy", "copy2", "art1", "logo"]
    assert "2.reads" in rubric.questions_for(boxes)


# ── before / after: the model compares the two layouts ──

def _compare(monkeypatch, judge):
    """judge(first, second) -> the reply; records the image order of each vote."""
    seen = []
    def chat_vision(system, parts, **kw):
        imgs = [p["image_url"]["url"] for p in parts if p.get("type") == "image_url"]
        seen.append(imgs)
        return judge(*imgs)
    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    monkeypatch.setattr(llm, "img_part", lambda path, **k: {"type": "image_url", "image_url": {"url": str(path)}})
    return seen


def pick(name):
    """A judge that always prefers the named file, wherever it is shown."""
    return lambda a, b: json.dumps({"better": "1" if a == name else "2"})


def test_the_after_layout_stays_only_when_most_votes_prefer_it(monkeypatch):
    seen = _compare(monkeypatch, pick("after.png"))
    assert rubric.better("before.png", "after.png") is True
    assert sorted(map(tuple, seen)) == [("after.png", "before.png"), ("before.png", "after.png"),
                                        ("before.png", "after.png")]  # the order swaps between votes
    _compare(monkeypatch, pick("before.png"))
    assert rubric.better("before.png", "after.png") is False


def test_a_judge_that_always_names_the_first_image_keeps_the_before_layout(monkeypatch):
    _compare(monkeypatch, lambda a, b: json.dumps({"better": "1"}))  # position bias, not a view
    assert rubric.better("before.png", "after.png") is False


def test_an_unanswered_comparison_keeps_the_before_layout(monkeypatch):
    _compare(monkeypatch, lambda a, b: json.dumps({"better": "neither"}))
    assert rubric.better("before.png", "after.png") is False
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert rubric.better("before.png", "after.png") is False
