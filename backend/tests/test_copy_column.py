"""Background-first: the copy is one designed column (one alignment edge, the
rhythm gaps, the CTA last on its pill) before it is placed on the painting."""
import pytest

from app.layout import onbg, system
from app.models import Brief, CopyBlock, Placement


def text(role, rect, content="x", **style):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": "#111111", **style})


def pill(rect, fill="#58CC02"):
    return Placement(kind="shape", role="cta_pill", rect=rect, style={"shape": "pill", "fill": fill})


def by_role(ps, role, kind="text"):
    return next(p for p in ps if p.role == role and p.kind == kind)


def test_scattered_copy_becomes_one_left_aligned_column_with_the_cta_last():
    ps = [text("headline", [0.10, 0.10, 0.60, 0.12]),
          text("cta", [0.55, 0.86, 0.30, 0.04], content="Go"), pill([0.53, 0.85, 0.34, 0.06]),
          text("sub", [0.40, 0.55, 0.40, 0.04])]
    out = system.copy_column(ps, palette=["#58CC02"])
    head, sub, cta, p = by_role(out, "headline"), by_role(out, "sub"), by_role(out, "cta"), by_role(out, "cta_pill", "shape")
    assert sub.rect[0] == pytest.approx(head.rect[0]) and p.rect[0] == pytest.approx(head.rect[0])  # one left edge
    assert head.rect[1] == 0.10  # the column starts where the headline was
    assert head.rect[1] + head.rect[3] < sub.rect[1] < p.rect[1]  # headline, sub, then the CTA
    assert sub.rect[1] - (head.rect[1] + head.rect[3]) < 0.05  # rhythm gap, not the planner's spread
    assert p.rect[1] < cta.rect[1] < p.rect[1] + p.rect[3]  # the label stays on its pill


def test_a_kicker_above_the_headline_keeps_its_place():
    ps = [text("sub", [0.06, 0.20, 0.30, 0.03], content="NEW YEAR"), text("headline", [0.06, 0.40, 0.60, 0.12])]
    out = system.copy_column(ps)
    assert by_role(out, "sub").rect[1] < by_role(out, "headline").rect[1]


def test_a_centred_headline_centres_the_column():
    ps = [text("headline", [0.20, 0.10, 0.60, 0.12], align="center"), text("sub", [0.06, 0.50, 0.30, 0.04])]
    out = system.copy_column(ps)
    head, sub = by_role(out, "headline"), by_role(out, "sub")
    assert abs((sub.rect[0] + sub.rect[2] / 2) - 0.5) < 1e-6


def test_a_cta_with_no_pill_gets_one_in_the_cta_colour():
    ps = [text("headline", [0.06, 0.10, 0.60, 0.12]), text("cta", [0.06, 0.80, 0.30, 0.04], content="Practice now")]
    out = system.copy_column(ps, palette=["#58CC02", "#FF9600"], cta_fill="#FF9600")
    p = by_role(out, "cta_pill", "shape")
    cta = by_role(out, "cta")
    assert p.style["fill"] == "#FF9600"
    assert p.rect[0] < cta.rect[0] and p.rect[1] < cta.rect[1]


def test_art_and_logo_are_left_alone():
    art = Placement(kind="image", role="hero", rect=[0.6, 0.6, 0.2, 0.2], asset_id="a")
    ps = [text("headline", [0.06, 0.10, 0.60, 0.12]), text("sub", [0.06, 0.70, 0.30, 0.04]), art]
    out = system.copy_column(ps)
    assert by_role(out, "hero", "image").rect == [0.6, 0.6, 0.2, 0.2]


def test_placement_on_the_painting_starts_from_the_column(tmp_path):
    from PIL import Image

    bg = tmp_path / "bg.png"
    Image.new("RGB", (64, 80), "white").save(bg)
    b = Brief(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="Hi"), trajectory="bg",
              placements=[text("headline", [0.06, 0.10, 0.60, 0.12]), text("sub", [0.06, 0.80, 0.30, 0.04])])
    ps = onbg.place_prep(b)
    head, sub = by_role(ps, "headline"), by_role(ps, "sub")
    assert sub.rect[1] - (head.rect[1] + head.rect[3]) < 0.05


def test_copy_the_plan_drew_apart_stays_apart_each_block_its_own_column():
    """The plan's own grouping is kept: a CTA drawn at the bottom stays at the bottom
    on its pill; the headline and sub drawn together form one column."""
    ps = [text("headline", [0.10, 0.10, 0.60, 0.12]), text("sub", [0.10, 0.25, 0.50, 0.04]),
          text("cta", [0.35, 0.84, 0.30, 0.04], content="Go"), pill([0.33, 0.83, 0.34, 0.06])]
    out = system.copy_column(ps, palette=["#58CC02"], apart=True)
    head, sub, cta = by_role(out, "headline"), by_role(out, "sub"), by_role(out, "cta")
    assert sub.rect[0] == pytest.approx(head.rect[0])  # headline and sub: one column
    assert cta.rect[1] > 0.8  # the CTA keeps the plan's place at the bottom
    p = by_role(out, "cta_pill", "shape")
    assert p.rect[1] < cta.rect[1] < p.rect[1] + p.rect[3]
