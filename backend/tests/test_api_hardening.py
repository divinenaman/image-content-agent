"""HTTP boundary: CORS, id validation, ingest roots, uploads, the canvas save."""
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, ingest_runner, main, store
from app.models import EditDraft, Job


@pytest.fixture
def client(monkeypatch):
    started = []
    monkeypatch.setattr(ingest_runner.flow, "ingest", lambda b, r, on_log=None: started.append((b, r)) or {})
    ingest_runner._state.clear()
    c = TestClient(main.app)
    c.started = started
    yield c
    ingest_runner._state.clear()


def png_bytes(color="white", size=(16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def make_job(tmp_path, status="done") -> dict:
    store.create_brand("duo", "Duo")
    bg = config.WORKSPACE / "bg.png"
    Image.new("RGB", (200, 200), "navy").save(bg)
    m = {"job_id": "job_1", "variant_id": "job_1_v1", "canvas": {"w": 200.0, "h": 200.0}, "ratio": "1:1",
         "design_src": str(bg),
         "layers": [{"type": "raster", "role": "background", "src": str(bg), "bbox": [0, 0, 200, 200]},
                    {"type": "shape", "role": "panel", "bbox": [10, 10, 50, 50], "style": {"fill": "#ff0000"}}]}
    mpath = store.job_dir("duo", "job_1") / "manifest.json"
    mpath.write_text(json.dumps(m))
    store.save_job("duo", Job(id="job_1", brand_id="duo", status=status,
                              edits=[EditDraft(id="generated", status="done", manifest=str(mpath))]))
    return m


# ── CORS ────────────────────────────────────────────────────────────────────
def preflight(c, origin):
    return c.options("/api/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})


def test_cors_allows_only_the_dev_frontend(client):
    assert preflight(client, "http://localhost:5173").headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-origin" not in preflight(client, "https://evil.example").headers


# ── ids ─────────────────────────────────────────────────────────────────────
def test_a_draft_path_traversal_is_refused(client, tmp_path):
    make_job(tmp_path)
    r = client.get("/api/brands/duo/jobs/job_1/manifest", params={"draft": "../../../../etc"})
    assert r.status_code == 400


@pytest.mark.parametrize("url", ["/api/brands/du.o/jobs", "/api/brands/duo/jobs/job.1",
                                 "/api/brands/duo/chats/a.b"])
def test_ids_with_dots_or_odd_characters_are_refused(client, url):
    store.create_brand("duo")
    assert client.get(url).status_code == 400


def test_a_get_for_an_unknown_brand_is_404_and_creates_nothing(client):
    for url in ("/api/brands/ghost", "/api/brands/ghost/tree", "/api/brands/ghost/jobs", "/api/brands/ghost/chats",
                "/api/brands/ghost/rules", "/api/brands/ghost/assets"):
        assert client.get(url).status_code == 404, url
    assert not (config.BRANDS_DIR / "ghost").exists()
    assert client.get("/api/brands/ghost/jobs/job_1").status_code == 404
    assert not (config.BRANDS_DIR / "ghost").exists()


# ── ingest ──────────────────────────────────────────────────────────────────
def test_ingest_refuses_a_root_outside_the_allowed_folders(client, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    r = client.post("/api/brands/duo/ingest", json={"root": str(outside)})
    assert r.status_code == 400
    r = client.post("/api/brands/duo/ingest", json={"root": str(config.WORKSPACE / ".." / "elsewhere")})
    assert r.status_code == 400
    assert not client.started


def test_ingest_refuses_a_root_with_too_many_files(client, monkeypatch):
    monkeypatch.setattr(config, "INGEST_MAX_FILES", 2)
    kit = config.WORKSPACE / "uploads" / "kit"
    kit.mkdir(parents=True)
    for i in range(3):
        (kit / f"{i}.png").write_bytes(png_bytes())
    assert client.post("/api/brands/duo/ingest", json={"root": str(kit)}).status_code == 400


def test_a_second_ingest_while_one_runs_is_409(client, monkeypatch):
    kit = config.WORKSPACE / "uploads" / "kit"
    kit.mkdir(parents=True)
    monkeypatch.setattr(ingest_runner.threading, "Thread",
                        lambda target, args, daemon: type("T", (), {"start": lambda s: None})())
    assert client.post("/api/brands/duo/ingest", json={"root": str(kit)}).status_code == 200
    assert ingest_runner.is_running("duo")  # running before the thread even starts
    assert client.post("/api/brands/duo/ingest", json={"root": str(kit)}).status_code == 409


def test_a_queued_ingest_gives_up_after_its_timeout(monkeypatch):
    ingest_runner._state["duo"] = {"running": True}
    ran = []
    monkeypatch.setattr(ingest_runner.flow, "ingest", lambda *a, **k: ran.append(a))
    ingest_runner.start_when_free("duo", "/x", wait_s=0.05, poll_s=0.01)
    import time

    time.sleep(0.2)
    assert not ran and ingest_runner._state["duo"] == {"running": True}
    ingest_runner._state.clear()


# ── uploads ─────────────────────────────────────────────────────────────────
def test_upload_keeps_two_files_with_the_same_name(client):
    files = [("files", ("logo.png", png_bytes("red"), "image/png")),
             ("files", ("logo.png", png_bytes("blue"), "image/png"))]
    r = client.post("/api/brands/duo/upload", files=files)
    assert r.status_code == 200 and r.json()["files"] == 2
    saved = sorted(p.name for p in (config.WORKSPACE / "uploads" / "duo").rglob("*.png"))
    assert saved == ["logo-1.png", "logo.png"]


def test_upload_refuses_a_file_over_the_size_cap(client, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_MAX_BYTES", 100)
    r = client.post("/api/brands/duo/upload", files=[("files", ("big.png", png_bytes(size=(200, 200)), "image/png"))])
    assert r.status_code == 413


# ── canvas save (PUT manifest) ──────────────────────────────────────────────
def test_a_saved_canvas_becomes_a_new_child_draft(client, tmp_path):
    m = make_job(tmp_path)
    m["layers"][1]["bbox"] = [100, 100, 50, 50]
    r = client.put("/api/brands/duo/jobs/job_1/manifest", params={"draft": "generated"}, json=m)
    assert r.status_code == 200
    new = r.json()["draft"]
    assert new.startswith("edit-") and new != "generated"
    got = client.get("/api/brands/duo/jobs/job_1/manifest", params={"draft": new}).json()
    assert got["layers"][1]["bbox"] == [100, 100, 50, 50]
    draft = next(e for e in store.load_job("duo", "job_1").edits if e.id == new)
    assert (draft.kind, draft.parent, draft.status) == ("manual", "generated", "done")
    preview = Image.open(draft.image).convert("RGB")
    assert preview.getpixel((120, 120)) == (255, 0, 0)  # the moved panel, rendered where the canvas has it
    # the parent is untouched
    parent = client.get("/api/brands/duo/jobs/job_1/manifest", params={"draft": "generated"}).json()
    assert parent["layers"][1]["bbox"] == [10, 10, 50, 50]


@pytest.mark.parametrize("body", [{"layers": "nope"}, {"canvas": {}}, {"layers": [{"type": "blob"}]}])
def test_a_canvas_save_without_a_layers_list_is_400(client, tmp_path, body):
    make_job(tmp_path)
    assert client.put("/api/brands/duo/jobs/job_1/manifest", json=body).status_code == 400


def test_a_canvas_save_checks_ids_parent_and_job_state(client, tmp_path):
    m = make_job(tmp_path)
    url = "/api/brands/duo/jobs/job_1/manifest"
    assert client.put(url, params={"draft": "../x"}, json=m).status_code == 400
    assert client.put(url, params={"draft": "nope"}, json=m).status_code == 404
    assert client.put("/api/brands/duo/jobs/job_404/manifest", json=m).status_code == 404
    store.mutate_job("duo", "job_1", lambda j: setattr(j, "status", "composing"))
    assert client.put(url, json=m).status_code == 409


# ── absolute paths from another machine ─────────────────────────────────────
def test_a_moved_workspace_path_resolves_by_its_workspace_suffix():
    real = config.WORKSPACE / "brands" / "duo" / "assets" / "a.png"
    real.parent.mkdir(parents=True)
    real.write_bytes(png_bytes())
    stale = "/Users/someone/old/checkout/workspace/brands/duo/assets/a.png"
    assert store.resolve_workspace_path(stale) == str(real)
    assert store.resolve_workspace_path("/nowhere/x.png") == "/nowhere/x.png"
    assert store.resolve_workspace_path(str(real)) == str(real)


def test_the_api_works_with_no_brands_folder_at_all(client):
    import shutil

    shutil.rmtree(config.BRANDS_DIR)
    assert client.get("/api/brands").json() == []
    with TestClient(main.app) as c:  # startup recreates it
        assert config.BRANDS_DIR.is_dir()
        assert c.post("/api/brands", json={"id": "fresh"}).status_code == 200


def test_ingest_without_a_root_reads_the_workspace_assets_folder(client):
    config.ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    r = client.post("/api/brands/duo/ingest", json={})
    assert r.status_code == 200
    assert r.json()["root"] == str(config.ASSETS_DIR.resolve())


def test_ingest_refuses_a_brand_kit_folder_beside_the_repo(client, monkeypatch):
    monkeypatch.setattr(config, "ROOT", config.WORKSPACE.parent)
    kit = config.ROOT / "Brand Kit"
    kit.mkdir()
    assert client.post("/api/brands/duo/ingest", json={"root": str(kit)}).status_code == 400
