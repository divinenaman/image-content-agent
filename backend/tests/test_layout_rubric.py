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


def planned():
    """A brief with its vision: the idea, the treatment, and each piece's reason and stage."""
    b = brief()
    b.idea, b.focal = "The Warmth of the Hearth", "a streak flame glowing inside the hearth"
    b.image_plan = "A quiet room; the streak flame burns in a white hearth."
    b.composition = "Headline first, then the flame in the hearth, then the CTA at the bottom."
    b.copy_ground = "the light grey upper wall"
    b.bg_prompt = "A minimalist room with a white hearth at the centre. Soft 3D render."
    b.placements[0].why = "the hero message, high on the wall"
    b.placements[1].why = "the call to act, at the bottom for the thumb"
    b.placements[2].why = "the fire in the hearth"
    b.placements[2].style = {"stage": "inside the white hearth"}
    b.placements[3].why = "signs the ad at the foot"
    return b


def painting(tmp_path, tone=230):
    p = tmp_path / "bg.png"
    Image.fromarray(np.full((256, 256, 3), tone, dtype=np.uint8)).save(p)
    return str(p)


def test_with_no_plan_each_box_gets_the_generic_questions_for_its_kind():
    qs = rubric.questions_for(rubric.numbered(brief().placements))
    assert {"1.hides_story", "1.reads"} <= set(qs) and "1.floats" not in qs  # 1 = the copy column
    assert {"3.hides_story", "3.floats"} <= set(qs) and "3.reads" not in qs  # 3 = art, on its own stage
    assert not any("covers" in q for q in qs)  # overlap alone is no fault: hiding the story is
    assert "4.logo_clear" in qs and "4.floats" not in qs  # 4 = the logo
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
    replies = iter([{"answers": {"3.floats": "yes"}}, {"answers": {"3.floats": "yes"}},
                    {"answers": {"3.floats": "no"}}])
    seen = []

    def chat_vision(system, parts, **kw):
        seen.append(parts)
        return json.dumps(next(replies))

    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    out, _ = rubric.ask(bg, bg, rubric.numbered(brief().placements), brief())
    assert out["3.floats"] is True and out["1.reads"] is False
    assert len(seen) == 3 and sum(p.get("type") == "image_url" for p in seen[0]) == 2
    assert "3.floats:" in seen[0][0]["text"] and "box 3" in seen[0][0]["text"]


def test_lost_votes_are_skipped_and_no_answer_at_all_raises(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    calls = iter([RuntimeError("quota"), {"answers": {"1.hides_story": "yes"}}, ValueError("bad json")])

    def chat_vision(system, parts, **kw):
        c = next(calls)
        if isinstance(c, Exception):
            raise c
        return json.dumps(c)

    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    assert rubric.ask(bg, bg, rubric.numbered(brief().placements), brief())[0]["1.hides_story"] is True
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(RuntimeError):
        rubric.ask(bg, bg, rubric.numbered(brief().placements), brief())


def test_measured_facts_flag_the_edge_and_low_contrast_but_never_overlap(tmp_path):
    """Text over an element can be design: whether an overlap works is the model's call."""
    b = brief(ink="#EEEEEE")  # light ink on light paint
    b.placements[2].rect = [0.05, 0.25, 0.3, 0.2]  # the art runs into the copy column
    b.placements[3].rect = [0.85, 0.9, 0.2, 0.05]  # the logo runs off the right edge
    out = rubric.measured(painting(tmp_path), b.placements, rubric.numbered(b.placements))
    assert not any(k.endswith("overlaps") for k in out)
    assert out["4.off_canvas"] and not out["1.off_canvas"]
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


def test_every_copy_piece_gets_its_own_box_with_its_backing():
    """The plan places each piece (the CTA at the bottom, the headline high): each one
    can be judged against its own reason and moved alone."""
    b = brief()
    b.placements.insert(2, Placement(kind="shape", role="cta_pill", rect=[0.08, 0.21, 0.24, 0.08]))
    boxes = rubric.numbered(b.placements)
    assert [uid for uid, _ in boxes.values()] == ["copy", "copy2", "art1", "logo"]
    assert [p.role for p in boxes[2][1]] == ["cta", "cta_pill"]  # the pill travels with its words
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


# ── the vision: the judge measures the result against the plan ──

def test_the_vision_card_carries_the_plan_and_each_boxs_reason_and_stage():
    b = planned()
    card = rubric.vision_card(b, rubric.numbered(b.placements))
    for want in ("The Warmth of the Hearth", "streak flame glowing inside the hearth", "CTA at the bottom",
                 "light grey upper wall", "the fire in the hearth", "inside the white hearth",
                 "at the bottom for the thumb"):
        assert want in card
    assert "Box 2" in card  # numbered as the judge sees the boxes


def test_questions_are_written_from_the_plan():
    b = planned()
    qs = rubric.questions_for(rubric.numbered(b.placements), b)
    assert "inside the white hearth" in qs["3.on_stage"].text  # art: on its planned stage
    assert "light grey upper wall" in qs["1.on_ground"].text  # copy: on its planned ground
    assert "1.as_planned" in qs and "3.as_planned" in qs
    assert "streak flame glowing inside the hearth" in qs["focal_first"].text
    assert "CTA at the bottom" in qs["reading_order"].text
    assert "white hearth at the centre" in qs["shows_scene"].text  # the painting against its prompt
    assert not any(k.endswith(("hides_story", "floats")) for k in qs)  # generic checks gave way to the plan
    assert "shows_scene" in rubric.PAINT_FLAGS  # a painting gap is noted, never shuffled


def test_a_plan_without_a_stage_or_reason_asks_nothing_about_it():
    b = brief()  # no plan fields at all
    qs = rubric.questions_for(rubric.numbered(b.placements), b)
    assert not any(k.endswith(("on_stage", "on_ground", "as_planned")) for k in qs)
    assert {"focal_first", "reading_order", "shows_scene"}.isdisjoint(qs)
    assert "1.reads" in qs and "4.logo_clear" in qs


def test_ask_returns_the_votes_and_the_biggest_gap_each_vote_names(monkeypatch, tmp_path):
    bg = painting(tmp_path)
    b = planned()
    replies = iter([{"answers": {"3.on_stage": "no"}, "gap": "the flame sits beside the hearth, not in it"},
                    {"answers": {"3.on_stage": "no"}, "gap": ""},
                    {"answers": {"3.on_stage": "yes"}, "gap": "the CTA is at the top, the plan puts it at the bottom"}])
    seen = []
    def chat_vision(system, parts, **kw):
        seen.append(parts)
        return json.dumps(next(replies))
    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    verdict, gaps = rubric.ask(bg, bg, rubric.numbered(b.placements), b)
    assert verdict["3.on_stage"] is True  # 2 of 3 say it is not on its stage
    assert sorted(gaps) == ["the CTA is at the top, the plan puts it at the bottom",
                            "the flame sits beside the hearth, not in it"]
    assert "The Warmth of the Hearth" in seen[0][0]["text"]  # the judge reads the plan first
