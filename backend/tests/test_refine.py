"""Placement review: a vision judge compares the render with the plan and the
fixes it proposes are applied within limits, for at most MAX_JUDGE_ROUNDS rounds."""
from PIL import Image

from app import config, llm
from app.layout import refine
from app.models import Brief, CopyBlock, Placement


def brief(**kw):
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="New Year, new language."),
                 image_plan="The trophy sits on the floating shelf.", insight="Resolutions fade by February.",
                 focal="the headline", placements=[
                     Placement(kind="text", role="headline", rect=[0.5, 0.5, 0.4, 0.1], content="New Year"),
                     Placement(kind="image", role="art", asset_id="trophy", rect=[0.1, 0.1, 0.15, 0.15]),
                     Placement(kind="image", role="art", asset_id="fire", rect=[0.1, 0.6, 0.15, 0.15]),
                     Placement(kind="image", role="logo", asset_id="logo", rect=[0.7, 0.05, 0.2, 0.08]),
                 ], **kw)


def by_asset(b, asset_id):
    return next(p for p in b.placements if p.asset_id == asset_id)


def test_the_judge_gets_the_whole_plan():
    ctx = refine.plan_context(brief())
    for part in ("floating shelf", "Resolutions fade", "the headline", "New Year, new language."):
        assert part in ctx


def test_art_moves_and_resizes_in_a_background_first_design():
    b = brief()
    notes = refine.apply_fixes(b, [{"id": "art1", "x": 0.3, "y": 0.2, "scale": 0.8}], "bg")
    assert by_asset(b, "trophy").rect == [0.3, 0.2, 0.15 * 0.8, 0.15 * 0.8]
    assert notes and "art1" in notes[0]


def test_copy_is_never_resized_and_is_locked_in_a_layout_first_design():
    b = brief()
    refine.apply_fixes(b, [{"id": "copy", "x": 0.45, "y": 0.4, "scale": 1.4}], "bg")
    assert b.placements[0].rect == [0.45, 0.4, 0.4, 0.1]  # moved, same size
    b = brief()
    refine.apply_fixes(b, [{"id": "copy", "x": 0.45, "y": 0.4}], "layout")
    assert b.placements[0].rect == [0.5, 0.5, 0.4, 0.1]  # the scene was painted around it


def test_layout_first_copy_moves_only_to_clear_a_face_and_only_a_little():
    b = brief()
    refused = []
    refine.apply_fixes(b, [{"id": "copy", "x": 0.45, "y": 0.4, "why": "more balanced"}], "layout", refused=refused)
    assert b.placements[0].rect[:2] == [0.5, 0.5] and "only to clear a face" in refused[0]
    refine.apply_fixes(b, [{"id": "copy", "x": 0.5, "y": 0.2, "why": "headline covers the girl's face"}], "layout")
    assert b.placements[0].rect[:2] == [0.5, 0.5]  # 0.3 away: too far for a layout-first nudge
    refine.apply_fixes(b, [{"id": "copy", "x": 0.5, "y": 0.35, "scale": 1.3, "why": "clear the person's face"}], "layout")
    assert b.placements[0].rect == [0.5, 0.35, 0.4, 0.1]  # moved, same size


def test_layout_first_art_only_nudges():
    b = brief()
    refine.apply_fixes(b, [{"id": "art1", "x": 0.6, "y": 0.3}], "layout")  # 0.5 away: refused
    assert by_asset(b, "trophy").rect[:2] == [0.1, 0.1]
    refine.apply_fixes(b, [{"id": "art1", "x": 0.2, "y": 0.15}], "layout")
    assert by_asset(b, "trophy").rect[:2] == [0.2, 0.15]


def test_overlapping_fixes_are_skipped_and_bleeds_pulled_inside():
    b = brief()
    refine.apply_fixes(b, [
        {"id": "art1", "x": 0.55, "y": 0.5},  # onto the copy
        {"id": "art2", "x": 0.95, "y": 0.6, "scale": 1.5},  # past the right edge: pulled back inside
    ], "bg")
    assert by_asset(b, "trophy").rect[:2] == [0.1, 0.1]
    fire = by_asset(b, "fire").rect
    assert abs(fire[0] + fire[2] - 0.97) < 1e-6 and fire[1] == 0.6


def test_only_art_can_be_dropped():
    b = brief()
    refine.apply_fixes(b, [{"id": "art2", "drop": True}, {"id": "copy", "drop": True},
                           {"id": "logo", "drop": True}], "bg")
    assert [p.asset_id or p.role for p in b.placements] == ["headline", "trophy", "logo"]


def run(tmp_path, monkeypatch, answers, rounds=2):
    bg = tmp_path / "bg.png"
    Image.new("RGB", (64, 64), "white").save(bg)
    renders = []

    def render(bg_path, b, out):
        renders.append(out)
        Image.new("RGB", (64, 64), "white").save(out)

    def chat_vision(system, parts, **kw):
        assert "floating shelf" in parts[0]["text"]  # the plan reaches the judge
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    monkeypatch.setattr(llm, "img_part", lambda p, detail="high": {"type": "image", "path": str(p)})
    b = brief()
    notes = refine.refine(str(bg), b, [], tmp_path, "v2", "bg", render=render, rounds=rounds)
    return b, notes, renders


def test_fix_then_approve_takes_two_rounds(tmp_path, monkeypatch):
    b, notes, renders = run(tmp_path, monkeypatch, [
        '{"ok": false, "issues": ["trophy floats beside the shelf"], "fixes": [{"id": "art1", "x": 0.3, "y": 0.2}]}',
        '{"ok": true, "issues": []}',
    ])
    assert len(renders) == 2 and by_asset(b, "trophy").rect[:2] == [0.3, 0.2]
    assert "approved" in notes[-1]


def test_rounds_never_exceed_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAX_JUDGE_ROUNDS", 2)
    fix = '{"ok": false, "fixes": [{"id": "art1", "x": %s, "y": 0.2}]}'
    b, notes, renders = run(tmp_path, monkeypatch, [fix % 0.3, fix % 0.4, fix % 0.5], rounds=None)
    assert len(renders) == 2 and by_asset(b, "trophy").rect[0] == 0.4


def test_an_unavailable_judge_keeps_the_placement(tmp_path, monkeypatch):
    b, notes, _ = run(tmp_path, monkeypatch, [RuntimeError("vision down")])
    assert by_asset(b, "trophy").rect[:2] == [0.1, 0.1]
    assert "judge unavailable" in notes[0]


def test_a_refused_fix_is_explained_to_the_judge_next_round(tmp_path, monkeypatch):
    seen = []
    answers = ['{"ok": false, "fixes": [{"id": "art1", "x": 0.55, "y": 0.5}]}', '{"ok": true}']

    def chat_vision(system, parts, **kw):
        seen.append(parts[0]["text"])
        return answers.pop(0)

    bg = tmp_path / "bg.png"
    Image.new("RGB", (64, 64)).save(bg)
    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    monkeypatch.setattr(llm, "img_part", lambda p, detail="high": {"type": "image"})
    render = lambda b, br, out: Image.new("RGB", (64, 64)).save(out)
    notes = refine.refine(str(bg), brief(), [], tmp_path, "v2", "bg", render=render, rounds=2)
    assert "refused" not in seen[0] and "art1: [0.55, 0.50, 0.15, 0.15] overlaps copy" in seen[1]
    assert any("refused art1" in n for n in notes)


def test_a_round_with_nothing_to_apply_or_retry_ends_the_review(tmp_path, monkeypatch):
    _, _, renders = run(tmp_path, monkeypatch, ['{"ok": false, "fixes": [{"id": "nope", "x": 0.2, "y": 0.2}]}'])
    assert len(renders) == 1


def test_a_giant_logo_can_shrink_to_a_quarter():
    b = brief()
    refine.apply_fixes(b, [{"id": "logo", "x": 0.7, "y": 0.05, "scale": 0.1}], "bg")
    assert by_asset(b, "logo").rect[2:] == [0.2 * 0.25, 0.08 * 0.25]


def test_a_coordinated_rearrangement_is_accepted():
    b = brief()
    by_asset(b, "logo").rect = [0.05, 0.05, 0.5, 0.3]  # big logo top-left, over the trophy's target
    refine.apply_fixes(b, [
        {"id": "art1", "x": 0.3, "y": 0.1},  # into the logo's old box...
        {"id": "logo", "x": 0.7, "y": 0.05, "scale": 0.4},  # ...which the logo leaves in the same answer
    ], "bg")
    assert by_asset(b, "trophy").rect[:2] == [0.3, 0.1]
    assert by_asset(b, "logo").rect[:2] == [0.7, 0.05]


def test_asset_boxes_shrink_to_the_visible_ink(tmp_path):
    from app.models import Asset

    wordmark = tmp_path / "wordmark.png"
    im = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    im.paste((255, 255, 255, 255), (0, 100, 300, 200))  # ink is 3:1 inside a square file
    im.save(wordmark)
    b = brief()
    logo = by_asset(b, "logo")
    logo.rect = [0.1, 0.1, 0.6, 0.6]
    refine.fit_to_ink(b, {"logo": Asset(id="logo", name="wordmark", kind="logo", png=str(wordmark))})
    x, y, w, h = logo.rect
    assert abs(w - 0.6) < 1e-6 and abs(h - 0.2) < 0.01 and abs(y - 0.3) < 0.01  # centred, 3:1


def test_the_judge_can_recolour_text_and_a_pill_even_when_copy_is_locked():
    b = brief()
    b.placements.append(Placement(kind="shape", role="cta_pill", rect=[0.5, 0.65, 0.3, 0.08], style={"fill": "#89E219"}))
    notes = refine.apply_recolors(b, [
        {"role": "headline", "color": "#FFFFFF", "why": "dark ink on a dark sky"},
        {"role": "cta_pill", "fill": "#58CC02"},
    ])
    assert next(p for p in b.placements if p.role == "headline").style["color"] == "#FFFFFF"
    assert next(p for p in b.placements if p.role == "cta_pill").style["fill"] == "#58CC02"
    assert len(notes) == 2


def test_a_recolour_needs_a_real_hex_and_a_known_role():
    b = brief()
    notes = refine.apply_recolors(b, [{"role": "headline", "color": "red"}, {"role": "ghost", "color": "#FFFFFF"},
                                      {"role": "art", "color": "#FFFFFF"}])
    assert notes == [] and "color" not in (b.placements[0].style or {})


def test_a_round_that_only_recolours_is_applied(tmp_path, monkeypatch):
    b, notes, renders = run(tmp_path, monkeypatch, [
        '{"ok": false, "issues": ["headline unreadable"], "fixes": [], "recolor": [{"role": "headline", "color": "#FFFFFF"}]}',
        '{"ok": true}',
    ])
    assert len(renders) == 2 and b.placements[0].style["color"] == "#FFFFFF"


def test_copy_far_apart_is_reviewed_as_separate_blocks():
    b = Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Jan vs Feb"), placements=[
        Placement(kind="text", role="headline", rect=[0.1, 0.06, 0.8, 0.1], content="Jan vs Feb"),
        Placement(kind="text", role="sub", rect=[0.1, 0.17, 0.8, 0.05], content="The arc"),
        Placement(kind="text", role="body", rect=[0.1, 0.65, 0.4, 0.15], content="Jan 1: 30 minutes"),
        Placement(kind="shape", role="cta_pill", rect=[0.1, 0.85, 0.4, 0.08], style={"fill": "#58CC02"}),
        Placement(kind="text", role="cta", rect=[0.13, 0.86, 0.3, 0.05], content="Start"),
        Placement(kind="image", role="art", asset_id="owl", rect=[0.6, 0.3, 0.2, 0.2]),
    ])
    units = refine.review_units(b.placements)
    assert {"copy", "copy2"} <= set(units)
    refine.apply_fixes(b, [{"id": "copy2", "x": 0.55, "y": 0.6}], "bg")
    body = next(p for p in b.placements if p.role == "body")
    head = next(p for p in b.placements if p.role == "headline")
    assert [round(v, 3) for v in body.rect[:2]] == [0.55, 0.6] and head.rect[:2] == [0.1, 0.06]


def test_fixes_are_applied_even_when_the_judge_also_says_ok(tmp_path, monkeypatch):
    b, notes, renders = run(tmp_path, monkeypatch, [
        '{"ok": true, "issues": ["trophy on the headline"], "fixes": [{"id": "art1", "x": 0.3, "y": 0.2}]}',
        '{"ok": true, "issues": []}',
    ])
    assert by_asset(b, "trophy").rect[:2] == [0.3, 0.2] and len(renders) == 2


def test_the_judge_can_switch_the_logo_to_another_colourway():
    from app.models import Asset

    green = Asset(id="logo_green", name="logo", kind="logo", png="g.png", cls="element", colorway="green", colorway_group="logo")
    white = Asset(id="logo_white", name="logo", kind="logo", png="w.png", cls="element", colorway="white", colorway_group="logo")
    b = brief()
    b.placements[3].asset_id = "logo_white"
    notes = refine.apply_recolors(b, [{"role": "logo", "colorway": "green", "why": "white on light"}], [green, white])
    assert b.placements[3].asset_id == "logo_green" and notes
    assert refine.apply_recolors(b, [{"role": "logo", "colorway": "purple"}], [green, white]) == []
