"""The painter's reference carries the brand art and logo only (no glyphs, no
text holders, no haze or shadow blobs); copy zones are told in the prompt as
plain tone lines. A backend with no reference paints from the prompt alone."""
from io import BytesIO

import pytest
from PIL import Image

from app import config, llm, store
from app.compose import bgfirst, fill
from app.models import Asset, Brief, CopyBlock, Placement

BANNED = ("glow", "haze", "soft shadow", "spot of light")


def png(path, colour, size=(64, 64)):
    Image.new("RGBA", size, colour).save(path)
    return str(path)


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    cat = [Asset(id="flame", name="streak flame", kind="charm", png=png(tmp_path / "f.png", (255, 120, 0, 255)),
                 colors=["#FF7800"]),
           Asset(id="logo", name="wordmark", kind="logo", png=png(tmp_path / "l.png", (0, 200, 0, 255), (64, 32)),
                 colors=["#00C800"])]
    monkeypatch.setattr(store, "load_catalog", lambda b: cat)
    monkeypatch.setattr(store, "get_asset", lambda b, aid: next((a for a in cat if a.id == aid), None))
    monkeypatch.setattr(store, "load_grammar", lambda b: None)
    return cat


def brief():
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Keep going"),
                 bg_story="a quiet park at dawn", placements=[
                     Placement(kind="text", role="headline", rect=[0.06, 0.06, 0.5, 0.14], content="Keep going",
                               style={"color": "#FFFFFF"}),
                     Placement(kind="shape", role="cta_pill", rect=[0.06, 0.8, 0.4, 0.08],
                               style={"fill": "#FF4B4B", "shape": "pill"}),
                     Placement(kind="text", role="cta", rect=[0.1, 0.82, 0.3, 0.04], content="Start now",
                               style={"color": "#FFFFFF"}),
                     Placement(kind="shape", role="sun_disc", rect=[0.7, 0.06, 0.2, 0.2],
                               style={"fill": "#123456", "shape": "circle"}),
                     Placement(kind="image", role="hero", rect=[0.6, 0.45, 0.3, 0.3], asset_id="flame"),
                     Placement(kind="image", role="logo", rect=[0.6, 0.88, 0.25, 0.06], asset_id="logo"),
                 ])


def px(im, fx, fy):
    W, H = im.size
    return im.getpixel((int(fx * W), int(fy * H)))


def test_a_shape_that_carries_copy_is_a_text_holder():
    b = brief()
    pill, disc = b.placements[1], b.placements[3]
    assert fill.holds_text(pill, b.placements)
    assert not fill.holds_text(disc, b.placements)


def test_the_art_reference_shows_art_logo_and_free_shapes_on_white_and_no_glyphs(tmp_path, catalog):
    out = fill.art_reference(brief(), tmp_path / "ref.png", brand_id="duo")
    im = Image.open(out).convert("RGB")
    assert px(im, 0.75, 0.6) == (255, 120, 0)  # the hero art, in its own colours
    assert px(im, 0.725, 0.91)[1] > 150 and px(im, 0.725, 0.91)[0] < 60  # the logo
    assert px(im, 0.8, 0.16) == (0x12, 0x34, 0x56)  # a free shape (not a text holder)
    assert px(im, 0.25, 0.84) == (255, 255, 255)  # the cta pill holds text: not drawn
    head = im.crop((0, 0, int(0.56 * im.width), int(0.2 * im.height)))
    assert head.getcolors() == [(head.width * head.height, (255, 255, 255))]  # no glyphs, no haze
    assert px(im, 0.02, 0.5) == (255, 255, 255)  # plain white canvas elsewhere


def test_the_art_reference_goes_to_the_painter_with_tone_lines_for_copy(tmp_path, catalog, monkeypatch):
    monkeypatch.setattr(config, "IMAGE_BACKEND", "fal")  # a backend whose layout-first guide is the art one
    monkeypatch.delenv("FILL_REFERENCE", raising=False)
    seen = {}

    def edit_image(prompt, src, size="1024x1024", **kw):
        seen["prompt"], seen["ref"] = prompt, Image.open(src).convert("RGB")
        buf = BytesIO()
        Image.new("RGB", (1024, 1024), "white").save(buf, format="PNG")
        return buf.getvalue()

    monkeypatch.setattr(llm, "edit_image", edit_image)
    _, prompt, ref = fill.fill_background(brief(), tmp_path / "v1_bg.png", brand_id="duo", workdir=tmp_path)
    assert ref.endswith("v1_bg_guide.png")
    assert px(seen["ref"], 0.75, 0.6) == (255, 120, 0)
    assert "At the top left: light copy sits there: keep it deep, even and uncluttered" in prompt
    for word in BANNED:
        assert word not in prompt.lower(), word


def test_no_reference_backends_paint_layout_first_from_the_prompt_alone(tmp_path, catalog, monkeypatch):
    monkeypatch.delenv("FILL_REFERENCE", raising=False)
    monkeypatch.setattr(config, "IMAGE_BACKEND", "cloudflare")
    seen = {}

    def generate_image(prompt, ref_paths=None, size="1024x1024", **kw):
        seen["prompt"], seen["refs"] = prompt, ref_paths
        buf = BytesIO()
        Image.new("RGB", (1024, 1024), "white").save(buf, format="PNG")
        return buf.getvalue()

    monkeypatch.setattr(llm, "generate_image", generate_image)
    monkeypatch.setattr(llm, "edit_image", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no reference")))
    _, prompt, ref = fill.fill_background(brief(), tmp_path / "v1_bg.png", brand_id="duo", workdir=tmp_path)
    assert ref == "" and not seen["refs"]
    assert "light copy sits there" in prompt and "attached" not in prompt.lower()
    for word in BANNED:
        assert word not in prompt.lower(), word


def test_the_scene_prompt_asks_for_the_copy_zone_in_the_tone_the_ink_needs():
    b = brief()
    b.copy_zone = "top"
    p = bgfirst.scene_prompt(b)
    assert "deep, dark" in p and "light copy" in p
    for q in b.placements:
        if q.kind == "text":
            q.style = {"color": "#111111"}
    p = bgfirst.scene_prompt(b)
    assert "light, even" in p and "dark copy" in p
    for word in BANNED:
        assert word not in p.lower(), word


def test_no_haze_or_field_map_is_left_in_the_fill_module():
    for name in ("_copy_haze", "field_map", "fieldmap_prompt", "FIELDMAP_BASE"):
        assert not hasattr(fill, name), name
