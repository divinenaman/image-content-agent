"""style["outline"] on an image piece draws a sticker outline (a dilated
silhouette in the outline colour under the art) the same way in the composite,
the manifest and the flattened preview."""
import numpy as np
from PIL import Image, ImageDraw

from app import store
from app.fidelity import manifest as manifest_mod
from app.fidelity import render
from app.layout import canvas
from app.models import Asset, Brief, CopyBlock, Layer, Manifest, Placement

RED = (255, 0, 0)


def _square_png(tmp_path):
    im = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle([20, 20, 79, 79], fill=(0, 200, 0, 255))
    p = tmp_path / "sq.png"
    im.save(p)
    return str(p)


def _bg(tmp_path):
    p = tmp_path / "bg.png"
    Image.new("RGB", (1024, 1024), (0, 0, 200)).save(p)
    return str(p)


def _placement(outline=None):
    st = {"outline": outline} if outline else {}
    return Placement(kind="image", role="hero", rect=[0.25, 0.25, 0.5, 0.5], asset_id="sq", style=st)


def _catalog(monkeypatch, png):
    a = Asset(id="sq", name="sq", kind="illustration", png=png)
    monkeypatch.setattr(store, "load_catalog", lambda bid: [a])


def _brief(p):
    return Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), placements=[p])


def _ink_edge_x(png):
    """x (px) just left of the art's ink at the vertical centre of the canvas."""
    box = canvas.asset_paste_box(_placement(), png, 1024, 1024)
    return int(box[0] + box[2] * 0.2) - 3, 512


def test_outline_is_drawn_in_the_composite(tmp_path, monkeypatch):
    png = _square_png(tmp_path)
    _catalog(monkeypatch, png)
    out = canvas.render_composite(_bg(tmp_path), _brief(_placement({"color": "#FF0000", "width": 8})), tmp_path / "c.png", "b")
    x, y = _ink_edge_x(png)
    assert Image.open(out).convert("RGB").getpixel((x, y)) == RED
    plain = canvas.render_composite(_bg(tmp_path), _brief(_placement()), tmp_path / "p.png", "b")
    assert Image.open(plain).convert("RGB").getpixel((x, y)) == (0, 0, 200)


def test_manifest_carries_the_outline_only_when_set(tmp_path, monkeypatch):
    png = _square_png(tmp_path)
    _catalog(monkeypatch, png)
    m = manifest_mod.build_manifest("b", "j", "v", _bg(tmp_path), _brief(_placement({"color": "#FF0000", "width": 8})))
    assert m.layers[1].style["outline"] == {"color": "#FF0000", "width": 8}
    plain = manifest_mod.build_manifest("b", "j", "v", _bg(tmp_path), _brief(_placement()))
    assert "outline" not in plain.layers[1].style


def test_preview_from_manifest_draws_the_same_outline(tmp_path, monkeypatch):
    png = _square_png(tmp_path)
    _catalog(monkeypatch, png)
    bg = _bg(tmp_path)
    m = manifest_mod.build_manifest("b", "j", "v", bg, _brief(_placement({"color": "#FF0000", "width": 8})))
    out = render.render_composite(bg, m, str(tmp_path / "prev.png"))
    x, y = _ink_edge_x(png)
    assert Image.open(out).convert("RGB").getpixel((x, y)) == RED


def test_a_malformed_outline_is_ignored_not_fatal(tmp_path):
    bg = _bg(tmp_path)
    png = _square_png(tmp_path)
    m = Manifest(job_id="j", variant_id="v", layers=[
        Layer(type="raster", role="background", src=bg, bbox=[0, 0, 1024, 1024]),
        Layer(type="image", role="hero", src=png, bbox=[256, 256, 512, 512], style={"outline": "red"}),
    ])
    out = render.render_composite(bg, m, str(tmp_path / "prev.png"))
    assert Image.open(out).convert("RGB").getpixel((256 + 50, 512)) == (0, 0, 200)


def test_outline_under_pads_and_keeps_the_art_on_top():
    art = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    ImageDraw.Draw(art).rectangle([10, 10, 29, 29], fill=(0, 200, 0, 255))
    out, pad = canvas.outline_under(art, {"color": "#FF0000", "width": 4})
    assert pad == 4 and out.size == (48, 48)
    px = np.asarray(out)
    assert tuple(px[24, 24][:3]) == (0, 200, 0)  # art on top
    assert tuple(px[24, 11][:3]) == RED  # ring outside the ink
    assert px[1, 1][3] == 0  # far corner stays transparent
