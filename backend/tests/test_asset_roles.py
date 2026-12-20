"""The user's element/reference choice is locked; references carry a style card."""
import json

from PIL import Image

from app import llm, store
from app.brief import style_cards
from app.ingest import groups, roles
from app.models import Asset

CARD = {"format": "ad", "name": "Giant object", "device": "one huge object", "layout": "centred",
        "typography": "stacked", "colour": "two tones", "picture": "matte 3D", "why": "scale surprise",
        "mood": "playful", "tags": ["3D", "Bold", "x" * 80]}


def png(tmp_path, name="scene", size=(1024, 1024)):
    p = tmp_path / f"{name}.png"
    Image.new("RGB", size, (250, 235, 230)).save(p)
    return str(p)


def test_a_user_locked_class_survives_reclassification(tmp_path):
    a = Asset(id="s", name="scene", kind="single", png=png(tmp_path), cls="element", role_lock="user")
    groups.enrich_classification([a])
    assert a.cls == "element"  # a full-bleed scene would be auto-classed reference
    b = Asset(id="t", name="scene", kind="single", png=png(tmp_path, "t"))
    groups.enrich_classification([b])
    assert b.cls == "reference"


def test_reingest_keeps_the_users_class_and_the_card(tmp_path):
    prev = [Asset(id="a", name="a", kind="single", cls="reference", role_lock="user", style_card=CARD)]
    fresh = [Asset(id="a", name="a", kind="single", cls="element"), Asset(id="b", name="b", kind="single")]
    roles.keep_user_roles(fresh, prev)
    assert (fresh[0].cls, fresh[0].role_lock, fresh[0].style_card) == ("reference", "user", CARD)
    assert fresh[1].role_lock == "auto"


def test_a_forced_role_applies_to_uploaded_files_not_extracted_pieces(tmp_path):
    roles.write_forced(tmp_path, "reference")
    assert roles.read_forced(tmp_path) == "reference"
    top = Asset(id="u_a", name="a", kind="single")
    piece = Asset(id="u_a__e1", name="logo", kind="logo", usage="Extracted logo element from 'a'")
    roles.apply_forced([top, piece], "reference")
    assert (top.cls, top.role_lock) == ("reference", "user")
    assert piece.role_lock == "auto"


def test_an_unknown_forced_role_is_ignored(tmp_path):
    (tmp_path / roles.ROLES_FILE).write_text('{"cls": "../etc"}')
    assert roles.read_forced(tmp_path) == ""
    (tmp_path / roles.ROLES_FILE).write_text("not json")
    assert roles.read_forced(tmp_path) == ""


def test_a_style_card_is_the_recipe_plus_mood_and_tags():
    card = style_cards.clamp_style_card(CARD)
    assert card["device"] == "one huge object" and card["mood"] == "playful"
    assert card["tags"] == ["3d", "bold"]  # lowercased, overlong dropped
    assert style_cards.clamp_style_card({"mood": "x"}) == {}


def test_style_cards_are_made_for_references_only_and_bounded(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: calls.append(1) or json.dumps(CARD))
    refs = [Asset(id=f"r{i}", name="r", kind="single", cls="reference", png=png(tmp_path, f"r{i}")) for i in range(3)]
    el = Asset(id="e", name="e", kind="logo", cls="element", png=png(tmp_path, "e"))
    made = style_cards.ensure_style_cards([*refs, el], limit=2)
    assert made == 2 and len(calls) == 2
    assert refs[0].style_card["name"] == "Giant object" and not el.style_card and not refs[2].style_card


def test_a_failed_card_leaves_it_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    r = Asset(id="r", name="r", kind="single", cls="reference", png=png(tmp_path))
    assert style_cards.ensure_style_cards([r]) == 0 and r.style_card == {}


def test_backfill_persists_cards_into_the_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps(CARD))
    store.create_brand("duo")
    store.save_catalog("duo", [Asset(id="r", name="r", kind="single", cls="reference", png=png(tmp_path))])
    out = style_cards.backfill("duo", store.load_catalog("duo"), limit=8)
    assert out[0].style_card["name"] == "Giant object"
    assert store.get_asset("duo", "r").style_card["name"] == "Giant object"


def run_kit(tmp_path, monkeypatch, forced=""):
    from app.ingest import classify, pipeline

    kit = tmp_path / "upload1"
    kit.mkdir(exist_ok=True)
    Image.new("RGB", (64, 64), "white").save(kit / "ad.png")
    if forced:
        roles.write_forced(kit, forced)
    item = {"file": "ad.png", "kind": "single", "name": "ad", "cls": "element",
            "extractions": [{"role": "logo", "name": "their logo", "bbox": [0, 0, 0.5, 0.5]}]}
    monkeypatch.setattr(classify, "classify_batch", lambda chunk, root: [item])
    monkeypatch.setattr(classify, "tighten_crops", lambda crops: {})
    monkeypatch.setattr(pipeline, "describe_art_style", lambda refs: "flat")
    monkeypatch.setattr(pipeline, "_read_design_voice", lambda *a: None)
    monkeypatch.setattr(style_cards, "describe_style_card", lambda p: dict(CARD))
    store.create_brand("duo")
    pipeline.run_ingest("duo", str(kit))
    return {a.id: a for a in store.load_catalog("duo")}


def test_a_forced_reference_upload_is_locked_carded_and_not_mined_for_logos(tmp_path, monkeypatch):
    cat = run_kit(tmp_path, monkeypatch, "reference")
    top = cat["upload1_ad"]
    assert (top.cls, top.role_lock, top.style_card["name"]) == ("reference", "user", "Giant object")
    assert not [a for a in cat if "__e" in a]  # another brand's logo never becomes our element


def test_reingest_never_overwrites_a_user_class(tmp_path, monkeypatch):
    run_kit(tmp_path, monkeypatch)
    store.update_asset("duo", "upload1_ad", lambda a: (setattr(a, "cls", "reference"), setattr(a, "role_lock", "user")))
    cat = run_kit(tmp_path, monkeypatch)
    assert (cat["upload1_ad"].cls, cat["upload1_ad"].role_lock) == ("reference", "user")
