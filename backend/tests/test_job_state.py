"""Job state: atomic writes, guarded claims, restart recovery, failure reporting."""
import json
import logging
import threading

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import chat, config, edits, jobguard, main, store
from app.models import EditDraft, Job, Manifest


def no_threads(monkeypatch):
    started = []
    monkeypatch.setattr("app.main.threading.Thread",
                        lambda target, args, daemon: type("T", (), {"start": lambda s: started.append((target, args))})())
    return started


def job(status="done", **kw) -> Job:
    j = Job(id="job_1", brand_id="duo", status=status,
            edits=[EditDraft(id="generated", status="done", manifest="m.json")], **kw)
    store.save_job("duo", j)
    return j


# ── atomic writes ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("write", [
    lambda p: store._write_json(p, {"a": 2}),
    lambda p: edits.save_manifest(p, {"a": 2}),
])
def test_a_failed_write_leaves_the_old_file_whole(tmp_path, monkeypatch, write):
    d = tmp_path / "out"
    d.mkdir()
    p = d / "f.json"
    p.write_text('{"a": 1}')

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", boom)
    with pytest.raises(OSError):
        write(p)
    assert json.loads(p.read_text()) == {"a": 1}
    assert [x.name for x in d.iterdir()] == ["f.json"]  # no temp file left behind


def test_chat_writes_are_atomic(monkeypatch):
    store.create_brand("duo")
    c = chat.create_chat("duo")
    monkeypatch.setattr("os.replace", lambda a, b: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        chat.post("duo", c["id"], "user", "hi")
    assert chat.load_chat("duo", c["id"])["messages"] == []


# ── claims ──────────────────────────────────────────────────────────────────
def test_mutate_job_serialises_concurrent_changes():
    job()

    def add(i):
        store.mutate_job("duo", "job_1", lambda j: j.log.append(str(i)))

    ts = [threading.Thread(target=add, args=(i,)) for i in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(store.load_job("duo", "job_1").log, key=int) == [str(i) for i in range(20)]


def test_only_one_edit_can_claim_a_job_and_ids_are_unique():
    job()
    eid, prev = jobguard.claim_edit("duo", "job_1", "generated", "bigger")
    assert prev == "done" and eid.startswith("edit-") and not eid[5:].isdigit()
    with pytest.raises(jobguard.JobBusy):
        jobguard.claim_edit("duo", "job_1", "generated", "again")
    store.mutate_job("duo", "job_1", lambda j: setattr(j, "status", "done"))
    eid2, _ = jobguard.claim_edit("duo", "job_1", "generated", "again")
    assert eid2 != eid


def test_the_edit_api_returns_409_while_busy_and_404_for_a_missing_parent(monkeypatch):
    no_threads(monkeypatch)
    job()
    c = TestClient(main.app)
    url = "/api/brands/duo/jobs/job_1/edits"
    assert c.post(url, json={"parent": "nope", "instruction": "x"}).status_code == 404
    r = c.post(url, json={"instruction": "x"})
    assert r.status_code == 200 and r.json()["edit_id"].startswith("edit-")
    assert c.post(url, json={"instruction": "y"}).status_code == 409
    assert c.post("/api/brands/duo/jobs/job_1/autofix", json={}).status_code == 409


def test_a_late_edit_merges_into_the_job_instead_of_overwriting_it(monkeypatch):
    job()
    eid, prev = jobguard.claim_edit("duo", "job_1", "generated", "bigger")
    # something else lands on the job while the edit is still painting
    store.mutate_job("duo", "job_1", lambda j: j.edits.append(EditDraft(id="edit-other", status="done")))
    monkeypatch.setattr(main.flow, "ensure_finalized", lambda b, j: None)
    monkeypatch.setattr(main, "_make_edit", lambda *a: {"image": "p.png", "manifest": "m2.json", "notes": ["ok"]})
    main.create_edit_draft("duo", "job_1", "generated", "bigger", eid, prev)
    j = store.load_job("duo", "job_1")
    assert {e.id for e in j.edits} == {"generated", "edit-other", eid}
    assert j.status == "done" and next(e for e in j.edits if e.id == eid).status == "done"


def test_the_chat_edit_tool_goes_through_the_same_claim(monkeypatch):
    store.create_brand("duo")
    job(status="composing")
    c = chat.create_chat("duo")
    chat.set_context("duo", c["id"], job_id="job_1", draft="generated")
    monkeypatch.setattr("app.flow.ensure_variant_drafts", lambda b, j: None)
    out = chat._dispatch("duo", c["id"], main.CHAT_STARTERS)("edit", {"instruction": "bigger"})
    assert out.startswith("error") and "composing" in out
    assert [e.id for e in store.load_job("duo", "job_1").edits] == ["generated"]


def test_run_refuses_a_job_that_is_running_or_editing(monkeypatch):
    started = no_threads(monkeypatch)
    c = TestClient(main.app)
    for status in ("composing", "editing", "planning"):
        job(status=status)
        assert c.post("/api/brands/duo/jobs/job_1/run", json={}).status_code == 409, status
    for status in ("done", "failed", "planned"):
        job(status=status)
        assert c.post("/api/brands/duo/jobs/job_1/run", json={}).status_code == 200, status
    assert len(started) == 3


# ── failures and restarts ───────────────────────────────────────────────────
def test_a_failed_edit_restores_the_job_status_and_tells_the_chat(monkeypatch):
    store.create_brand("duo")
    job()
    c = chat.create_chat("duo")
    jobguard.claim_status("duo", "job_1", ("done",), "editing")

    def runner(b, j, p):
        raise RuntimeError("model down")

    main._edit_safe("duo", "job_1", "generated", "", runner, "done", c["id"])
    j = store.load_job("duo", "job_1")
    assert j.status == "done" and "model down" in j.error
    assert "model down" in chat.load_chat("duo", c["id"])["messages"][-1]["text"]


def test_a_failed_edit_never_marks_a_failed_job_done():
    job(status="failed")
    eid = "edit-x"
    store.mutate_job("duo", "job_1", lambda j: (j.edits.append(EditDraft(id=eid, status="running")),
                                                setattr(j, "status", "editing")))
    main._edit_safe("duo", "job_1", "generated", "", lambda *a: 1 / 0, "failed", "", eid)
    j = store.load_job("duo", "job_1")
    assert j.status == "failed" and next(e for e in j.edits if e.id == eid).status == "failed"


def test_startup_marks_interrupted_jobs_failed_and_frees_edits():
    store.create_brand("duo")
    store.save_job("duo", Job(id="job_a", brand_id="duo", status="composing"))
    store.save_job("duo", Job(id="job_b", brand_id="duo", status="editing",
                              edits=[EditDraft(id="edit-1", status="running")]))
    store.save_job("duo", Job(id="job_c", brand_id="duo", status="planned"))
    with TestClient(main.app):
        pass
    a, b, c = (store.load_job("duo", i) for i in ("job_a", "job_b", "job_c"))
    assert (a.status, a.error) == ("failed", "interrupted (server restart)")
    assert b.status == "done" and b.edits[0].status == "failed"
    assert c.status == "planned"


def test_get_job_does_not_write_when_nothing_changes(monkeypatch):
    job()
    writes = []
    monkeypatch.setattr(store, "save_job", lambda *a: writes.append(a))
    assert TestClient(main.app).get("/api/brands/duo/jobs/job_1").status_code == 200
    assert writes == []


def test_get_job_backfills_the_generated_draft_once():
    store.save_job("duo", Job(id="job_1", brand_id="duo", status="done"))
    (store.job_dir("duo", "job_1") / "manifest.json").write_text('{"design_src": "bg.png"}')
    c = TestClient(main.app)
    first = c.get("/api/brands/duo/jobs/job_1").json()
    second = c.get("/api/brands/duo/jobs/job_1").json()
    assert [e["id"] for e in first["edits"]] == ["generated"] == [e["id"] for e in second["edits"]]


def test_a_proposal_whose_job_cannot_be_created_is_marked_failed():
    store.create_brand("duo")
    c = chat.create_chat("duo")
    msg = chat.post("duo", c["id"], "step", "x", kind="proposal", brief="a flyer", status="pending")

    def create(*a, **k):
        raise OSError("disk full")

    with pytest.raises(chat.ProposalError):
        chat.approve_proposal("duo", c["id"], msg["id"], {"create": create})
    card = next(m for m in chat.load_chat("duo", c["id"])["messages"] if m["id"] == msg["id"])
    assert card["status"] == "failed" and "disk full" in card["error"]


def test_watch_edit_follows_its_own_draft_and_stops_on_failure(monkeypatch):
    store.create_brand("duo")
    monkeypatch.setattr(chat, "POLL_S", 0.0)
    c = chat.create_chat("duo")
    store.save_job("duo", Job(id="job_1", brand_id="duo", status="done", edits=[
        EditDraft(id="edit-mine", status="failed", notes=["model down"]),
        EditDraft(id="edit-newer", status="done", instruction="someone else's"),
    ]))
    chat.watch_edit("duo", c["id"], "job_1", "edit-mine")
    msgs = chat.load_chat("duo", c["id"])["messages"]
    assert len(msgs) == 1 and "model down" in msgs[0]["text"]


def test_watch_edit_stops_when_no_edit_is_running_any_more(monkeypatch):
    store.create_brand("duo")
    monkeypatch.setattr(chat, "POLL_S", 0.0)
    monkeypatch.setattr(chat, "WATCH_LIMIT_S", 5)
    c = chat.create_chat("duo")
    job()
    chat.watch_edit("duo", c["id"], "job_1", "", {"generated"})  # returns at once: nothing to wait for
    assert chat.load_chat("duo", c["id"])["messages"] == []


# ── swallowed errors are logged ─────────────────────────────────────────────
def test_a_missing_image_layer_is_logged_with_its_path(tmp_path, caplog):
    from app.fidelity.render import render_composite

    bg = tmp_path / "bg.png"
    Image.new("RGB", (50, 50)).save(bg)
    m = Manifest(job_id="j", variant_id="v", canvas={"w": 50, "h": 50},
                 layers=[{"type": "image", "role": "logo", "src": "/gone/logo.png", "bbox": [0, 0, 10, 10]}])
    with caplog.at_level(logging.WARNING):
        render_composite(str(bg), m, str(tmp_path / "out.png"))
    assert "/gone/logo.png" in caplog.text


def test_a_failed_classifier_is_logged(monkeypatch, caplog):
    monkeypatch.setattr(edits.llm, "chat_agent", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("503")))
    with caplog.at_level(logging.WARNING):
        edits.classify_edit("make the headline bigger", {"canvas": {"w": 10, "h": 10}, "layers": []})
    assert "heuristic" in caplog.text
