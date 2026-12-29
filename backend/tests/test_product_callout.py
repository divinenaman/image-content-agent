"""Tests for AI-native product subject_refs, arrow/callout shapes, and vision grounding."""
from pathlib import Path
from PIL import Image

from app import llm
from app.fidelity.manifest import build_manifest
from app.layout import canvas, grounding
from app.models import Brief, CopyBlock, Placement


def _arrow_brief() -> Brief:
    return Brief(
        job_id="j_prod",
        use_case="3D product spec breakdown of a running shoe with pointer arrows",
        ratio="4:5",
        subject_refs=["shoe_hero"],
        copy=CopyBlock(headline="AERO-X1", subline="Engineered for speed.", cta="SHOP NOW"),
        placements=[
            Placement(kind="text", role="headline", rect=[0.06, 0.05, 0.5, 0.1],
                      content="AERO-X1", style={"color": "#FFFFFF"}),
            Placement(kind="text", role="callout_1", rect=[0.05, 0.28, 0.28, 0.08],
                      content="NITRO HEEL\nDual-density foam",
                      style={"color": "#FFFFFF", "anchor_target": "heel air cushion"}),
            Placement(kind="shape", role="callout_arrow_1", rect=[0.33, 0.32, 0.25, 0.18],
                      style={"shape": "arrow", "from": [0.33, 0.32], "to": [0.58, 0.50],
                             "color": "#38BDF8", "width": 4, "head": "arrow",
                             "anchor_target": "heel air cushion"}),
        ],
    )


def test_canvas_renders_arrow_shape(tmp_path):
    out = tmp_path / "arrow_proof.png"
    canvas.render_layout(_arrow_brief(), out, brand_id="", mode="proof")
    im = Image.open(out).convert("RGB")
    # Check midpoint of arrow (0.455, 0.41) has non-white pixels (arrow color #38BDF8)
    w, h = im.size
    crop = im.crop((int(0.42 * w), int(0.38 * h), int(0.49 * w), int(0.44 * h)))
    px = list(crop.getdata())
    assert any(b > 200 and r < 100 for r, g, b in px)


def test_manifest_preserves_arrow_shape_metadata(tmp_path):
    bg = tmp_path / "bg.png"
    Image.new("RGB", (1024, 1280), (20, 24, 32)).save(bg)
    manifest = build_manifest("b1", "j_prod", "v1", str(bg), _arrow_brief())
    arrows = [l for l in manifest.layers if l.type == "shape" and l.style.get("shape") == "arrow"]
    assert len(arrows) == 1
    assert arrows[0].style["from"] == [0.33, 0.32]
    assert arrows[0].style["to"] == [0.58, 0.50]
    assert arrows[0].style["head"] == "arrow"


def test_ground_callouts_updates_arrow_endpoints_from_vision(monkeypatch, tmp_path):
    bg = tmp_path / "bg.png"
    Image.new("RGB", (1024, 1280), (20, 24, 32)).save(bg)
    b = _arrow_brief()
    monkeypatch.setattr(
        llm,
        "chat_vision",
        lambda *a, **k: '{"anchors": [{"target": "heel air cushion", "x": 0.64, "y": 0.62}]}',
    )
    notes = grounding.ground_callouts(str(bg), b)
    arrow = next(p for p in b.placements if p.kind == "shape" and p.style.get("shape") == "arrow")
    assert arrow.style["to"] == [0.64, 0.62]
    assert notes


def test_ground_callouts_normalizes_1000_scale_coordinates(monkeypatch, tmp_path):
    bg = tmp_path / "bg.png"
    Image.new("RGB", (1024, 1280), (20, 24, 32)).save(bg)
    b = _arrow_brief()
    monkeypatch.setattr(
        llm,
        "chat_vision",
        lambda *a, **k: '{"anchors": [{"target": "heel air cushion", "x": 640, "y": 620}]}',
    )
    grounding.ground_callouts(str(bg), b)
    arrow = next(p for p in b.placements if p.kind == "shape" and p.style.get("shape") == "arrow")
    assert arrow.style["to"] == [0.64, 0.62]
