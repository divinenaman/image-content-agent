"""The painter hears each piece's colours and each copy ink, so art and copy do not merge with the painting."""
from app import store
from app.compose import fill
from app.models import Asset, Brief, CopyBlock, Placement


def brief(*ps):
    return Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), placements=list(ps))


def test_the_painter_hears_each_pieces_colours_and_each_copy_ink(monkeypatch):
    monkeypatch.setattr(store, "get_asset", lambda b, aid: Asset(id=aid, name="streak flame", kind="charm", png="f.png",
                                                                  colors=["#FF7A00", "#C8F000"]))
    b = brief(Placement(kind="image", role="hero", rect=[0.6, 0.1, 0.3, 0.3], asset_id="flame"),
              Placement(kind="text", role="headline", rect=[0.06, 0.1, 0.5, 0.15], content="Hi", style={"color": "#FFFFFF"}))
    p = fill.bg_prompt(b, None, brand_id="duo")
    assert "#FF7A00" in p and "contrast" in p
    assert "light copy" in p.lower() and "deep" in p.lower()  # white copy needs a deep area
