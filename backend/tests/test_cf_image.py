"""Cloudflare FLUX.2 image backend: one reference, exact size, account rotation."""
import base64
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from app import cf_image, config, llm


def png(w, h, color="white", mode="RGB"):
    out = BytesIO()
    Image.new(mode, (w, h), color).save(out, format="PNG")
    return out.getvalue()


def ok(w=1024, h=1024, color="white"):
    body = {"result": {"image": base64.b64encode(png(w, h, color)).decode()}, "success": True}
    return SimpleNamespace(status_code=200, json=lambda: body, text="", headers={"content-type": "application/json"})


def fail(status, code=0, msg="nope"):
    body = {"errors": [{"code": code, "message": msg}], "success": False}
    return SimpleNamespace(status_code=status, json=lambda: body, text=msg, headers={"content-type": "application/json"})


@pytest.fixture
def cf(monkeypatch):
    calls, replies = [], []
    monkeypatch.setattr(config, "CLOUDFLARE_CREDENTIALS", [("tok-a", "acc-a"), ("tok-b", "acc-b")])
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "tok-a")
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "acc-a")
    monkeypatch.setattr(config, "CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-2-klein-9b")
    monkeypatch.setattr(cf_image.time, "sleep", lambda s: None)
    monkeypatch.setattr(cf_image, "_rested", {})
    monkeypatch.setattr(cf_image, "_turn", lambda: 0)  # every call starts at the first account

    def post(url, headers=None, data=None, files=None, timeout=None):
        calls.append({"url": url, "auth": headers["Authorization"], "data": data, "files": files or {}})
        return replies.pop(0) if replies else ok(int(data["width"]), int(data["height"]))

    monkeypatch.setattr(cf_image.httpx, "post", post)
    return calls, replies


def test_generate_draws_at_the_requested_size_snapped_to_16(cf):
    calls, _ = cf
    raw = cf_image.generate("a calm studio", size="1024x1280")
    assert Image.open(BytesIO(raw)).size == (1024, 1280)
    assert calls[0]["url"].endswith("/acc-a/ai/run/@cf/black-forest-labs/flux-2-klein-9b")
    assert calls[0]["data"]["width"] == "1024" and calls[0]["files"] == {}


def test_edit_sends_exactly_one_reference(cf, tmp_path):
    calls, _ = cf
    src = tmp_path / "wire.png"
    src.write_bytes(png(1024, 1024, (0, 0, 0, 0), "RGBA"))
    cf_image.edit("paint the scene", src, size="1024x1024")
    assert list(calls[0]["files"]) == ["input_image_0"]
    assert "input image 0" in calls[0]["data"]["prompt"].lower()


def test_a_masked_edit_keeps_the_original_outside_the_window(cf, tmp_path):
    calls, replies = cf
    src = tmp_path / "src.png"
    src.write_bytes(png(64, 64, "red"))
    mask = Image.new("RGBA", (64, 64), (0, 0, 0, 255))  # alpha 255 = keep original
    for x in range(32):
        for y in range(64):
            mask.putpixel((x, y), (0, 0, 0, 0))  # left half editable
    mpath = tmp_path / "mask.png"
    mask.save(mpath)
    replies.append(ok(64, 64, "blue"))
    out = Image.open(BytesIO(cf_image.edit("make it blue", src, size="64x64", mask_path=mpath))).convert("RGB")
    assert out.getpixel((5, 32)) == (0, 0, 255)
    assert out.getpixel((60, 32)) == (255, 0, 0)


def test_an_exhausted_account_rotates_to_the_next(cf):
    calls, replies = cf
    replies.append(fail(429, 4006, "daily free allocation used"))
    cf_image.generate("x", size="512x512")
    assert [c["auth"] for c in calls] == ["Bearer tok-a", "Bearer tok-b"]
    cf_image.generate("y", size="512x512")
    assert calls[-1]["auth"] == "Bearer tok-b"  # the spent account rests for the day


def test_a_safety_flag_raises_without_burning_other_accounts(cf):
    calls, replies = cf
    replies.append(fail(400, 3030, "has been flagged"))
    with pytest.raises(RuntimeError, match="flagged"):
        cf_image.generate("x", size="512x512")
    assert len(calls) == 1


@pytest.mark.image_routing
def test_llm_routes_cloudflare_images_here(cf, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "IMAGE_BACKEND", "cloudflare")
    src = tmp_path / "wire.png"
    src.write_bytes(png(256, 256))
    raw = llm.edit_image("scene", src, size="256x256")
    assert Image.open(BytesIO(raw)).size == (256, 256)


def test_credentials_pair_comma_lists(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t1, t2")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a1,a2")
    assert config.cloudflare_credentials() == [("t1", "a1"), ("t2", "a2")]
