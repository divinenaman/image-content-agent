"""Qwen bridge: a local OpenAI-style server for images (IMAGE_BACKEND=qwen) and
for text and vision (LLM_TEXT_BACKEND=qwen, or "qwen" in LLM_FALLBACKS)."""
import base64
from io import BytesIO

import pytest
from PIL import Image

from app import config, llm, qwen_bridge


def png(w=1024, h=1024, color="white"):
    out = BytesIO()
    Image.new("RGB", (w, h), color).save(out, format="PNG")
    return out.getvalue()


def image_body(raw=None):
    return {"data": [{"b64_json": base64.b64encode(raw or png(768, 1152)).decode()}]}


def chat_body(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


class FakeResp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = text

    def json(self):
        return self._body


@pytest.fixture
def bridge(monkeypatch):
    calls = []
    answer = {"resp": FakeResp(body=image_body())}

    def post(url, **kw):
        calls.append({"url": url, **kw})
        return answer["resp"]

    monkeypatch.setattr(qwen_bridge.httpx, "post", post)
    monkeypatch.setattr(qwen_bridge, "BASE", "http://127.0.0.1:8787/v1")
    monkeypatch.setattr(qwen_bridge, "KEY", "test-key")
    return calls, answer


# ── images ──

def test_generate_posts_the_prompt_and_returns_the_image_at_the_asked_size(bridge):
    calls, _ = bridge
    out = qwen_bridge.generate("a lit hearth", size="1024x1536")
    assert Image.open(BytesIO(out)).size == (1024, 1536)
    call = calls[0]
    assert call["url"] == "http://127.0.0.1:8787/v1/images/generations"
    assert call["json"]["prompt"] == "a lit hearth"
    assert call["json"]["size"] == "1024x1536"
    assert call["headers"]["Authorization"] == "Bearer test-key"


def test_generate_with_references_sends_them_in_order_to_the_edit_endpoint(bridge, tmp_path):
    calls, _ = bridge
    refs = []
    for i in range(4):
        p = tmp_path / f"r{i}.png"
        p.write_bytes(png())
        refs.append(p)
    qwen_bridge.generate("the mascot on a beach", size="1024x1024", refs=refs)
    call = calls[0]
    assert call["url"].endswith("/images/edits")
    assert [f[1][0] for f in call["files"]] == ["r0.png", "r1.png", "r2.png"]  # the bridge takes 3


def test_edit_sends_the_source_as_the_reference(bridge, tmp_path):
    calls, _ = bridge
    src = tmp_path / "src.png"
    src.write_bytes(png())
    qwen_bridge.edit("warmer light", src, size="1024x1024")
    call = calls[0]
    assert call["url"].endswith("/images/edits")
    assert call["data"]["prompt"] == "warmer light"
    assert call["files"][0][0] == "image"


def test_a_bridge_error_fails_loudly(bridge):
    _, answer = bridge
    answer["resp"] = FakeResp(status=502, text="captcha")
    with pytest.raises(RuntimeError, match="502"):
        qwen_bridge.generate("x")


def test_an_answer_with_no_image_fails_loudly(bridge):
    _, answer = bridge
    answer["resp"] = FakeResp(body={"data": []})
    with pytest.raises(RuntimeError, match="no image"):
        qwen_bridge.generate("x")


def test_the_watermark_strip_at_the_bottom_is_cropped_away(bridge, monkeypatch):
    """Qwen stamps its mark in the bottom-right corner: the bottom strip is cut
    (the sides by the same share, so nothing stretches) before the resize."""
    _, answer = bridge
    im = Image.new("RGB", (1000, 1000), "white")
    im.paste((255, 0, 0), (0, 960, 1000, 1000))  # the mark's strip
    raw = BytesIO()
    im.save(raw, format="PNG")
    answer["resp"] = FakeResp(body=image_body(raw.getvalue()))
    monkeypatch.setattr(qwen_bridge, "WATERMARK_CROP", 0.06)
    out = Image.open(BytesIO(qwen_bridge.generate("x", size="1024x1024"))).convert("RGB")
    assert out.size == (1024, 1024)
    assert out.getpixel((1000, 1020)) == (255, 255, 255)


# ── key ──

def test_the_key_falls_back_to_the_bridge_key_file(monkeypatch, tmp_path):
    key = tmp_path / "api-key"
    key.write_text("from-file\n")
    monkeypatch.setattr(qwen_bridge, "KEY", "")
    monkeypatch.setattr(qwen_bridge, "KEY_FILE", key)
    assert qwen_bridge.api_key() == "from-file"
    assert qwen_bridge.available()


def test_no_key_anywhere_fails_loudly(monkeypatch, tmp_path):
    monkeypatch.setattr(qwen_bridge, "KEY", "")
    monkeypatch.setattr(qwen_bridge, "KEY_FILE", tmp_path / "missing")
    assert not qwen_bridge.available()
    with pytest.raises(RuntimeError, match="QWEN_BRIDGE_KEY"):
        qwen_bridge.api_key()


# ── text and vision ──

def test_ask_sends_system_and_user_and_returns_the_answer(bridge):
    calls, answer = bridge
    answer["resp"] = FakeResp(body=chat_body('{"ok": true}'))
    out = qwen_bridge.ask("be brief", "hello", json_mode=True)
    assert out == '{"ok": true}'
    call = calls[0]
    assert call["url"].endswith("/chat/completions")
    msgs = call["json"]["messages"]
    assert msgs[0] == {"role": "system", "content": "be brief"}
    assert msgs[1]["role"] == "user" and "hello" in str(msgs[1]["content"])
    assert "JSON" in str(msgs[1]["content"])  # the bridge has no JSON mode: the prompt asks


def test_ask_passes_up_to_three_images_as_data_urls(bridge):
    calls, answer = bridge
    answer["resp"] = FakeResp(body=chat_body("a hearth"))
    url = "data:image/png;base64," + base64.b64encode(png(8, 8)).decode()
    parts = [{"type": "text", "text": "what is this"},
             {"type": "image_url", "image_url": {"url": url, "detail": "high"}}]
    assert qwen_bridge.ask("", parts) == "a hearth"
    sent = calls[0]["json"]["messages"][0]["content"]
    assert sent[1] == {"type": "image_url", "image_url": {"url": url}}


def test_more_images_than_the_bridge_takes_fails_so_the_next_provider_answers(bridge):
    url = "data:image/png;base64," + base64.b64encode(png(8, 8)).decode()
    parts = [{"type": "image_url", "image_url": {"url": url}}] * 4
    with pytest.raises(RuntimeError, match="at most 3"):
        qwen_bridge.ask("", parts)


def test_an_empty_answer_fails_loudly(bridge):
    _, answer = bridge
    answer["resp"] = FakeResp(body=chat_body(""))
    with pytest.raises(RuntimeError, match="empty"):
        qwen_bridge.ask("", "hello")


# ── wiring ──

@pytest.mark.image_routing
def test_the_pipeline_routes_qwen_draws_to_the_bridge(bridge, monkeypatch):
    calls, _ = bridge
    monkeypatch.setattr(config, "IMAGE_BACKEND", "qwen")
    llm.generate_image("a lit hearth", size="1024x1024")
    assert calls and calls[0]["url"].endswith("/images/generations")


def test_text_calls_go_to_the_bridge_when_it_is_the_text_backend(bridge, monkeypatch):
    calls, answer = bridge
    answer["resp"] = FakeResp(body=chat_body("hi"))
    monkeypatch.setattr(config, "LLM_TEXT_BACKEND", "qwen")
    monkeypatch.setattr(config, "LLM_FALLBACKS", [])
    assert llm.chat_text("sys", "hello") == "hi"
    assert calls[0]["url"].endswith("/chat/completions")


def test_qwen_paints_background_first_with_no_reference(monkeypatch):
    monkeypatch.delenv("TRAJECTORIES", raising=False)
    monkeypatch.delenv("FILL_REFERENCE", raising=False)
    monkeypatch.setattr(config, "IMAGE_BACKEND", "qwen")
    assert config.image_profile() == {"trajectories": ["bg"], "reference": "none"}


# ── which image model the bridge drives ──

def test_the_image_model_is_sent_on_both_image_endpoints(bridge, monkeypatch, tmp_path):
    calls, _ = bridge
    monkeypatch.setattr(qwen_bridge, "IMAGE_MODEL", "flux")
    qwen_bridge.generate("a lit hearth")
    src = tmp_path / "src.png"
    src.write_bytes(png())
    qwen_bridge.edit("warmer", src)
    assert calls[0]["json"]["model"] == "flux"
    assert calls[1]["data"]["model"] == "flux"


def test_only_qwen_images_lose_the_bottom_strip(bridge, monkeypatch):
    """The crop removes Qwen's stamp; Flux images are kept whole."""
    _, answer = bridge
    im = Image.new("RGB", (1000, 1000), "white")
    im.paste((255, 0, 0), (0, 960, 1000, 1000))
    raw = BytesIO()
    im.save(raw, format="PNG")
    answer["resp"] = FakeResp(body=image_body(raw.getvalue()))
    monkeypatch.setattr(qwen_bridge, "IMAGE_MODEL", "flux")
    out = Image.open(BytesIO(qwen_bridge.generate("x", size="1000x1000"))).convert("RGB")
    assert out.getpixel((500, 990)) == (255, 0, 0)
