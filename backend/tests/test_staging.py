"""Every asset has a stage in the scene: the painter builds a natural place for
it (never the asset itself), so overlays blend instead of floating."""
from io import BytesIO

from PIL import Image

from app import config, llm, store
from app.brief import fastplan
from app.compose import bgfirst, fill
from app.layout import onbg
from app.models import Asset, Brief, CopyBlock, Placement


def flame_asset(tmp_path):
    p = tmp_path / "flame.png"
    Image.new("RGBA", (64, 64), (255, 120, 0, 255)).save(p)
    return Asset(id="flame", name="streak flame", kind="charm", png=str(p), colors=["#FF7A00"])


def staged_brief():
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="h"), copy_zone="right",
                 bg_story="a cosy study", placements=[
                     Placement(kind="image", role="hero", rect=[0.1, 0.2, 0.25, 0.25], asset_id="flame",
                               style={"stage": "resting on a sunlit windowsill"}),
                     Placement(kind="text", role="headline", rect=[0.55, 0.2, 0.38, 0.12], content="Hi",
                               style={"color": "#111111"})])


def test_the_planner_must_stage_every_asset():
    assert "style.stage" in fastplan.DESIGN_SYSTEM and "never floats" in fastplan.DESIGN_SYSTEM


def test_the_painter_builds_the_stage_and_never_paints_the_asset(monkeypatch, tmp_path):
    a = flame_asset(tmp_path)
    monkeypatch.setattr(store, "get_asset", lambda b, aid: a)
    p = fill.bg_prompt(staged_brief(), None, brand_id="duo")
    assert "resting on a sunlit windowsill" in p
    assert "flame" not in p.lower() and "streak" not in p.lower()  # what a prompt names gets painted


def test_glow_words_and_the_assets_name_are_scrubbed_from_a_stage():
    p = Placement(kind="image", role="hero", rect=[0, 0, 0.2, 0.2], asset_id="flame",
                  style={"stage": "a streak flame glowing boldly on the coffee table"})
    s = fill.stage_setting(p, "streak flame")
    assert "flame" not in s and "glowing" not in s and "coffee table" in s


def test_the_logo_never_gets_a_stage_in_the_scene():
    b = staged_brief()
    b.placements.append(Placement(kind="image", role="logo", rect=[0.06, 0.88, 0.25, 0.06], asset_id="logo",
                                  style={"stage": "resting on the calm field"}))
    assert "calm field" not in bgfirst.scene_prompt(b)


def test_the_guide_shows_the_art_where_it_rests_with_no_shadow_blob(monkeypatch, tmp_path):
    a = flame_asset(tmp_path)
    monkeypatch.setattr(store, "load_catalog", lambda b: [a])
    seen = {}

    def edit_image(prompt, src, size="1024x1024", **kw):
        seen["ref"] = Image.open(src).convert("RGB")
        out = BytesIO()
        Image.new("RGB", (8, 8)).save(out, format="PNG")
        return out.getvalue()

    monkeypatch.setattr(llm, "edit_image", edit_image)
    monkeypatch.setattr(config, "IMAGE_BACKEND", "fal")  # a backend whose layout-first guide is the art one
    monkeypatch.delenv("FILL_REFERENCE", raising=False)
    fill.fill_background(staged_brief(), tmp_path / "bg.png", brand_id="duo", workdir=tmp_path)
    ref = seen["ref"]
    W, H = ref.size
    assert ref.getpixel((int(0.225 * W), int(0.3 * H))) == (255, 120, 0)  # the flame itself, where it rests
    assert ref.getpixel((int(0.225 * W), int(0.47 * H))) == (255, 255, 255)  # no contact shadow under it


def test_background_first_paints_the_stage_where_the_art_was_planned_and_keeps_it_there(tmp_path):
    b = staged_brief()
    p = bgfirst.scene_prompt(b)
    assert "resting on a sunlit windowsill" in p and "top left" in p
    import numpy as np

    Image.fromarray(np.full((256, 256, 3), 200, dtype=np.uint8)).save(tmp_path / "bg.png")
    out = onbg.place(str(tmp_path / "bg.png"), b)
    assert next(x for x in out if x.role == "hero").rect == [0.1, 0.2, 0.25, 0.25]  # staged art stays put


def test_the_copy_never_lands_on_a_staged_icon(tmp_path):
    import numpy as np

    Image.fromarray(np.full((256, 256, 3), 200, dtype=np.uint8)).save(tmp_path / "flat.png")
    b = staged_brief()
    b.copy_zone = "left"  # the zone points at the icon's spot
    out = onbg.place(str(tmp_path / "flat.png"), b)
    hero = next(x for x in out if x.role == "hero").rect
    head = next(x for x in out if x.role == "headline").rect
    assert not onbg._overlap(hero, head)


def test_scene_clauses_that_name_a_placed_asset_never_reach_the_painter(monkeypatch, tmp_path):
    a = flame_asset(tmp_path)
    monkeypatch.setattr(store, "get_asset", lambda b, aid: a)
    b = staged_brief()
    b.bg_story = ("A cheerful New Year scene: confetti in Streak green rains down across the top right, a subtle glow emanates from "
                  "the centre where the streak flame hero sits, soft bokeh lights dot the background. "
                  "Bottom-left is a warm green glow radiating from the flame.")
    for p in (fill.bg_prompt(b, None, brand_id="duo"), bgfirst.scene_prompt(b, brand_id="duo")):
        assert "flame" not in p.lower() and "streak" not in p.lower()
        assert "confetti in green rains down" in p and "bokeh" in p  # the rest of the scene survives
