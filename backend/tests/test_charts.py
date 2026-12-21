"""Infographic charts: drawn in code from exact numbers."""
from PIL import Image

from app.brief.placements import sanitize_placements
from app.layout import charts
from app.layout.judge import det_check
from app.models import Brief, CopyBlock, Placement

GREEN, GREY = (88, 204, 2), (229, 229, 229)


def near(px, rgb, tol=40):
    return px[3] > 200 and all(abs(a - b) <= tol for a, b in zip(px[:3], rgb))


def share(im, rgb):
    px = list(im.getdata())
    return sum(1 for p in px if near(p, rgb)) / len(px)


def test_a_donut_fills_its_share_of_the_ring_clockwise_from_the_top():
    im = charts.render_chart(charts.clean_chart({"type": "donut", "value": 25}), 200, 200)
    assert near(im.getpixel((150, 15)), GREEN)  # top right quarter: filled
    assert near(im.getpixel((50, 185)), GREY)  # bottom left: track
    assert im.getpixel((100, 100))[3] == 0  # the hole stays clear for the number


def test_progress_and_bars_are_proportional():
    bar = charts.render_chart(charts.clean_chart({"type": "progress", "value": 70}), 400, 40)
    assert near(bar.getpixel((260, 20)), GREEN) and near(bar.getpixel((300, 20)), GREY)
    bars = charts.render_chart(charts.clean_chart({"type": "bars", "values": [1, 2, 4]}), 300, 400)
    heights = [sum(1 for y in range(400) if near(bars.getpixel((x, y)), GREEN)) for x in (50, 150, 250)]
    assert heights[0] < heights[1] < heights[2] and abs(heights[2] / heights[1] - 2) < 0.15


def test_dots_fill_value_of_total():
    im = charts.render_chart(charts.clean_chart({"type": "dots", "value": 3, "total": 10, "color": "#FF0000"}), 500, 100)
    assert 0.25 < share(im, (255, 0, 0)) / (share(im, (255, 0, 0)) + share(im, GREY)) < 0.35


def test_bad_charts_are_rejected_and_values_clamped():
    assert charts.clean_chart({"type": "pie3d", "value": 4}) is None
    assert charts.clean_chart({"type": "bars", "values": ["x"]}) is None
    assert charts.clean_chart({"type": "dots", "value": 3}) is None
    assert charts.clean_chart({"type": "donut", "value": 140, "color": "red"}) == {
        "type": "donut", "color": charts.DEFAULT_COLOR, "track": charts.DEFAULT_TRACK, "value": 100, "thickness": 0.22}


def test_the_sanitizer_keeps_a_valid_chart_and_drops_a_broken_one():
    raw = [{"kind": "shape", "role": "chart", "rect": [0.1, 0.1, 0.3, 0.3], "style": {"shape": "chart", "fill": "#000000",
            "chart": {"type": "donut", "value": 68}}},
           {"kind": "shape", "role": "chart2", "rect": [0.5, 0.1, 0.3, 0.3], "style": {"shape": "chart", "chart": {}}}]
    ps, _ = sanitize_placements(raw, CopyBlock(headline="x"), [])
    assert len(ps) == 1 and ps[0].style == {"shape": "chart", "chart": charts.clean_chart({"type": "donut", "value": 68})}


def test_a_value_inside_a_donut_is_not_a_collision():
    donut = Placement(kind="shape", role="chart", rect=[0.1, 0.1, 0.3, 0.3],
                      style={"shape": "chart", "chart": charts.clean_chart({"type": "donut", "value": 68})})
    value = Placement(kind="text", role="stat", rect=[0.17, 0.2, 0.16, 0.1], content="68%")
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), placements=[donut, value])
    assert next(i for i in det_check(b) if i.check == "piece_clearance").pass_


def test_the_composite_draws_the_chart_and_the_manifest_layer_matches(tmp_path, monkeypatch):
    from app.fidelity.manifest import build_manifest
    from app.layout.canvas import render_composite

    donut = Placement(kind="shape", role="chart", rect=[0.25, 0.25, 0.5, 0.5],
                      style={"shape": "chart", "chart": charts.clean_chart({"type": "donut", "value": 50})})
    b = Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="h"), placements=[donut])
    bg = tmp_path / "v_bg.png"
    Image.new("RGB", (1024, 1024), "white").save(bg)
    out = tmp_path / "design.png"
    render_composite(str(bg), b, out)
    im = Image.open(out).convert("RGBA")
    assert near(im.getpixel((640, 300)), GREEN)  # right half of the ring
    m = build_manifest("", "j", "v", str(bg), b)
    layer = next(l for l in m.layers if l.role == "chart")
    assert layer.type == "image" and Image.open(layer.src).size == (512, 512)
