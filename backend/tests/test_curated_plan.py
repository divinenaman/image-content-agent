"""The curated shortlist (not the first 28) reaches the idea and design calls."""
import json

from app import llm, store
from app.brief import fastplan, shortlist
from app.models import Asset, Grammar

DESIGN = {
    "name": "Owl hero", "idea": "a giant owl",
    "copy": {"headline": "Learn daily", "sub": "", "body": [], "cta": "Start"},
    "placements": [
        {"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.2], "content": "Learn daily", "style": {"color": "#FFFFFF"}},
        {"kind": "image", "role": "charm", "rect": [0.3, 0.4, 0.4, 0.4], "asset_id": "owl", "style": {}},
    ],
    "bg_prompt": "a park with lanterns",
}
CARD = {"format": "ad", "name": "Giant object", "device": "one huge object", "layout": "centred", "mood": "playful"}


def library():
    els = [Asset(id=f"e{i}", name=f"thing {i}", kind="charm", png="x.png") for i in range(40)]
    return els + [Asset(id="owl", name="owl", kind="charm", png="o.png"),
                  Asset(id="ref", name="giant ad", kind="photo-scene", cls="reference", png="r.png", style_card=CARD)]


def run(monkeypatch, curation=None, ctx=None):
    cat = library()
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: cat)
    monkeypatch.setattr(store, "load_catalog", lambda b: cat)
    monkeypatch.setattr(fastplan, "ensure_design_voice", lambda *a: {})
    ideas, designs = [], []
    monkeypatch.setattr(fastplan, "ideate", lambda *a, **k: ideas.append((a, k)) or [])
    monkeypatch.setattr(llm, "chat_text", lambda system, user, **k: designs.append(json.loads(user)) or json.dumps(DESIGN))
    if ctx is not None:
        with shortlist.using_curation(ctx):
            out = fastplan.plan_cohorts_llm("duo", "owl post", Grammar(brand="Duo"), n=1, seed=1)
    else:
        out = fastplan.plan_cohorts_llm("duo", "owl post", Grammar(brand="Duo"), n=1, seed=1, curation=curation)
    return out, ideas, designs


CUR = {"elements": [{"id": "owl", "why": "the hero"}], "references": [{"id": "ref", "borrow": "the scale"}],
       "paint_in_scene": ["festival lanterns"], "directions": ["make it warm"]}


def test_the_design_call_gets_the_shortlist_with_reasons(monkeypatch):
    out, ideas, designs = run(monkeypatch, curation=CUR)
    assert out and [e["id"] for e in designs[0]["element_pool"]] == ["owl"]
    assert designs[0]["element_pool"][0]["why"] == "the hero"
    ref = designs[0]["reference_pool"][0]
    assert ref["borrow"] == "the scale" and ref["style_card"]["device"] == "one huge object"
    assert designs[0]["paint_in_scene"] == ["festival lanterns"] and designs[0]["user_direction"] == ["make it warm"]


def test_shortlisted_references_are_pitched_as_recipes(monkeypatch):
    _, ideas, _ = run(monkeypatch, curation=CUR)
    refs = ideas[0][1]["user_refs"]
    assert refs[0]["library_reference"] is True and refs[0]["borrow"] == "the scale"
    assert ideas[0][1]["extra"]["paint_in_scene"] == ["festival lanterns"]


def test_the_shortlist_also_comes_from_the_context(monkeypatch):
    _, _, designs = run(monkeypatch, ctx=CUR)
    assert [e["id"] for e in designs[0]["element_pool"]] == ["owl"]


def test_without_curation_the_planner_ranks_the_library_as_before(monkeypatch):
    _, _, designs = run(monkeypatch)
    assert len(designs[0]["element_pool"]) == fastplan.ELEMENT_POOL
    assert "paint_in_scene" not in designs[0]


def test_the_designer_is_told_to_paint_the_needed_scene_objects():
    assert "paint_in_scene" in fastplan.DESIGN_SYSTEM and "borrow" in fastplan.DESIGN_SYSTEM
    assert "library_reference" in fastplan.IDEATE_SYSTEM
