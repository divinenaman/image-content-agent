"""The review judge also flags painted lettering and artefacts (blobs, spots,
doubled art); the picker scores a rubric and never picks a flagged design
while a clean one exists."""
from PIL import Image

from app import llm
from app.layout import pick, refine
from app.models import Brief, CopyBlock, Placement, Variant


def brief():
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Hi"), placements=[
        Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.5, 0.1], content="Hi", style={"color": "#111111"})])


def run(tmp_path, monkeypatch, answers, rounds=2):
    bg = tmp_path / "bg.png"
    Image.new("RGB", (64, 64), "white").save(bg)
    replies = iter(answers)
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: next(replies))
    monkeypatch.setattr(llm, "img_part", lambda p, detail="high": {"type": "image"})
    render = lambda b, br, out: Image.new("RGB", (64, 64)).save(out)
    return refine.refine(str(bg), brief(), [], tmp_path, "v1", "bg", render=render, rounds=rounds)


def test_the_judge_is_asked_for_lettering_and_artefacts():
    assert '"lettering"' in refine.JUDGE_SYSTEM and '"artefacts"' in refine.JUDGE_SYSTEM
    assert "blobs" in refine.JUDGE_SYSTEM and "letters" in refine.JUDGE_SYSTEM


def test_the_first_reviews_flags_come_back_with_the_notes(tmp_path, monkeypatch):
    notes = run(tmp_path, monkeypatch, [
        '{"ok": false, "lettering": true, "artefacts": false, "recolor": [{"piece": "p0", "color": "#000000"}]}',
        '{"ok": true, "lettering": false, "artefacts": false}',
    ])
    assert notes.flags == {"lettering": True, "artefacts": False}
    assert any("approved" in n for n in notes)


def test_a_clean_review_has_no_flags(tmp_path, monkeypatch):
    notes = run(tmp_path, monkeypatch, ['{"ok": true}'])
    assert notes.flags == {"lettering": False, "artefacts": False}


def test_without_a_judge_code_recolours_only_when_the_readability_module_is_missing(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(refine, "recolor_unreadable", lambda bg, b: calls.append(1) or [])
    monkeypatch.setattr(refine, "_readable_available", lambda: True)
    run(tmp_path, monkeypatch, ["not json"])
    assert calls == []
    monkeypatch.setattr(refine, "_readable_available", lambda: False)
    run(tmp_path, monkeypatch, ["not json"])
    assert calls == [1]


def variants(tmp_path, n=3, errors=None):
    out = []
    for i in range(n):
        p = tmp_path / f"v{i}.png"
        Image.new("RGB", (64, 64), (i * 60, 100, 100)).save(p)
        out.append(Variant(id=f"v{i + 1}", image=str(p), fill_error=(errors or [""] * n)[i]))
    return out


def test_the_picker_scores_a_rubric_and_takes_the_best_total(tmp_path, monkeypatch):
    seen = {}

    def vision(system, parts, **kw):
        seen["system"] = system
        return ('{"scores": [{"design": 1, "idea": 6, "distinctiveness": 5, "brand_fit": 7, "craft": 6, "readability": 8},'
                ' {"design": 2, "idea": 9, "distinctiveness": 9, "brand_fit": 8, "craft": 8, "readability": 8},'
                ' {"design": 3, "idea": 7, "distinctiveness": 4, "brand_fit": 9, "craft": 9, "readability": 9}],'
                ' "why": "the boldest idea"}')

    monkeypatch.setattr(llm, "chat_vision", vision)
    win, why = pick.pick_winner(variants(tmp_path), use_case="x")
    assert win.id == "v2" and "boldest" in why
    for word in ("idea", "distinctiveness", "brand fit", "craft", "readability"):
        assert word in seen["system"].lower(), word


def test_a_flagged_design_never_wins_while_a_clean_one_exists(tmp_path, monkeypatch):
    seen = {}

    def vision(system, parts, **kw):
        seen["images"] = sum(1 for x in parts if x.get("type") == "image_url")
        return '{"ranking": [1]}'

    monkeypatch.setattr(llm, "chat_vision", vision)
    flags = {"v1": {"artefacts": True}, "v2": {"lettering": True}}
    win, _ = pick.pick_winner(variants(tmp_path), use_case="x", flags=flags)
    assert win.id == "v3"


def test_when_every_design_is_flagged_the_judge_still_chooses(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: '{"ranking": [2]}')
    flags = {"v1": {"artefacts": True}, "v2": {"lettering": True}}
    win, _ = pick.pick_winner(variants(tmp_path, n=2), use_case="x", flags=flags)
    assert win.id == "v2"
