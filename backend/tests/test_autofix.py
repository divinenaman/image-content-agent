"""Auto-fix placement from the UI: one judge pass on a draft's layers makes a new
child draft; the parent is untouched and each layer keeps its own box shape."""
import re
import json

from fastapi.testclient import TestClient
from PIL import Image

from app import autofix, edits, llm, store
from app.main import app
from app.models import Brief, CopyBlock, EditDraft, Job, Variant


def manifest(tmp_path):
    bg = tmp_path / "bg.png"
    Image.new("RGB", (1000, 1000), "white").save(bg)
    return {
        "job_id": "job_x", "variant_id": "job_x_v2", "canvas": {"w": 1000.0, "h": 1000.0}, "ratio": "1:1",
        "design_src": str(bg),
        "layers": [
            {"type": "raster", "role": "background", "src": str(bg), "bbox": [0, 0, 1000, 1000]},
            {"type": "text", "role": "headline", "content": "New Year", "bbox": [500, 500, 400, 100], "style": {}},
            {"type": "image", "role": "art", "asset_id": "trophy", "bbox": [100, 100, 150, 150], "style": {}},
            {"type": "image", "role": "logo", "asset_id": "logo", "bbox": [700, 50, 200, 80], "style": {}},
        ],
    }


def setup_job(tmp_path):
    m = manifest(tmp_path)
    jdir = store.job_dir("demo", "job_x")
    jdir.mkdir(parents=True, exist_ok=True)
    mpath = jdir / "edits" / "v2" / "manifest.json"
    edits.save_manifest(mpath, m)
    plan = Brief(job_id="job_x", use_case="x", ratio="1:1", copy=CopyBlock(headline="New Year"),
                 image_plan="The trophy sits on the floating shelf.")
    job = Job(id="job_x", brand_id="demo", status="done", selected="job_x_v1",
              variants=[Variant(id="job_x_v1", trajectory="layout"),
                        Variant(id="job_x_v2", trajectory="bg", brief=plan)],
              edits=[EditDraft(id="v2", status="done", manifest=str(mpath), image=m["design_src"]),
                     EditDraft(id="edit-1", parent="v2", status="done", manifest=str(mpath))])
    store.save_job("demo", job)
    return mpath


def fake_services(monkeypatch, answer):
    seen = []

    def chat_vision(system, parts, **kw):
        seen.append(parts[0]["text"])
        return answer

    monkeypatch.setattr(llm, "chat_vision", chat_vision)
    monkeypatch.setattr(llm, "img_part", lambda p, detail="high": {"type": "image"})
    monkeypatch.setattr(edits, "preview_of", lambda m, bg, out: Image.new("RGB", (8, 8)).save(out) or str(out))
    monkeypatch.setattr("app.flow.ensure_variant_drafts", lambda b, j: None)
    monkeypatch.setattr("app.flow.ensure_finalized", lambda b, j: None)
    monkeypatch.setattr(store, "load_catalog", lambda b: [])
    return seen


def test_a_draft_traces_back_to_its_variant(tmp_path):
    setup_job(tmp_path)
    job = store.load_job("demo", "job_x")
    assert autofix.variant_of(job, "edit-1").id == "job_x_v2"
    assert autofix.variant_of(job, "generated").id == "job_x_v1"


def test_autofix_makes_a_child_draft_and_leaves_the_parent(tmp_path, monkeypatch):
    mpath = setup_job(tmp_path)
    seen = fake_services(monkeypatch, '{"ok": false, "fixes": [{"id": "art1", "x": 0.3, "y": 0.2, "scale": 0.8}]}')
    before = mpath.read_text()
    d = autofix.create_autofix_draft("demo", "job_x", "edit-1")
    assert re.fullmatch(r"edit-[0-9a-f]{8}", d.id) and d.parent == "edit-1" and d.kind == "autofix" and d.status == "done"
    assert "floating shelf" in seen[0]  # the variant's plan reaches the judge
    assert mpath.read_text() == before
    art = next(l for l in json.loads(open(d.manifest).read())["layers"] if l.get("asset_id") == "trophy")
    assert [round(v, 3) for v in art["bbox"]] == [300.0, 200.0, 120.0, 120.0]
    assert store.load_job("demo", "job_x").status == "done"


def test_the_api_starts_it_and_refuses_while_the_job_is_busy(tmp_path, monkeypatch):
    setup_job(tmp_path)
    started = []
    monkeypatch.setattr("app.main.threading.Thread",
                        lambda target, args, daemon: type("T", (), {"start": lambda s: started.append(args)})())
    c = TestClient(app)
    assert c.post("/api/brands/demo/jobs/job_x/autofix", json={"parent": "v2"}).status_code == 200
    assert started and started[0][2] == "v2"
    job = store.load_job("demo", "job_x")
    job.status = "editing"
    store.save_job("demo", job)
    assert c.post("/api/brands/demo/jobs/job_x/autofix", json={"parent": "v2"}).status_code == 409
    assert c.post("/api/brands/demo/jobs/nope/autofix", json={}).status_code == 404


def test_a_repeat_autofix_tells_the_judge_what_was_refused_last_time(tmp_path, monkeypatch):
    setup_job(tmp_path)
    job = store.load_job("demo", "job_x")
    job.edits[1].notes = ["refine: refused logo: [0.03, 0.03, 0.80, 0.19] overlaps art2"]
    store.save_job("demo", job)
    seen = fake_services(monkeypatch, '{"ok": true}')
    autofix.create_autofix_draft("demo", "job_x", "edit-1")
    assert "logo: [0.03, 0.03, 0.80, 0.19] overlaps art2" in seen[0]
