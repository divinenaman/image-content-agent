from PIL import Image

from app import llm
from app.compose import fill
from app.layout import pick
from app.models import Variant


def variants(tmp_path, n=3):
    out = []
    for i in range(n):
        p = tmp_path / f"v{i}.png"
        Image.new("RGB", (64, 80), (i * 60, 100, 100)).save(p)
        out.append(Variant(id=f"v{i + 1}", image=str(p)))
    return out


def test_the_judge_picks_by_number_and_sees_every_design(tmp_path, monkeypatch):
    seen = {}

    def vision(system, parts, **kw):
        seen["images"] = sum(1 for x in parts if x.get("type") == "image_url")
        seen["system"] = system
        return '{"ranking": [3, 1, 2], "why": "clear focal point and one copy block"}'

    monkeypatch.setattr(llm, "chat_vision", vision)
    win, why = pick.pick_winner(variants(tmp_path), use_case="flyer")
    assert win.id == "v3" and "focal" in why
    assert seen["images"] == 3 and "distinctiveness" in seen["system"]


def test_a_broken_answer_falls_back_to_the_first_design(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: "no idea")
    win, why = pick.pick_winner(variants(tmp_path), use_case="flyer")
    assert win.id == "v1" and why


def test_one_design_needs_no_judge(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: 1 / 0)
    win, _ = pick.pick_winner(variants(tmp_path, n=1), use_case="flyer")
    assert win.id == "v1"


def test_the_painter_is_told_never_to_draw_mascots():
    assert "mascot" in fill._BG_FORBID.lower()
