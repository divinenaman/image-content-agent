"""The planner's answer is read with the shared JSON parser."""
from app.brief import fastplan


def test_a_thinking_model_answer_is_parsed():
    raw = '<think>first {"draft": 1}</think>\n```json\n{"name": "Streak", "placements": []}\n```'
    assert fastplan._parse(raw) == {"name": "Streak", "placements": []}


def test_an_answer_without_json_is_an_empty_design():
    assert fastplan._parse("sorry, I cannot") == {}
