"""Round 9: what the Christmas run showed (empty card, text half on cards,
a painter's guide that did not match the layout)."""
from io import BytesIO

from PIL import Image

from app import config, llm, store
from app.compose import fill
from app.layout import system
from app.models import Asset, BgField, Brief, CopyBlock, Placement


def T(role, rect, content, **st):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": "#111111", **st})


def S(role, rect, fill_="#F7F7F7", **st):
    return Placement(kind="shape", role=role, rect=rect, style={"fill": fill_, "shape": "rect", "radius": 16, **st})


def mk(*ps, fields=()):
    return Brief(job_id="j", use_case="x", ratio="9:16", copy=CopyBlock(headline="h"), placements=list(ps), bg_fields=list(fields))


def test_a_card_that_holds_nothing_is_dropped():
    out = system.apply(mk(S("calendar_card", [0.05, 0.05, 0.3, 0.3]), T("headline", [0.06, 0.45, 0.88, 0.12], "Christmas Eve")))
    assert [p.role for p in out.placements] == ["headline"]


def test_a_ring_and_a_card_behind_an_image_are_kept():
    ring = Placement(kind="shape", role="accent_ring", rect=[0.5, 0.05, 0.4, 0.3], style={"fill": "none", "stroke": "#FFC800", "shape": "circle"})
    disc = S("hero_disc", [0.1, 0.1, 0.35, 0.35], shape="circle")
    hero = Placement(kind="image", role="hero", rect=[0.15, 0.15, 0.25, 0.25], asset_id="flame")
    out = system.apply(mk(ring, disc, hero, T("headline", [0.06, 0.6, 0.88, 0.1], "Hi")))
    assert {"accent_ring", "hero_disc", "hero"} <= {p.role for p in out.placements}


def test_text_half_on_cards_ends_up_inside_one_card():
    head_card = S("headline_card", [0.5, 0.525, 0.4, 0.17], "#FFFFFF")
    body_card = S("body_card", [0.5, 0.713, 0.4, 0.084], "#FFFFFF")
    out = system.apply(mk(head_card, body_card,
                          T("headline", [0.52, 0.55, 0.36, 0.12], "Forgot practice? Streak at risk."),
                          T("sub", [0.52, 0.69, 0.36, 0.021], "One lesson keeps it alive."),
                          T("body", [0.52, 0.738, 0.36, 0.034], "Quick session now, celebrate later.")))
    cards = [p for p in out.placements if p.kind == "shape"]
    assert len(cards) == 1  # one copy block, one card
    texts = [p for p in out.placements if p.kind == "text"]
    assert all(system._inside(t.rect, cards[0].rect, frac=0.95) for t in texts)


def test_the_painters_guide_carries_the_art_only(tmp_path, monkeypatch):
    flame = tmp_path / "flame.png"
    Image.new("RGBA", (64, 64), (255, 120, 0, 255)).save(flame)
    monkeypatch.setattr(store, "load_catalog", lambda b: [Asset(id="flame", name="flame", kind="charm", png=str(flame))])
    seen = {}

    def edit_image(prompt, src, size="1024x1024", **kw):
        seen["ref"], seen["prompt"] = Image.open(src).convert("RGB"), prompt
        out = BytesIO()
        Image.new("RGB", (8, 8)).save(out, format="PNG")
        return out.getvalue()

    monkeypatch.setattr(llm, "edit_image", edit_image)
    monkeypatch.setattr(config, "IMAGE_BACKEND", "fal")  # a backend whose layout-first guide is the art one
    monkeypatch.delenv("FILL_REFERENCE", raising=False)
    b = mk(Placement(kind="image", role="hero", rect=[0.5, 0.05, 0.4, 0.2], asset_id="flame"),
           S("cta_pill", [0.06, 0.8, 0.5, 0.06], "#FF4B4B", shape="pill"),
           T("cta", [0.1, 0.81, 0.4, 0.04], "Start"),
           T("headline", [0.06, 0.45, 0.88, 0.12], "Christmas Eve", color="#FFFFFF"),
           fields=[BgField(rect=[0, 0, 1, 0.4], color="#58CC02")])
    fill.fill_background(b, tmp_path / "bg.png", brand_id="duo", workdir=tmp_path)
    ref = seen["ref"]
    W, H = ref.size
    assert ref.getpixel((int(0.7 * W), int(0.15 * H))) == (255, 120, 0)  # the art, where it rests
    assert ref.getpixel((int(0.3 * W), int(0.83 * H))) == (255, 255, 255)  # the button holds text: described, not drawn
    assert ref.getpixel((int(0.5 * W), int(0.5 * H))) == (255, 255, 255)  # no headline glyphs
    assert ref.getpixel((int(0.5 * W), int(0.3 * H))) == (255, 255, 255)  # no colour field block
    assert "Keep the bottom left plain" in seen["prompt"] and "card" not in seen["prompt"].split("Scene")[0]
