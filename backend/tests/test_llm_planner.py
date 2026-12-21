"""The LLM creative director: the request verbatim, freedom inside the brand, no template fallback."""
import json

import pytest

from app import llm, store
from app.brief import fastplan
from app.models import Asset, Grammar

@pytest.fixture(autouse=True)
def no_idea_round(monkeypatch):
    """These tests look at the design calls; the idea round has its own tests."""
    monkeypatch.setattr(fastplan, "ideate", lambda *a, **k: [])


DESIGN = {
    "name": "Streak hero",
    "angle": "aspirational_gain",
    "story": "daily habit wins",
    "idea": "a giant streak flame",
    "color_story": "green and orange",
    "archetype": "poster_center",
    "boldness": "bold",
    "copy": {"headline": "Five minutes. Every day.", "sub": "Your streak, your fluency.", "body": [], "cta": "Start now"},
    "placements": [
        {"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.2], "content": "Five minutes. Every day.", "style": {"color": "#FFFFFF"}},
        {"kind": "image", "role": "charm", "rect": [0.3, 0.4, 0.4, 0.4], "asset_id": "flame", "style": {}},
    ],
    "bg_story": "a sunny park",
    "bg_fields": [{"rect": [0, 0, 1, 0.35], "intent": "deep green field", "color": "#58CC02", "why": "white headline"}],
    "palette_refs": [],
}


def _systems(monkeypatch, use_case, n=2):
    flame = Asset(id="flame", name="streak flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    seen = []
    monkeypatch.setattr(llm, "chat_text", lambda system, user, **k: seen.append(system) or json.dumps(DESIGN))
    fastplan.plan_cohorts_llm("duo", use_case, Grammar(brand="Duolingo"), n=n, seed=1)
    return seen


def test_an_infographic_brief_gets_infographic_layouts(monkeypatch):
    systems = _systems(monkeypatch, "Infographic: 4 stats about how people learn languages")
    assert all("INFOGRAPHIC" in s for s in systems)
    assert all("ONE COPY BLOCK" not in s for s in systems)
    assert len({s for s in systems}) == 2  # each concept gets a different infographic layout


def test_an_ad_brief_gets_creative_freedom_not_a_composition_template(monkeypatch):
    systems = _systems(monkeypatch, "Flyer for the summer streak challenge")
    assert all("INFOGRAPHIC" not in s and "ONE COPY BLOCK" not in s for s in systems)
    assert "variant 1 of 2" in systems[0] or "variant 1 of 2" in systems[1]
    assert all("full creative freedom" in s for s in systems)


def test_the_request_reaches_the_planner_verbatim(monkeypatch):
    flame = Asset(id="flame", name="streak flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    users = []
    monkeypatch.setattr(llm, "chat_text", lambda system, user, **k: users.append(json.loads(user)) or json.dumps(DESIGN))
    ask = "Variant 1 - 'My New Year resolution: learn a language'. Feather Green #58CC02."
    fastplan.plan_cohorts_llm("duo", ask, Grammar(brand="Duolingo"), n=1, ratio="9:16")
    assert users[0]["request"] == ask
    assert users[0]["canvas_ratio"] == "9:16"  # rects are fractions: the planner must know the shape


def test_an_unusable_concept_is_asked_again(monkeypatch):
    flame = Asset(id="flame", name="streak flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    replies = ["not json at all", json.dumps(DESIGN)]
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: replies.pop(0))
    out = fastplan.plan_cohorts_llm("duo", "Flyer for the summer streak challenge", Grammar(brand="Duolingo"), n=1)
    assert out[0].copy.headline == "Five minutes. Every day."


def test_a_concept_that_stays_unusable_is_dropped_never_template_copy(monkeypatch):
    flame = Asset(id="flame", name="streak flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: "not json")
    assert fastplan.plan_cohorts_llm("duo", "Flyer", Grammar(brand="Duolingo"), n=1) == []


def test_the_llm_concept_survives_to_the_cohort(monkeypatch):
    flame = Asset(id="flame", name="streak flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: json.dumps(DESIGN))
    out = fastplan.plan_cohorts_llm("duo", "streak flyer", Grammar(brand="Duolingo"), n=1)
    assert len(out) == 1
    assert out[0].copy.headline == "Five minutes. Every day."
    assert any(p.asset_id == "flame" for p in out[0].placements)


def test_an_occasion_in_the_request_is_shown_in_the_picture_by_default():
    assert "occasion or season" in fastplan.DESIGN_SYSTEM and "unless the user says otherwise" in fastplan.DESIGN_SYSTEM


def test_the_plan_discloses_design_language_composition_colours_and_reasons(monkeypatch):
    flame = Asset(id="flame", name="streak flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    design = {
        **DESIGN,
        "design_language": {"mood": "warm, celebratory", "typography": "Nunito 800 headline", "secret": "dropped", "shapes": 3},
        "composition": "Headline top, flame centre, CTA bottom.",
        "palette_roles": [{"hex": "#58cc02", "use": "CTA pill"}, {"hex": "green", "use": "not a hex"}],
        "placements": [{**DESIGN["placements"][0], "why": "the promise reads first"}, DESIGN["placements"][1]],
    }
    monkeypatch.setattr(llm, "chat_text", lambda system, user, **k: json.dumps(design))
    [c] = fastplan.plan_cohorts_llm("duo", "flyer", Grammar(brand="Duolingo"), n=1)
    assert c.design_language == {"mood": "warm, celebratory", "typography": "Nunito 800 headline"}
    assert c.composition == "Headline top, flame centre, CTA bottom."
    assert c.palette_roles == [{"hex": "#58CC02", "use": "CTA pill"}]
    assert c.placements[0].why == "the promise reads first"


def test_a_brand_with_no_assets_still_gets_a_design(monkeypatch):
    """A new brand (no logo, no kit yet) designs from the request: type,
    shapes and a painted scene. It used to return nothing without calling the
    model, so every retry failed the same way at once."""
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [])
    text_only = {**DESIGN, "placements": [DESIGN["placements"][0]]}
    monkeypatch.setattr(llm, "chat_text", lambda system, user, **k: json.dumps(text_only))
    out = fastplan.plan_cohorts_llm("brekka", "Christmas story for our cafe", Grammar(brand="Brekka"), n=1, seed=1)
    assert len(out) == 1 and out[0].copy.headline == "Five minutes. Every day."
    assert all(p.kind != "image" for p in out[0].placements)
