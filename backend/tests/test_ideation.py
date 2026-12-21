"""The idea round: concepts pitched from design recipes, the strongest planned."""
import json
import random

from app import llm, store
from app.brief import fastplan
from app.models import Asset, Grammar

DESIGN = {"name": "x", "copy": {"headline": "Go"},
          "placements": [{"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.2], "content": "Go"}]}


def test_recipes_match_the_format():
    rng = random.Random(1)
    assert {r["format"] for r in fastplan.recipes_for("Infographic: 5 stats", rng)} == {"infographic"}
    assert {r["format"] for r in fastplan.recipes_for("Summer sale poster", rng)} <= {"ad", "social"}


def test_the_strongest_ideas_are_chosen_with_their_recipe(monkeypatch):
    recipe = fastplan.recipes_for("poster", random.Random(2))[0]
    monkeypatch.setattr(fastplan, "recipes_for", lambda *a, **k: [recipe])
    ideas = [{"idea": f"idea {i}", "recipe_id": recipe["id"] if i == 3 else ""} for i in range(8)]
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: json.dumps({"ideas": ideas, "chosen": [3, 5]}))
    out = fastplan.ideate("poster", Grammar(brand="Duo"), [], 2, "2026-12-14")
    assert [c["idea"] for c in out] == ["idea 3", "idea 5"]
    assert out[0]["recipe"]["id"] == recipe["id"] and out[1]["recipe"] is None


def test_too_few_choices_are_topped_up_and_a_failure_returns_nothing(monkeypatch):
    ideas = [{"idea": "a"}, {"idea": "b"}, {"idea": "c"}]
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: json.dumps({"ideas": ideas, "chosen": [2, 99]}))
    assert [c["idea"] for c in fastplan.ideate("poster", Grammar(), [], 2, "")] == ["c", "a"]
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert fastplan.ideate("poster", Grammar(), [], 2, "") == []


def test_each_variant_builds_its_chosen_concept(monkeypatch):
    flame = Asset(id="flame", name="flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    concepts = [{"idea": "the streak as a fuse", "recipe": {"id": "r9", "name": "Fuse Countdown"}},
                {"idea": "a calendar that burns", "recipe": None}]
    monkeypatch.setattr(fastplan, "ideate", lambda *a, **k: concepts)
    calls = []
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: calls.append((s, json.loads(u))) or json.dumps(DESIGN))
    out = fastplan.plan_cohorts_llm("duo", "flyer", Grammar(brand="Duo"), n=2)
    assert {c[1]["assigned_concept"]["idea"] for c in calls} == {"the streak as a fuse", "a calendar that burns"}
    assert all("Build the assigned_concept" in c[0] for c in calls)
    assert sorted(c.inspiration for c in out) == ["", "Fuse Countdown"]
