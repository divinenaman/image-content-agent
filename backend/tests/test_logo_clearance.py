"""The logo never ends up under another piece: when every corner and every
short slide is blocked (a wide CTA pill across the bottom, a wide headline
across the top), it goes to the nearest clear spot of the safe area, and
smaller only when no clear spot fits it."""
from app.layout import system
from app.layout.judge import hard_failures
from app.models import Brief, CopyBlock, Placement


def _p(kind, role, rect, **kw):
    return Placement(kind=kind, role=role, rect=rect, **kw)


def _blocked_corners() -> list[Placement]:
    # job_dd8bbdf431_v1, as the design system left it
    return [
        _p("text", "headline", [0.1, 0.069, 0.8, 0.154], content="Practice Conversations"),
        _p("text", "sub", [0.15, 0.242, 0.7, 0.06], content="with ai"),
        _p("text", "body", [0.15, 0.71, 0.7, 0.086], content="Real-time Dialogue Practice"),
        _p("shape", "cta_pill", [0.218, 0.824, 0.563, 0.104], style={"shape": "pill", "fill": "#58CC02"}),
        _p("text", "cta", [0.253, 0.84, 0.493, 0.072], content="Start Speaking"),
        _p("image", "logo", [0.06, 0.893, 0.2, 0.047], asset_id="logo"),
    ]


def _overlap(a, b) -> float:
    return max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * \
        max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


def test_a_logo_with_every_corner_blocked_finds_a_clear_spot():
    ps = _blocked_corners()
    logo = ps[-1]
    rect = system._free_corner(logo, ps)
    assert all(_overlap(rect, o.rect) == 0 for o in ps if o is not logo)
    m = system.MARGIN
    assert m - 1e-9 <= rect[0] and rect[0] + rect[2] <= 1 - m + 1e-9
    assert m - 1e-9 <= rect[1] and rect[1] + rect[3] <= 1 - m + 1e-9


def test_the_clear_spot_is_the_nearest_one_at_full_size():
    ps = _blocked_corners()
    rect = system._free_corner(ps[-1], ps)
    assert abs(rect[2] - 0.2) < 1e-9  # full size: there is room
    assert rect[1] > 0.5  # it stays near the bottom where it was


def test_a_full_canvas_shrinks_the_logo_rather_than_overlap():
    ps = [_p("shape", f"card{i}", [0.06, 0.06 + i * 0.3, 0.88, 0.25]) for i in range(3)]
    logo = _p("image", "logo", [0.06, 0.06, 0.3, 0.06], asset_id="logo")
    ps.append(logo)
    rect = system._free_corner(logo, ps)
    assert all(_overlap(rect, o.rect) == 0 for o in ps if o is not logo)
    assert rect[2] < 0.3


def test_the_settled_layout_reports_no_logo_failure():
    b = Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Practice Conversations"),
              placements=_blocked_corners())
    out = system.apply(b)
    assert not [f for f in hard_failures(out) if "logo" in f]
