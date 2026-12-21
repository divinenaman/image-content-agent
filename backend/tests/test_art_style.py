from PIL import Image

from app import llm
from app.ingest import grammar


def test_art_style_is_one_line_from_the_brand_images(monkeypatch, tmp_path):
    p = tmp_path / "ref.png"
    Image.new("RGB", (64, 64), "green").save(p)
    seen = {}

    def vision(system, parts, **kw):
        seen["images"] = sum(1 for x in parts if x.get("type") == "image_url")
        return '"flat vector, chunky rounded shapes"\nextra chatter'

    monkeypatch.setattr(llm, "chat_vision", vision)
    assert grammar.describe_art_style([str(p)] * 6) == "flat vector, chunky rounded shapes"
    assert seen["images"] == 4


def test_no_images_no_call(monkeypatch):
    monkeypatch.setattr(llm, "chat_vision", lambda *a, **k: 1 / 0)
    assert grammar.describe_art_style([]) == ""
