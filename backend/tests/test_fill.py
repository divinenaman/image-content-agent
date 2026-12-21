"""Background fill: the image model gets the scene, the brand's art style and a
reference that carries the brand art only (no text, no colour zones to copy)."""
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app import config, llm
from app.compose import fill
from app.models import BgField, Brief, CopyBlock, Grammar, Placement


def brief_with_art():
    """brief() plus a free decorative ring low down: something for the art guide to show."""
    b = brief()
    b.placements.append(Placement(kind="shape", role="ring", rect=[0.4, 0.6, 0.2, 0.2],
                                  style={"shape": "circle", "fill": "#FF9600"}))
    return b


def brief():
    return Brief(
        job_id="j", use_case="flyer", ratio="1:1",
        copy=CopyBlock(headline="Keep your streak"),
        placements=[Placement(kind="text", role="headline", rect=[0.1, 0.05, 0.8, 0.2],
                              content="Keep your streak", style={"color": "#FFFFFF"})],
        bg_fields=[BgField(rect=[0, 0, 1, 0.3], intent="feather green band", color="#58CC02")],
        bg_story="a girl on a beanbag doing a lesson on her phone, plants around her",
    )


def test_prompt_carries_the_scene_and_the_brand_art_style():
    g = Grammar(art_style="flat vector, chunky rounded shapes, thick soft outlines")
    p = fill.bg_prompt(brief(), g)
    assert "a girl on a beanbag" in p
    assert "flat vector, chunky rounded shapes" in p


@pytest.fixture
def captured(monkeypatch, tmp_path):
    seen = {}

    def edit_image(prompt, src, size="1024x1024", **kw):
        seen["prompt"], seen["ref"] = prompt, Image.open(src).convert("RGB")
        out = BytesIO()
        Image.new("RGB", (1024, 1024), "white").save(out, format="PNG")
        return out.getvalue()

    monkeypatch.setattr(llm, "edit_image", edit_image)
    monkeypatch.setattr(config, "IMAGE_BACKEND", "openai")
    monkeypatch.delenv("FILL_REFERENCE", raising=False)
    return seen


def test_the_reference_never_carries_text_or_colour_zone_blocks(captured, tmp_path, monkeypatch):
    monkeypatch.setenv("FILL_REFERENCE", "art")  # the art guide, whatever the backend's default
    fill.fill_background(brief_with_art(), tmp_path / "bg.png", workdir=tmp_path)
    band = captured["ref"].crop((0, 0, 1024, int(0.3 * 1024) - 2))
    assert band.getcolors() == [(band.width * band.height, (255, 255, 255))]  # blank white: no text, field or haze


def test_the_painter_sees_the_placed_artwork_and_logo_but_never_text(captured, tmp_path, monkeypatch):
    monkeypatch.setenv("FILL_REFERENCE", "art")  # the art guide, whatever the backend's default
    from app import store
    from app.models import Asset

    flame = tmp_path / "flame.png"
    Image.new("RGBA", (64, 64), (255, 120, 0, 255)).save(flame)
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (64, 32), (0, 200, 0, 255)).save(logo)
    cat = {"flame": Asset(id="flame", name="streak flame", kind="charm", png=str(flame)),
           "logo": Asset(id="logo", name="wordmark", kind="logo", png=str(logo))}
    monkeypatch.setattr(store, "load_catalog", lambda b: list(cat.values()))
    b = brief()
    b.placements += [Placement(kind="image", role="hero", rect=[0.6, 0.5, 0.3, 0.3], asset_id="flame"),
                     Placement(kind="image", role="logo", rect=[0.06, 0.88, 0.25, 0.06], asset_id="logo")]
    fill.fill_background(b, tmp_path / "bg.png", brand_id="duo", workdir=tmp_path)
    ref = captured["ref"]
    assert ref.getpixel((int(0.75 * 1024), int(0.65 * 1024))) == (255, 120, 0)  # the art, in its own colours
    assert ref.getpixel((int(0.18 * 1024), int(0.91 * 1024))) == (0, 200, 0)  # the logo
    assert ref.getpixel((int(0.5 * 1024), int(0.15 * 1024))) == (255, 255, 255)  # never the headline


def test_the_painter_is_told_what_sits_on_top_and_where(monkeypatch):
    from app import store
    from app.models import Asset

    monkeypatch.setattr(store, "get_asset", lambda b, aid: Asset(id=aid, name="streak flame", kind="charm", png="f.png"))
    b = brief()
    b.placements.append(Placement(kind="image", role="hero", rect=[0.55, 0.1, 0.4, 0.4], asset_id="flame"))
    p = fill.bg_prompt(b, None, brand_id="duo")
    assert "streak flame" not in p and "top right" in p  # the spot is described, the art never named
    assert "empty, uncluttered spot" in p  # the scene leaves a setting for the placed art
    assert "copy" in p and "top" in p  # the headline zone is described too


def test_the_prompt_explains_the_reference_and_the_copy_tone(captured, tmp_path, monkeypatch):
    monkeypatch.setenv("FILL_REFERENCE", "art")  # the art guide, whatever the backend's default
    fill.fill_background(brief_with_art(), tmp_path / "bg.png", workdir=tmp_path)
    assert "attached image shows only the brand artwork" in captured["prompt"]
    assert "light copy sits there: keep it deep" in captured["prompt"]  # white copy needs a deep area
