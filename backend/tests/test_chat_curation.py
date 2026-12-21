"""Chat: the director curates before planning, asks for real assets it lacks, and the user pins and uploads."""
import io
import json
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import chat, chat_curation, chat_pins, chat_questions, flow, ingest_runner, llm, main, store
from app.brief import shortlist, style_cards
from app.ingest import roles
from app.models import Asset


def png_bytes(size=(16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, "white").save(buf, "PNG")
    return buf.getvalue()


class Now(threading.Thread):  # background steps run inline, so tests see their result
    def start(self):
        self.run()


@pytest.fixture
def ws(tmp_path, monkeypatch):
    store.create_brand("duo", "Duo")
    p = tmp_path / "owl.png"
    Image.new("RGB", (16, 16), "green").save(p)
    store.save_catalog("duo", [
        Asset(id="owl", name="owl mascot", kind="charm", png=str(p)),
        Asset(id="logo", name="wordmark", kind="logo", png=str(p)),
        Asset(id="ref", name="giant ad", kind="photo-scene", cls="reference", png=str(p), style_card={"name": "x", "device": "y"}),
    ])
    for mod in (chat, chat_curation, chat_pins):
        monkeypatch.setattr(mod, "threading", SimpleNamespace(Thread=Now, Lock=threading.Lock))
    monkeypatch.setattr(chat, "watch_job", lambda *a: None)
    monkeypatch.setattr(chat, "POLL_S", 0.0)
    return tmp_path


@pytest.fixture
def client(ws, monkeypatch):
    started = []
    monkeypatch.setattr(ingest_runner.flow, "ingest", lambda b, r, on_log=None: started.append((b, r)) or {})
    monkeypatch.setattr(main.chat_mod, "watch_ingest", lambda *a: None)
    ingest_runner._state.clear()
    c = TestClient(main.app)
    c.started = started
    c.chat_id = chat.create_chat("duo")["id"]
    yield c
    ingest_runner._state.clear()


def curation_reply(gaps):
    return json.dumps({"elements": [{"id": "owl", "why": "the hero"}], "references": [{"id": "ref", "borrow": "scale"}],
                       "gaps": gaps})


def starters(seen):
    def create(b, brief, ratio, n, typeset=""):
        return flow.create_job(b, brief, ratio, n).id

    def plan(job_id, b):
        seen.append(shortlist.current_curation())
        job = store.load_job(b, job_id)
        job.status = "planned"
        job.plans = [SimpleNamespace()]  # truthy: the card moves on
        return job

    return {"create": create, "plan": plan, "run": None, "edit": None, "curate": chat_curation.curate_for_proposal}


def proposal(chat_id):
    return chat.post("duo", chat_id, "step", "post", step="Design proposal", kind="proposal",
                     brief="owl festival post", ratio="1:1", variants=1, status="pending")["id"]


def msg(chat_id, msg_id):
    return next(m for m in chat.load_chat("duo", chat_id)["messages"] if m["id"] == msg_id)


def approve_with_gap(monkeypatch, chat_id, seen):
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: curation_reply(
        [{"need": "festival lanterns", "must_be_real": False}, {"need": "partner acme badge", "must_be_real": True}]))
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no vision")))
    pid = proposal(chat_id)
    chat.approve_proposal("duo", chat_id, pid, starters(seen))
    q = next(m for m in chat.load_chat("duo", chat_id)["messages"] if m.get("kind") == "question")
    return pid, q


# ── curation before planning ────────────────────────────────────────────────
def test_the_proposal_card_shows_the_shortlist_and_gaps_and_waits_for_a_real_asset(ws, monkeypatch):
    c, seen = chat.create_chat("duo"), []
    pid, q = approve_with_gap(monkeypatch, c["id"], seen)
    card = msg(c["id"], pid)
    assert seen == [] and card["status"] == "planning"
    assert [e["id"] for e in card["shortlist"]["elements"]] == ["owl", "logo"]
    assert card["shortlist"]["elements"][0]["png"] and card["shortlist"]["references"][0]["borrow"] == "scale"
    assert [(g["need"], g["resolution"]) for g in card["gaps"]] == [("festival lanterns", "paint"), ("partner acme badge", "ask")]
    assert (q["options"], q["allow_text"], q["blocking"], q["status"]) == (["Upload it", "Go without"], True, True, "open")
    assert q["role"] == "assistant" and "partner acme badge" in q["question"]


def test_go_without_drops_the_need_and_plans_with_the_shortlist(ws, monkeypatch):
    c, seen = chat.create_chat("duo"), []
    pid, q = approve_with_gap(monkeypatch, c["id"], seen)
    chat_curation.answer("duo", c["id"], q["id"], "Go without", starters(seen))
    assert msg(c["id"], q["id"])["status"] == "answered" and msg(c["id"], q["id"])["answer"] == "Go without"
    assert chat.load_chat("duo", c["id"])["messages"][-1]["role"] in ("user", "step", "assistant")
    assert len(seen) == 1 and msg(c["id"], pid)["status"] == "planned"
    cur = seen[0]
    assert [e["id"] for e in cur["elements"]][:1] == ["owl"] and cur["paint_in_scene"] == ["festival lanterns"]
    assert not cur.get("directions")


def test_a_free_text_answer_is_direction_for_the_planner(ws, monkeypatch):
    c, seen = chat.create_chat("duo"), []
    pid, q = approve_with_gap(monkeypatch, c["id"], seen)
    chat_curation.answer("duo", c["id"], q["id"], "use a generic handshake instead", starters(seen))
    assert seen and "use a generic handshake instead" in seen[0]["directions"][0]


def test_upload_it_waits_for_the_upload_then_plans_with_it_pinned(ws, monkeypatch):
    c, seen = chat.create_chat("duo"), []
    pid, q = approve_with_gap(monkeypatch, c["id"], seen)
    chat_curation.answer("duo", c["id"], q["id"], "Upload it", starters(seen))
    assert seen == [] and msg(c["id"], pid)["status"] == "planning"
    assert chat.load_chat("duo", c["id"])["messages"][-1]["role"] == "assistant"
    pins = chat_pins.save_chat_upload("duo", c["id"], [("badge.png", ".png", png_bytes())])
    chat_curation.on_upload("duo", c["id"], starters(seen))
    assert len(seen) == 1 and pins[0]["id"] in [e["id"] for e in seen[0]["elements"]]


def test_a_question_is_answered_once(ws, monkeypatch):
    c, seen = chat.create_chat("duo"), []
    _, q = approve_with_gap(monkeypatch, c["id"], seen)
    chat_curation.answer("duo", c["id"], q["id"], "Go without", starters(seen))
    with pytest.raises(chat_questions.QuestionError):
        chat_curation.answer("duo", c["id"], q["id"], "Go without", starters(seen))
    assert len(seen) == 1


def test_without_a_curate_starter_planning_is_unchanged(ws):
    c, seen = chat.create_chat("duo"), []
    pid = proposal(c["id"])
    s = starters(seen)
    del s["curate"]
    chat.approve_proposal("duo", c["id"], pid, s)
    assert seen == [None] and msg(c["id"], pid)["status"] == "planned"


def test_a_failing_curation_never_blocks_the_plan(ws, monkeypatch):
    c, seen = chat.create_chat("duo"), []
    pid = proposal(c["id"])
    s = starters(seen)
    s["curate"] = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
    chat.approve_proposal("duo", c["id"], pid, s)
    assert msg(c["id"], pid)["status"] == "planned"


# ── the agent's tools ───────────────────────────────────────────────────────
def test_ask_user_posts_a_question_card_and_ends_the_turn(ws, monkeypatch):
    c = chat.create_chat("duo")
    chat.post("duo", c["id"], "user", "make something")

    def agent(system, user, tools, dispatch, should_stop=None, **kw):
        assert {"ask_user", "curate_assets", "pin_asset"} <= {t["function"]["name"] for t in tools}
        dispatch("ask_user", {"question": "Who is it for?", "options": ["Kids", "Adults"], "allow_text": True})
        assert should_stop()
        return "", []

    monkeypatch.setattr(llm, "run_agent", agent)
    chat.reply("duo", c["id"], {})
    msgs = chat.load_chat("duo", c["id"])["messages"]
    q = msgs[-1]
    assert (q["kind"], q["question"], q["options"], q["status"]) == ("question", "Who is it for?", ["Kids", "Adults"], "open")


def test_at_most_three_questions_before_a_proposal(ws):
    c = chat.create_chat("duo")
    run = chat._dispatch("duo", c["id"], {})
    for _ in range(3):
        assert not run("ask_user", {"question": "q?"}).startswith("error")
    assert run("ask_user", {"question": "q?"}).startswith("error")


def test_pin_asset_and_curate_assets_tools(ws, monkeypatch):
    c = chat.create_chat("duo")
    run = chat._dispatch("duo", c["id"], {})
    assert "owl" in run("pin_asset", {"asset_id": "owl"})
    assert run("pin_asset", {"asset_id": "../x"}).startswith("error")
    assert chat.load_chat("duo", c["id"])["context"]["pins"][0]["id"] == "owl"
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: curation_reply([{"need": "a cake", "must_be_real": False}]))
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: "{}")
    out = run("curate_assets", {"request": "birthday post"})
    m = chat.load_chat("duo", c["id"])["messages"][-1]
    assert m["kind"] == "shortlist" and m["gaps"][0]["resolution"] == "paint" and "owl" in out
    assert not [x for x in chat.load_chat("duo", c["id"])["messages"] if x.get("kind") == "proposal"]


def test_find_assets_results_carry_ids(ws):
    c = chat.create_chat("duo")
    out = chat._dispatch("duo", c["id"], {})("find_assets", {"query": "owl"})
    m = chat.load_chat("duo", c["id"])["messages"][-1]
    assert m["assets"][0] == {"id": "owl", "name": "owl mascot", "png": m["assets"][0]["png"]} and "owl" in out


# ── API ─────────────────────────────────────────────────────────────────────
def test_pins_api(client):
    base = f"/api/brands/duo/chats/{client.chat_id}/pins"
    r = client.post(base, json={"asset_id": "owl"})
    assert r.status_code == 200 and r.json()["pins"][0] == {"id": "owl", "name": "owl mascot", "cls": "element",
                                                           "png": r.json()["pins"][0]["png"]}
    assert client.post(base, json={"asset_id": "nope"}).status_code == 404
    assert client.post(base, json={"asset_id": "a/b"}).status_code == 400
    assert client.get(f"/api/brands/duo/chats/{client.chat_id}").json()["context"]["pins"][0]["id"] == "owl"
    assert client.delete(f"{base}/owl").json() == {"pins": []}


def test_answer_api_resumes_the_agent(client, monkeypatch):
    replies = []
    monkeypatch.setattr(main.chat_mod, "reply", lambda *a: replies.append(a))
    q = chat_questions.post_question("duo", client.chat_id, "Who is it for?", ["Kids"], allow_text=False)
    url = f"/api/brands/duo/chats/{client.chat_id}/messages/{q['id']}/answer"
    assert client.post(url, json={"answer": "Robots"}).status_code == 400  # not an option, no free text
    r = client.post(url, json={"answer": "Kids"})
    assert r.status_code == 200
    msgs = chat.load_chat("duo", client.chat_id)["messages"]
    assert msgs[-1]["role"] == "user" and msgs[-1]["text"] == "Kids"
    assert next(m for m in msgs if m["id"] == q["id"])["status"] == "answered"
    for _ in range(50):
        if replies:
            break
        threading.Event().wait(0.02)
    assert replies
    assert client.post(url, json={"answer": "Kids"}).status_code == 409


def test_patch_asset_class_locks_it_and_cards_a_reference(client, monkeypatch):
    monkeypatch.setattr(style_cards, "describe_style_card", lambda p: {"name": "Card", "device": "d"})
    r = client.patch("/api/brands/duo/assets/owl", json={"cls": "reference"})
    assert r.status_code == 200
    body = r.json()
    assert (body["cls"], body["role_lock"], body["style_card"]["name"]) == ("reference", "user", "Card")
    assert client.patch("/api/brands/duo/assets/nope", json={"cls": "element"}).status_code == 404
    assert client.patch("/api/brands/duo/assets/owl", json={"cls": "scene"}).status_code == 422
    listed = {a["id"]: a for a in client.get("/api/brands/duo/assets").json()}
    assert listed["owl"]["role_lock"] == "user" and listed["logo"]["role_lock"] == "auto" and listed["logo"]["style_card"] == {}


def upload(client, files, **data):
    return client.post(f"/api/brands/duo/chats/{client.chat_id}/upload", files=files, data=data)


def test_a_saved_reference_upload_is_ingested_with_the_users_choice(client):
    r = upload(client, [("files", ("ad.png", png_bytes(), "image/png"))], use_as="reference", save="true")
    assert r.status_code == 200 and client.started
    assert roles.read_forced(__import__("pathlib").Path(client.started[0][1])) == "reference"


def test_a_saved_upload_defaults_to_an_asset(client):
    assert upload(client, [("files", ("a.png", png_bytes(), "image/png"))]).status_code == 200
    assert roles.read_forced(__import__("pathlib").Path(client.started[0][1])) == "element"


def test_an_svg_cannot_be_a_reference(client):
    r = upload(client, [("files", ("a.svg", b"<svg/>", "image/svg+xml"))], use_as="reference", save="true")
    assert r.status_code == 400 and not client.started
    assert upload(client, [("files", ("a.png", png_bytes(), "image/png"))], use_as="scene").status_code == 400


def test_a_chat_only_asset_is_pinned_and_kept_out_of_the_library(client):
    r = upload(client, [("files", ("../badge.png", png_bytes(), "image/png"))], use_as="asset", save="false")
    assert r.status_code == 200 and not client.started
    pin = chat.load_chat("duo", client.chat_id)["context"]["pins"][0]
    assert pin["kind"] == "upload" and pin["name"] == "badge.png" and ".." not in pin["path"]
    assert store.get_asset("duo", pin["id"]).chat_id == client.chat_id
    assert pin["id"] not in {a["id"] for a in client.get("/api/brands/duo/assets").json()}


def test_the_old_reference_flag_still_keeps_it_chat_only(client):
    r = upload(client, [("files", ("a.png", png_bytes(), "image/png"))], as_reference="true")
    assert r.status_code == 200 and not client.started
    assert chat.load_chat("duo", client.chat_id)["context"]["pending_refs"]


def test_the_agent_loop_stops_when_asked(monkeypatch):
    calls = []

    class Msg(SimpleNamespace):
        pass

    def complete(role, model, **kw):
        calls.append(1)
        tc = SimpleNamespace(id="t1", function=SimpleNamespace(name="ask_user", arguments="{}"))
        return SimpleNamespace(choices=[SimpleNamespace(message=Msg(content="", tool_calls=[tc]))])

    monkeypatch.setattr(llm, "_complete", complete)
    monkeypatch.setattr(llm, "_use_nvidia", lambda: True)
    stop = {"v": False}
    out = llm.chat_agent("s", "u", [{"type": "function"}], lambda n, a: stop.update(v=True) or "ok",
                         should_stop=lambda: stop["v"])
    assert out == "" and len(calls) == 1


def test_a_search_with_no_hits_posts_no_empty_card(ws):
    """The agent may search several times; an empty search adds no
    '0 matching assets' card to the chat, and tells the agent not to retry
    when the brand has no assets at all."""
    store.create_brand("bare", "Bare")
    c = chat.create_chat("bare")
    run = chat._dispatch("bare", c["id"], {})
    for q in ("logo", "photos", "anything"):
        out = run("find_assets", {"query": q})
    assert not [m for m in chat.load_chat("bare", c["id"])["messages"] if m.get("step") == "Brand assets"]
    assert "no assets" in out and "do not search again" in out
