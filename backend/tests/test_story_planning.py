"""Ideas are stories that sell, and every piece of the ad comes from one design
language: the idea round asks what the ad sells, the viewer's tension and the
one-frame story; the critic scores selling and story; the director fixes a
motif and a shared material and light; each placed piece states its part."""
import json

from app import llm
from app.brief import critic, fastplan
from app.layout import onbg
from app.models import Asset, Brief, CopyBlock, Grammar, Placement


def test_ideas_start_from_what_the_ad_sells_and_the_story_it_tells():
    system = fastplan.IDEATE_SYSTEM
    for field in ('"sell"', '"tension"', '"story"'):
        assert field in system
    assert "setup" in system and "payoff" in system


def test_the_critic_scores_selling_and_story(monkeypatch):
    assert "sells" in critic.CRITERIA and "story" in critic.CRITERIA
    row = {"index": 0, "reason": "r", **{k: 5 for k in critic.CRITERIA}}
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: json.dumps({"scores": [row]}))
    scores = critic.score_ideas([{"idea": "x"}], "poster", Grammar(brand="Duo"), {})
    assert scores[0]["total"] == 5 * len(critic.CRITERIA)


def test_the_design_language_has_a_motif_and_a_shared_material_and_light():
    assert "motif" in fastplan.DESIGN_LANGUAGE_KEYS and "material_light" in fastplan.DESIGN_LANGUAGE_KEYS
    lang = fastplan._design_language({"motif": "the teardrop", "material_light": "felt under low lamp light"})
    assert lang == {"motif": "the teardrop", "material_light": "felt under low lamp light"}
    assert '"motif"' in fastplan.DESIGN_SYSTEM and "story" in fastplan.DESIGN_SYSTEM.lower()


def test_the_look_serves_the_story_not_the_brand_style_by_default():
    assert "art_style made specific" not in fastplan.DESIGN_SYSTEM


def test_the_vision_placer_sees_each_pieces_part_in_the_story():
    art = Placement(kind="image", role="hero_art", rect=[0.1, 0.1, 0.2, 0.2], asset_id="flame",
                    why="payoff: the streak survives the party")
    d = onbg._describe("art1", [art], {"flame": Asset(id="flame", name="flame", kind="charm", png="x.png")})
    assert d["part"].startswith("payoff")


def test_on_cloudflare_every_negated_clause_is_dropped_not_only_text():
    from app.compose import bgfirst
    out = bgfirst.drop_not_painted("Bold solid colours, no gradients, with no textures. A snowy hill at dusk.")
    assert out == "Bold solid colours. A snowy hill at dusk."


def test_a_capitalised_ground_of_any_word_reads_inside_the_sentence():
    from app.compose import bgfirst
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), copy_zone="top",
              bg_story="a canyon", copy_ground="Deep uniform dark cyan sky")
    assert "canvas): deep uniform dark cyan sky, plain and even" in bgfirst.scene_prompt(b, Grammar())


def test_the_look_prefers_real_material_depth_and_light_over_flat_clip_art():
    system = fastplan.DESIGN_SYSTEM
    assert "clip art" in system and "material, depth and light" in system


def test_brand_fit_lets_the_rendering_go_beyond_the_art_style():
    brand_fit = next(line for line in critic.CRITIC_SYSTEM.splitlines() if line.startswith("- brand_fit"))
    assert "beyond" in brand_fit


def test_vision_rotates_across_its_models_too(monkeypatch):
    monkeypatch.setenv("GEMINI_VISION_MODEL", "v-a,v-b")
    from app import config
    assert config.gemini_vision_models() == ["v-a", "v-b"]


def test_a_brand_character_without_an_asset_is_never_painted():
    assert "a brand character with no asset in element_pool is left out" in fastplan.DESIGN_SYSTEM


def test_the_design_step_is_told_the_feed_hierarchy():
    """A feed ad is read at thumb size: the headline must win after the hero."""
    s = fastplan.DESIGN_SYSTEM
    assert "thumb size" in s
    assert "never outsizes the headline" in s


def test_the_planner_pictures_the_finished_ad_before_placing_pieces():
    """Pieces come from the planner's picture of the finished ad; nothing is
    added that the picture does not hold, so nothing has to be removed later."""
    s = fastplan.DESIGN_SYSTEM
    assert "exactly what image_plan shows" in s
    assert "every piece it holds" in s
