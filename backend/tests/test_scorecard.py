"""Scorecard: the judge's grades are parsed, clamped and summarised."""
import json

from PIL import Image

from app import llm, scorecard


def img(tmp_path):
    p = tmp_path / "d.png"
    Image.new("RGB", (16, 16), "white").save(p)
    return str(p)


def test_scores_are_clamped_and_unreadable_ones_left_empty(tmp_path, monkeypatch):
    answer = {"idea": 12, "typography": "7", "composition": 0, "imagery": "n/a", "brand": 6, "overall": 5.5,
              "best": "bold type", "worst": "art floats"}
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: "```json\n" + json.dumps(answer) + "\n```")
    s = scorecard.score_design(img(tmp_path), "a poster")
    assert (s["idea"], s["typography"], s["composition"], s["imagery"]) == (10.0, 7.0, 1.0, None)
    assert s["worst"] == "art floats"


def test_a_failed_judge_scores_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("503")))
    assert scorecard.score_design(img(tmp_path), "a poster") == {}


def test_means_skip_missing_scores_and_the_report_lists_every_row():
    rows = [{"brief_id": "a", "variant": "v1", "image": "a.png", "scores": {"idea": 6, "overall": 5}},
            {"brief_id": "b", "variant": "v1", "image": "b.png", "scores": {"idea": 8, "overall": None}},
            {"brief_id": "c", "variant": "-", "image": "", "error": "planner down"}]
    means = scorecard.summarise(rows)
    assert means["idea"] == 7.0 and means["overall"] == 5.0 and means["brand"] is None
    md = scorecard.report(rows, means, "test")
    assert "| a |" in md and "planner down" in md
