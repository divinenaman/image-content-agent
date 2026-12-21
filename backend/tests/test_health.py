"""/api/health reports the providers that will actually run, not fixed labels."""
from fastapi.testclient import TestClient

from app import config, main


def test_health_names_the_configured_text_and_image_backends(monkeypatch):
    monkeypatch.setattr(config, "LLM_TEXT_BACKEND", "gemini")
    monkeypatch.setattr(config, "IMAGE_BACKEND", "cloudflare")
    d = TestClient(main.app).get("/api/health").json()
    assert d["ok"] is True
    assert d["text_backend"] == "gemini"
    assert d["image_backend"] == "cloudflare"
    assert "agent_thinking" not in d and "deepseek" not in str(d).lower()
