"""A painting that misses the plan is painted again once, told what it missed."""
from app import flow
from app.models import Brief, CopyBlock


def test_a_painting_that_misses_the_plan_is_a_reason_to_repaint():
    assert "plan" in flow._repaint_reason({"shows_scene": True})
    assert flow._repaint_reason({"shows_scene": False, "lettering": False}) == ""


def test_the_repaint_prompt_carries_what_the_first_painting_missed():
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), bg_prompt="A bridge over a gap.")
    out = flow._with_plan_gaps(b.bg_prompt, ["the bridge is grey; the plan wants it Fox-orange"])
    assert out.startswith("A bridge over a gap.") and "Fox-orange" in out
    assert flow._with_plan_gaps("A bridge.", []) == "A bridge."
