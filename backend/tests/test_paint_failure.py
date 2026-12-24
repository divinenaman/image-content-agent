"""When every painter fails, a plan with colour fields ships as a flat field
fill; a plan with none fails the variant loudly, never a blank white ad."""
import pytest
from PIL import Image

from app import flow
from app.models import BgField, Brief, CopyBlock, Job


def brief(fields):
    return Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="Hi"), bg_fields=fields)


def test_a_plan_with_colour_fields_falls_back_to_the_flat_fill(tmp_path):
    bg = tmp_path / "bg.png"
    b = brief([BgField(rect=[0, 0, 1, 1], color="#112233")])
    flow._flat_field_fallback(Job(id="j", brand_id="b", use_case="x"), "j_v1", b, bg, RuntimeError("quota"))
    assert Image.open(bg).convert("RGB").getpixel((5, 5)) == (0x11, 0x22, 0x33)


def test_a_plan_with_no_colour_fields_fails_the_variant(tmp_path):
    bg = tmp_path / "bg.png"
    with pytest.raises(RuntimeError, match="no painting.*quota"):
        flow._flat_field_fallback(Job(id="j", brand_id="b", use_case="x"), "j_v1", brief([]), bg,
                                  RuntimeError("quota"))
    assert not bg.exists()
