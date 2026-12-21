"""Style references the user drops into the chat: stored with the chat, described once, pitched first."""
import io
import json
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import chat, config, flow, ingest_runner, llm, main, store
from app.brief import fastplan, references
from app.models import Grammar


def png_bytes(color="white", size=(16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def client(monkeypatch):
    started = []
    monkeypatch.setattr(ingest_runner.flow, "ingest", lambda b, r, on_log=None: started.append((b, r)) or {})
    ingest_runner._state.clear()
    store.create_brand("duo", "Duo")
    c = TestClient(main.app)
    c.started = started
    c.chat_id = chat.create_chat("duo")["id"]
    yield c
    ingest_runner._state.clear()


def upload(client, files, as_reference=True):
    data = {"as_reference": "true"} if as_reference else {}
    return client.post(f"/api/brands/duo/chats/{client.chat_id}/upload", files=files, data=data)


# ── upload ──────────────────────────────────────────────────────────────────
def test_a_reference_is_kept_with_the_chat_not_the_brand_kit(client):
    r = upload(client, [("files", ("../../evil.png", png_bytes(), "image/png"))])
    assert r.status_code == 200, r.text
    refs = chat.load_chat("duo", client.chat_id)["context"]["pending_refs"]
    assert len(refs) == 1
    path = config.brand_path("duo") / "chats" / "refs" / client.chat_id
    assert refs[0]["path"].startswith(str(path)) and ".." not in refs[0]["path"]
    assert refs[0]["name"] == "evil.png"
    assert client.started == [] and store.load_catalog("duo") == []
    last = chat.load_chat("duo", client.chat_id)["messages"][-1]
    assert last["role"] == "user" and last["images"][0]["path"] == refs[0]["path"]


def test_a_reference_must_be_a_real_raster_image(client):
    assert upload(client, [("files", ("x.png", b"not an image", "image/png"))]).status_code == 400
    assert upload(client, [("files", ("x.svg", b"<svg/>", "image/svg+xml"))]).status_code == 400
    assert upload(client, [("files", ("x.txt", b"hi", "text/plain"))]).status_code == 400
    assert not (chat.load_chat("duo", client.chat_id)["context"].get("pending_refs"))


def test_a_reference_over_the_size_cap_is_refused(client, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_MAX_BYTES", 100)
    assert upload(client, [("files", ("big.png", png_bytes(size=(200, 200)), "image/png"))]).status_code == 413


def test_pending_references_are_capped(client):
    for _ in range(3):
        upload(client, [("files", ("a.png", png_bytes(), "image/png")), ("files", ("b.png", png_bytes(), "image/png"))])
    assert len(chat.load_chat("duo", client.chat_id)["context"]["pending_refs"]) == chat.MAX_REFS


def test_a_plain_upload_still_goes_to_the_brand_kit(client):
    r = upload(client, [("files", ("a.png", png_bytes(), "image/png"))], as_reference=False)
    assert r.status_code == 200 and client.started
    assert not chat.load_chat("duo", client.chat_id)["context"].get("pending_refs")


def test_a_pending_reference_can_be_removed(client):
    upload(client, [("files", ("a.png", png_bytes(), "image/png"))])
    ref = chat.load_chat("duo", client.chat_id)["context"]["pending_refs"][0]
    assert client.delete(f"/api/brands/duo/chats/{client.chat_id}/refs/{ref['id']}").status_code == 200
    assert chat.load_chat("duo", client.chat_id)["context"]["pending_refs"] == []
    assert client.delete(f"/api/brands/duo/chats/{client.chat_id}/refs/..%2Fx").status_code in (400, 404)


# ── describe ────────────────────────────────────────────────────────────────
def test_a_reference_is_described_in_the_recipe_shape(tmp_path, monkeypatch):
    p = tmp_path / "r.png"
    Image.new("RGB", (8, 8)).save(p)
    reply = {"format": "poster", "name": "Split Duotone", "device": "d", "layout": "l", "typography": "t",
             "colour": "c", "picture": "p", "composition": "tight crop", "lighting": "hard on-camera flash",
             "camera": "close, shallow focus", "texture": "film grain", "props": "glass, ice", "setting": "bar counter",
             "mood": "raw", "why": "w", "brand": "Nike", "copy": "Just do it"}
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: json.dumps(reply))
    out = references.describe_reference(str(p))
    assert out["format"] == "ad" and out["name"] == "Split Duotone"
    assert set(out) == {"format", "name", "device", "layout", "typography", "colour", "picture", "composition",
                        "lighting", "camera", "texture", "props", "setting", "mood", "why"}
    assert out["lighting"] == "hard on-camera flash"  # the design language, not only the craft
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert references.describe_reference(str(p)) == {}


def test_ideate_puts_user_references_first(monkeypatch):
    monkeypatch.setattr(fastplan, "recipes_for", lambda *a, **k: [{"id": "r1", "name": "Board"}])
    seen = []
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: seen.append((s, json.loads(u))) or json.dumps(
        {"ideas": [{"idea": "a", "recipe_id": "u1"}, {"idea": "b"}], "chosen": [0, 1]}))
    ref = {"id": "u1", "name": "User Split", "device": "split", "user_reference": True}
    out = fastplan.ideate("poster", Grammar(), [], 1, "", user_refs=[ref])
    system, payload = seen[0]
    assert payload["recipes"][0]["user_reference"] is True and payload["recipes"][1]["id"] == "r1"
    assert "user_reference" in system and "design language" in system
    assert "never copy their content, subjects" not in system  # a vibe to learn, not a subject to avoid
    assert out[0]["recipe"]["name"] == "User Split"


# ── approve → plan ──────────────────────────────────────────────────────────
@pytest.fixture
def inline(monkeypatch):
    class Now(threading.Thread):
        def start(self):
            self.run()

    monkeypatch.setattr(chat, "threading", SimpleNamespace(Thread=Now, Lock=threading.Lock))
    monkeypatch.setattr(chat, "watch_job", lambda *a: None)


def test_approval_uses_the_pending_references_once(inline, tmp_path, monkeypatch):
    store.create_brand("duo", "Duo")
    c = chat.create_chat("duo")
    chat.refs_dir("duo", c["id"]).mkdir(parents=True)
    p = chat.refs_dir("duo", c["id"]) / "abc.png"
    Image.new("RGB", (8, 8)).save(p)
    stray = tmp_path / "elsewhere.png"  # a path outside the chat's folder is never used
    Image.new("RGB", (8, 8)).save(stray)
    chat.set_context("duo", c["id"], pending_refs=[{"id": "abc", "path": str(p), "name": "r.png"},
                                                   {"id": "zzz", "path": str(stray), "name": "x.png"}])
    m = chat.post("duo", c["id"], "step", "flyer", kind="proposal", brief="summer flyer", ratio="4:5", variants=1,
                  status="pending")
    monkeypatch.setattr(references, "describe_reference", lambda path: {"name": "Ref", "device": "d", "format": "ad"})
    seen = {}

    def plan(job_id, b):
        seen["refs"] = fastplan.current_user_references()
        job = store.load_job(b, job_id)
        job.status = "failed"
        store.save_job(b, job)
        return job

    starters = {"create": lambda b, brief, ratio, n, typeset="": flow.create_job(b, brief, ratio, n).id, "plan": plan}
    chat.approve_proposal("duo", c["id"], m["id"], starters)
    assert seen["refs"] == [{"name": "Ref", "device": "d", "format": "ad", "id": "u1", "user_reference": True}]
    after = chat.load_chat("duo", c["id"])
    # this plan failed: the used reference goes back for the retry (never the stray)
    assert [r["path"] for r in after["context"]["pending_refs"]] == [str(p)]
    card = next(x for x in after["messages"] if x["id"] == m["id"])
    assert card["references"] == [str(p)]
    assert fastplan.current_user_references() is None  # never leaks into the next plan



def test_a_reference_upload_is_a_note_that_waits_for_no_reply(client):
    """The chat shows 'thinking' after a user message; a dropped reference is
    not a question, so its message is a note (no reply ever comes for it)."""
    assert upload(client, [("files", ("r.png", png_bytes(), "image/png"))]).status_code == 200
    last = chat.load_chat("duo", client.chat_id)["messages"][-1]
    assert last["role"] == "user" and last.get("note") is True


def test_a_failed_plan_gives_the_references_back_for_the_retry(client, monkeypatch):
    """The references are taken when a proposal is approved; when its plan
    fails they go back to pending, so the retried proposal still uses them."""
    assert upload(client, [("files", ("look.png", png_bytes(), "image/png"))]).status_code == 200
    cid = client.chat_id
    taken = chat._take_references("duo", cid)
    assert taken and not chat.load_chat("duo", cid)["context"]["pending_refs"]
    card = chat.post("duo", cid, "step", "", kind="proposal", status="planning")
    monkeypatch.setattr(chat, "_describe_references", lambda paths: [])
    starters = {"plan": lambda job_id, brand_id: (_ for _ in ()).throw(RuntimeError("model down"))}
    chat.run_plan("duo", cid, card["id"], "job_x", starters, taken)
    pending = chat.load_chat("duo", cid)["context"]["pending_refs"]
    assert [r["path"] for r in pending] == taken
    assert pending[0]["name"] == "look.png"


def test_a_successful_plan_keeps_the_references_used(client, monkeypatch):
    assert upload(client, [("files", ("look.png", png_bytes(), "image/png"))]).status_code == 200
    cid = client.chat_id
    taken = chat._take_references("duo", cid)
    card = chat.post("duo", cid, "step", "", kind="proposal", status="planning")
    monkeypatch.setattr(chat, "_describe_references", lambda paths: [])
    ok = SimpleNamespace(status="planned", plans=[1], error="")
    chat.run_plan("duo", cid, card["id"], "job_x", {"plan": lambda job_id, brand_id: ok}, taken)
    assert not chat.load_chat("duo", cid)["context"]["pending_refs"]


def test_a_reference_that_could_not_be_read_is_flagged_on_the_card(client, monkeypatch):
    """A reference whose description fails (e.g. the vision model is out of
    quota) is not silently dropped: the plan card says so."""
    assert upload(client, [("files", ("look.png", png_bytes(), "image/png"))]).status_code == 200
    cid = client.chat_id
    taken = chat._take_references("duo", cid)
    card = chat.post("duo", cid, "step", "", kind="proposal", status="planning")
    monkeypatch.setattr(references, "describe_reference", lambda p: {})
    ok = SimpleNamespace(status="planned", plans=[1], error="")
    chat.run_plan("duo", cid, card["id"], "job_x", {"plan": lambda job_id, brand_id: ok}, taken)
    m = next(x for x in chat.load_chat("duo", cid)["messages"] if x["id"] == card["id"])
    assert "could not be read" in m["ref_warning"]


def test_a_concept_on_a_user_reference_carries_its_design_language_to_the_painter(monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: seen.append(s) or "{}")
    ref = {"id": "u1", "name": "Flash Pour", "device": "d", "lighting": "hard flash", "user_reference": True}
    fastplan._design_one("post", [], [], "bold", Grammar(), 1, 1, concept={"idea": "x", "recipe": ref})
    assert "design language" in seen[0] and "lighting" in seen[0]
    fastplan._design_one("post", [], [], "bold", Grammar(), 1, 1, concept={"idea": "x", "recipe": {"id": "r1", "name": "Board"}})
    assert "not something to copy" in seen[-1]  # library recipes stay craft only


def test_the_critic_cannot_drop_every_idea_built_on_the_users_reference(monkeypatch):
    monkeypatch.setattr(fastplan, "recipes_for", lambda *a, **k: [{"id": "r1", "name": "Board"}])
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: json.dumps({"ideas": [
        {"idea": "lib a", "recipe_id": "r1"}, {"idea": "lib b", "recipe_id": "r1"}, {"idea": "on ref", "recipe_id": "u1"}]}))
    monkeypatch.setattr(fastplan, "_critic_choice", lambda ideas, *a, **k: ([0, 1], {}))
    ref = {"id": "u1", "name": "User Split", "device": "split", "user_reference": True}
    out = fastplan.ideate("post", Grammar(), [], 2, "", user_refs=[ref])
    assert [c["idea"] for c in out] == ["lib a", "on ref"]  # the critic's best, then the user's reference
    one = fastplan.ideate("post", Grammar(), [], 1, "", user_refs=[ref])
    assert [c["idea"] for c in one] == ["on ref"]  # a single variant is the one on the reference
