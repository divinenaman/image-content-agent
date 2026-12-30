"""Tests for sketch-first / spatial blueprint rendering and pre-paint critique."""
from PIL import Image

from app import llm
from app.layout import blueprint
from app.models import Brief, CopyBlock, Placement


def _brief() -> Brief:
    return Brief(
        job_id="j1",
        brand="duolingo",
        use_case="New Year 2027 streak",
        ratio="1:1",
        copy=CopyBlock(headline="KEEP THE FLAME", subline="Protect your streak."),
        bg_prompt="A warm snowy cabin window looking out at midnight fireworks.",
        copy_zone="top",
        copy_ground="deep night sky",
        focal="glowing lantern on the windowsill",
        composition="copy in the dark sky at top, lantern below right",
        placements=[
            Placement(kind="text", role="headline", rect=[0.08, 0.08, 0.84, 0.14],
                      content="KEEP THE FLAME", style={"color": "#FFFFFF"}),
            Placement(kind="text", role="subline", rect=[0.08, 0.24, 0.84, 0.07],
                      content="Protect your streak.", style={"color": "#FFFFFF"}),
            Placement(kind="image", role="flame_emblem", asset_id="streak_flame",
                      rect=[0.65, 0.58, 0.22, 0.22], why="sits as a badge on the lantern card",
                      style={"stage": "warm wooden card"}),
        ],
    )


def test_critic_blueprint_renders_image_at_requested_size(tmp_path):
    out = tmp_path / "bp_critic.png"
    res = blueprint.render_blueprint(_brief(), out, brand_id="duolingo", for_critic=True)
    assert res == str(out)
    im = Image.open(out)
    assert im.size == (1024, 1024)


def test_painter_blueprint_has_no_text_or_sharp_box_outlines(tmp_path):
    out = tmp_path / "bp_painter.png"
    res = blueprint.render_blueprint(_brief(), out, brand_id="duolingo", for_critic=False)
    assert res == str(out)
    im = Image.open(out).convert("RGB")
    assert im.size == (1024, 1024)
    # Copy zone at top should be a calm tonal area, not bright magenta/cyan critic boxes
    top_strip = im.crop((100, 100, 900, 200))
    px = list(top_strip.getdata())
    assert not any(r > 220 and b > 220 and g < 80 for r, g, b in px)


def test_critique_blueprint_flags_fusion_mismatch(monkeypatch, tmp_path):
    bp = tmp_path / "bp.png"
    blueprint.render_blueprint(_brief(), bp, for_critic=True)
    monkeypatch.setattr(
        llm,
        "chat_vision",
        lambda *a, **k: '{"ok": false, "fusion_mismatch": true, "issues": ["flame is asked to replace the balloon"], "fixes": ["stage the flame as a badge on a card"]}',
    )
    verdict = blueprint.critique_blueprint(str(bp), _brief(), [])
    assert verdict["ok"] is False
    assert verdict["fusion_mismatch"] is True
    assert verdict["issues"]
    assert verdict["fixes"]
