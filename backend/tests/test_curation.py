"""Curation: a reasoned shortlist of elements and references, gaps routed search → paint → ask."""
import json

from PIL import Image

from app import llm, store
from app.brief import curate, gaps, shortlist
from app.models import Asset, Grammar

CARD = {"name": "Giant object", "device": "one huge object", "mood": "playful", "tags": ["3d"]}


def catalog(tmp_path):
    def img(name):
        p = tmp_path / f"{name}.png"
        Image.new("RGB", (32, 32), "white").save(p)
        return str(p)

    return [
        Asset(id="logo", name="wordmark", kind="logo", png=img("logo")),
        Asset(id="owl", name="owl mascot", kind="charm", png=img("owl"), tags=["mascot"]),
        Asset(id="flame", name="streak flame", kind="charm", png=img("flame")),
        Asset(id="r1", name="giant owl ad", kind="photo-scene", cls="reference", png=img("r1"), style_card=CARD),
        Asset(id="r2", name="summer ad", kind="photo-scene", cls="reference", png=img("r2")),
        Asset(id="r3", name="city ad", kind="photo-scene", cls="reference", png=img("r3")),
    ]


REPLY = {"elements": [{"id": "owl", "why": "the hero"}, {"id": "ghost", "why": "made up"}, {"id": "r1", "why": "wrong class"}],
         "references": [{"id": "r1", "borrow": "the scale surprise"}, {"id": "owl", "borrow": "not a reference"}],
         "gaps": [{"need": "festival lanterns", "must_be_real": False, "note": "scene"},
                  {"need": "photo of the new plan", "must_be_real": True}]}


def test_the_whole_library_is_indexed_with_reference_cards(tmp_path):
    idx = curate.library_index(catalog(tmp_path))
    assert {e["id"] for e in idx} == {"logo", "owl", "flame", "r1", "r2", "r3"}
    r1 = next(e for e in idx if e["id"] == "r1")
    assert r1["cls"] == "reference" and r1["style_card"]["device"] == "one huge object"


def test_the_curation_reply_keeps_real_ids_of_the_right_class_plus_pins_and_logo(tmp_path):
    out = curate.parse_curation(REPLY, catalog(tmp_path), pins=[{"id": "flame"}, {"id": "r3"}])
    assert [e["id"] for e in out["elements"]] == ["flame", "owl", "logo"]
    assert out["elements"][1]["why"] == "the hero" and out["elements"][0]["png"]
    assert [r["id"] for r in out["references"]] == ["r3", "r1"]
    assert out["references"][1]["borrow"] == "the scale surprise"
    assert [g["need"] for g in out["gaps"]] == ["festival lanterns", "photo of the new plan"]
    assert out["gaps"][1]["must_be_real"] is True


def test_curation_asks_the_llm_then_checks_the_reference_pictures(tmp_path, monkeypatch):
    texts, visions = [], []
    monkeypatch.setattr(llm, "chat_text", lambda system, user, **k: texts.append(json.loads(user)) or json.dumps(REPLY))

    def vision(system, parts, **k):
        visions.append(parts)
        return json.dumps({"references": [{"n": 2, "borrow": "the colour split"}, {"n": 1, "borrow": "scale"}]})

    monkeypatch.setattr(llm, "chat_vision", vision)
    out = curate.curate("owl festival post", Grammar(brand="Duo"), catalog(tmp_path), pins=[])
    assert texts[0]["request"] == "owl festival post" and len(texts[0]["library"]) == 6
    assert len(visions) == 1 and any(p.get("type") == "image_url" for p in visions[0])
    assert [r["id"] for r in out["references"]][0] != "r1" or len(out["references"]) == 2
    assert {r["id"] for r in out["references"]} <= {"r1", "r2", "r3"} and len(out["references"]) == 2


def test_a_failed_vision_check_keeps_the_text_choice(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: json.dumps(REPLY))
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    out = curate.curate("owl post", Grammar(), catalog(tmp_path), pins=[])
    assert [r["id"] for r in out["references"]] == ["r1"]


def test_a_failed_curation_falls_back_to_ranked_elements_and_first_references(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    out = curate.curate("streak flame post", Grammar(), catalog(tmp_path), pins=[{"id": "owl"}])
    ids = [e["id"] for e in out["elements"]]
    assert ids[0] == "owl" and "logo" in ids and "flame" in ids
    assert out["gaps"] == [] and len(out["references"]) >= 1 and out["fallback"] is True


# ── gaps ───────────────────────────────────────────────────────────────────
def test_gaps_are_searched_then_painted_then_asked(tmp_path, monkeypatch):
    store.create_brand("duo")
    cat = catalog(tmp_path) + [Asset(id="plan", name="super plan card", kind="ui-shot", tags=["subscription"])]
    store.save_catalog("duo", cat)
    sl = {"elements": [{"id": "owl", "name": "owl mascot", "why": "hero"}], "references": []}
    found = [{"need": "the super plan card", "must_be_real": True, "note": ""},
             {"need": "festival lanterns", "must_be_real": False, "note": ""},
             {"need": "partner logo of acme", "must_be_real": True, "note": ""}]
    routed, sl2 = gaps.route_gaps("duo", found, sl)
    assert [g["resolution"] for g in routed] == ["found", "paint", "ask"]
    assert routed[0]["asset_id"] == "plan" and "plan" in [e["id"] for e in sl2["elements"]]
    assert gaps.paint_list(routed) == ["festival lanterns"]
    assert sl["elements"] == [{"id": "owl", "name": "owl mascot", "why": "hero"}]  # input untouched


def test_a_gap_word_match_on_one_common_word_is_not_a_find(tmp_path):
    store.create_brand("duo")
    store.save_catalog("duo", catalog(tmp_path))
    routed, _ = gaps.route_gaps("duo", [{"need": "photo of our office mascot team", "must_be_real": True}],
                                {"elements": [], "references": []})
    assert routed[0]["resolution"] == "ask"


# ── the shortlist reaches the planner ──────────────────────────────────────
def test_the_shortlist_becomes_the_planners_pools(tmp_path):
    cat = catalog(tmp_path)
    cur = {"elements": [{"id": "owl", "why": "the hero"}], "references": [{"id": "r1", "borrow": "scale"}]}
    els = shortlist.element_pool(cur, cat)
    assert [e["id"] for e in els] == ["owl"] and els[0]["why"] == "the hero" and "colorway_group" in els[0]
    refs = shortlist.reference_pool(cur, cat)
    assert refs[0]["borrow"] == "scale" and refs[0]["style_card"]["device"] == "one huge object"
    rec = shortlist.reference_recipes(cur, cat)
    assert rec[0]["library_reference"] is True and rec[0]["device"] == "one huge object" and rec[0]["borrow"] == "scale"
