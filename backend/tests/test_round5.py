"""Regressions from the first full design-system run."""
from pathlib import Path

from app.layout import judge, system
from app.models import Brief, CopyBlock, Placement

NUNITO = str(Path(__file__).resolve().parents[2] / "workspace" / "fonts" / "Nunito.ttf")


def T(role, rect, content, **st):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": "#111111", **st})


def test_weights_written_as_words_do_not_crash_the_checks():
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"),
              placements=[T("headline", [0.1, 0.1, 0.8, 0.1], "Hello", weight="SemiBold")])
    assert judge.hard_failures(b) == []


def test_characters_the_font_lacks_are_replaced_not_drawn_as_boxes():
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"),
              placements=[T("headline", [0.1, 0.1, 0.8, 0.1], "30" + chr(0x2011) + "Day streak" + chr(0xA0) + "now")])
    out = system.apply(b)
    assert out.placements[0].content == "30-Day streak" + chr(0xA0) + "now"  # the font has a no-break space


def test_the_headline_does_not_grow_far_past_the_space_it_was_given():
    b = Brief(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="h"), placements=[
        T("headline", [0.1, 0.05, 0.8, 0.1], "Duolingo by the Numbers"),
        T("body", [0.1, 0.4, 0.8, 0.2], "Four"),
    ])
    out = system.apply(b)
    head = out.placements[0]
    assert head.rect[3] <= 0.1 * 1.3
