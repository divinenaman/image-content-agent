"""The chat shows what planning is doing: each stage is written on the
proposal card while the plan runs, and the card says when planning began."""
from types import SimpleNamespace

from app import chat, store
from app.brief import progress


def test_report_without_a_listener_does_nothing():
    progress.report("pitching ideas")  # no error, nowhere to send it


def test_report_reaches_the_listener_of_its_block_only():
    seen = []
    with progress.reporting(seen.append):
        progress.report("pitching ideas")
    progress.report("after the block")
    assert seen == ["pitching ideas"]


def test_a_failing_listener_never_breaks_planning():
    def broken(stage):
        raise OSError("disk full")

    with progress.reporting(broken):
        progress.report("pitching ideas")


def test_run_plan_writes_each_stage_on_the_card():
    store.create_brand("duo", "Duo")
    cid = chat.create_chat("duo")["id"]
    card = chat.post("duo", cid, "step", "", kind="proposal", status="planning")
    stages = []

    def plan(job_id, brand_id):
        progress.report("pitching ideas")
        stages.append(next(m for m in chat.load_chat("duo", cid)["messages"] if m["id"] == card["id"])["stage"])
        return SimpleNamespace(status="planned", plans=[1], error="")

    chat.run_plan("duo", cid, card["id"], "job_x", {"plan": plan}, [])
    assert stages == ["pitching ideas"]
    done = next(m for m in chat.load_chat("duo", cid)["messages"] if m["id"] == card["id"])
    assert done["status"] == "planned" and not done.get("stage")


def test_approving_stamps_when_planning_began(monkeypatch):
    store.create_brand("duo", "Duo")
    cid = chat.create_chat("duo")["id"]
    card = chat.post("duo", cid, "step", "", kind="proposal", status="pending", brief="a winter post")
    monkeypatch.setattr(chat.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: None))
    chat.approve_proposal("duo", cid, card["id"], {"create": lambda *a, **k: "job_x"})
    m = next(m for m in chat.load_chat("duo", cid)["messages"] if m["id"] == card["id"])
    assert m["status"] == "planning" and m["planning_since"] > 0
