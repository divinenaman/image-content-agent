"""The element pool the director sees: logos first, then the assets the request talks about."""
import json

from app import llm, store
from app.brief import fastplan
from app.models import Asset, Grammar


def asset(i, name, kind="charm", semantic="", tags=()):
    return Asset(id=i, name=name, kind=kind, semantic=semantic, tags=list(tags), png="x.png", cls="element")


def test_logos_first_then_the_most_relevant():
    pool = [asset("a1", "coin stack"), asset("a2", "snowflake", tags=["winter"]),
            asset("logo", "wordmark", kind="logo"), asset("a3", "gift box", semantic="a present for the holidays"),
            asset("a4", "trophy")]
    ranked = fastplan.rank_elements(pool, "Winter holiday gifts sale with presents")
    assert [a.id for a in ranked][:3] == ["logo", "a3", "a2"]
    assert {a.id for a in ranked[3:]} == {"a1", "a4"}


def test_the_pool_keeps_at_most_28():
    pool = [asset(f"x{i:02}", f"thing {i}") for i in range(40)] + [asset("star", "gold star")]
    ranked = fastplan.rank_elements(pool, "a gold star award")
    assert len(ranked) == 28 and ranked[0].id == "star"


def test_the_planner_sees_the_relevant_assets(monkeypatch):
    monkeypatch.setattr(fastplan, "ideate", lambda *a, **k: [])
    pool = [asset(f"x{i:02}", f"thing {i}") for i in range(30)] + [asset("zz", "rocket", tags=["launch"])]
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: pool)
    seen = []
    design = {"name": "x", "copy": {"headline": "Go"},
              "placements": [{"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.2], "content": "Go"}]}
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: seen.append(json.loads(u)) or json.dumps(design))
    fastplan.plan_cohorts_llm("duo", "Rocket launch announcement", Grammar(), n=1)
    assert seen[0]["element_pool"][0]["id"] == "zz"
