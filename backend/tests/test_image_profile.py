"""Each image backend has a capability profile: which ways of making a design
it can do well (trajectories) and what reference image it gets."""
import pytest

from app import config, flow
from app.models import CopyBlock, Cohort, Job, Placement


@pytest.fixture
def clean_env(monkeypatch):
    monkeypatch.delenv("TRAJECTORIES", raising=False)
    monkeypatch.delenv("FILL_REFERENCE", raising=False)
    return monkeypatch


def test_cloudflare_paints_only_background_first_with_no_reference(clean_env):
    clean_env.setattr(config, "IMAGE_BACKEND", "cloudflare")
    assert config.image_profile() == {"trajectories": ["bg"], "reference": "none"}


def test_gpt_image_is_sent_the_whole_layout(clean_env):
    """gpt-image paints the plate behind the real layout (copy included) and
    leaves the copy out: tested; it designs the scene around the copy."""
    clean_env.setattr(config, "IMAGE_BACKEND", "openai")
    assert config.image_profile() == {"trajectories": ["layout", "bg"], "reference": "full"}


def test_fal_does_both_ways_with_an_art_reference(clean_env):
    clean_env.setattr(config, "IMAGE_BACKEND", "fal")
    assert config.image_profile() == {"trajectories": ["layout", "bg"], "reference": "art"}


def test_grok_on_bridge_uses_layout_first_with_art_reference(clean_env):
    clean_env.setattr(config, "IMAGE_BACKEND", "qwen")
    clean_env.setenv("QWEN_BRIDGE_IMAGE_MODEL", "grok-build")
    assert config.image_profile() == {"trajectories": ["layout", "bg"], "reference": "art"}


def test_explicit_env_settings_override_the_profile(clean_env):
    clean_env.setattr(config, "IMAGE_BACKEND", "cloudflare")
    clean_env.setenv("TRAJECTORIES", "layout")
    clean_env.setenv("FILL_REFERENCE", "art")
    assert config.image_profile() == {"trajectories": ["layout"], "reference": "art"}


def test_unusable_env_values_keep_the_profile(clean_env):
    clean_env.setattr(config, "IMAGE_BACKEND", "openai")
    clean_env.setenv("TRAJECTORIES", "sideways")
    clean_env.setenv("FILL_REFERENCE", "fieldmap")
    assert config.image_profile() == {"trajectories": ["layout", "bg"], "reference": "full"}


def test_the_planner_gets_the_profiles_trajectories(clean_env):
    clean_env.setattr(config, "IMAGE_BACKEND", "cloudflare")
    seen = {}

    def plan(*a, **kw):
        seen.update(kw)
        return [Cohort(id="c1", name="c", copy=CopyBlock(headline="Hi"), placements=[
            Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.5, 0.1], content="Hi")])]

    clean_env.setattr(flow, "plan_cohorts_llm", plan)
    clean_env.setattr(flow, "_brand_typeset", lambda b: "brand")
    flow._design_concepts(Job(id="j", brand_id="b", use_case="x"), None, 2)
    assert seen["trajectories"] == ["bg"]
