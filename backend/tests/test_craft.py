"""The craft pass: one focused call turns the planner's scene into a rich
painter's brief (medium, light, depth, detail, optics) before it is painted."""
import json

import pytest

from app import llm
from app.brief import craft
from app.models import Brief, CopyBlock

pytestmark = pytest.mark.craft


def brief(**kw):
    base = dict(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="Hi"), trajectory="bg",
                bg_prompt="A cosy living room at night, flat vector.", copy_zone="top",
                copy_ground="an off-white plaster wall", palette=["#58CC02"],
                design_language={"motif": "the flame"})
    return Brief(**{**base, **kw})


def test_the_planner_scene_is_rewritten_as_a_rich_brief_with_the_brand_limits(monkeypatch):
    seen = {}

    def chat_text(system, user, **kw):
        seen["system"], seen["user"], seen["kw"] = system, json.loads(user), kw
        return json.dumps({"bg_prompt": "A felt-craft miniature living room, stitched seams, warm lamp light."})

    monkeypatch.setattr(llm, "chat_text", chat_text)
    voice = {"never": ["photorealism"]}
    out = craft.craft_scene(brief(), design_voice=voice)
    assert out == "A felt-craft miniature living room, stitched seams, warm lamp light."
    assert seen["user"]["scene"] == "A cosy living room at night, flat vector."
    assert seen["user"]["copy_ground"] == "an off-white plaster wall"
    assert seen["user"]["never"] == ["photorealism"]
    assert seen["kw"].get("json_mode") is True
    for craft_field in ("medium", "light", "depth", "detail", "optics"):
        assert craft_field in seen["system"]


def test_a_failed_or_empty_answer_keeps_the_planner_scene(monkeypatch):
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert craft.craft_scene(brief()) == "A cosy living room at night, flat vector."
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: json.dumps({"bg_prompt": "  "}))
    assert craft.craft_scene(brief()) == "A cosy living room at night, flat vector."


def test_a_brief_with_no_planner_scene_is_left_alone(monkeypatch):
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: pytest.fail("no call without a scene"))
    assert craft.craft_scene(brief(bg_prompt="")) == ""


def test_the_brief_is_a_frozen_moment_written_as_what_is_seen():
    s = craft.CRAFT_SYSTEM
    assert "moment" in s and "contrast" in s
    assert "never flat vector" in s
    assert "no reasons" in s
