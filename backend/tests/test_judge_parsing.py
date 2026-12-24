"""Layout checks use the real canvas size; model JSON goes through one parser."""
from app import llm
from app.fidelity import typo
from app.layout import judge, onbg
from app.layout.canvas import canvas_size
from app.models import Brief, CopyBlock, Placement


def test_text_fit_measures_the_box_on_the_real_canvas(monkeypatch):
    seen = []

    def fit(fp, text, w, h, **kw):
        seen.append((w, h))
        return {"size": 40, "lines": [text], "line_gap": 1.2}

    monkeypatch.setattr(judge, "fit_text_block", fit)
    b = Brief(job_id="j", use_case="x", ratio="9:16", copy=CopyBlock(headline="Hi"),
              placements=[Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.5, 0.5], content="Hello there")])
    judge.det_check(b)
    W, H = canvas_size("9:16")
    assert seen == [(0.5 * W, 0.5 * H)]


def test_fix_collisions_reads_a_thinking_model_answer(monkeypatch):
    b = Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Hi"), placements=[
        Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.5, 0.1], content="Hi"),
        Placement(kind="text", role="body", rect=[0.1, 0.12, 0.5, 0.1], content="Overlap"),
    ])
    fixed = [
        {"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.5, 0.1], "content": "Hi"},
        {"kind": "text", "role": "body", "rect": [0.1, 0.5, 0.5, 0.1], "content": "Overlap"},
    ]
    import json

    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: "<think>{x}</think>Sure:\n" + json.dumps({"placements": fixed}))
    seen = []
    real = llm.parse_json_reply
    monkeypatch.setattr(llm, "parse_json_reply", lambda t: seen.append(t) or real(t))
    out, notes = judge.fix_collisions(b, [])
    assert seen and not any("unusable" in n for n in notes)


def test_vision_place_uses_the_shared_parser(tmp_path, monkeypatch):
    from PIL import Image

    bg = tmp_path / "bg.png"
    Image.new("RGB", (64, 64), "white").save(bg)
    b = Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Hi"),
              placements=[Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.4, 0.1], content="Hi")])
    monkeypatch.setattr(llm, "img_part", lambda p, detail="high": {"type": "image"})
    monkeypatch.setattr(llm, "chat_vision",
                        lambda *a, **k: '<think>{"units": []}</think>```json\n{"units": [{"id": "copy", "spot": 1}]}\n```')
    monkeypatch.setattr(onbg, "candidate_spots", lambda busy, w, h, **k: [[0.5, 0.6, w, h]])
    ps = onbg.vision_place(str(bg), b)
    assert ps and abs(ps[0].rect[0] - 0.5) < 1e-6 and abs(ps[0].rect[1] - 0.6) < 1e-6
