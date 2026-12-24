"""Qwen image backend: a local OpenAI-style bridge (IMAGE_BACKEND=qwen)."""
import base64
from io import BytesIO

import pytest
from PIL import Image

from app import config, llm, qwen_image


def png(w=1024, h=1024, color="white"):
    out = BytesIO()
    Image.new("RGB", (w, h), color).save(out, format="PNG")
    return out.getvalue()


class FakeResp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = text

    def json(self):
        return self._body


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    calls = []
    answer = {"resp": FakeResp(body={"data": [{"b64_json": base64.b64encode(png(768, 1152)).decode()}]})}

    def post(url, **kw):
        calls.append({"url": url, **kw})
        return answer["resp"]

    monkeypatch.setattr(qwen_image.httpx, "post", post)
    monkeypatch.setattr(config, "QWEN_IMAGE_BASE", "http://127.0.0.1:8787/v1")
    monkeypatch.setattr(config, "QWEN_IMAGE_KEY", "test-key")
    return calls, answer


def test_generate_posts_the_prompt_and_returns_the_image_at_the_asked_size(bridge):
    calls, _ = bridge
    out = qwen_image.generate("a lit hearth", size="1024x1536")
    assert Image.open(BytesIO(out)).size == (1024, 1536)
    call = calls[0]
    assert call["url"] == "http://127.0.0.1:8787/v1/images/generations"
    assert call["json"]["prompt"] == "a lit hearth"
    assert call["json"]["size"] == "1024x1536"
    assert call["headers"]["Authorization"] == "Bearer test-key"


def test_edit_sends_the_source_as_the_reference(bridge, tmp_path):
    calls, _ = bridge
    src = tmp_path / "src.png"
    src.write_bytes(png())
    qwen_image.edit("warmer light", src, size="1024x1024")
    call = calls[0]
    assert call["url"].endswith("/images/edits")
    assert call["data"]["prompt"] == "warmer light"
    assert call["files"][0][0] == "image"


def test_a_bridge_error_fails_loudly(bridge):
    _, answer = bridge
    answer["resp"] = FakeResp(status=502, text="captcha")
    with pytest.raises(RuntimeError, match="502"):
        qwen_image.generate("x")


def test_an_answer_with_no_image_fails_loudly(bridge):
    _, answer = bridge
    answer["resp"] = FakeResp(body={"data": []})
    with pytest.raises(RuntimeError, match="no image"):
        qwen_image.generate("x")


def test_the_key_falls_back_to_the_bridge_key_file(monkeypatch, tmp_path):
    key = tmp_path / "api-key"
    key.write_text("from-file\n")
    monkeypatch.setattr(config, "QWEN_IMAGE_KEY", "")
    monkeypatch.setattr(qwen_image, "KEY_FILE", key)
    assert qwen_image.api_key() == "from-file"


def test_no_key_anywhere_fails_loudly(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "QWEN_IMAGE_KEY", "")
    monkeypatch.setattr(qwen_image, "KEY_FILE", tmp_path / "missing")
    with pytest.raises(RuntimeError, match="QWEN_IMAGE_KEY"):
        qwen_image.api_key()


@pytest.mark.image_routing
def test_the_pipeline_routes_qwen_draws_to_the_bridge(bridge, monkeypatch):
    calls, _ = bridge
    monkeypatch.setattr(config, "IMAGE_BACKEND", "qwen")
    llm.generate_image("a lit hearth", size="1024x1024")
    assert calls and calls[0]["url"].endswith("/images/generations")


def test_qwen_paints_background_first_with_no_reference(monkeypatch):
    monkeypatch.delenv("TRAJECTORIES", raising=False)
    monkeypatch.delenv("FILL_REFERENCE", raising=False)
    monkeypatch.setattr(config, "IMAGE_BACKEND", "qwen")
    assert config.image_profile() == {"trajectories": ["bg"], "reference": "none"}


def test_the_watermark_strip_at_the_bottom_is_cropped_away(bridge, monkeypatch):
    """Qwen stamps its mark in the bottom-right corner: the bottom strip is cut
    (the sides by the same share, so nothing stretches) before the resize."""
    _, answer = bridge
    im = Image.new("RGB", (1000, 1000), "white")
    im.paste((255, 0, 0), (0, 960, 1000, 1000))  # the mark's strip
    raw = BytesIO()
    im.save(raw, format="PNG")
    answer["resp"] = FakeResp(body={"data": [{"b64_json": base64.b64encode(raw.getvalue()).decode()}]})
    monkeypatch.setattr(config, "QWEN_WATERMARK_CROP", 0.06)
    out = Image.open(BytesIO(qwen_image.generate("x", size="1024x1024"))).convert("RGB")
    assert out.size == (1024, 1024)
    assert out.getpixel((1000, 1020)) == (255, 255, 255)
