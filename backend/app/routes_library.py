"""API: the asset's element/reference switch, chat pins and question answers.

Every brand/chat/msg id in the path is checked by the app-wide dependency in
main.py; asset ids (longer) are checked here.
"""
from __future__ import annotations

import logging
import threading
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import chat, chat_curation, chat_pins, chat_questions, store
from .brief import style_cards
from .ids import validate_asset_id
from .ingest import groups

log = logging.getLogger("crux.api")
router = APIRouter()


def _starters() -> dict:
    from .main import CHAT_STARTERS  # main includes this router after defining them

    return CHAT_STARTERS


def _chat_or_404(brand_id: str, chat_id: str) -> dict:
    doc = chat.load_chat(brand_id, chat_id)
    if doc is None:
        raise HTTPException(404, "chat not found")
    return doc


class AssetPatch(BaseModel):
    cls: Literal["element", "reference"]


def set_asset_class(brand_id: str, asset_id: str, cls: str):
    """Switch an asset's class and lock it as the user's choice; a reference
    without a card gets one (a failed card is logged and left empty)."""

    def apply(a):
        a.cls, a.role_lock = cls, "user"
        if cls == "element":
            a.colorway, a.colorway_group = groups.colorway_of(a)

    asset = store.update_asset(brand_id, asset_id, apply)
    if asset is None or cls != "reference" or asset.style_card:
        return asset
    card = style_cards.describe_style_card(store.resolve_workspace_path(asset.png)) if asset.png else {}
    if not card:
        log.warning("[%s] no style card for %s", brand_id, asset_id)
        return asset
    return store.update_asset(brand_id, asset_id, lambda a: setattr(a, "style_card", card)) or asset


@router.patch("/api/brands/{brand_id}/assets/{asset_id}")
def patch_asset(brand_id: str, asset_id: str, req: AssetPatch):
    """Use an asset as an element or as a reference (the user's choice is kept)."""
    validate_asset_id(asset_id)
    if not store.get_brand(brand_id):
        raise HTTPException(404, "brand not found")
    current = next((a for a in store.library(store.load_catalog(brand_id)) if a.id == asset_id), None)
    asset = set_asset_class(brand_id, asset_id, req.cls) if current is not None else None
    if asset is None:
        raise HTTPException(404, "asset not found")
    return asset.model_dump()


class PinReq(BaseModel):
    asset_id: str = Field(..., max_length=128)


@router.post("/api/brands/{brand_id}/chats/{chat_id}/pins")
def add_pin(brand_id: str, chat_id: str, req: PinReq):
    _chat_or_404(brand_id, chat_id)
    validate_asset_id(req.asset_id)
    try:
        return {"pins": chat_pins.pin(brand_id, chat_id, req.asset_id)}
    except chat_pins.PinError as e:
        raise HTTPException(404, "asset not found") from e


@router.delete("/api/brands/{brand_id}/chats/{chat_id}/pins/{asset_id}")
def remove_pin(brand_id: str, chat_id: str, asset_id: str):
    _chat_or_404(brand_id, chat_id)
    validate_asset_id(asset_id)
    return {"pins": chat_pins.unpin(brand_id, chat_id, asset_id)}


class AnswerReq(BaseModel):
    answer: str = Field(..., max_length=chat_questions.MAX_ANSWER)


@router.post("/api/brands/{brand_id}/chats/{chat_id}/messages/{msg_id}/answer")
def answer_question(brand_id: str, chat_id: str, msg_id: str, req: AnswerReq):
    """Answer a question card: the agent (or the waiting plan) carries on."""
    doc = _chat_or_404(brand_id, chat_id)
    q = next((m for m in doc["messages"] if m["id"] == msg_id and m.get("kind") == "question"), None)
    if q is None:
        raise HTTPException(404, "question not found")
    if q.get("status") != "open":
        raise HTTPException(409, "this question is already answered")
    try:
        chat_curation.answer(brand_id, chat_id, msg_id, req.answer, _starters())
    except chat_questions.QuestionError as e:
        raise HTTPException(409 if "already" in str(e) else 400, str(e)) from e
    return {"ok": True}


def resume_after_upload(brand_id: str, chat_id: str) -> None:
    """Proposals waiting for an upload carry on (in the background)."""
    threading.Thread(target=chat_curation.on_upload, args=(brand_id, chat_id, _starters()), daemon=True).start()
