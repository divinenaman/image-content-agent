"""The winner is always a painted design when one exists."""
from PIL import Image

from app import llm
from app.layout import pick
from app.models import Variant


def variants(tmp_path, errors):
    out = []
    for i, err in enumerate(errors):
        p = tmp_path / f"v{i}.png"
        Image.new("RGB", (64, 64), (i * 60, 100, 100)).save(p)
        out.append(Variant(id=f"v{i + 1}", image=str(p), fill_error=err))
    return out


def test_a_failed_fill_is_never_picked_when_a_painted_design_exists(tmp_path, monkeypatch):
    seen = {}

    def vision(system, parts, **kw):
        seen["images"] = sum(1 for x in parts if x.get("type") == "image_url")
        return '{"ranking": [1], "why": "only painted one"}'

    monkeypatch.setattr(llm, "chat_vision", vision)
    win, _ = pick.pick_winner(variants(tmp_path, ["quota", "", "quota"]), use_case="x")
    assert win.id == "v2"


def test_a_broken_answer_falls_back_to_a_painted_design(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: "no idea")
    win, why = pick.pick_winner(variants(tmp_path, ["quota", "", ""]), use_case="x")
    assert win.id == "v2" and "judge unavailable" in why


def test_when_every_fill_failed_one_is_still_delivered(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: '{"ranking": [2]}')
    win, _ = pick.pick_winner(variants(tmp_path, ["quota", "quota"]), use_case="x")
    assert win.id == "v2"


def test_a_fenced_answer_with_thinking_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: '<think>{"ranking": [1]}</think>```json\n{"ranking": [3, 1]}\n```')
    win, _ = pick.pick_winner(variants(tmp_path, ["", "", ""]), use_case="x")
    assert win.id == "v3"
