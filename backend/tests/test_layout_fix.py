import json

from app import llm
from app.layout import judge
from app.models import Brief, CopyBlock, Placement


def brief(icon_rect):
    return Brief(job_id="j", use_case="x", copy=CopyBlock(headline="40+ languages"), placements=[
        Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.6, 0.15], content="40+ languages", style={"color": "#111111"}),
        Placement(kind="image", role="icon", rect=icon_rect, asset_id="gem"),
    ])


def test_a_piece_over_most_of_a_text_block_is_a_hard_failure():
    assert judge.hard_failures(brief([0.15, 0.1, 0.3, 0.15]))


def test_an_icon_on_the_glyphs_fails_even_when_it_covers_little_of_the_box():
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="t"), placements=[
        Placement(kind="text", role="stat", rect=[0.05, 0.7, 0.28, 0.12], content="100M+", style={"color": "#111111", "weight": 900}),
        Placement(kind="image", role="icon", rect=[0.24, 0.7, 0.08, 0.08], asset_id="gem"),
    ])
    assert any("icon" in f for f in judge.hard_failures(b))


def test_stacked_text_boxes_that_only_touch_do_not_fail():
    # boxes from a real infographic plan: they overlap by 0.02, the glyphs do not
    b = Brief(job_id="j", use_case="x", ratio="4:5",
              copy=CopyBlock(headline="Duolingo by the Numbers", sub="Small habits, global impact"), placements=[
        Placement(kind="text", role="headline", rect=[0.08, 0.03, 0.84, 0.1], content="Duolingo by the Numbers",
                  style={"color": "#111111", "weight": 900}),
        Placement(kind="text", role="sub", rect=[0.15, 0.11, 0.7, 0.06], content="Small habits, global impact",
                  style={"color": "#111111", "weight": 700}),
    ])
    assert judge.hard_failures(b) == []


def test_text_flush_against_its_card_edge_fails():
    card = Placement(kind="shape", role="stat_card", rect=[0.05, 0.4, 0.3, 0.3], style={"fill": "#F7F7F7"})
    flush = Placement(kind="text", role="stat", rect=[0.05, 0.45, 0.25, 0.1], content="5 min", style={"color": "#111111"})
    inset = Placement(kind="text", role="stat", rect=[0.08, 0.45, 0.22, 0.1], content="5 min", style={"color": "#111111"})
    mk = lambda t: Brief(job_id="j", use_case="x", copy=CopyBlock(headline="t"), placements=[card, t])  # noqa: E731
    assert any("padding" in f for f in judge.hard_failures(mk(flush)))
    assert not judge.hard_failures(mk(inset))


def test_a_corner_overlap_is_a_designed_rule_break_not_a_failure():
    assert not judge.hard_failures(brief([0.65, 0.2, 0.2, 0.2]))


def test_fix_collisions_moves_pieces_with_the_reasoning_model(monkeypatch):
    calls = []

    def adjust(system, user, **kw):
        calls.append(json.loads(user))
        return json.dumps({"placements": [
            {"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.6, 0.15], "content": "40+ languages", "style": {"color": "#111111"}},
            {"kind": "image", "role": "icon", "rect": [0.75, 0.1, 0.15, 0.15], "asset_id": "gem"},
        ]})

    monkeypatch.setattr(llm, "chat_text", adjust)
    from app.models import Asset

    fixed, notes = judge.fix_collisions(brief([0.15, 0.1, 0.3, 0.15]), catalog=[Asset(id="gem", name="gem", kind="charm", png="g.png")])
    assert not judge.hard_failures(fixed) and notes
    assert calls[0]["failures"]


def test_a_clean_layout_costs_no_call(monkeypatch):
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: 1 / 0)
    b = brief([0.75, 0.4, 0.15, 0.15])
    fixed, notes = judge.fix_collisions(b, catalog=[])
    assert fixed is b and notes == []


def test_a_stroke_only_ring_through_the_lettering_fails():
    ring = Placement(kind="shape", role="accent_ring", rect=[0.05, 0.05, 0.9, 0.5], style={"shape": "circle", "fill": "none", "stroke": "#FFC800"})
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="t"), placements=[
        ring, Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.8, 0.12], content="Fill your August", style={"color": "#111111"})])
    assert any("accent_ring" in f for f in judge.hard_failures(b))


def test_art_covering_one_whole_letter_of_a_long_headline_fails():
    from app.layout import judge as j
    from app.models import Brief, CopyBlock, Placement

    b = Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="January 1 vs February 1"), placements=[
        Placement(kind="text", role="headline", rect=[0.08, 0.06, 0.84, 0.079], content="January 1 vs February 1",
                  style={"color": "#58CC02", "align": "center", "size": 70, "weight": 800}),
        Placement(kind="image", role="accent", asset_id="book", rect=[0.06, 0.063, 0.12, 0.114]),
    ])
    assert any("accent" in f and "headline" in f for f in j.hard_failures(b))


def test_two_art_pieces_stacked_on_each_other_fail():
    from app.layout import judge as j
    from app.models import Brief, CopyBlock, Placement

    b = Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="h"), placements=[
        Placement(kind="image", role="book", asset_id="book", rect=[0.06, 0.6, 0.12, 0.114]),
        Placement(kind="image", role="flame", asset_id="flame", rect=[0.073, 0.6, 0.094, 0.12]),
    ])
    assert any("book" in f and "flame" in f for f in j.hard_failures(b))
