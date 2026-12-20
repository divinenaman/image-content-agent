"""Cloudflare FLUX.2: spent accounts fail fast, a model fallback chain, the
reference line survives truncation, calls spread across accounts."""
import base64
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from app import cf_image, config


def png(w, h):
    out = BytesIO()
    Image.new("RGB", (w, h), "white").save(out, format="PNG")
    return out.getvalue()


def ok(w, h):
    body = {"result": {"image": base64.b64encode(png(w, h)).decode()}}
    return SimpleNamespace(status_code=200, json=lambda: body, text="", headers={"content-type": "application/json"})


def fail(status, code=0, msg="nope"):
    body = {"errors": [{"code": code, "message": msg}]}
    return SimpleNamespace(status_code=status, json=lambda: body, text=msg, headers={"content-type": "application/json"})


@pytest.fixture
def cf(monkeypatch):
    calls, replies = [], []
    monkeypatch.setattr(config, "CLOUDFLARE_CREDENTIALS", [("tok-a", "acc-a"), ("tok-b", "acc-b")])
    monkeypatch.setattr(config, "CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-2-klein-9b")
    monkeypatch.setattr(cf_image.time, "sleep", lambda s: None)
    monkeypatch.setattr(cf_image, "_rested", {})
    monkeypatch.setattr(cf_image, "_turn", lambda: 0)

    def post(url, headers=None, data=None, files=None, timeout=None):
        calls.append({"url": url, "auth": headers["Authorization"], "data": data})
        return replies.pop(0) if replies else ok(int(data["width"]), int(data["height"]))

    monkeypatch.setattr(cf_image.httpx, "post", post)
    return calls, replies


def test_every_account_spent_fails_fast_without_calling(cf):
    calls, _ = cf
    for _, acc in config.CLOUDFLARE_CREDENTIALS:
        cf_image._rested[(acc, config.CF_IMAGE_MODEL)] = cf_image._today()
        for m in cf_image.FALLBACK_MODELS:
            cf_image._rested[(acc, m)] = cf_image._today()
    with pytest.raises(RuntimeError, match="(?i)daily.*(allocation|quota)"):
        cf_image.generate("x", size="512x512")
    assert calls == []


def test_a_spent_model_falls_back_to_the_next_model(cf):
    calls, replies = cf
    replies.extend([fail(429, 4006, "daily free allocation used")] * 2)
    cf_image.generate("x", size="512x512")
    assert calls[-1]["url"].endswith("/ai/run/@cf/black-forest-labs/flux-2-klein-4b")
    assert len(calls) == 3


def test_the_fallback_chain_starts_with_the_configured_model():
    assert cf_image._models()[0] == config.CF_IMAGE_MODEL
    assert "@cf/black-forest-labs/flux-2-klein-4b" in cf_image._models()
    assert len(cf_image._models()) == len(set(cf_image._models()))


def test_the_reference_line_comes_first_and_survives_truncation(cf, tmp_path):
    calls, _ = cf
    ref = tmp_path / "ref.png"
    ref.write_bytes(png(64, 64))
    cf_image.generate("y" * 9000, size="512x512", ref=ref)
    prompt = calls[0]["data"]["prompt"]
    assert prompt.startswith(cf_image._REF_LINE) and len(prompt) <= cf_image.MAX_PROMPT


def test_calls_start_at_the_next_account(cf, monkeypatch):
    calls, _ = cf
    turns = iter([0, 1])
    monkeypatch.setattr(cf_image, "_turn", lambda: next(turns))
    cf_image.generate("a", size="512x512")
    cf_image.generate("b", size="512x512")
    assert [c["auth"] for c in calls] == ["Bearer tok-a", "Bearer tok-b"]
