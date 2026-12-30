"""The critic round: a separate, cool-headed call scores the pitched ideas; the best n are built."""
import json

from app import llm
from app.brief import critic, fastplan
from app.models import Grammar

IDEAS = [
    {"idea": "a phone that is a passport", "device": "object double duty", "picture": "passport phone"},
    {"idea": "a calendar on fire", "device": "streak as flame", "picture": "burning calendar"},
    {"idea": "a calendar on fire again", "device": "streak as flame", "picture": "burning calendar pages"},
    {"idea": "a tiny owl on a giant word", "device": "scale surprise", "picture": "owl atop huge letters"},
]


def score(i, total_each):
    return {"index": i, "sells": total_each, "story": total_each, "originality": total_each, "brand_fit": total_each, "request_fit": total_each,
            "paintability": total_each, "visual_craft": total_each, "reason": f"idea {i}"}


def test_the_top_n_by_total_are_chosen():
    scores = [score(0, 5), score(1, 9), score(2, 3), score(3, 7)]
    assert critic.choose(IDEAS, critic.clamp_scores(scores, len(IDEAS)), 2) == [1, 3]


def test_ties_go_to_the_idea_most_different_from_those_already_chosen():
    scores = [score(0, 8), score(1, 9), score(2, 8), score(3, 2)]
    # 0 and 2 tie; 2 is nearly the same as the chosen 1, so 0 wins
    assert critic.choose(IDEAS, critic.clamp_scores(scores, len(IDEAS)), 2) == [1, 0]


def test_scores_are_clamped_and_bad_rows_dropped():
    rows = critic.clamp_scores([{"index": 0, "originality": 40, "brand_fit": -3, "request_fit": "7",
                                 "paintability": None, "visual_craft": 5, "sells": 3, "story": 4,
                                 "reason": "x" * 400},
                                {"index": 99}, "junk", {"index": "1"}], 2)
    assert set(rows) == {0}
    r = rows[0]
    assert r["originality"] == 10 and r["brand_fit"] == 1 and r["request_fit"] == 7 and r["paintability"] == 1
    assert r["total"] == 10 + 1 + 7 + 1 + 5 + 3 + 4 and len(r["reason"]) <= 200


def test_the_critic_is_a_separate_cool_call(monkeypatch):
    seen = []

    def text(system, user, **k):
        seen.append((system, json.loads(user), k))
        return json.dumps({"scores": [score(0, 5), score(1, 9)]})

    monkeypatch.setattr(llm, "chat_text", text)
    rows = critic.score_ideas(IDEAS[:2], "poster", Grammar(brand="Duo"), {"expressiveness": 2})
    system, payload, kwargs = seen[0]
    assert kwargs["temperature"] <= 0.3
    for k in ("sells", "story", "originality", "brand_fit", "request_fit", "paintability", "visual_craft"):
        assert k in system
    assert payload["design_voice"] == {"expressiveness": 2} and len(payload["ideas"]) == 2
    assert rows[1]["total"] == 63


def test_ideate_pitches_then_the_critic_chooses(monkeypatch):
    monkeypatch.setattr(fastplan, "recipes_for", lambda *a, **k: [])
    replies = [json.dumps({"ideas": IDEAS}), json.dumps({"scores": [score(0, 1), score(1, 2), score(2, 3), score(3, 9)]})]
    systems = []
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: systems.append(s) or replies.pop(0))
    out = fastplan.ideate("poster", Grammar(), [], 2, "2026-12-14")
    assert [c["idea"] for c in out] == [IDEAS[3]["idea"], IDEAS[2]["idea"]]
    assert "choose" not in systems[0].lower()  # the pitch no longer picks its own winners
    assert out[0]["critic"]["total"] == 63


def test_a_failed_critic_falls_back_to_the_pitch_choice(monkeypatch):
    monkeypatch.setattr(fastplan, "recipes_for", lambda *a, **k: [])
    replies = [json.dumps({"ideas": IDEAS, "chosen": [2, 0]})]

    def text(s, u, **k):
        if not replies:
            raise RuntimeError("critic down")
        return replies.pop(0)

    monkeypatch.setattr(llm, "chat_text", text)
    assert [c["idea"] for c in fastplan.ideate("poster", Grammar(), [], 2, "")] == [IDEAS[2]["idea"], IDEAS[0]["idea"]]


def test_the_pitch_names_the_cliches_and_the_critic_scores_against_them(monkeypatch):
    """The obvious pictures for the request are named first, so the pitch can
    get past them and the critic can mark an idea built on one."""
    monkeypatch.setattr(fastplan, "recipes_for", lambda *a, **k: [])
    cliches = ["a pile of gift boxes", "fireworks over a skyline"]
    replies = [json.dumps({"cliches": cliches, "ideas": IDEAS}),
               json.dumps({"scores": [score(0, 9), score(1, 2), score(2, 3), score(3, 4)]})]
    seen = []
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: seen.append((s, json.loads(u))) or replies.pop(0))
    fastplan.ideate("poster", Grammar(), [], 2, "2026-12-14")
    pitch_system, critic_system, critic_payload = seen[0][0], seen[1][0], seen[1][1]
    assert "cliches" in pitch_system and "shot" in pitch_system
    assert critic_payload["cliches"] == cliches
    assert "cliches" in critic_system


def test_the_critic_knows_the_brands_placeable_art_and_caps_a_character_it_lacks(monkeypatch):
    """A picture built on the brand's character needs that character as a real
    asset: the painter may not draw it, so without one the idea cannot be made."""
    monkeypatch.setattr(fastplan, "recipes_for", lambda *a, **k: [])
    replies = [json.dumps({"cliches": [], "ideas": IDEAS}),
               json.dumps({"scores": [score(0, 9), score(1, 2), score(2, 3), score(3, 4)]})]
    seen = []
    monkeypatch.setattr(llm, "chat_text", lambda s, u, **k: seen.append((s, json.loads(u))) or replies.pop(0))
    elements = [{"id": "flame", "name": "streak flame", "kind": "single"}, {"id": "wm", "name": "wordmark", "kind": "logo"}]
    fastplan.ideate("poster", Grammar(), elements, 2, "2026-12-14")
    critic_system, payload = seen[1]
    assert payload["brand_assets"] == ["streak flame (single)", "wordmark (logo)"]
    assert "brand_assets" in critic_system and "character" in critic_system
