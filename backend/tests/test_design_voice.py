"""Brand design voice: how sober or expressive the brand designs, read once from its imagery."""
import json

from PIL import Image

from app import llm, store
from app.brief import fastplan, voice
from app.models import Asset, Cohort, CopyBlock, Grammar

GOOD = {"expressiveness": 2, "signature_devices": ["hairline grid", "one bold primary dot"],
        "rendering": "flat vector, crisp edges", "composition_habits": "wide margins, left-aligned stack",
        "type_attitude": "quiet geometric sans, tight hierarchy", "never": ["drop shadows", "gradients"]}


def png(tmp_path, name, color="white"):
    p = tmp_path / name
    Image.new("RGB", (8, 8), color).save(p)
    return str(p)


def test_old_grammar_files_load_without_a_voice():
    g = Grammar.model_validate({"brand": "Duo", "palette": []})
    assert g.design_voice == {}


def test_the_voice_is_clamped_and_trimmed():
    v = voice.clamp_voice({"expressiveness": "9", "signature_devices": ["a"] * 20 + [3, None],
                           "rendering": "x" * 900, "never": "not a list", "extra": "dropped"})
    assert v["expressiveness"] == 5
    assert len(v["signature_devices"]) <= 6 and all(isinstance(s, str) for s in v["signature_devices"])
    assert len(v["rendering"]) <= 300 and v["never"] == [] and "extra" not in v
    assert voice.clamp_voice({"expressiveness": 0})["expressiveness"] == 1
    assert voice.clamp_voice("nonsense") == {}
    assert voice.clamp_voice({"expressiveness": "loud"}) == {}


def test_one_vision_call_over_at_most_six_images(tmp_path, monkeypatch):
    paths = [png(tmp_path, f"r{i}.png") for i in range(9)]
    calls = []

    def vision(system, parts, **k):
        calls.append((system, parts, k))
        return json.dumps(GOOD)

    monkeypatch.setattr(llm, "chat_vision", vision)
    out = voice.extract_design_voice(paths, Grammar(brand="Duo", art_style="flat vector"))
    assert len(calls) == 1
    assert sum(1 for p in calls[0][1] if p.get("type") == "image_url") == 6
    assert "expressiveness" in calls[0][0] and "never" in calls[0][0]
    assert out == GOOD


def test_no_images_means_no_call(monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    assert voice.extract_design_voice([], Grammar()) == {}


def test_references_first_then_the_logo_when_refs_are_few(tmp_path):
    ref = Asset(id="ref1", name="ad", kind="single", cls="reference", png=png(tmp_path, "a.png"))
    logo = Asset(id="logo", name="logo", kind="logo", cls="element", png=png(tmp_path, "l.png"))
    charm = Asset(id="charm", name="charm", kind="charm", cls="element", png=png(tmp_path, "c.png"))
    ghost = Asset(id="ghost", name="gone", kind="single", cls="reference", png=str(tmp_path / "missing.png"))
    assert voice.voice_images([charm, logo, ghost, ref]) == [ref.png, logo.png, charm.png]
    many = [Asset(id=f"r{i}", name="r", kind="single", cls="reference", png=png(tmp_path, f"m{i}.png")) for i in range(8)]
    assert voice.voice_images(many + [logo]) == [a.png for a in many[:6]]


def test_planning_extracts_a_missing_voice_once_and_saves_it(tmp_path, monkeypatch):
    store.create_brand("duo", "Duo")
    ref = Asset(id="ref1", name="ad", kind="single", cls="reference", png=png(tmp_path, "a.png"))
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps(GOOD))
    g = Grammar(brand="Duo")
    assert voice.ensure_design_voice("duo", g, [ref]) == GOOD
    assert store.load_grammar("duo").design_voice == GOOD
    g2 = Grammar(brand="Duo", design_voice={"expressiveness": 4})
    assert voice.ensure_design_voice("duo", g2, [ref]) == {"expressiveness": 4}  # already known: no call


def test_a_failing_voice_extraction_never_blocks_planning(tmp_path, monkeypatch):
    ref = Asset(id="ref1", name="ad", kind="single", cls="reference", png=png(tmp_path, "a.png"))
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert voice.ensure_design_voice("duo", Grammar(), [ref]) == {}


DESIGN = {"name": "x", "copy": {"headline": "Go"}, "expressiveness": {"level": 7, "why": "festival launch"},
          "placements": [{"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.2], "content": "Go"}]}


def test_the_director_gets_the_voice_and_states_its_expressiveness(monkeypatch):
    monkeypatch.setattr(fastplan, "ideate", lambda *a, **k: [])
    flame = Asset(id="flame", name="flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    calls = []
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: calls.append((s, json.loads(u))) or json.dumps(DESIGN))
    out = fastplan.plan_cohorts_llm("duo", "Festival launch poster", Grammar(brand="Duo", design_voice=GOOD), n=1)
    system, payload = calls[0]
    assert payload["design_voice"] == GOOD
    assert "expressiveness" in system and "restraint" in system and "stock" in system
    assert out[0].expressiveness.level == 5 and out[0].expressiveness.why == "festival launch"


def test_a_missing_expressiveness_stays_empty():
    c = Cohort(id="i", name="n", copy=CopyBlock(headline="h"))
    assert c.expressiveness is None
    assert fastplan._expressiveness({"level": "x"}) is None
    assert fastplan._expressiveness({"level": 0, "why": "corporate"}).level == 1


def test_ingest_reads_the_voice_and_a_failure_leaves_it_empty(tmp_path, monkeypatch):
    from app.ingest import pipeline

    store.create_brand("duo", "Duo")
    ref = Asset(id="ref1", name="ad", kind="single", cls="reference", png=png(tmp_path, "a.png"))
    logs = []
    g = Grammar()
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    pipeline._read_design_voice("duo", g, [ref], logs.append)
    assert g.design_voice == {} and "design voice skipped" in logs[-1]
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps(GOOD))
    pipeline._read_design_voice("duo", g, [ref], logs.append)
    assert g.design_voice == GOOD and "expressiveness 2/5" in logs[-1]
