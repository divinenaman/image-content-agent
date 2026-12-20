"""The chat agent's library tools: ask the user, curate, pin.

ask_user posts a question card and ends the agent's turn (the answer resumes
it); curate_assets shows the shortlist and gaps for a request without
planning; pin_asset puts a library asset in this chat's designs.
"""
from __future__ import annotations

import logging

from .ids import is_asset_id

log = logging.getLogger("crux.chat")

TOOLS = [
    {"type": "function", "function": {
        "name": "ask_user", "description": "Ask the user one short question when the answer would change the design (audience, offer, must-have assets, tone, format). Shows a question card with options; ends your turn until they answer.",
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"}, "description": "2-4 short answers to pick from."},
            "allow_text": {"type": "boolean", "description": "Whether the user may also type their own answer (default true)."}},
            "required": ["question"]}}},
    {"type": "function", "function": {
        "name": "curate_assets", "description": "Show which brand assets and style references you would use for a request, and what is missing, without planning anything.",
        "parameters": {"type": "object", "properties": {"request": {"type": "string"}}, "required": ["request"]}}},
    {"type": "function", "function": {
        "name": "pin_asset", "description": "Pin a brand asset by id (from find_assets) so this chat's designs always use it.",
        "parameters": {"type": "object", "properties": {"asset_id": {"type": "string"}}, "required": ["asset_id"]}}},
]
NAMES = {t["function"]["name"] for t in TOOLS}


def _ask_user(brand_id: str, chat_id: str, args: dict, state: dict) -> str:
    from . import chat, chat_questions

    if chat_questions.asked_since_proposal(chat.load_chat(brand_id, chat_id) or {}) >= chat_questions.MAX_BEFORE_PROPOSAL:
        return (f"error: you already asked {chat_questions.MAX_BEFORE_PROPOSAL} questions; "
                "act on what you know now (propose a design)")
    options = args.get("options") if isinstance(args.get("options"), list) else []
    try:
        chat_questions.post_question(brand_id, chat_id, str(args.get("question") or ""), options,
                                     allow_text=args.get("allow_text") is not False, blocking=True)
    except chat_questions.QuestionError as e:
        return f"error: {e}"
    state["stop"] = True
    return "question shown; wait for the user's answer"


def _pin(brand_id: str, chat_id: str, args: dict) -> str:
    from . import chat_pins

    asset_id = str(args.get("asset_id") or "")
    if not is_asset_id(asset_id):
        return "error: not an asset id"
    try:
        pins = chat_pins.pin(brand_id, chat_id, asset_id)
    except chat_pins.PinError:
        return f"error: no asset {asset_id} in the brand library (use find_assets for ids)"
    return f"pinned {asset_id}; pinned now: {', '.join(p['name'] for p in pins)}"


def run(brand_id: str, chat_id: str, name: str, args: dict, state: dict) -> str:
    if name == "ask_user":
        return _ask_user(brand_id, chat_id, args, state)
    if name == "pin_asset":
        return _pin(brand_id, chat_id, args)
    if name == "curate_assets":
        from . import chat_curation

        request = str(args.get("request") or "").strip()[:2000]
        return chat_curation.preview(brand_id, chat_id, request) if request else "error: a request is required"
    return f"error: unknown tool {name}"
