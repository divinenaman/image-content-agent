"""Display typography: type presets and the text treatments the renderer draws."""
import json

import pytest
from PIL import Image

from app.brief import typesets
from app.brief.placements import sanitize_placements
from app.layout import typeset
from app.layout.typeset import clean_treatments, layout_runs
from app.models import Asset, CopyBlock, Grammar

FONT = typeset.font_path_resolver(None)  # the default face: tests need no network


def runs(content, style, w=600, h=300):
    return layout_runs(content, style, w, h, FONT)


def ink(im: Image.Image) -> int:
    return sum(1 for a in im.getchannel("A").getdata() if a > 40)


# ── presets ────────────────────────────────────────────────────────────────
def test_every_preset_is_offered_and_brand_is_the_default():
    ids = [o["id"] for o in typesets.options()]
    assert ids[0] == "brand" and "poster_condensed" in ids
    assert typesets.valid("nope") == "brand"


def test_the_brand_preset_uses_the_brand_kit_fonts():
    g = Grammar(brand="Duo", typography={"headline_font": "Feather Bold", "body_font": "Nunito"})
    system = typesets.type_system("brand", g)
    assert system["display"]["font"] == "Feather Bold" and system["text"]["font"] == "Nunito"
    assert "stack" in system["style_keys"]


def test_a_display_preset_gives_its_fonts_and_how_to_use_them():
    system = typesets.type_system("script_pop", Grammar(brand="Duo"))
    assert system["display"]["font"] == "Archivo Black" and system["accent"]["font"] == "Yellowtail"
    assert "script" in system["use"]


def test_the_planner_gets_the_type_system(monkeypatch):
    from app import llm, store
    from app.brief import fastplan

    flame = Asset(id="flame", name="flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    monkeypatch.setattr(fastplan, "ideate", lambda *a, **k: [])
    seen = []
    design = {"copy": {"headline": "Go"}, "placements": [{"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.2], "content": "Go"}]}
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: seen.append(json.loads(u)) or json.dumps(design))
    fastplan.plan_cohorts_llm("duo", "flyer", Grammar(brand="Duo"), n=1, typeset="poster_condensed")
    assert seen[0]["type_system"]["display"]["font"] == "Anton"


# ── treatments ─────────────────────────────────────────────────────────────
def test_case_is_applied_when_drawn_not_to_the_content():
    assert " ".join(r.text for r in runs("summer time", {"case": "upper"})) == "SUMMER TIME"


def test_tracking_spreads_the_letters():
    tight = runs("SPREAD", {"size": 40})[0]
    wide = runs("SPREAD", {"size": 40, "tracking": 0.2})[0]
    assert wide.size == tight.size and wide.w > tight.w + 30


def test_a_stack_sets_each_line_at_its_own_scale_without_wrapping():
    style = {"stack": [{"text": "Choose", "scale": 0.5}, {"text": "THE RIGHT"}, {"text": "Cider", "scale": 1.6, "color": "#FFFFFF"}]}
    rs = runs("Choose the right cider", style)
    assert [r.text for r in rs] == ["Choose", "THE RIGHT", "Cider"]
    assert rs[2].size > rs[1].size > rs[0].size
    assert rs[2].color == "#FFFFFF"
    assert all(r.w <= 600 + 1 for r in rs) and rs[-1].y + rs[-1].size <= 300 * 1.05


def test_text_fits_its_box():
    rs = runs("a long line of words that has to wrap inside the box", {"tracking": 0.1}, w=300, h=200)
    assert len(rs) > 1 and all(r.w <= 301 for r in rs)
    assert rs[-1].y + rs[-1].size <= 200 * 1.05


def test_outline_only_text_draws_only_its_outline():
    im_fill, im_line = (Image.new("RGBA", (600, 300), (0, 0, 0, 0)) for _ in range(2))
    typeset.draw_runs(im_fill, runs("O", {"size": 200, "color": "#000000"}), (0, 0, 600, 300))
    typeset.draw_runs(im_line, runs("O", {"size": 200, "color": "none", "stroke": "#000000", "strokeWidth": 0.03}), (0, 0, 600, 300))
    assert 0 < ink(im_line) < ink(im_fill)


def test_a_highlight_bar_sits_behind_the_line():
    im = Image.new("RGBA", (600, 300), (0, 0, 0, 0))
    typeset.draw_runs(im, runs("label", {"size": 40, "color": "#FFFFFF", "highlight": "#FF0000"}), (0, 0, 600, 300))
    reds = sum(1 for px in im.getdata() if px[0] > 200 and px[1] < 60 and px[3] > 200)
    assert reds > 2000


def test_tilted_text_is_drawn_tilted():
    flat, tilt = (Image.new("RGBA", (600, 300), (0, 0, 0, 0)) for _ in range(2))
    typeset.draw_runs(flat, runs("TILT", {"size": 80}), (100, 50, 400, 200))
    typeset.draw_runs(tilt, runs("TILT", {"size": 80}), (100, 50, 400, 200), rotation=10)
    assert flat.getbbox()[3] - flat.getbbox()[1] < tilt.getbbox()[3] - tilt.getbbox()[1]


# ── the planner's styles are untrusted ─────────────────────────────────────
@pytest.mark.parametrize("style,gone", [
    ({"case": "shout"}, "case"),
    ({"tracking": "wide"}, "tracking"),
    ({"stroke": "red"}, "stroke"),
    ({"highlight": "#12"}, "highlight"),
    ({"stack": [{"text": "something else"}]}, "stack"),
])
def test_bad_treatments_are_dropped(style, gone):
    assert gone not in clean_treatments(style, "Go now")


def test_treatments_are_clamped_and_a_matching_stack_is_kept():
    out = clean_treatments({"rotation": 40, "tracking": 2, "stack": [{"text": "Go", "scale": 9}, {"text": "NOW"}]}, "Go now")
    assert out["rotation"] == 12 and out["tracking"] == 0.3
    assert out["stack"][0]["scale"] == 3.0 and out["stack"][1] == {"text": "NOW"}


def test_outline_only_needs_an_outline():
    assert "color" not in clean_treatments({"color": "none"}, "Go")


def test_tilted_display_type_survives_the_sanitizer():
    raw = [{"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.3], "content": "Go",
            "style": {"rotation": -6, "case": "upper"}}]
    [p], _ = sanitize_placements(raw, CopyBlock(headline="Go"), [])
    assert p.style["rotation"] == -6 and p.style["case"] == "upper"


# ── the editor gets the same runs ──────────────────────────────────────────
def test_the_manifest_carries_the_runs(tmp_path):
    from app.fidelity.manifest import _font_style
    from app.models import Placement

    p = Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.8, 0.3], content="Go now",
                  style={"case": "upper", "tracking": 0.05, "rotation": -4})
    st = _font_style(p, 1000, 1000)
    assert [r["text"] for r in st["runs"]] == ["GO NOW"] and st["rotation"] == -4
    assert st["runs"][0]["tracking"] > 0


# ── styled labels follow the role size like plain ones ─────────────────────
def test_styled_labels_share_their_role_size_and_never_outgrow_it():
    from app.layout import system
    from app.models import Brief, CopyBlock, Placement

    def label(y, text):
        return Placement(kind="text", role="stat_label", rect=[0.1, y, 0.6, 0.02], content=text,
                         style={"case": "upper", "tracking": 0.05, "color": "#333333"})
    labels = [label(0.30, "Daily practice average"), label(0.45, "Quick catch-up after a missed day")]
    brief = Brief(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="h"), placements=labels)
    out = system.apply(brief, "").placements
    sizes = {p.style["size"] for p in out if p.role == "stat_label"}
    assert len(sizes) == 1
    for p in out:
        rs = typeset.layout_runs(p.content, p.style, p.rect[2] * 1024, p.rect[3] * 1280, FONT)
        assert all(r.size <= p.style["size"] for r in rs)


@pytest.mark.parametrize("text,want", [
    ("practice real conversations with an AI partner", "Practice Real Conversations With An AI Partner"),
    ("new on iOS and macOS", "New On iOS And macOS"),
    ("don't miss it", "Don't Miss It"),
    ("NEW: 24/7 help", "NEW: 24/7 Help"),
])
def test_title_case_keeps_acronyms_and_inner_capitals(text, want):
    assert typeset._cased(text, "title") == want
