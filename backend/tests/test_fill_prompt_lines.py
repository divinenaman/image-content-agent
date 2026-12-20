"""The painter's prompt: bg fields named briefly; FLUX (no negative prompt) gets
a positive no-text line instead of a list of forbidden things it would paint."""
import inspect

from app import config
from app.compose import fill
from app.models import BgField, Brief, CopyBlock, Placement


def brief():
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Hi"), bg_story="a park at dusk",
                 placements=[Placement(kind="text", role="headline", rect=[0.1, 0.05, 0.8, 0.2], content="Hi",
                                       style={"color": "#FFFFFF"})],
                 bg_fields=[BgField(rect=[0, 0, 1, 0.3], intent="deep green band", color="#1F6F3A")])


def test_the_prompt_names_each_bg_field_colour_and_place():
    p = fill.bg_prompt(brief())
    assert "#1F6F3A" in p and "top" in p


def test_cloudflare_gets_a_positive_wordless_line(monkeypatch):
    monkeypatch.setattr(config, "IMAGE_BACKEND", "cloudflare")
    p = fill.bg_prompt(brief(), reference=False)
    assert "wordless" in p and fill._BG_FORBID not in p
    for named in ("logo", "mascot", "letters", "watermark", "signs"):
        assert named not in p.lower(), named


def test_other_backends_keep_the_explicit_rule(monkeypatch):
    monkeypatch.setattr(config, "IMAGE_BACKEND", "openai")
    assert fill._BG_FORBID in fill.bg_prompt(brief())


def test_the_art_reference_never_draws_text():
    src = inspect.getsource(fill.art_reference) + inspect.getsource(fill._reference_pieces)
    assert "_draw_text" not in src
