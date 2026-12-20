"""The painted background never carries see-through holes into the design."""
from io import BytesIO

from PIL import Image

from app.compose import fill


def png(im: Image.Image) -> bytes:
    buf = BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_a_scene_with_a_hole_comes_back_opaque_in_the_scene_tone():
    im = Image.new("RGBA", (200, 200), (120, 200, 80, 255))
    for x in range(60, 140):
        for y in range(60, 140):
            im.putpixel((x, y), (0, 0, 0, 0))
    out, holes = fill.opaque_scene(png(im))
    flat = Image.open(BytesIO(out))
    assert flat.mode == "RGB" and 0.15 < holes < 0.17
    r, g, b = flat.getpixel((100, 100))
    assert g > 150 and r > 80  # green scene tone, not black


def test_an_opaque_scene_is_untouched():
    data = png(Image.new("RGB", (50, 50), "white"))
    assert fill.opaque_scene(data) == (data, 0.0)


def test_the_reference_is_flattened_onto_the_blank_canvas(tmp_path):
    p = tmp_path / "wire.png"
    Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(p)
    fill.flatten_reference(p)
    im = Image.open(p)
    assert im.mode == "RGB" and im.getpixel((5, 5)) == fill.REFERENCE_CANVAS


def test_the_painter_is_asked_for_an_opaque_scene(tmp_path, monkeypatch):
    from app import llm
    from app.models import Brief, CopyBlock

    seen = {}
    monkeypatch.setattr("app.config.IMAGE_BACKEND", "openai")
    monkeypatch.setattr("app.layout.canvas.render_layout",
                        lambda b, out, **k: Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(out))
    monkeypatch.setattr(llm, "edit_image",
                        lambda prompt, src, **k: seen.update(k) or png(Image.new("RGBA", (64, 64), (9, 9, 9, 0))))
    out, _, _ = fill.fill_background(Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h")), tmp_path / "bg.png", workdir=tmp_path)
    assert seen["background"] == "opaque"
    assert Image.open(out).mode == "RGB"  # the see-through answer was filled


def test_the_painter_keeps_a_pale_spot_for_a_green_logo(monkeypatch):
    from app import store
    from app.models import Asset, Brief, CopyBlock, Placement

    monkeypatch.setattr(store, "get_asset", lambda b, i: Asset(id=i, name="logo", kind="logo", png="x", colors=["#58CC02"]))
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"),
              placements=[Placement(kind="image", role="logo", rect=[0.35, 0.91, 0.3, 0.05], asset_id="l")])
    prompt = fill.bg_prompt(b, None, "duolingo")
    assert "bottom centre: the brand logo (#58CC02)" in prompt and "pale" in prompt
