"""Round 6: what the first design-system run still got wrong, as general rules."""
from app.layout import judge, system
from app.models import Brief, CopyBlock, Placement


def T(role, rect, content, **st):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": "#111111", **st})


def mk(*ps):
    return Brief(job_id="j", use_case="x", ratio="4:5", copy=CopyBlock(headline="h"), placements=list(ps))


def test_one_copy_block_takes_one_alignment():
    b = system.apply(mk(T("headline", [0.1, 0.1, 0.8, 0.12], "30 Days. Double XP.", align="left"),
                        T("sub", [0.2, 0.25, 0.6, 0.05], "Join millions this summer", align="center"),
                        T("body", [0.1, 0.32, 0.8, 0.05], "One lesson a day", align="center")))
    assert {p.style.get("align", "left") for p in b.placements if p.kind == "text"} == {"left"}


def test_a_piece_on_the_logo_is_a_hard_failure():
    logo = Placement(kind="image", role="logo", rect=[0.6, 0.85, 0.3, 0.06], asset_id="logo")
    pill = Placement(kind="shape", role="cta_pill", rect=[0.45, 0.84, 0.3, 0.08], style={"fill": "#FF4B4B", "shape": "pill"})
    assert any("logo" in f for f in judge.hard_failures(mk(logo, pill)))


def test_a_copy_block_stays_inside_the_safe_margins():
    pill = Placement(kind="shape", role="cta_pill", rect=[0.7, 0.75, 0.3, 0.07], style={"fill": "#58CC02", "shape": "pill"})
    out = system.apply(mk(T("headline", [0.68, 0.5, 0.32, 0.15], "30-Day Streak. Double XP."),
                          pill, T("cta", [0.72, 0.76, 0.26, 0.05], "Start Streak Today")))
    for p in out.placements:
        assert p.rect[0] + p.rect[2] <= 1 - system.MARGIN + 1e-6


def test_headline_and_sub_planned_apart_still_read_as_one_block():
    out = system.apply(mk(T("headline", [0.1, 0.2, 0.8, 0.12], "30 Days. Zero Breaks."),
                          T("sub", [0.1, 0.5, 0.8, 0.06], "Keep your streak alive all August")))
    h, s = out.placements
    assert s.rect[1] - (h.rect[1] + h.rect[3]) < 0.05


def test_a_cta_pill_over_the_hero_image_is_a_hard_failure():
    hero = Placement(kind="image", role="hero", rect=[0.4, 0.3, 0.5, 0.5], asset_id="flame")
    pill = Placement(kind="shape", role="cta_pill", rect=[0.06, 0.45, 0.45, 0.08], style={"fill": "#58CC02", "shape": "pill"})
    assert any("cta_pill" in f for f in judge.hard_failures(mk(hero, pill)))


def test_planner_style_junk_does_not_skip_the_system():
    out = system.apply(mk(T("headline", [0.1, 0.1, 0.8, 0.12], "30 Days", size="clamp(2.2rem, 6vw, 3.5rem)",
                            lineHeight="tight", weight="heavy")))
    st = out.placements[0].style
    assert isinstance(st["size"], int) and st["size"] > 0


def test_the_pass_is_idempotent():
    card = Placement(kind="shape", role="stat_card", rect=[0.06, 0.4, 0.4, 0.25], style={"fill": "#EEEEEE", "shape": "rect"})
    b = mk(T("headline", [0.06, 0.06, 0.88, 0.12], "Duolingo by the Numbers"), T("sub", [0.06, 0.2, 0.7, 0.05], "Small habits"),
           card, T("stat", [0.06, 0.45, 0.4, 0.1], "100M+"), T("stat_label", [0.06, 0.56, 0.4, 0.05], "Monthly learners"))
    once = system.apply(b)
    twice = system.apply(system.apply(once))
    assert [p.style.get("size") for p in once.placements] == [p.style.get("size") for p in twice.placements]
    for a, c in zip(once.placements, twice.placements):
        assert all(abs(u - v) < 0.002 for u, v in zip(a.rect, c.rect))


def test_type_is_not_stepped_down_when_that_does_not_help(monkeypatch):
    from app.layout import judge as j

    monkeypatch.setattr(j, "failing_text_roles", lambda b: {"stat"})  # a failure shrinking cannot fix
    monkeypatch.setattr(j, "hard_failures", lambda b: ["text stat has no padding inside card"])
    b = mk(T("stat", [0.1, 0.4, 0.4, 0.12], "100M+"))
    free = system._apply_once(b, "", {})
    out = system.apply(b)
    assert out.placements[0].style["size"] == free.placements[0].style["size"]


def test_a_blocked_logo_moves_to_a_free_corner_at_its_size():
    logo = Placement(kind="image", role="logo", rect=[0.6, 0.86, 0.3, 0.06], asset_id="logo")
    pill = Placement(kind="shape", role="cta_pill", rect=[0.45, 0.85, 0.3, 0.08], style={"fill": "#FF4B4B", "shape": "pill"})
    label = T("cta", [0.48, 0.865, 0.24, 0.05], "Start now")
    out = system.apply(mk(T("headline", [0.06, 0.1, 0.88, 0.12], "Keep your streak"), pill, label, logo))
    lg = next(p for p in out.placements if p.role == "logo")
    assert abs(lg.rect[2] - 0.3) < 1e-6
    assert not [f for f in judge.hard_failures(out) if "logo" in f]


def test_icons_in_cards_take_one_corner_slot_and_text_makes_room():
    cards = [Placement(kind="shape", role="stat_card", rect=[x, 0.4, 0.4, 0.25], style={"fill": "#EEEEEE", "shape": "rect"})
             for x in (0.06, 0.52)]
    icons = [Placement(kind="image", role="icon", rect=[0.08, 0.42, 0.08, 0.08], asset_id="a"),
             Placement(kind="image", role="icon", rect=[0.7, 0.5, 0.1, 0.1], asset_id="b")]
    stats = [T("stat", [0.06, 0.45, 0.4, 0.1], "100M+"), T("stat", [0.52, 0.45, 0.4, 0.1], "40+")]
    out = system.apply(mk(*cards, *icons, *stats))
    ic = [p for p in out.placements if p.kind == "image"]
    cs = [p for p in out.placements if p.kind == "shape"]
    for icon, card in zip(ic, cs):
        right = card.rect[0] + card.rect[2] - system.CARD_INSET
        assert abs(icon.rect[0] + icon.rect[2] - right) < 0.005  # pinned to the top-right corner
    assert abs(ic[0].rect[2] - ic[1].rect[2]) < 1e-6  # same size in every card
    assert judge.hard_failures(out) == []


def test_a_title_that_would_run_into_the_cards_is_stepped_down():
    card = Placement(kind="shape", role="stat_card", rect=[0.06, 0.2, 0.88, 0.3], style={"fill": "#EEEEEE", "shape": "rect"})
    out = system.apply(mk(card, T("headline", [0.06, 0.06, 0.88, 0.12], "Duolingo by the Numbers for every learner"),
                          T("sub", [0.06, 0.15, 0.88, 0.04], "Small habits, global impact"),
                          T("stat", [0.1, 0.3, 0.5, 0.1], "5 min")))
    assert judge.hard_failures(out) == []


def test_a_centred_logo_under_a_growing_pill_slides_down_and_stays_centred():
    # chat aac45d3d25: the pill hugs its label, grows onto the logo, and the
    # logo used to jump to the bottom-left corner
    pill = Placement(kind="shape", role="cta_pill", rect=[0.2, 0.83, 0.6, 0.07], style={"fill": "#58CC02", "shape": "pill"})
    label = T("cta", [0.2, 0.83, 0.6, 0.07], "Start your streak")
    logo = Placement(kind="image", role="logo", rect=[0.35, 0.91, 0.3, 0.07], asset_id="logo")
    out = system.apply(mk(T("headline", [0.1, 0.03, 0.8, 0.12], "Learn a language in 2027"), pill, label, logo))
    lg = next(p for p in out.placements if p.role == "logo")
    assert abs(lg.rect[0] + lg.rect[2] / 2 - 0.5) < 0.01  # still centred
    assert not [f for f in judge.hard_failures(out) if "logo" in f]
