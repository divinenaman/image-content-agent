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
