"""Readability is enforced on the painted background, in code, deterministically:
text gets a feathered tone vignette (or a new ink), art that melts into the paint
gets a sibling colourway or a thin sticker outline."""
import numpy as np
from PIL import Image, ImageDraw

from app.compose import backing, readable
from app.models import Asset, Brief, CopyBlock, Placement, SlotFill


def _bg(tmp_path, rgb, size=(400, 400)):
    arr = np.zeros((size[1], size[0], 3), dtype=np.uint8)
    arr[:] = rgb
    p = tmp_path / "bg.png"
    Image.fromarray(arr).save(p)
    return str(p)


def _pixels(path):
    return np.asarray(Image.open(path).convert("RGB")).copy()


def _brief(placements, ratio="1:1"):
    return Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), ratio=ratio, placements=placements)


def _disc_png(tmp_path, name, rgb, size=100):
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([5, 5, size - 6, size - 6], fill=tuple(rgb) + (255,))
    p = tmp_path / f"{name}.png"
    im.save(p)
    return str(p)


def test_flat_light_paint_is_never_darkened_into_a_patch_the_ink_changes(tmp_path):
    """White copy on a flat pale wall: darkening the wall enough to read shows
    as a grey smudge, so the paint stays and the ink changes instead."""
    path = _bg(tmp_path, (225, 228, 232))
    before = _pixels(path)
    t = Placement(kind="text", role="body", rect=[0.3, 0.45, 0.4, 0.05], content="Read me", style={"color": "#FFFFFF"})
    b = _brief([t])
    notes = readable.enforce_readability(path, b, [], ["#FFFFFF"])
    assert (_pixels(path) == before).all()
    assert t.style["color"] == "#000000"
    assert backing.text_contrasts(path, b.placements)[0] >= 4.5
    assert notes and "body" in notes[0]


def test_a_near_miss_is_closed_with_an_invisible_tone_and_keeps_the_ink(tmp_path):
    path = _bg(tmp_path, (150, 150, 150))  # white headline just under 3:1
    t = Placement(kind="text", role="headline", rect=[0.1, 0.4, 0.8, 0.12], content="Big", style={"color": "#FFFFFF"})
    b = _brief([t])
    readable.enforce_readability(path, b, [], [])
    assert t.style["color"] == "#FFFFFF"
    c = backing.text_contrasts(path, b.placements)[0]
    assert 3.0 <= c < 3.3  # the least tone that reaches the large-text target
    darkest = int(_pixels(path)[:, :, 0].min())
    assert darkest >= 150 * (1 - readable.FLAT_TONE) - 1  # never deeper than the flat-paint cap


def test_the_tone_is_feathered_never_a_hard_box(tmp_path):
    path = _bg(tmp_path, (150, 150, 150))
    t = Placement(kind="text", role="headline", rect=[0.1, 0.4, 0.8, 0.12], content="Big", style={"color": "#FFFFFF"})
    readable.enforce_readability(path, _brief([t]), [], [])
    col = _pixels(path)[:, 200, 0].astype(int)  # a column through the text
    assert np.abs(np.diff(col)).max() <= 3  # a soft gradient, not a pasted rectangle


def test_textured_paint_allows_more_tone_than_flat_paint(tmp_path):
    rng = np.random.default_rng(5)
    flat = np.full((100, 100, 3), 150, dtype=np.float32)
    textured = np.clip(flat + rng.normal(0, 40, flat.shape), 0, 255)
    assert readable.tone_cap(textured) > readable.tone_cap(flat)
    assert abs(readable.tone_cap(flat) - readable.FLAT_TONE) < 1e-6
    assert readable.tone_cap(textured) <= readable.TONE_CAP


def test_already_readable_changes_nothing(tmp_path):
    path = _bg(tmp_path, (240, 240, 240))
    before = _pixels(path)
    t = Placement(kind="text", role="body", rect=[0.3, 0.45, 0.4, 0.05], content="Fine", style={"color": "#111111"})
    assert readable.enforce_readability(path, _brief([t]), [], []) == []
    assert (_pixels(path) == before).all()
    assert t.style["color"] == "#111111"


def test_when_the_vignette_cap_is_not_enough_the_ink_is_recoloured(tmp_path, monkeypatch):
    monkeypatch.setattr(readable, "TONE_CAP", 0.02)
    path = _bg(tmp_path, (225, 228, 232))
    t = Placement(kind="text", role="body", rect=[0.3, 0.45, 0.4, 0.05], content="Read me", style={"color": "#FFFFFF"})
    b = _brief([t])
    notes = readable.enforce_readability(path, b, [], ["#FFFFFF", "#0A2540"])
    assert t.style["color"] == "#0A2540"
    assert backing.text_contrasts(path, b.placements)[0] >= 4.5
    assert any("ink" in n for n in notes)


def test_text_on_a_solid_card_fixes_only_the_ink(tmp_path):
    path = _bg(tmp_path, (225, 228, 232))
    before = _pixels(path)
    card = Placement(kind="shape", role="card", rect=[0.2, 0.4, 0.6, 0.2], style={"shape": "rect", "fill": "#F5F5F5"})
    t = Placement(kind="text", role="body", rect=[0.3, 0.45, 0.4, 0.05], content="On card", style={"color": "#FFFFFF"})
    b = _brief([card, t])
    notes = readable.enforce_readability(path, b, [], ["#FFFFFF"])
    assert (_pixels(path) == before).all()
    assert t.style["color"] != "#FFFFFF" and notes
    assert backing.text_contrasts(path, b.placements)[1] >= 4.5


def test_green_art_on_green_paint_takes_a_sibling_colourway(tmp_path):
    path = _bg(tmp_path, (60, 170, 30))
    green = Asset(id="leaf_g", name="leaf", kind="illustration", png=_disc_png(tmp_path, "g", (64, 168, 34)),
                  colors=["#40A822"], colorway="green", colorway_group="leaf")
    white = Asset(id="leaf_w", name="leaf", kind="illustration", png=_disc_png(tmp_path, "w", (245, 245, 245)),
                  colors=["#F5F5F5"], colorway="white", colorway_group="leaf")
    p = Placement(kind="image", role="hero", rect=[0.3, 0.3, 0.4, 0.4], asset_id="leaf_g")
    b = _brief([p])
    b.slots = [SlotFill(role="hero", asset_id="leaf_g")]
    notes = readable.enforce_readability(path, b, [green, white], [])
    assert p.asset_id == "leaf_w" and b.slots[0].asset_id == "leaf_w"
    assert "outline" not in p.style
    assert notes


def test_green_art_without_siblings_gets_a_thin_sticker_outline(tmp_path):
    path = _bg(tmp_path, (60, 170, 30))
    green = Asset(id="leaf_g", name="leaf", kind="illustration", png=_disc_png(tmp_path, "g", (64, 168, 34)), colors=["#40A822"])
    p = Placement(kind="image", role="hero", rect=[0.3, 0.3, 0.4, 0.4], asset_id="leaf_g")
    notes = readable.enforce_readability(path, _brief([p]), [green], [])
    out = p.style["outline"]
    assert out["color"] in ("#000000", "#FFFFFF") and 1 <= out["width"] <= 16
    assert notes
    # idempotent: a second pass adds nothing
    assert readable.enforce_readability(path, _brief([p]), [green], []) == []


def test_art_that_already_separates_is_left_alone(tmp_path):
    path = _bg(tmp_path, (20, 30, 120))
    orange = Asset(id="o", name="o", kind="illustration", png=_disc_png(tmp_path, "o", (250, 140, 20)), colors=["#FA8C14"])
    p = Placement(kind="image", role="hero", rect=[0.3, 0.3, 0.4, 0.4], asset_id="o")
    assert readable.enforce_readability(path, _brief([p]), [orange], []) == []
    assert "outline" not in p.style and p.asset_id == "o"


def test_logo_colourway_is_still_fitted_and_idempotent(tmp_path):
    path = _bg(tmp_path, (60, 170, 30))
    green = Asset(id="logo_g", name="logo", kind="logo", png=_disc_png(tmp_path, "lg", (48, 192, 0)), colors=["#30C000"],
                  colorway="green", colorway_group="logo")
    white = Asset(id="logo_w", name="logo", kind="logo", png=_disc_png(tmp_path, "lw", (240, 240, 240)), colors=["#F0F0F0"],
                  colorway="white", colorway_group="logo")
    p = Placement(kind="image", role="logo", rect=[0.05, 0.85, 0.3, 0.08], asset_id="logo_g")
    b = _brief([p])
    assert readable.enforce_readability(path, b, [green, white], [])
    assert p.asset_id == "logo_w"
    assert readable.enforce_readability(path, b, [green, white], []) == []


def test_delta_e_of_identical_colours_is_zero_and_black_white_is_large():
    lab = readable.rgb_to_lab(np.array([[0, 0, 0], [255, 255, 255], [255, 255, 255]], dtype=np.float32))
    assert abs(lab[1, 0] - 100) < 0.5 and abs(lab[0, 0]) < 0.5
    assert np.linalg.norm(lab[1] - lab[2]) == 0


DUO_GREEN = "#58CC02"


def test_brand_ink_on_its_own_brand_pill_is_kept(tmp_path):
    """Green CTA on a white pill is the brand's own pairing: it stays green
    instead of turning black (2:1 on a flat backing reads for short bold copy)."""
    path = _bg(tmp_path, (40, 40, 40))
    pill = Placement(kind="shape", role="cta_pill", rect=[0.3, 0.8, 0.4, 0.08], style={"shape": "pill", "fill": "#FFFFFF"})
    t = Placement(kind="text", role="cta", rect=[0.33, 0.81, 0.34, 0.05], content="Start", style={"color": DUO_GREEN})
    b = _brief([pill, t])
    readable.enforce_readability(path, b, [], [DUO_GREEN, "#1CB0F6"])
    assert t.style["color"] == DUO_GREEN


def test_small_body_copy_on_a_brand_pill_still_needs_full_contrast(tmp_path):
    path = _bg(tmp_path, (40, 40, 40))
    card = Placement(kind="shape", role="card", rect=[0.2, 0.4, 0.6, 0.2], style={"shape": "rect", "fill": "#FFFFFF"})
    t = Placement(kind="text", role="body", rect=[0.3, 0.45, 0.4, 0.03], content="Fine print", style={"color": DUO_GREEN})
    b = _brief([card, t])
    readable.enforce_readability(path, b, [], [DUO_GREEN])
    assert t.style["color"] != DUO_GREEN


def test_a_replacement_ink_prefers_white_over_black_when_both_read(tmp_path, monkeypatch):
    monkeypatch.setattr(readable, "TONE_CAP", 0.02)  # toning cannot rescue the brand ink
    path = _bg(tmp_path, (137, 137, 137))  # white ~3.5:1, black ~6:1: both pass 3:1
    t = Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.8, 0.12], content="Big", style={"color": DUO_GREEN})
    b = _brief([t])
    readable.enforce_readability(path, b, [], [DUO_GREEN])
    assert t.style["color"] == "#FFFFFF"


def test_a_brand_colour_that_reads_beats_white_and_black(tmp_path, monkeypatch):
    monkeypatch.setattr(readable, "TONE_CAP", 0.02)
    path = _bg(tmp_path, (245, 245, 245))
    t = Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.8, 0.12], content="Big", style={"color": DUO_GREEN})
    b = _brief([t])
    readable.enforce_readability(path, b, [], [DUO_GREEN, "#1453A8"])
    assert t.style["color"] == "#1453A8"


def test_white_cta_on_the_brand_green_pill_is_kept(tmp_path):
    path = _bg(tmp_path, (40, 40, 40))
    pill = Placement(kind="shape", role="cta_pill", rect=[0.3, 0.8, 0.4, 0.08], style={"shape": "pill", "fill": DUO_GREEN})
    t = Placement(kind="text", role="cta", rect=[0.33, 0.81, 0.34, 0.05], content="Try", style={"color": "#FFFFFF"})
    b = _brief([pill, t])
    readable.enforce_readability(path, b, [], [DUO_GREEN])
    assert t.style["color"] == "#FFFFFF"


def test_two_neutrals_are_not_a_brand_pair(tmp_path):
    path = _bg(tmp_path, (40, 40, 40))
    pill = Placement(kind="shape", role="cta_pill", rect=[0.3, 0.8, 0.4, 0.08], style={"shape": "pill", "fill": "#DDDDDD"})
    t = Placement(kind="text", role="cta", rect=[0.33, 0.81, 0.34, 0.05], content="Try", style={"color": "#FFFFFF"})
    b = _brief([pill, t])
    readable.enforce_readability(path, b, [], [DUO_GREEN])
    assert t.style["color"] != "#FFFFFF"


def test_light_ink_on_a_dark_see_through_card_is_left_alone(tmp_path):
    # "#1a120bdd" (with alpha) was read as mid grey, so cream ink was swapped
    # for the card's own dark brown and the copy vanished
    path = _bg(tmp_path, (90, 60, 30))
    card = Placement(kind="shape", role="card", rect=[0.1, 0.6, 0.8, 0.3], style={"shape": "rect", "fill": "#1a120bdd"})
    t = Placement(kind="text", role="body", rect=[0.15, 0.7, 0.7, 0.1], content="Christmas Eve: 8am", style={"color": "#f4ede2"})
    readable.enforce_readability(path, _brief([card, t]), [], ["#1a120b", "#f4ede2"])
    assert t.style["color"] == "#f4ede2"
