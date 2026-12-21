"""Brand chat: thread storage, agent tools and pipeline steps posted as messages."""
import json
from pathlib import Path

import pytest
from PIL import Image

from app import chat, config, llm, store
from app.models import EditDraft, Job, TrailItem, Variant


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BRANDS_DIR", tmp_path / "brands")
    monkeypatch.setattr(chat, "POLL_S", 0.0)
    (tmp_path / "brands").mkdir()
    store.create_brand("duo", "Duo")
    return tmp_path


def png(path: Path) -> str:
    Image.new("RGB", (8, 8), "white").save(path)
    return str(path)


def test_messages_persist_and_the_first_user_line_titles_the_chat(ws):
    c = chat.create_chat("duo")
    chat.post("duo", c["id"], "user", "Make a summer flyer")
    chat.post("duo", c["id"], "assistant", "On it.")
    again = chat.load_chat("duo", c["id"])
    assert [m["role"] for m in again["messages"]] == ["user", "assistant"]
    assert again["title"] == "Make a summer flyer"
    assert chat.list_chats("duo")[0]["messages"] == 2


def test_the_agent_proposes_a_design_and_starts_nothing(ws, monkeypatch):
    c = chat.create_chat("duo")
    chat.post("duo", c["id"], "user", "Make a summer streak flyer")

    def agent(system, user, tools, dispatch, **kw):
        names = {t["function"]["name"] for t in tools}
        assert "propose_design" in names and "generate" not in names
        out = dispatch("propose_design", {"brief": "summer streak flyer", "ratio": "4:5", "variants": 3})
        return f"Check and approve. ({out})", []

    monkeypatch.setattr(llm, "run_agent", agent)
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("nothing may start before approval"))
    chat.reply("duo", c["id"], {"create": boom, "plan": boom, "run": boom, "edit": boom})
    msgs = chat.load_chat("duo", c["id"])["messages"]
    card = next(m for m in msgs if m.get("kind") == "proposal")
    assert (card["brief"], card["ratio"], card["variants"], card["status"]) == ("summer streak flyer", "4:5", 3, "pending")
    assert msgs[-1]["role"] == "assistant"


def test_asset_search_matches_words_not_the_whole_phrase(ws, monkeypatch):
    from app.models import Asset

    cat = [Asset(id="l", name="wordmark", kind="logo", png="l.png", cls="element"),
           Asset(id="i", name="streak flame", kind="charm", png="i.png", cls="element", tags=["icon"]),
           Asset(id="s", name="park scene", kind="photo-scene", png="s.png", cls="reference")]
    monkeypatch.setattr(store, "load_catalog", lambda b: cat)
    assert {a.id for a in chat.search_assets("duo", "show the brand logos and icons")} == {"l", "i"}
    assert {a.id for a in chat.search_assets("duo", "unicorns")} == {"l", "i"}  # nothing matched: the elements


def test_edit_needs_a_finished_design(ws, monkeypatch):
    c = chat.create_chat("duo")
    out = chat._dispatch("duo", c["id"], {})("edit", {"instruction": "bigger headline"})
    assert out.startswith("error")


def test_the_model_being_down_still_gets_an_answer(ws, monkeypatch):
    c = chat.create_chat("duo")
    chat.post("duo", c["id"], "user", "hi")
    monkeypatch.setattr(llm, "run_agent", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("503")))
    chat.reply("duo", c["id"], {})
    assert "couldn't reach the model" in chat.load_chat("duo", c["id"])["messages"][-1]["text"]


def test_variant_slots_fill_in_as_each_step_lands(ws):
    folder = ws / "job"
    folder.mkdir()
    st = chat.variant_progress(folder, "job_9_v1")
    assert st == {"images": [], "final": "", "status": "planning"}
    png(folder / "job_9_v1_contact.png")
    png(folder / "job_9_v1_layout.png")
    st = chat.variant_progress(folder, "job_9_v1")
    assert [i["slot"] for i in st["images"]] == ["assets", "layout"] and st["status"] == "painting the background"
    png(folder / "job_9_v1_bg.png")
    png(folder / "job_9_v1_design.png")
    st = chat.variant_progress(folder, "job_9_v1")  # a composite on disk is not final until the variant is done
    assert st["final"] == "" and st["status"] == "composing"
    done = Variant(id="job_9_v1", status="done", image=str(folder / "job_9_v1_design.png"))
    assert chat.variant_progress(folder, "job_9_v1", done)["final"].endswith("job_9_v1_design.png")


def test_the_variant_card_carries_the_prompt_the_painter_got(ws):
    folder = ws / "job"
    folder.mkdir()
    painting = Variant(id="job_9_v1", status="composing", fill_prompt="A cup of espresso.\nNO TEXT.")
    assert chat.variant_progress(folder, "job_9_v1", painting)["fill_prompt"] == "A cup of espresso.\nNO TEXT."
    done = Variant(id="job_9_v1", status="done", image=png(folder / "d.png"), fill_prompt="A cup of espresso.")
    assert chat.variant_progress(folder, "job_9_v1", done)["fill_prompt"] == "A cup of espresso."
    assert "fill_prompt" not in chat.variant_progress(folder, "job_9_v1", Variant(id="job_9_v1", status="composing"))


def test_a_run_shows_its_variant_cards_as_soon_as_concepts_are_planned(ws, monkeypatch):
    from app import flow

    monkeypatch.setattr(flow, "ensure_variant_drafts", lambda b, j: None)
    c = chat.create_chat("duo")
    job = Job(id="job_9", brand_id="duo", status="done", selected="job_9_v2",
              trail=[TrailItem(stage="brief", label="layout specs locked", notes=["Streak hero [gain]", "Calm study [proof]"])], n_variants=2)
    folder = store.job_dir("duo", "job_9")
    for i in (1, 2):
        png(folder / f"job_9_v{i}_contact.png")
        png(folder / f"job_9_v{i}_layout.png")
    job.variants = [Variant(id=f"job_9_v{i}", status="done", image=png(folder / f"job_9_v{i}_design.png")) for i in (1, 2)]
    store.save_job("duo", job)
    chat.watch_job("duo", c["id"], "job_9")
    msgs = chat.load_chat("duo", c["id"])["messages"]
    cards = [m for m in msgs if m.get("variant")]
    assert [m["step"] for m in msgs if m["role"] == "step"] == ["Variant v1", "Variant v2"]
    assert cards[0]["text"] == "Streak hero" and cards[0]["notes"] == ["Streak hero [gain]", "Calm study [proof]"]
    assert [m["status"] for m in cards] == ["ready", "ready"]
    assert [i["caption"] for i in cards[0]["images"]] == ["brand assets", "layout"]
    assert cards[0]["final"].endswith("job_9_v1_design.png")
    assert [m["draft"] for m in cards] == ["v1", "v2"] and [m["pick"] for m in cards] == [False, True]
    assert chat.load_chat("duo", c["id"])["context"] == {"job_id": "job_9", "draft": "v2"}


def test_focus_switches_which_variant_the_next_edit_changes(ws, monkeypatch):
    from app import flow

    monkeypatch.setattr(flow, "ensure_variant_drafts", lambda b, j: None)
    c = chat.create_chat("duo")
    chat.focus("duo", c["id"], "job_9", "v1")
    assert chat.load_chat("duo", c["id"])["context"] == {"job_id": "job_9", "draft": "v1"}


def test_a_finished_edit_posts_the_refined_design(ws):
    c = chat.create_chat("duo")
    d = ws / "e"
    d.mkdir()
    job = Job(id="job_9", brand_id="duo", status="done",
              edits=[EditDraft(id="generated", status="done"),
                     EditDraft(id="edit-1", parent="generated", instruction="bigger headline", status="done",
                               image=png(d / "p.png"), notes=["headline 64 → 80 px"])])
    store.save_job("duo", job)
    chat.watch_edit("duo", c["id"], "job_9", "edit-1")
    m = chat.load_chat("duo", c["id"])["messages"][-1]
    assert m["step"] == "Refined" and m["text"] == "bigger headline" and m["editor"].endswith("/e/edit-1")


def test_the_chat_agent_knows_todays_date_and_leaves_the_brand_kit_to_the_designer():
    from app import chat

    assert "Today is {today}" in chat.SYSTEM and "word for word" in chat.SYSTEM
    assert "do not restate the brand kit" in chat.SYSTEM
