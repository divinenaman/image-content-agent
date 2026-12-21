"""The logo takes the colourway that reads on the painted pixels."""
import numpy as np
from PIL import Image

from app.compose import backing
from app.models import Asset, Brief, CopyBlock, Placement, SlotFill


def bg(tmp_path, arr):
    p = tmp_path / "bg.png"
    Image.fromarray(arr.astype("uint8")).save(p)
    return str(p)


def test_the_logo_takes_the_colourway_that_reads_on_the_painted_pixels(tmp_path):
    green = Asset(id="logo_green", name="logo green", kind="logo", png="g.png", colors=["#30C000"], colorway="green", colorway_group="logo")
    white = Asset(id="logo_white", name="logo white", kind="logo", png="w.png", colors=["#F0F0F0"], colorway="white", colorway_group="logo")
    arr = np.zeros((400, 400, 3)); arr[:] = (60, 170, 30)  # painted grass under the logo
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"),
              placements=[Placement(kind="image", role="logo", rect=[0.05, 0.85, 0.3, 0.08], asset_id="logo_green")])
    b.slots = [SlotFill(role="logo", asset_id="logo_green")]
    notes = backing.fit_logo_colorway(bg(tmp_path, arr), b, [green, white])
    assert b.placements[0].asset_id == "logo_white" and notes
    assert b.slots[0].asset_id == "logo_white"  # the selected-assets sheet shows what ships


def test_the_planned_colourway_stays_while_it_reads(tmp_path):
    green = Asset(id="logo_green", name="logo green", kind="logo", png="g.png", colors=["#58CC02"], colorway="green", colorway_group="logo")
    black = Asset(id="logo_black", name="logo black", kind="logo", png="b.png", colors=["#111111"], colorway="black", colorway_group="logo")
    arr = np.zeros((400, 400, 3)); arr[:] = (250, 250, 245)  # a pale sky: green reads, black reads even more
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"),
              placements=[Placement(kind="image", role="logo", rect=[0.35, 0.85, 0.3, 0.08], asset_id="logo_green")])
    assert backing.fit_logo_colorway(bg(tmp_path, arr), b, [green, black]) == []
    assert b.placements[0].asset_id == "logo_green"  # the plan's colour, as the user approved it
