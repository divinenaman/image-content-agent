from pathlib import Path

from PIL import Image, ImageDraw

from app.brief.placements import sanitize_placements
from app.fidelity.typo import load_font
from app.models import CopyBlock

NUNITO = str(Path(__file__).resolve().parents[2] / "workspace" / "fonts" / "Nunito.ttf")


def ink(font) -> int:
    im = Image.new("L", (900, 200), 0)
    ImageDraw.Draw(im).text((10, 10), "Keep your streak", font=font, fill=255)
    return sum(1 for v in im.getdata() if v > 128)


def test_variable_fonts_render_at_the_asked_weight_not_the_default_instance():
    regular, black = load_font(NUNITO, 80, 400), load_font(NUNITO, 80, 900)
    raw = Image.new("L", (1, 1))  # noqa: F841
    from PIL import ImageFont

    default = ImageFont.truetype(NUNITO, 80)  # Nunito's default instance is ExtraLight
    assert ink(default) < ink(regular) < ink(black)


def test_weight_names_in_any_spelling():
    from app.fidelity.typo import as_weight

    assert as_weight("ExtraBold") == as_weight("extra-bold") == as_weight("Extra Bold") == 800
    assert as_weight("SemiBold") == 600 and as_weight("Black") == 900 and as_weight("ExtraLight") == 200


def test_text_roles_get_brand_weights_when_the_planner_gives_none():
    copy = CopyBlock(headline="Keep your streak", sub="All August", body=["One lesson a day"], cta="Start")
    raw = [
        {"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.2]},
        {"kind": "text", "role": "body", "rect": [0.1, 0.5, 0.8, 0.1]},
        {"kind": "text", "role": "stat", "rect": [0.1, 0.7, 0.3, 0.1], "content": "34M"},
        {"kind": "text", "role": "sub", "rect": [0.1, 0.35, 0.8, 0.1], "style": {"weight": 300}},
    ]
    out, _ = sanitize_placements(raw, copy, [])
    w = {p.role: p.style.get("weight") for p in out}
    assert w["headline"] == 900 and w["stat"] == 900 and w["body"] == 600
    assert w["sub"] == 300  # an explicit weight is kept


HOURS = "Christmas Eve: 8am - 4pm\nChristmas Day: Closed\nNew Year's Eve: 8am - 6pm\nNew Year's Day: 9am - 4pm"


def test_fitting_keeps_the_line_breaks_the_copy_was_written_with():
    # as the layout's typesetter does: hours, lists and addresses stay one per line
    from app.fidelity.typo import fit_text_block

    fit = fit_text_block(NUNITO, HOURS, 760, 270, multiline=True, weight=500)
    assert fit["lines"] == HOURS.split("\n")
    assert fit_text_block(NUNITO, "A\nB", 760, 100, multiline=False)["lines"] == ["A B"]
