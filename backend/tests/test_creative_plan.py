"""The planner owns the creative plan: a director's treatment shown to the user,
its own background prompt, the palette; every later step works from it."""
import json
from io import BytesIO

from PIL import Image

from app import chat, config, llm
from app.brief import fastplan
from app.brief.placements import sanitize_placements
from app.compose import bgfirst, fill
from app.models import Brief, CopyBlock, Placement


def planned(**kw):
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="New year"),
                 image_plan="A quiet desk at dawn tells the story of a habit starting.",
                 bg_prompt="A sunlit desk at dawn, a mug beside an open notebook; the top right stays open and light.",
                 palette=["#58CC02", "#FFFFFF"], **kw,
                 placements=[Placement(kind="text", role="headline", rect=[0.55, 0.1, 0.4, 0.1], content="New year",
                                       style={"color": "#111111"})])


def test_the_planner_writes_a_plan_a_background_prompt_and_a_palette():
    for field in ('"image_plan"', '"bg_prompt"', '"palette"'):
        assert field in fastplan.DESIGN_SYSTEM
    assert "few or none is fine" in fastplan.DESIGN_SYSTEM


def test_a_placed_asset_needs_a_job_and_a_painted_place_or_it_stays_out():
    """A piece the judge later has to move was added without a vision: the planner
    places art only with its part in the story and the painted thing that holds it."""
    s = fastplan.DESIGN_SYSTEM
    assert "a job in the story AND a painted place" in s
    assert "to decorate, fill space or repeat the brand" in s


def test_both_painters_paint_from_the_plans_own_prompt():
    b = planned()
    for p in (fill.bg_prompt(b, None), bgfirst.scene_prompt(b)):
        assert "A sunlit desk at dawn" in p and "#58CC02" in p


def test_layout_capable_models_get_the_art_guide_others_paint_from_the_prompt(tmp_path, monkeypatch):
    def image(prompt, *a, **kw):
        out = BytesIO()
        Image.new("RGB", (8, 8)).save(out, format="PNG")
        return out.getvalue()

    monkeypatch.setattr(llm, "edit_image", image)
    monkeypatch.setattr(llm, "generate_image", image)
    monkeypatch.delenv("FILL_REFERENCE", raising=False)
    monkeypatch.setattr(config, "IMAGE_BACKEND", "openai")
    _, _, ref = fill.fill_background(planned(), tmp_path / "v1_bg.png", workdir=tmp_path)
    assert ref.endswith("v1_bg_guide.png")  # the chat shows the painter's guide step
    monkeypatch.setattr(config, "IMAGE_BACKEND", "cloudflare")
    _, _, ref = fill.fill_background(planned(), tmp_path / "v2_bg.png", workdir=tmp_path)
    assert ref == ""  # no reference at all: no guide step


def test_a_design_keeps_one_logo():
    raw = [{"kind": "image", "role": "logo", "rect": [0.06, 0.06, 0.3, 0.1], "asset_id": "logo_green"},
           {"kind": "image", "role": "logo", "rect": [0.06, 0.85, 0.2, 0.08], "asset_id": "logo_white"},
           {"kind": "text", "role": "headline", "rect": [0.1, 0.4, 0.8, 0.1], "content": "Hi"}]
    from app.models import Asset

    cat = [Asset(id=i, name=i.replace("_", " "), kind="logo", png="x.png") for i in ("logo_green", "logo_white")]
    out, _ = sanitize_placements(raw, CopyBlock(headline="Hi"), cat)
    assert [p.asset_id for p in out if "logo" in p.role] == ["logo_green"]


def test_the_card_carries_the_plan(tmp_path):
    (tmp_path / "j_v1_plan.json").write_text(json.dumps({"image_plan": "A quiet desk at dawn.", "palette": ["#58CC02"]}))
    assert chat.variant_progress(tmp_path, "j_v1")["plan"]["image_plan"] == "A quiet desk at dawn."


def test_the_layout_painter_gets_the_plans_scene_not_coordinate_boxes():
    p = fill.bg_prompt(planned())
    assert "A sunlit desk at dawn" in p and "full-bleed" in p and "NO TEXT" in p
    assert "x=" not in p and "copy-safe" not in p and "Backing field" not in p


def test_the_brand_logo_is_the_logo_whatever_role_the_planner_named():
    from app.models import Asset

    cat = [Asset(id="wordmark", name="wordmark", kind="logo", png="x.png"),
           Asset(id="flame", name="streak flame", kind="single", png="y.png")]
    raw = [{"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.5, 0.1], "content": "Hi"},
           {"kind": "image", "role": "signature", "rect": [0.7, 0.9, 0.2, 0.05], "asset_id": "wordmark"},
           {"kind": "image", "role": "hero", "rect": [0.5, 0.5, 0.3, 0.3], "asset_id": "flame"}]
    out, _ = sanitize_placements(raw, CopyBlock(headline="Hi"), cat)
    assert {p.asset_id: p.role for p in out if p.kind == "image"} == {"wordmark": "logo", "flame": "hero"}
