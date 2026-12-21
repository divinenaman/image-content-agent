"""Round 8: from the first painted run with the design system."""
import json

from app import llm
from app.brief import fastplan
from app.layout import judge, system
from app.models import Asset, Brief, CopyBlock, Placement


def T(role, rect, content, **st):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": "#111111", **st})


def mk(*ps):
    return Brief(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="h"), placements=list(ps))


def test_scene_rules_keep_text_objects_elements_and_characters_out():
    s = fastplan.DESIGN_SYSTEM
    assert "signs" in s and "already placed" in s and "characters" in s


def test_an_empty_cta_pill_takes_the_cta_label_planned_beside_it():
    pill = Placement(kind="shape", role="cta_pill", rect=[0.55, 0.78, 0.3, 0.06], style={"fill": "#FFC800", "shape": "pill"})
    label = T("cta", [0.55, 0.7, 0.35, 0.04], "Start your streak today")
    out = system.apply(mk(T("headline", [0.06, 0.1, 0.8, 0.1], "Five minutes"), pill, label))
    p = next(x for x in out.placements if x.role == "cta_pill")
    c = next(x for x in out.placements if x.role == "cta")
    assert system._inside(c.rect, p.rect, frac=0.95)


def test_a_malformed_fix_is_asked_again(monkeypatch):
    good = {"placements": [
        {"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.6, 0.15], "content": "40+ languages", "style": {"color": "#111111"}},
        {"kind": "image", "role": "icon", "rect": [0.75, 0.1, 0.15, 0.15], "asset_id": "gem"}]}
    replies = ['{"placements": [ {"kind": "text" "role"', json.dumps(good)]
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: replies.pop(0))
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="40+ languages"), placements=[
        T("headline", [0.1, 0.1, 0.6, 0.15], "40+ languages"),
        Placement(kind="image", role="icon", rect=[0.15, 0.1, 0.3, 0.15], asset_id="gem")])
    fixed, notes = judge.fix_collisions(b, catalog=[Asset(id="gem", name="gem", kind="charm", png="g.png")], rounds=3)
    assert not judge.hard_failures(fixed)
