"""The painter must not paint the copy it is shown: a deterministic check finds
the planned lettering in the painting (at or near its planned place), so the
variant is repainted clean instead of shipping doubled, ghosted text."""
import numpy as np
from PIL import Image

from app.compose import ghost
from app.layout.canvas import render_layout
from app.models import Brief, CopyBlock, Placement

SIZE = 512


def _brief():
    head = Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.8, 0.14], content="KEEP TALKING",
                     style={"color": "#FFFFFF"})
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="KEEP TALKING"), placements=[head])


def _flat(path, rgb=(40, 90, 160)):
    Image.new("RGB", (1024, 1024), rgb).save(path)
    return str(path)


def test_a_painting_that_copied_the_headline_is_caught(tmp_path):
    b = _brief()
    bg = _flat(tmp_path / "bg.png")
    proof = tmp_path / "proof.png"
    render_layout(b, proof, mode="proof")  # the headline exactly where it is planned
    base = Image.open(bg).convert("RGBA")
    base.alpha_composite(Image.open(proof).convert("RGBA").resize(base.size))
    base.convert("RGB").save(bg)
    assert ghost.painted_copy(bg, b, workdir=tmp_path) == ["headline"]


def test_a_clean_flat_painting_passes(tmp_path):
    b = _brief()
    assert ghost.painted_copy(_flat(tmp_path / "bg.png"), b, workdir=tmp_path) == []


def test_busy_texture_without_letters_passes(tmp_path):
    rng = np.random.default_rng(2)
    arr = rng.integers(0, 255, (1024, 1024, 3), dtype=np.uint8)
    p = tmp_path / "bg.png"
    Image.fromarray(arr).save(p)
    assert ghost.painted_copy(str(p), _brief(), workdir=tmp_path) == []


def test_lettering_shifted_a_few_pixels_is_still_caught(tmp_path):
    b = _brief()
    bg = _flat(tmp_path / "bg.png")
    proof = tmp_path / "proof.png"
    render_layout(b, proof, mode="proof")
    base = Image.open(bg).convert("RGBA")
    layer = Image.open(proof).convert("RGBA").resize(base.size)
    base.alpha_composite(layer, dest=(4, 3))
    base.convert("RGB").save(bg)
    assert ghost.painted_copy(bg, b, workdir=tmp_path) == ["headline"]


def test_the_words_repainted_in_another_font_are_caught(tmp_path):
    from PIL import ImageDraw, ImageFont

    b = _brief()
    im = Image.new("RGB", (1024, 1024), (40, 90, 160))
    ImageDraw.Draw(im).text((130, 150), "KEEP TALKING", font=ImageFont.load_default(size=72), fill=(255, 255, 255))
    p = tmp_path / "bg.png"
    im.save(p)
    assert ghost.painted_copy(str(p), b, workdir=tmp_path) == ["headline"]


def test_a_dense_pattern_far_from_the_copy_is_not_lettering(tmp_path):
    rng = np.random.default_rng(4)
    arr = np.full((1024, 1024, 3), 200, dtype=np.uint8)
    arr[600:900] = rng.integers(0, 255, (300, 1024, 3), dtype=np.uint8)  # busy, but below the headline
    p = tmp_path / "bg.png"
    Image.fromarray(arr).save(p)
    assert ghost.painted_copy(str(p), _brief(), workdir=tmp_path) == []
