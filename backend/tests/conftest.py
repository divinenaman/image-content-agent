import sys
from pathlib import Path

import pytest

# `app` is the backend package; tests run from the repo root or from backend/
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def _isolated_workspace(tmp_path, monkeypatch):
    """Every test gets its own empty workspace. A test once monkeypatched the
    catalog while the store's one-time migration ran over the REAL brands and
    saved a one-asset catalog over Duolingo's: tests must never see real data."""
    from app import config, store

    ws = tmp_path / "workspace"
    (ws / "brands").mkdir(parents=True)
    monkeypatch.setattr(config, "WORKSPACE", ws)
    monkeypatch.setattr(config, "BRANDS_DIR", ws / "brands")
    monkeypatch.setattr(config, "ASSETS_DIR", ws / "assets")
    monkeypatch.setattr(store, "_migrated", True)  # never migrate during tests
    yield


@pytest.fixture(autouse=True)
def _fresh_model_cooldowns():
    """A vision model cooled down by one test must not be skipped in the next."""
    from app import llm

    llm.reset_model_cooldowns()
    yield
    llm.reset_model_cooldowns()


@pytest.fixture(autouse=True)
def _no_real_image_calls(request, monkeypatch):
    """A test that does not mock the painter must fail at once, never call a
    paid image model (a code change once routed unmocked tests to the real one).
    Tests of the routing itself (marked image_routing) mock the backends instead."""
    from app import llm

    if request.node.get_closest_marker("image_routing"):
        return

    def refuse(*a, **k):
        raise RuntimeError("test reached a real image model: mock llm.generate_image / llm.edit_image")

    monkeypatch.setattr(llm, "generate_image", refuse)
    monkeypatch.setattr(llm, "edit_image", refuse)


@pytest.fixture(autouse=True)
def _no_real_fallback_providers(monkeypatch):
    """The Google, Cloudflare and Qwen bridge credentials (.env, the bridge's
    key file) must never be used by a test: text and vision fall back to them
    when the primary fails, so a test that wants a fallback sets the
    credentials itself and mocks the calls."""
    from app import config, qwen_bridge

    monkeypatch.setattr(config, "GEMINI_KEY", "")
    monkeypatch.setattr(config, "CLOUDFLARE_ACCOUNT_ID", "")
    monkeypatch.setattr(config, "CLOUDFLARE_API_TOKEN", "")
    monkeypatch.setattr(qwen_bridge, "KEY", "")
    monkeypatch.setattr(qwen_bridge, "KEY_FILE", qwen_bridge.Path("/nonexistent/qwen-bridge-key"))


def pytest_configure(config):
    config.addinivalue_line("markers", "image_routing: tests llm.generate_image/edit_image routing (backends mocked)")
    config.addinivalue_line("markers", "job_curation: tests the job path's curation call (not stubbed)")
    config.addinivalue_line("markers", "craft: tests the craft pass itself (not stubbed)")


@pytest.fixture(autouse=True)
def _no_job_curation(request, monkeypatch):
    """Planner tests script the director's LLM replies one by one; the job
    path's curation call would take one of them. Tests of curation itself call
    `job_curation` directly (marked job_curation)."""
    if request.node.get_closest_marker("job_curation"):
        yield
        return
    from app.brief import fastplan

    monkeypatch.setattr(fastplan, "job_curation", lambda *a, **k: None)
    yield


@pytest.fixture(autouse=True)
def _no_craft_pass(request, monkeypatch):
    """Flow tests script or refuse LLM calls; the craft pass before each
    background-first painting would take one. Its own tests are marked craft."""
    if request.node.get_closest_marker("craft"):
        yield
        return
    from app import flow

    monkeypatch.setattr(flow, "craft_scene", lambda brief, **k: brief.bg_prompt)
    yield
