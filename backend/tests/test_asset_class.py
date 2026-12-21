from PIL import Image

from app.ingest.groups import cls_of
from app.models import Asset


def asset(tmp_path, name, mode, size, color):
    p = tmp_path / f"{name}.png"
    Image.new(mode, size, color).save(p)
    return Asset(id=name, name=name, kind="single", png=str(p))


def test_an_opaque_full_scene_is_a_reference_not_a_stamp(tmp_path):
    assert cls_of(asset(tmp_path, "scene", "RGB", (1024, 1024), (250, 235, 230))) == "reference"


def test_a_cut_out_illustration_stays_an_element(tmp_path):
    a = asset(tmp_path, "cutout", "RGBA", (1024, 1024), (0, 0, 0, 0))
    assert cls_of(a) == "element"


def test_a_small_opaque_badge_stays_an_element(tmp_path):
    assert cls_of(asset(tmp_path, "badge", "RGB", (200, 200), (255, 200, 0))) == "element"
