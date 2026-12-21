"""FILL_REFERENCE=full: the painter sees the whole layout, copy included, and is
asked for the clean background plate behind it."""
from PIL import Image

from app import config
from app.compose import fill
from app.models import Brief, CopyBlock, Placement


def _brief():
    head = Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.8, 0.14], content="KEEP TALKING",
                     style={"color": "#FFFFFF"})
    pill = Placement(kind="shape", role="cta_pill", rect=[0.3, 0.8, 0.4, 0.08], style={"shape": "pill", "fill": "#58CC02"})
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="KEEP TALKING"),
                 bg_story="a city rooftop at dusk", placements=[head, pill])


def test_full_is_a_known_reference(monkeypatch):
    monkeypatch.setenv("FILL_REFERENCE", "full")
    assert config.image_profile()["reference"] == "full"


def test_the_full_reference_is_the_whole_layout_on_mid_grey(tmp_path):
    """Mid grey, not white: white copy on a white canvas is invisible to the painter."""
    out = fill.full_reference(_brief(), tmp_path / "ref.png")
    im = Image.open(out)
    assert im.mode == "RGB"  # flattened: no see-through holes for the painter to keep
    px = im.load()
    assert px[5, 5] == fill.FULL_REFERENCE_CANVAS
    w, h = im.size
    assert px[w // 2, int(h * 0.84)] != fill.FULL_REFERENCE_CANVAS  # the CTA pill is in it
    head = im.crop((int(0.1 * w), int(0.1 * h), int(0.9 * w), int(0.24 * h))).convert("L")
    assert head.getextrema()[1] > 230  # the white headline shows on the grey


def test_the_full_prompt_asks_for_the_plate_behind_the_layout_and_no_tone_lines():
    p = fill.bg_prompt(_brief(), reference="full")
    assert "plate" in p.lower() and "behind" in p.lower()
    assert "Composition:" not in p  # the painter sees the layout: no prescribed placement
    assert "copy sits there" not in p  # it sees the copy: no zone-by-zone tone lines
    assert "a city rooftop at dusk" in p


def test_art_and_none_prompts_are_unchanged_by_the_new_mode():
    assert "BACKGROUND ONLY. The attached image shows only the brand artwork" in fill.bg_prompt(_brief(), reference=True)
    assert "attached" not in fill.bg_prompt(_brief(), reference=False)


def test_the_full_prompt_forbids_placeholder_slots_for_the_copy():
    """Shown the copy, the painter once painted a ring of blank label pills for
    it: the copy sits straight on the scene, with nothing made to hold it."""
    p = fill.bg_prompt(_brief(), reference="full").lower()
    assert "placeholder" in p and "label" in p


def test_an_art_guide_with_nothing_on_it_is_not_sent(tmp_path, monkeypatch):
    """No logo, art or free shape to show (a brand with no kit, a text-only
    design): the art guide would be a blank white image, so the painter gets
    the prompt alone, with the copy zones in it."""
    from app import llm
    from app.models import Brief, CopyBlock, Placement

    b = Brief(job_id="j", use_case="x", ratio="9:16", copy=CopyBlock(headline="Celebrate"),
              placements=[Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.8, 0.2], content="Celebrate")])
    calls = []
    monkeypatch.setattr(llm, "generate_image", lambda prompt, size="": calls.append(("gen", prompt)) or b"png")
    monkeypatch.setattr(llm, "edit_image", lambda *a, **k: calls.append(("edit", a)) or b"png")
    raw, prompt, ref = fill._paint(b, tmp_path / "bg.png", "", tmp_path, None, None, reference="art")
    assert [c[0] for c in calls] == ["gen"] and ref == ""
    assert "BACKGROUND PLATE" not in prompt and "attached" not in prompt.lower()
