"""OpenAI GPT image backend: direct calls, and draws pooled into one Batch API job."""
import base64
import json
import threading
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from app import config, llm, openai_image


def png(w=1024, h=1024, mode="RGB", color="white"):
    out = BytesIO()
    Image.new(mode, (w, h), color).save(out, format="PNG")
    return out.getvalue()


def b64(w=1024, h=1024):
    return base64.b64encode(png(w, h)).decode()


class FakeClient:
    """Records Images/Files/Batches calls; batch output lines come from `outcome`."""

    def __init__(self, outcome=None, status="completed"):
        self.calls = []
        self.uploads = []
        self.outcome = outcome or {}
        self.status = status
        answer = SimpleNamespace(model_dump=lambda: {"data": [{"b64_json": b64(1024, 1536)}]})

        def images_call(kind):
            def call(**kw):
                self.calls.append((kind, kw))
                return answer
            return call

        self.images = SimpleNamespace(generate=images_call("generate"), edit=images_call("edit"))
        self.files = SimpleNamespace(create=self._upload, content=self._content)
        self.batches = SimpleNamespace(
            create=self._create, retrieve=self._retrieve, cancel=lambda bid: self.calls.append(("cancel", bid))
        )

    def _upload(self, file, purpose):
        self.uploads.append(file[1].decode())
        return SimpleNamespace(id=f"file-{len(self.uploads)}")

    def _create(self, input_file_id, endpoint, completion_window):
        self.calls.append(("batch", endpoint))
        return SimpleNamespace(id="batch-1", status="in_progress")

    def _retrieve(self, bid):
        return SimpleNamespace(
            id=bid, status=self.status, output_file_id="out-1", error_file_id=None, errors=None
        )

    def _content(self, file_id):
        lines = []
        for row in self.uploads[-1].splitlines():
            cid = json.loads(row)["custom_id"]
            ok = self.outcome.get(len(lines), True)
            body = {"data": [{"b64_json": b64()}]} if ok else {"error": {"message": "moderation"}}
            lines.append(
                json.dumps({"custom_id": cid, "response": {"status_code": 200 if ok else 400, "body": body}})
            )
        return SimpleNamespace(content="\n".join(lines).encode())


@pytest.fixture
def oa(monkeypatch):
    def install(mode="direct", **kw):
        fake = FakeClient(**kw)
        monkeypatch.setattr(config, "OPENAI_IMAGE_KEY", "sk-test")
        monkeypatch.setattr(config, "OPENAI_IMAGE_MODEL", "gpt-image-2.5-flare")
        monkeypatch.setattr(config, "OPENAI_IMAGE_MODE", mode)
        monkeypatch.setattr(config, "IMAGE_QUALITY", "low")
        monkeypatch.setattr(config, "OPENAI_BATCH_WINDOW_S", 0.2)
        monkeypatch.setattr(config, "OPENAI_BATCH_POLL_S", 0)
        monkeypatch.setattr(openai_image, "_client", lambda: fake)
        monkeypatch.setattr(openai_image, "_batcher", openai_image._Batcher())
        return fake

    return install


def test_direct_generate_uses_the_cheapest_model_and_returns_the_exact_size(oa):
    fake = oa()
    raw = openai_image.generate("a calm studio", size="1024x1280")
    kind, kw = fake.calls[0]
    assert kind == "generate"
    assert kw["model"] == "gpt-image-2.5-flare" and kw["quality"] == "low"
    assert kw["size"] == "1024x1536"  # 4:5 drawn at the nearest portrait size
    assert Image.open(BytesIO(raw)).size == (1024, 1280)


def test_direct_edit_sends_the_source_and_the_mask_at_the_source_size(oa, tmp_path):
    fake = oa()
    src, mask = tmp_path / "src.png", tmp_path / "mask.png"
    src.write_bytes(png(800, 800))
    mask.write_bytes(png(400, 400, "RGBA", (0, 0, 0, 0)))
    openai_image.edit("repaint the sky", src, size="1024x1024", mask_path=mask)
    kind, kw = fake.calls[0]
    assert kind == "edit" and len(kw["image"]) == 1
    assert Image.open(BytesIO(kw["mask"][1])).size == (800, 800)


def test_batch_mode_pools_parallel_draws_into_one_job(oa):
    fake = oa(mode="batch")
    out = [None, None]

    def draw(i):
        out[i] = openai_image.generate(f"variant {i}", size="1024x1024")

    threads = [threading.Thread(target=draw, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert [c for c in fake.calls if c[0] == "batch"] == [("batch", "/v1/images/generations")]
    rows = [json.loads(r) for r in fake.uploads[0].splitlines()]
    assert len(rows) == 2 and {r["body"]["model"] for r in rows} == {"gpt-image-2.5-flare"}
    assert all(Image.open(BytesIO(o)).size == (1024, 1024) for o in out)


def test_batch_edit_sends_references_as_data_urls(oa, tmp_path):
    fake = oa(mode="batch")
    src = tmp_path / "wire.jpg"
    Image.new("RGB", (64, 64)).save(src, format="JPEG")
    openai_image.edit("paint the scene", src, size="1024x1024")
    row = json.loads(fake.uploads[0])
    assert row["url"] == "/v1/images/edits"
    assert row["body"]["images"][0]["image_url"].startswith("data:image/png;base64,")


def test_a_failed_line_fails_only_its_own_draw(oa):
    oa(mode="batch", outcome={1: False})
    results = {}

    def draw(i):
        try:
            results[i] = openai_image.generate(f"variant {i}")
        except RuntimeError as e:
            results[i] = e

    threads = [threading.Thread(target=draw, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert sorted(type(r).__name__ for r in results.values()) == ["RuntimeError", "bytes"]


def test_a_failed_batch_with_no_output_fails_every_draw(oa):
    fake = oa(mode="batch", status="failed")
    fake.batches.retrieve = lambda bid: SimpleNamespace(
        id=bid, status="failed", output_file_id=None, error_file_id=None, errors="bad input"
    )
    with pytest.raises(RuntimeError, match="failed"):
        openai_image.generate("x")


def test_an_unknown_mode_is_refused(oa):
    oa(mode="later")
    with pytest.raises(RuntimeError, match="OPENAI_IMAGE_MODE"):
        openai_image.generate("x")


@pytest.mark.image_routing
def test_llm_routes_the_openai_backend(oa, monkeypatch):
    fake = oa()
    llm.generate_image("a scene", size="1536x1024", backend="openai")
    assert fake.calls[0][1]["size"] == "1536x1024"


def _wire(path):
    """A layout wireframe: transparent everywhere (black under the alpha) except one opaque piece."""
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    im.paste((20, 120, 220, 255), (40, 40, 60, 60))
    im.save(path)
    return path


def _decode(data_url):
    return Image.open(BytesIO(base64.b64decode(data_url.split(",", 1)[1])))


def test_a_transparent_wireframe_reaches_the_model_on_a_light_canvas_not_black(oa, tmp_path):
    fake = oa()
    openai_image.edit("paint around the layout", _wire(tmp_path / "wire.png"), size="1024x1024")
    _, kw = fake.calls[0]
    sent = Image.open(BytesIO(kw["image"][0][1]))
    assert sent.mode == "RGB"
    assert sent.getpixel((5, 5)) == (255, 255, 255)  # the hole is light, not the hidden black
    assert sent.getpixel((50, 50)) == (20, 120, 220)  # the piece is untouched


def test_a_wireframe_is_sent_as_a_plain_reference_without_a_mask(oa, tmp_path):
    fake = oa(mode="batch")
    openai_image.edit("paint around the layout", _wire(tmp_path / "wire.png"), size="1024x1024")
    body = json.loads(fake.uploads[0])["body"]
    assert "mask" not in body
    assert _decode(body["images"][0]["image_url"]).getpixel((5, 5)) == (255, 255, 255)


def test_a_transparent_reference_is_not_turned_into_a_mask(oa, tmp_path):
    fake = oa()
    openai_image.generate("a scene", size="1024x1024", refs=[_wire(tmp_path / "logo.png")])
    _, kw = fake.calls[0]
    assert "mask" not in kw
