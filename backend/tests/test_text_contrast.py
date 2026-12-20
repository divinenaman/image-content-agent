"""Text contrast measured in code: one ink-darkness rule, the WCAG ratio of each
text on the paint under it (sent to the judge), and a code recolour when the
judge cannot answer. Recolours target one piece, not every piece of a role."""
import json

import pytest
from PIL import Image

from app import llm
from app.compose import backing
from app.layout import refine
from app.models import Brief, CopyBlock, Placement


def half_dark_bg(tmp_path):
    """Black left half, white right half."""
    im = Image.new("RGB", (100, 100), "white")
    im.paste((0, 0, 0), (0, 0, 50, 100))
    p = tmp_path / "bg.png"
    im.save(p)
    return str(p)


def brief(**kw):
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Hi"), palette=["#58CC02", "#1CB0F6"],
                 placements=[
                     Placement(kind="text", role="headline", rect=[0.05, 0.1, 0.4, 0.1], content="Hi",
                               style={"color": "#111111"}),  # dark ink on black paint
                     Placement(kind="text", role="stat", rect=[0.6, 0.1, 0.3, 0.1], content="34M",
                               style={"color": "#111111"}),  # dark ink on white paint
                     Placement(kind="text", role="stat", rect=[0.05, 0.5, 0.3, 0.1], content="92%",
                               style={"color": "#111111"}),  # dark ink on black paint
                 ], **kw)


# ── one rule for "is this ink light?" ─────────────────────────────────────────

@pytest.mark.parametrize("hexv, light", [("#FFFFFF", True), ("#111111", False), ("#58CC02", True),
                                         ("#1CB0F6", True), ("#7A1FA2", False), ("#666666", False)])
def test_ink_is_light_is_the_side_with_more_contrast(hexv, light):
    assert backing.ink_is_light(hexv) is light


def test_every_ink_rule_uses_the_shared_helper():
    import inspect

    from app.compose import fill
    from app.layout import onbg

    for mod in (fill, onbg):
        src = inspect.getsource(mod)
        assert "ink_is_light" in src
        assert "> 0.5" not in src and "is_dark(" not in src


# ── contrast measured on the painting ─────────────────────────────────────────

def test_contrast_is_measured_on_the_paint_under_each_text(tmp_path):
    b = brief()
    ratios = backing.text_contrasts(half_dark_bg(tmp_path), b.placements)
    assert ratios[0] < 1.5 and ratios[1] > 15 and ratios[2] < 1.5


def test_a_text_on_its_own_card_is_measured_on_the_card(tmp_path):
    b = brief()
    b.placements.append(Placement(kind="shape", role="card", rect=[0.0, 0.05, 0.5, 0.2], style={"fill": "#FFFFFF"}))
    ratios = backing.text_contrasts(half_dark_bg(tmp_path), b.placements)
    assert ratios[0] > 15  # the white card, not the black paint behind it


def test_best_ink_prefers_a_palette_colour_that_reads():
    assert backing.best_ink(0.0, ["#58CC02", "#1CB0F6"]) == "#58CC02"  # on black: brand green reads
    assert backing.best_ink(1.0, ["#58CC02", "#1CB0F6"]) == "#000000"  # on white neither reaches 4.5


# ── the judge sees contrast and one id per piece ──────────────────────────────

def test_units_carry_contrast_and_a_unique_piece_id(tmp_path):
    b = brief()
    units = refine.review_units(b.placements)
    rows = json.loads(refine._units_text(units, {}, set(), b.placements, refine.contrast_of(half_dark_bg(tmp_path), b)))
    pieces = [q for r in rows for q in r.get("pieces", [])]
    assert len({q["piece"] for q in pieces}) == 3
    stats = [q for q in pieces if q["role"] == "stat"]
    assert sorted(q["contrast"] for q in stats)[0] < 1.5 and sorted(q["contrast"] for q in stats)[1] > 15


def test_a_recolour_by_piece_hits_only_that_piece():
    b = brief()
    notes = refine.apply_recolors(b, [{"piece": "p2", "color": "#FFFFFF", "why": "dark on dark"}])
    assert [p.style["color"] for p in b.placements] == ["#111111", "#111111", "#FFFFFF"]
    assert len(notes) == 1


def test_a_recolour_by_role_still_works():
    b = brief()
    refine.apply_recolors(b, [{"role": "stat", "color": "#FFFFFF"}])
    assert [p.style["color"] for p in b.placements] == ["#111111", "#FFFFFF", "#FFFFFF"]


# ── the judge's answer ────────────────────────────────────────────────────────

def run_refine(tmp_path, monkeypatch, answer):
    bg = half_dark_bg(tmp_path)
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: answer)
    monkeypatch.setattr(llm, "img_part", lambda p, detail="high": {"type": "image"})
    b = brief()
    notes = refine.refine(bg, b, [], tmp_path, "v1", "bg", render=lambda *a: Image.new("RGB", (8, 8)).save(a[2]),
                          rounds=1)
    return b, notes


def test_a_reply_without_json_is_judge_unavailable_not_approved(tmp_path, monkeypatch):
    _, notes = run_refine(tmp_path, monkeypatch, "Looks great to me!")
    assert any("judge unavailable" in n for n in notes)
    assert not any("approved" in n for n in notes)


def test_without_a_judge_unreadable_text_is_recoloured_in_code(tmp_path, monkeypatch):
    monkeypatch.setattr(refine, "_readable_available", lambda: False)  # the fallback when readable.py is missing
    b, notes = run_refine(tmp_path, monkeypatch, "no json")
    inks = [p.style["color"] for p in b.placements]
    assert inks[1] == "#111111"  # dark on white already reads
    assert inks[0] == inks[2] == "#58CC02"  # dark on black: the brand colour that reads
    assert any("contrast" in n for n in notes)


def test_an_approving_judge_leaves_the_ink_alone(tmp_path, monkeypatch):
    b, _ = run_refine(tmp_path, monkeypatch, '{"ok": true}')
    assert [p.style["color"] for p in b.placements] == ["#111111"] * 3


def test_a_piece_recolour_lands_even_when_the_same_answer_drops_art(tmp_path, monkeypatch):
    bg = half_dark_bg(tmp_path)
    answer = '{"fixes": [{"id": "art1", "drop": true}], "recolor": [{"piece": "p3", "color": "#FFFFFF"}]}'
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: answer)
    monkeypatch.setattr(llm, "img_part", lambda p, detail="high": {"type": "image"})
    b = brief()
    b.placements.insert(0, Placement(kind="image", role="art", asset_id="a", rect=[0.6, 0.6, 0.2, 0.2]))
    refine.refine(bg, b, [], tmp_path, "v1", "bg", render=lambda *a: Image.new("RGB", (8, 8)).save(a[2]), rounds=1)
    assert [p.style["color"] for p in b.placements] == ["#111111", "#111111", "#FFFFFF"]


def test_the_judge_checks_painted_lettering_on_the_bare_painting(tmp_path, monkeypatch):
    # a placed (e.g. rotated) text layer on the composite was taken for painted lettering
    from app import llm

    seen = {}
    monkeypatch.setattr(llm, "chat_vision", lambda system, parts, **k: seen.update(system=system, parts=parts) or "{}")
    bg = half_dark_bg(tmp_path)
    preview = tmp_path / "preview.png"
    Image.new("RGB", (100, 100), "gray").save(preview)
    refine.judge(str(preview), brief(), {}, "layout", None, bg_path=bg)
    images = [p for p in seen["parts"] if p.get("type") == "image_url"]
    labels = " ".join(p["text"] for p in seen["parts"] if p.get("type") == "text")
    assert len(images) == 2 and "painting alone" in labels
    assert "painting alone" in seen["system"]
