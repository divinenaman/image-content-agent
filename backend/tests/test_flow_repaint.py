"""A variant whose first review finds painted lettering or artefacts is painted
again, once, background-first with no reference; the readability pass runs
when its module exists and never sinks a variant."""
from io import BytesIO
from types import SimpleNamespace

from PIL import Image

from app import flow, llm, store
from app.compose import backing
from app.layout import onbg, refine
from app.models import Brief, CopyBlock, Job, Placement, Variant


def brief():
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Hi"), trajectory="layout",
                 bg_story="a park", placements=[
                     Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.5, 0.1], content="Hi",
                               style={"color": "#111111"})])


def png_bytes():
    buf = BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, format="PNG")
    return buf.getvalue()


def test_readability_is_skipped_quietly_when_its_module_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(flow, "_readability_fn", lambda: None)
    job = Job(id="j", brand_id="b", use_case="x")
    assert flow._readability_pass(job, "v1", str(tmp_path / "bg.png"), brief(), "b") == []


def test_readability_runs_with_the_catalog_and_palette_and_logs_its_notes(monkeypatch, tmp_path):
    seen = {}

    def enforce(bg, b, catalog, palette):
        seen.update(bg=bg, catalog=catalog, palette=palette)
        return ["headline ink -> #FFFFFF"]

    monkeypatch.setattr(flow, "_readability_fn", lambda: enforce)
    monkeypatch.setattr(store, "load_catalog", lambda b: ["asset"])
    b = brief()
    b.palette = ["#58CC02"]
    job = Job(id="j", brand_id="b", use_case="x")
    flow._readability_pass(job, "v1", "bg.png", b, "b")
    assert seen == {"bg": "bg.png", "catalog": ["asset"], "palette": ["#58CC02"]}
    assert any("headline ink" in m for m in job.log)


def test_a_failing_readability_pass_is_logged_not_raised(monkeypatch):
    monkeypatch.setattr(flow, "_readability_fn", lambda: (lambda *a: 1 / 0))
    monkeypatch.setattr(store, "load_catalog", lambda b: [])
    job = Job(id="j", brand_id="b", use_case="x")
    assert flow._readability_pass(job, "v1", "bg.png", brief(), "b") == []
    assert any("readability skipped" in m for m in job.log)


def test_flagged_reviews_need_a_repaint():
    assert flow._repaint_reason({"lettering": True, "artefacts": False}) == "lettering"
    assert flow._repaint_reason({"lettering": False, "artefacts": True}) == "artefacts"
    assert flow._repaint_reason({"lettering": False, "artefacts": False}) == ""
    assert flow._repaint_reason(None) == ""


def test_a_flagged_variant_is_repainted_background_first_with_no_reference(monkeypatch, tmp_path):
    seen = {"refs": "unset"}

    def generate_image(prompt, ref_paths=None, size="1024x1024", **kw):
        seen["prompt"], seen["refs"] = prompt, ref_paths
        return png_bytes()

    def review(bg, b, cat, workdir, vid, render, rounds=None, **kw):
        seen["rounds"], seen["trajectory"] = rounds, b.trajectory
        out = refine.ReviewNotes(["rubric round 1: every check passed"])
        out.flags = {"lettering": False, "artefacts": False}
        return out

    monkeypatch.setattr(llm, "generate_image", generate_image)
    monkeypatch.setattr(llm, "edit_image", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no reference")))
    monkeypatch.setattr(onbg, "vision_place", lambda *a, **k: None)
    monkeypatch.setattr(onbg, "place", lambda bg, b: b.placements)
    monkeypatch.setattr(store, "load_catalog", lambda b: [])
    monkeypatch.setattr(store, "load_grammar", lambda b: None)
    monkeypatch.setattr(flow, "_settle_layout", lambda b, bid, known_fails=None: [])
    monkeypatch.setattr(backing, "fit_logo_colorway", lambda *a: [])
    monkeypatch.setattr(flow, "_readability_fn", lambda: None)
    monkeypatch.setattr(refine, "refine", lambda *a, **k: (_ for _ in ()).throw(AssertionError("rubric judge")))
    monkeypatch.setattr(flow, "rubric_review", review)  # the repaint is background-first: the rubric reviews it
    job = Job(id="j", brand_id="b", use_case="x")
    b = brief()
    variant = Variant(id="j_v1", trajectory="layout", fill_error="old")
    ctx = SimpleNamespace(job=job, bid="b", jdir=tmp_path, grammar=None, stage=lambda vid, t: None)
    flags = flow._repaint_clean(ctx, "j_v1", variant, b, tmp_path / "j_v1_bg.png", str(tmp_path / "c.png"), "lettering")
    assert flags == {"lettering": False, "artefacts": False}
    assert not seen["refs"] and "a park" in seen["prompt"]
    assert seen["rounds"] == 1 and seen["trajectory"] == "bg"
    assert b.trajectory == variant.trajectory == "bg" and variant.fill_error == "" and variant.ref_image == ""
    assert any("repaint" in m and "lettering" in m for m in job.log)


def test_the_copy_check_logs_its_move_and_never_sinks_a_variant(monkeypatch, tmp_path):
    job = Job(id="j", brand_id="b", use_case="x")
    monkeypatch.setattr(onbg, "settle_copy", lambda bg, b: ["copy moved off busy paint"])
    assert flow._settle_copy(job, "v1", "bg.png", brief()) == ["copy moved off busy paint"]
    assert any("copy moved" in line for line in job.log)

    def broken(bg, b):
        raise OSError("unreadable painting")

    monkeypatch.setattr(onbg, "settle_copy", broken)
    assert flow._settle_copy(job, "v1", "bg.png", brief()) == []
    assert any("copy check skipped" in line for line in job.log)


def test_painted_copy_under_the_full_reference_is_painted_again_with_the_art_reference(monkeypatch, tmp_path):
    from app.compose import ghost

    job = Job(id="j", brand_id="b", use_case="x")
    calls = []
    results = iter([["headline"], []])
    monkeypatch.setattr(ghost, "painted_copy", lambda *a, **k: next(results))

    def fake_fill(b, bg, brand_id="", workdir=None, on_prepared=None, reference=None):
        calls.append(reference)
        return str(bg), "art prompt", str(tmp_path / "guide.png")

    monkeypatch.setattr(flow, "fill_background", fake_fill)
    v = Variant(id="v1")
    first = flow._painted_copy(job, "v1", "bg.png", brief(), "b", tmp_path)
    left = flow._refill_without_copy(job, "v1", v, brief(), tmp_path / "bg.png", "b", tmp_path, None, first)
    assert first == ["headline"] and left == [] and calls == ["art"]
    assert v.fill_prompt == "art prompt"
    assert any("lettering" in line for line in job.log)


def test_a_failed_art_repaint_keeps_the_first_painting_and_its_flag(monkeypatch, tmp_path):
    job = Job(id="j", brand_id="b", use_case="x")

    def boom(*a, **k):
        raise RuntimeError("quota")

    monkeypatch.setattr(flow, "fill_background", boom)
    v = Variant(id="v1", fill_prompt="full prompt")
    left = flow._refill_without_copy(job, "v1", v, brief(), tmp_path / "bg.png", "b", tmp_path, None, ["headline"])
    assert left == ["headline"] and v.fill_prompt == "full prompt"
