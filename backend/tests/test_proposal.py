"""Proposal → plan → generate: nothing is planned or painted without the user's approval."""
import threading
from types import SimpleNamespace

import pytest

from app import chat, config, flow, store
from app.brief import plan_edit
from app.models import Asset, CopyBlock, Cohort, Placement, SlotFill


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BRANDS_DIR", tmp_path / "brands")
    (tmp_path / "brands").mkdir()
    store.create_brand("duo", "Duo")

    class Now(threading.Thread):  # background steps run inline, so tests see their result
        def start(self):
            self.run()

    # only the chat module's threads run inline: the test client needs real ones
    monkeypatch.setattr(chat, "threading", SimpleNamespace(Thread=Now, Lock=threading.Lock))
    monkeypatch.setattr(chat, "watch_job", lambda *a: None)
    return tmp_path


def cohort(name="Streak hero") -> Cohort:
    return Cohort(
        id="idea_1", name=name, image_plan="a giant flame", bg_prompt="sunny park",
        copy=CopyBlock(headline="Five minutes a day", cta="Start now"),
        placements=[
            Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.8, 0.2], content="Five minutes a day"),
            Placement(kind="image", role="logo", rect=[0.1, 0.85, 0.2, 0.1], asset_id="logo"),
            Placement(kind="image", role="charm", rect=[0.3, 0.4, 0.4, 0.3], asset_id="flame"),
            Placement(kind="text", role="cta", rect=[0.3, 0.75, 0.4, 0.08], content="Start now"),
        ],
        slots=[SlotFill(role="logo", asset_id="logo", why="brand mark"), SlotFill(role="charm", asset_id="flame", why="streak")],
    )


def proposal(ratio="4:5", variants=2):
    c = chat.create_chat("duo")
    m = chat.post("duo", c["id"], "step", "flyer", step="Design proposal", kind="proposal",
                  brief="summer flyer", ratio=ratio, variants=variants, status="pending")
    return c["id"], m["id"]


def starters(calls):
    def create(b, brief, ratio, n, typeset=""):
        job = flow.create_job(b, brief, ratio, n)
        calls["create"] = (brief, ratio, n)
        return job.id

    def plan(job_id, b):
        job = store.load_job(b, job_id)
        job.plans, job.status = [cohort(f"idea {i + 1}") for i in range(job.n_variants)], "planned"
        store.save_job(b, job)
        return job

    return {"create": create, "plan": plan, "run": lambda b, j, r: calls.setdefault("run", j), "edit": None}


def card(chat_id, msg_id):
    return next(m for m in chat.load_chat("duo", chat_id)["messages"] if m["id"] == msg_id)


def test_approving_plans_with_the_users_ratio_and_count_but_paints_nothing(ws):
    chat_id, msg_id = proposal()
    calls = {}
    job_id = chat.approve_proposal("duo", chat_id, msg_id, starters(calls), ratio="9:16", variants=3)
    assert calls["create"] == ("summer flyer", "9:16", 3)
    assert "run" not in calls
    assert card(chat_id, msg_id)["status"] == "planned" and card(chat_id, msg_id)["job_id"] == job_id
    assert len(store.load_job("duo", job_id).plans) == 3


def test_a_proposal_is_approved_once(ws):
    chat_id, msg_id = proposal()
    chat.approve_proposal("duo", chat_id, msg_id, starters({}))
    with pytest.raises(chat.ProposalError):
        chat.approve_proposal("duo", chat_id, msg_id, starters({}))


def test_a_failed_plan_shows_on_the_card(ws):
    chat_id, msg_id = proposal()
    s = starters({})
    s["plan"] = lambda job_id, b: (_ for _ in ()).throw(RuntimeError("model down"))
    chat.approve_proposal("duo", chat_id, msg_id, s)
    assert card(chat_id, msg_id)["status"] == "failed" and "model down" in card(chat_id, msg_id)["error"]


def test_generate_paints_the_plan_with_the_users_edits(ws, monkeypatch):
    monkeypatch.setattr(store, "load_catalog", lambda b: [Asset(id=i, name=i, kind="charm") for i in ("logo", "flame", "owl")])
    chat_id, msg_id = proposal(variants=1)
    calls = {}
    s = starters(calls)
    job_id = chat.approve_proposal("duo", chat_id, msg_id, s, variants=1)
    chat.generate_from_plan("duo", chat_id, msg_id, [{"variant": 0, "texts": {"0": "Learn in 5"}, "assets": {"2": "owl"}}], s)
    job = store.load_job("duo", job_id)
    assert calls["run"] == job_id and card(chat_id, msg_id)["status"] == "generating"
    assert job.plans[0].copy.headline == "Learn in 5" and job.plans[0].placements[2].asset_id == "owl"
    with pytest.raises(chat.ProposalError):  # once only
        chat.generate_from_plan("duo", chat_id, msg_id, [], s)


def test_a_bad_edit_changes_nothing_and_starts_nothing(ws, monkeypatch):
    monkeypatch.setattr(store, "load_catalog", lambda b: [Asset(id="logo", name="logo", kind="logo")])
    chat_id, msg_id = proposal(variants=1)
    calls = {}
    s = starters(calls)
    chat.approve_proposal("duo", chat_id, msg_id, s, variants=1)
    with pytest.raises(plan_edit.PlanEditError):
        chat.generate_from_plan("duo", chat_id, msg_id, [{"variant": 0, "assets": {"2": "not-in-kit"}}], s)
    assert "run" not in calls and card(chat_id, msg_id)["status"] == "planned"


# ── plan edits (pure) ──────────────────────────────────────────────────────
def test_editing_copy_updates_the_piece_and_the_copy_block():
    out = plan_edit.apply_edit(cohort(), {"texts": {"3": "Join today"}, "image_plan": "owl in snow"}, set())
    assert out.placements[3].content == "Join today" and out.copy.cta == "Join today"
    assert out.image_plan == "owl in snow"
    assert cohort().copy.cta == "Start now"  # the original is untouched


def test_removing_an_asset_drops_its_piece_and_slot():
    out = plan_edit.apply_edit(cohort(), {"assets": {"2": ""}}, {"logo", "flame"})
    assert [p.asset_id for p in out.placements if p.kind == "image"] == ["logo"]
    assert [s.asset_id for s in out.slots] == ["logo"]


def test_a_swapped_asset_keeps_its_place():
    out = plan_edit.apply_edit(cohort(), {"assets": {"2": "owl"}}, {"owl"})
    assert out.placements[2].asset_id == "owl" and out.placements[2].rect == [0.3, 0.4, 0.4, 0.3]
    assert out.slots[1].why == "chosen by the user"


@pytest.mark.parametrize("edit", [
    {"texts": {"1": "x"}},          # piece 1 is an image
    {"texts": {"9": "x"}},          # no such piece
    {"texts": {"0": "  "}},         # empty text
    {"assets": {"0": "logo"}},      # piece 0 is text
    {"assets": {"1": "unknown"}},   # not in the kit
])
def test_edits_that_do_not_fit_are_refused(edit):
    with pytest.raises(plan_edit.PlanEditError):
        plan_edit.apply_edit(cohort(), edit, {"logo", "flame"})


def test_an_edit_for_a_missing_variant_is_refused():
    with pytest.raises(plan_edit.PlanEditError):
        plan_edit.apply_edits([cohort()], [{"variant": 3}], set())


# ── flow ───────────────────────────────────────────────────────────────────
def test_plan_job_saves_concepts_without_painting(ws, monkeypatch):
    seen = {}
    monkeypatch.setattr(flow, "plan_cohorts_llm", lambda *a, **k: seen.update(k) or [cohort()])
    job = flow.create_job("duo", "summer flyer", "9:16", 1)
    out = flow.plan_job(job.id, "duo")
    assert out.status == "planned" and out.plans[0].name == "Streak hero"
    assert seen["ratio"] == "9:16"
    assert not any(store.job_dir("duo", job.id).glob("*.png"))


def test_plan_job_failure_marks_the_job_failed(ws, monkeypatch):
    monkeypatch.setattr(flow, "plan_cohorts_llm", lambda *a, **k: [])
    job = flow.create_job("duo", "summer flyer", "1:1", 1)
    out = flow.plan_job(job.id, "duo")
    assert out.status == "failed" and "no usable concept" in out.error


# ── HTTP ───────────────────────────────────────────────────────────────────
def test_the_api_refuses_a_bad_ratio_and_a_second_approval(ws, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setattr(main, "CHAT_STARTERS", starters({}))
    client = TestClient(main.app)
    chat_id, msg_id = proposal()
    url = f"/api/brands/duo/chats/{chat_id}/proposals/{msg_id}"
    assert client.post(f"{url}/approve", json={"ratio": "3:2"}).status_code == 400
    assert client.post(f"{url}/approve", json={"ratio": "1:1", "variants": 1}).status_code == 200
    again = client.post(f"{url}/approve", json={})
    assert again.status_code == 409 and "planned" in again.json()["detail"]
    bad = client.post(f"{url}/generate", json={"edits": [{"variant": 0, "texts": {"1": "x"}}]})
    assert bad.status_code == 400


def test_the_design_language_and_composition_can_be_edited():
    base = cohort().model_copy(update={"design_language": {"mood": "calm"}})
    out = plan_edit.apply_edit(base, {"design_language": {"mood": "loud and playful"}, "composition": "all centred"}, set())
    assert out.design_language["mood"] == "loud and playful" and out.composition == "all centred"
    with pytest.raises(plan_edit.PlanEditError):
        plan_edit.apply_edit(base, {"design_language": {"budget": "x"}}, set())
