"""Plans settle in parallel (order kept); a settled plan is not sent to the LLM
collision fix again for failures it already had; drafts are written atomically."""
import inspect
import threading
import time

from app import flow, store
from app.layout import judge, system
from app.models import CopyBlock, Cohort, Job, Placement


def cohort(i, trajectory="layout"):
    return Cohort(id=f"c{i}", name=f"concept {i}", copy=CopyBlock(headline="Hi"), trajectory=trajectory,
                  placements=[Placement(kind="text", role="headline", rect=[0.1, 0.1 * i, 0.5, 0.1], content="Hi")])


def test_plans_settle_in_parallel_and_keep_their_order(monkeypatch):
    job = Job(id="job_x", brand_id="b", use_case="x", plans=[cohort(1), cohort(2, "bg"), cohort(3), cohort(4)])
    active, peak, lock = [0], [0], threading.Lock()

    def settle(brief, brand_id, known_fails=None):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        brief.placements = [p.model_copy(update={"content": f"settled {brief.archetype}"}) for p in brief.placements]
        with lock:
            active[0] -= 1
        return []

    monkeypatch.setattr(flow, "_settle_layout", settle)
    flow.settle_plans(job)
    assert peak[0] > 1
    assert [p.placements[0].content for p in job.plans] == ["settled concept 1", "Hi", "settled concept 3", "settled concept 4"]


def test_known_failures_do_not_go_back_to_the_llm(monkeypatch):
    calls = []
    monkeypatch.setattr(system, "apply", lambda brief, brand_id=None: brief)
    monkeypatch.setattr(store, "load_catalog", lambda b: [])
    monkeypatch.setattr(judge, "hard_failures", lambda brief: ["text a overlaps text b"])
    monkeypatch.setattr(judge, "fix_collisions", lambda brief, cat: calls.append(1) or (brief, []))
    brief = flow._cohort_to_brief(Job(id="j", brand_id="b", use_case="x"), cohort(1))
    flow._settle_layout(brief, "b", known_fails={"text a overlaps text b"})
    assert calls == []
    flow._settle_layout(brief, "b", known_fails=set())
    flow._settle_layout(brief, "b")
    assert len(calls) == 2


def test_a_settled_plan_remembers_its_failures_until_it_is_edited(tmp_path):
    c = cohort(1)
    flow._remember_settled(tmp_path, c, ["text a overlaps text b"])
    assert flow._settled_fails(tmp_path, c) == {"text a overlaps text b"}
    edited = c.model_copy(deep=True)
    edited.placements[0].rect = [0.2, 0.2, 0.5, 0.1]
    assert flow._settled_fails(tmp_path, edited) is None


def test_writes_are_atomic(tmp_path):
    path = tmp_path / "edits" / "v1" / "manifest.json"
    path.parent.mkdir(parents=True)
    flow._write_atomic(path, '{"a": 1}')
    assert path.read_text() == '{"a": 1}'
    assert [p.name for p in path.parent.iterdir()] == ["manifest.json"]
    assert "_write_atomic(" in inspect.getsource(flow.ensure_variant_drafts)
