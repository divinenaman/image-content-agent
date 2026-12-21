"""With no vision judge, the winner is the design that measures best: copy on
calm paint that reads, nothing stacked on the art. Never 'the first one'."""
import numpy as np
from PIL import Image

from app import llm
from app.layout import pick
from app.models import Brief, CopyBlock, Placement, Variant

HEAD = [0.1, 0.1, 0.8, 0.12]


def _bg(path, busy: bool):
    rng = np.random.default_rng(1)
    arr = np.full((200, 200, 3), 30, dtype=np.uint8)
    if busy:
        arr[10:50, 10:190] = rng.integers(0, 255, (40, 180, 3), dtype=np.uint8)
    Image.fromarray(arr).save(path)


def _variant(tmp_path, n: int, busy: bool, extra=()):
    vid = f"job_v{n}"
    _bg(tmp_path / f"{vid}_bg.png", busy)
    design = tmp_path / f"{vid}_design.png"
    Image.new("RGB", (200, 200)).save(design)
    head = Placement(kind="text", role="headline", rect=HEAD, content="Hello", style={"color": "#FFFFFF"})
    brief = Brief(job_id="job", use_case="x", copy=CopyBlock(headline="Hello"), placements=[head, *extra])
    return Variant(id=vid, image=str(design), brief=brief)


def test_no_judge_picks_the_design_whose_copy_sits_on_calm_paint(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    busy = _variant(tmp_path, 1, busy=True)
    calm = _variant(tmp_path, 2, busy=False)
    win, why = pick.pick_winner([busy, calm], use_case="x")
    assert win.id == calm.id
    assert "measured" in why and "first design" not in why


def test_no_judge_penalises_copy_stacked_on_the_logo(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: "not json")
    logo = Placement(kind="image", role="logo", rect=[0.4, 0.15, 0.2, 0.1], asset_id="logo")
    crammed = _variant(tmp_path, 1, busy=False, extra=[logo])
    clear_logo = Placement(kind="image", role="logo", rect=[0.75, 0.85, 0.2, 0.1], asset_id="logo")
    clear = _variant(tmp_path, 2, busy=False, extra=[clear_logo])
    win, _ = pick.pick_winner([crammed, clear], use_case="x")
    assert win.id == clear.id


def test_measuring_survives_a_missing_background(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: "not json")
    a = Variant(id="a", image=str(tmp_path / "a.png"))
    Image.new("RGB", (50, 50)).save(a.image)
    b = _variant(tmp_path, 2, busy=False)
    win, _ = pick.pick_winner([a, b], use_case="x")
    assert win.id == b.id
