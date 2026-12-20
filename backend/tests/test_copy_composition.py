"""Layout-first: the painter is told where the focal subject lives (the open
part of the layout) and that the copy areas stay open background; after
painting, copy that landed on busy paint moves to the calmest open spot."""
import numpy as np
from PIL import Image

from app.compose import fill
from app.layout import onbg
from app.models import Brief, CopyBlock, Placement


def _brief(placements):
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Hi"), placements=placements)


def _text(role, rect):
    return Placement(kind="text", role=role, rect=rect, content="Words", style={"color": "#000000"})


def test_the_focal_subject_goes_to_the_open_part_of_the_layout():
    b = _brief([_text("headline", [0.06, 0.42, 0.88, 0.12]), _text("body", [0.06, 0.56, 0.88, 0.07]),
                _text("cta", [0.1, 0.68, 0.23, 0.03]),
                Placement(kind="image", role="logo", rect=[0.72, 0.07, 0.22, 0.05], asset_id="logo")])
    line = fill.composition_line(b)
    assert "top third" in line
    assert "focal" in line and "centre" in line  # the copy band is named as open background
    assert line in fill.bg_prompt(b, reference=False)


def test_no_copy_means_no_composition_line():
    assert fill.composition_line(_brief([])) == ""


def _bg(path, busy_rows):
    rng = np.random.default_rng(3)
    arr = np.full((200, 200, 3), 200, dtype=np.uint8)
    y0, y1 = busy_rows
    arr[y0:y1] = rng.integers(0, 255, (y1 - y0, 200, 3), dtype=np.uint8)
    Image.fromarray(arr).save(path)
    return str(path)


def test_copy_on_busy_paint_moves_as_one_block_to_calm_paint(tmp_path):
    bg = _bg(tmp_path / "bg.png", (80, 140))  # busy middle band
    head = _text("headline", [0.1, 0.42, 0.8, 0.1])
    cta_pill = Placement(kind="shape", role="cta_pill", rect=[0.1, 0.55, 0.3, 0.08], style={"shape": "pill", "fill": "#FFFFFF"})
    cta = _text("cta", [0.12, 0.56, 0.26, 0.06])
    b = _brief([head, cta_pill, cta])
    gap_before = cta.rect[1] - head.rect[1]
    notes = onbg.settle_copy(bg, b)
    assert notes
    busy = onbg.busyness(bg)
    assert onbg._mean(busy, head.rect) < 0.1
    assert abs((cta.rect[1] - head.rect[1]) - gap_before) < 1e-9  # the block kept its shape
    assert abs(cta_pill.rect[1] - cta.rect[1] - (0.55 - 0.56)) < 1e-9


def test_copy_on_calm_paint_stays_put(tmp_path):
    bg = _bg(tmp_path / "bg.png", (0, 30))  # busy only at the very top
    head = _text("headline", [0.1, 0.5, 0.8, 0.1])
    b = _brief([head])
    assert onbg.settle_copy(bg, b) == []
    assert head.rect == [0.1, 0.5, 0.8, 0.1]


def test_copy_never_moves_onto_the_art(tmp_path):
    bg = _bg(tmp_path / "bg.png", (80, 140))
    art = Placement(kind="image", role="hero", rect=[0.1, 0.05, 0.8, 0.3], asset_id="a")
    head = _text("headline", [0.1, 0.45, 0.8, 0.1])
    b = _brief([art, head])
    onbg.settle_copy(bg, b)
    assert not onbg._overlap(head.rect, art.rect)


def test_copy_on_its_own_pill_asks_nothing_of_the_paint():
    pill = Placement(kind="shape", role="cta_pill", rect=[0.3, 0.8, 0.4, 0.08], style={"shape": "pill", "fill": "#58CC02"})
    cta = Placement(kind="text", role="cta", rect=[0.33, 0.81, 0.34, 0.05], content="Go", style={"color": "#FFFFFF"})
    body = Placement(kind="text", role="body", rect=[0.3, 0.9, 0.4, 0.04], content="Words", style={"color": "#222222"})
    lines = fill._copy_zone_lines(_brief([pill, cta, body]))
    assert lines == ["At the bottom centre: dark copy sits there: keep it light, even and uncluttered."]


def test_one_zone_never_gets_two_contradicting_tones():
    light = Placement(kind="text", role="sub", rect=[0.3, 0.8, 0.4, 0.04], content="A", style={"color": "#FFFFFF"})
    dark = Placement(kind="text", role="body", rect=[0.3, 0.88, 0.4, 0.04], content="B", style={"color": "#222222"})
    lines = fill._copy_zone_lines(_brief([light, dark]))
    assert lines == ["At the bottom centre: copy sits there: keep it calm, even and uncluttered."]
