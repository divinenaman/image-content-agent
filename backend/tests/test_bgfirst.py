"""Background-first trajectory: a strategy-led scene is painted first (leaving
open space for the copy), then the layout is set on the calm areas of it."""
import json

import numpy as np
from PIL import Image

from app import llm, store
from app.brief import fastplan
from app.compose import bgfirst
from app.layout import onbg, system
from app.models import Asset, Brief, CopyBlock, Grammar, Placement


def T(role, rect, content, **st):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": "#FFFFFF", **st})


def busy_left(tmp_path, ratio=(1024, 1280)):
    W, H = ratio
    rng = np.random.default_rng(0)
    arr = np.full((H, W, 3), 40, dtype=np.uint8)
    arr[:, : W // 2] = rng.integers(0, 256, (H, W // 2, 3))  # busy scene on the left
    p = tmp_path / "bg.png"
    Image.fromarray(arr).save(p)
    return str(p)


def test_the_copy_block_moves_onto_the_calm_side_of_the_painting(tmp_path):
    b = Brief(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="h"), copy_zone="left", placements=[
        T("headline", [0.06, 0.1, 0.4, 0.12], "Keep your streak"),
        T("sub", [0.06, 0.24, 0.4, 0.05], "All August long"),
        Placement(kind="shape", role="cta_pill", rect=[0.06, 0.32, 0.3, 0.06], style={"fill": "#58CC02", "shape": "pill"}),
        T("cta", [0.08, 0.33, 0.26, 0.04], "Start"),
    ])
    out = onbg.place(busy_left(tmp_path), b)
    for p in out:
        assert p.rect[0] >= 0.48, (p.role, p.rect)  # all of the copy block is on the calm right half
    head, sub = out[0], out[1]
    rhythm = system.GAP * system.GAP_AFTER["headline"]  # the copy is one column: the rhythm gap
    assert abs((sub.rect[1] - head.rect[1]) - (head.rect[3] + rhythm)) < 1e-6  # the block moves as one


def test_art_goes_to_a_calm_spot_away_from_the_copy(tmp_path):
    b = Brief(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="h"), placements=[
        T("headline", [0.55, 0.1, 0.4, 0.12], "Hi"),
        Placement(kind="image", role="hero", rect=[0.1, 0.1, 0.3, 0.3], asset_id="flame"),
    ])
    out = onbg.place(busy_left(tmp_path), b)
    hero = next(p for p in out if p.role == "hero")
    head = next(p for p in out if p.role == "headline")
    assert hero.rect[0] >= 0.48  # off the busy side
    hx, hy, hw, hh = head.rect
    x, y, w, h = hero.rect
    assert x >= hx + hw or x + w <= hx or y >= hy + hh or y + h <= hy  # not on the copy


def test_the_scene_prompt_reserves_the_copy_zone_and_names_the_trend():
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), copy_zone="top",
              bg_story="a cosy living room at night", trend="claymation 3D")
    p = bgfirst.scene_prompt(b, Grammar(art_style="flat vector"))
    assert "a cosy living room at night" in p and "claymation 3D" in p
    assert "top" in p and "empty" in p.lower()


DESIGN = {
    "name": "Streak hero", "insight": "people panic about breaking streaks on holidays",
    "hook": "your streak survives Christmas", "trend": "claymation 3D", "focal": "a clay flame",
    "copy_zone": "top",
    "copy": {"headline": "Streaks don't take holidays", "sub": "", "body": [], "cta": "Practice now"},
    "placements": [{"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.15], "content": "Streaks don't take holidays"}],
    "bg_story": "a cosy room", "bg_fields": [],
}


def test_concepts_carry_their_strategy_and_alternate_trajectories(monkeypatch):
    flame = Asset(id="flame", name="flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: json.dumps(DESIGN))
    out = fastplan.plan_cohorts_llm("duo", "Christmas post", Grammar(brand="Duo"), n=2, trajectories=["layout", "bg"])
    assert [c.trajectory for c in out] == ["layout", "bg"]
    assert out[0].insight.startswith("people panic") and out[0].trend == "claymation 3D" and out[0].copy_zone == "top"


def test_wins_are_tallied_per_trajectory():
    from app import flow, store

    store.create_brand("duo", "Duo")
    flow.record_trajectory_result("duo", ["layout", "bg"], "bg")
    stats = flow.record_trajectory_result("duo", ["layout", "bg", "layout"], "layout")
    assert stats == {"layout": {"runs": 2, "wins": 1}, "bg": {"runs": 2, "wins": 1}}


def test_a_planned_backdrop_card_is_dropped_and_an_art_card_travels_with_its_art(tmp_path):
    band = Placement(kind="shape", role="colour_block", rect=[0.06, 0.06, 0.4, 0.3], style={"fill": "#58CC02"})
    holder = Placement(kind="shape", role="icon_card", rect=[0.1, 0.5, 0.2, 0.2], style={"fill": "#FFFFFF"})
    icon = Placement(kind="image", role="icon", rect=[0.12, 0.52, 0.16, 0.16], asset_id="book")
    b = Brief(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="h"),
              placements=[band, holder, icon, T("headline", [0.55, 0.1, 0.4, 0.1], "Hi")])
    out = onbg.place(busy_left(tmp_path), b)
    roles = [p.role for p in out]
    assert "colour_block" not in roles
    h = next(p for p in out if p.role == "icon_card")
    i = next(p for p in out if p.role == "icon")
    assert abs((i.rect[0] - h.rect[0]) - 0.02) < 1e-6 and abs((i.rect[1] - h.rect[1]) - 0.02) < 1e-6


def test_a_huge_card_around_a_small_icon_is_a_backdrop_and_is_dropped(tmp_path):
    big = Placement(kind="shape", role="hero_card", rect=[0.06, 0.06, 0.5, 0.5], style={"fill": "#58CC02"})
    icon = Placement(kind="image", role="icon", rect=[0.4, 0.08, 0.1, 0.1], asset_id="book")
    b = Brief(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="h"),
              placements=[big, icon, T("headline", [0.6, 0.7, 0.3, 0.1], "Hi")])
    out = onbg.place(busy_left(tmp_path), b)
    assert "hero_card" not in [p.role for p in out] and "icon" in [p.role for p in out]


def test_on_cloudflare_the_scene_prompt_never_names_what_it_must_not_paint(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "IMAGE_BACKEND", "cloudflare")
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), copy_zone="top", bg_story="a quiet harbour at dawn")
    p = bgfirst.scene_prompt(b, Grammar()).lower()
    for word in ("logo", "mascot", "sign", "jersey", "watermark", "letter"):
        assert word not in p, word


def test_the_copy_zone_is_a_part_of_the_scene_when_the_planner_names_it():
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), copy_zone="top",
              bg_story="a lighthouse on a cliff", copy_ground="a wide, clear dusk sky")
    p = bgfirst.scene_prompt(b, Grammar())
    assert "EMPTY area at the top (about 40% of the canvas): a wide, clear dusk sky, plain and even" in p


def test_a_capitalised_ground_reads_as_part_of_the_sentence():
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), copy_zone="top left",
              bg_story="a party hall", copy_ground="The plain grey floor of the hall.")
    p = bgfirst.scene_prompt(b, Grammar())
    assert "at the top left (about 40% of the canvas): the plain grey floor of the hall, plain and even" in p


def test_concepts_carry_the_ground_their_copy_sits_on(monkeypatch):
    flame = Asset(id="flame", name="flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: json.dumps({**DESIGN, "copy_ground": "a plain plaster wall"}))
    out = fastplan.plan_cohorts_llm("duo", "Christmas post", Grammar(brand="Duo"), n=1, trajectories=["bg"])
    assert out[0].copy_ground == "a plain plaster wall"


def test_the_director_is_asked_for_a_named_look_and_the_copy_ground():
    system = fastplan.DESIGN_SYSTEM
    assert '"copy_ground"' in system
    assert "signature details" in system and "never" in system.lower()


def test_on_cloudflare_the_planners_no_text_clauses_are_dropped(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "IMAGE_BACKEND", "cloudflare")
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), copy_zone="top",
              bg_prompt="A lighthouse on a cliff at dusk. Clean aesthetic, soft gradients, no photorealism, no text, "
                        "no letters, no numbers. No text, no letters, no symbols.")
    p = bgfirst.scene_prompt(b, Grammar())
    assert "A lighthouse on a cliff at dusk." in p and "soft gradients" in p
    for word in ("no text", "letters", "numbers", "symbols"):
        assert word not in p.lower(), word


def test_the_planners_ground_is_trusted_over_the_ink_tone():
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), copy_zone="top",
              bg_story="confetti", copy_ground="a pale, clean studio wall",
              placements=[T("headline", [0.1, 0.05, 0.8, 0.15], "Hi")])  # white ink would ask for dark
    p = bgfirst.scene_prompt(b, Grammar())
    assert "a pale, clean studio wall" in p and "dark" not in p.lower()
