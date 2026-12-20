"""Curation in the chat: the shortlist and gaps on the proposal card, and the
planning that waits for the user when a gap needs a real asset.

approve → curate_for_proposal: shortlist (pins first) + gaps routed
  search → paint → ask; an "ask" gap posts a blocking question and the plan
  waits (the card stays "planning" with waiting=true).
answer → "Go without" drops the need, "Upload it" waits for an upload
  (on_upload resumes), any other text is direction for the planner; once
  no gap question is open, `resume` plans with the shortlist.
"""
from __future__ import annotations

import logging
import threading

from . import chat, chat_pins, chat_questions, store
from .brief import curate as curate_mod
from .brief import gaps as gaps_mod
from .brief import style_cards

log = logging.getLogger("crux.chat")

AWAITING_UPLOAD = "waiting for your upload"


def _catalog(brand_id: str, chat_id: str) -> list:
    return [a for a in store.query_assets(brand_id, chat_id=chat_id) if a.kind != "doc"]


def _shortlist(found: dict) -> dict:
    """The contract shape of a shortlist."""
    return {"elements": [{k: e.get(k, "") for k in ("id", "name", "why", "png")} for e in found.get("elements") or []],
            "references": [{k: r.get(k, "") for k in ("id", "name", "borrow", "png")} for r in found.get("references") or []]}


def run_curation(brand_id: str, chat_id: str, request: str) -> tuple[dict, list[dict]] | None:
    """(shortlist, routed gaps) for a request; None when the library is empty."""
    catalog = _catalog(brand_id, chat_id)
    if not catalog:
        return None
    catalog = style_cards.backfill(brand_id, catalog)
    pins = chat_pins.pins_of(chat.load_chat(brand_id, chat_id) or {})
    found = curate_mod.curate(request, store.load_grammar(brand_id), catalog, pins)
    routed, with_found = gaps_mod.route_gaps(brand_id, found.get("gaps") or [], found)
    return _shortlist(with_found), routed


def _merged(entries: list[dict], extra: list[dict]) -> list[dict]:
    have = {e["id"] for e in entries}
    return entries + [e for e in extra if e["id"] not in have]


def planner_curation(card: dict, pins: list[dict]) -> dict:
    """What the planner gets: pins first, the card's shortlist, the scene
    objects to paint and the user's answers."""
    sl = card.get("shortlist") or {}
    pin_els = [{"id": p["id"], "why": curate_mod.PINNED} for p in pins if p.get("cls") != "reference"]
    pin_refs = [{"id": p["id"], "borrow": curate_mod.PINNED} for p in pins if p.get("cls") == "reference"]
    return {"elements": _merged(pin_els, sl.get("elements") or []),
            "references": _merged(pin_refs, sl.get("references") or []),
            "paint_in_scene": list(card.get("paint_in_scene") or []),
            "directions": list(card.get("directions") or [])}


def _ask(brand_id: str, chat_id: str, msg_id: str, need: str) -> None:
    chat_questions.post_question(
        brand_id, chat_id,
        f"This design needs {need}, and the brand library has none. Upload it, or go without?",
        chat_questions.GAP_OPTIONS, allow_text=True, blocking=True, proposal_id=msg_id, gap=need)


def curate_for_proposal(brand_id: str, chat_id: str, msg_id: str) -> dict | None:
    """The chat's "curate" starter: the curation for the planner, {} when the
    library is empty, None when the plan waits for the user's answers."""
    card = next((m for m in (chat.load_chat(brand_id, chat_id) or {}).get("messages", []) if m["id"] == msg_id), {})
    res = run_curation(brand_id, chat_id, str(card.get("brief") or ""))
    if res is None:
        return {}
    sl, routed = res
    asks = [g for g in routed if g["resolution"] == gaps_mod.ASK]
    chat._patch_message(brand_id, chat_id, msg_id, shortlist=sl, gaps=routed, paint_in_scene=gaps_mod.paint_list(routed),
                        directions=[], waiting=bool(asks), awaiting_upload=False)
    for g in asks:
        _ask(brand_id, chat_id, msg_id, g["need"])
    if asks:
        log.info("[%s] planning %s waits for %d answers", chat_id, msg_id, len(asks))
        return None
    return planner_curation({**card, "shortlist": sl, "paint_in_scene": gaps_mod.paint_list(routed)}, [])


def answer(brand_id: str, chat_id: str, msg_id: str, text: str, starters: dict) -> dict:
    """Answer a question card, then resume: planning for a gap question, the agent otherwise."""
    q = chat_questions.answer_question(brand_id, chat_id, msg_id, text)
    if q.get("proposal_id"):
        threading.Thread(target=_on_gap_answer, args=(brand_id, chat_id, q, starters), daemon=True).start()
    else:
        threading.Thread(target=chat.reply, args=(brand_id, chat_id, starters), daemon=True).start()
    return q


def _note_answer(card: dict, need: str, ans: str) -> None:
    for g in card.get("gaps") or []:
        if g.get("need") != need or g.get("resolution") != gaps_mod.ASK:
            continue
        if ans == chat_questions.GO_WITHOUT:
            g.update(note="going without it", dropped=True)
        elif ans == chat_questions.UPLOAD_IT:
            g["note"] = AWAITING_UPLOAD
            card["awaiting_upload"] = True
        else:
            g["note"] = f"your direction: {ans}"[:200]
            card["directions"] = [*(card.get("directions") or []), f"{need}: {ans}"[:400]]


def _on_gap_answer(brand_id: str, chat_id: str, q: dict, starters: dict) -> None:
    pid, need, ans = q["proposal_id"], q.get("gap", ""), q.get("answer", "")

    def apply(doc):
        card = next((m for m in doc["messages"] if m["id"] == pid), None)
        if card is not None:
            _note_answer(card, need, ans)

    chat._update(brand_id, chat_id, apply)
    if ans == chat_questions.UPLOAD_IT:
        chat.post(brand_id, chat_id, "assistant",
                  f"Upload {need} here (use it as an asset) and I'll carry on planning.")
    resume(brand_id, chat_id, pid, starters)


def resume(brand_id: str, chat_id: str, msg_id: str, starters: dict) -> bool:
    """Plan a waiting proposal once nothing blocks it (claimed once); True when it ran."""
    claimed: dict = {}

    def apply(doc):
        card = next((m for m in doc["messages"] if m["id"] == msg_id and m.get("kind") == "proposal"), None)
        if card is None or card.get("status") != "planning" or not card.get("waiting"):
            return
        if card.get("awaiting_upload") or chat_questions.open_gap_questions(doc, msg_id):
            return
        card["waiting"] = False
        claimed.update(card)

    doc = chat._update(brand_id, chat_id, apply)
    if not claimed or not claimed.get("job_id"):
        return False
    curation = planner_curation(claimed, chat_pins.pins_of(doc))
    chat.run_plan(brand_id, chat_id, msg_id, claimed["job_id"], starters, claimed.get("references"), curation)
    return True


def on_upload(brand_id: str, chat_id: str, starters: dict) -> None:
    """An upload arrived: proposals waiting for one carry on planning."""
    pids: list[str] = []

    def apply(doc):
        for m in doc["messages"]:
            if m.get("kind") == "proposal" and m.get("status") == "planning" and m.get("awaiting_upload"):
                m["awaiting_upload"] = False
                for g in m.get("gaps") or []:
                    if g.get("note") == AWAITING_UPLOAD:
                        g["note"] = "uploaded"
                pids.append(m["id"])

    chat._update(brand_id, chat_id, apply)
    for pid in pids:
        resume(brand_id, chat_id, pid, starters)


def preview(brand_id: str, chat_id: str, request: str) -> str:
    """The curate_assets tool: show the shortlist and gaps; plans nothing."""
    res = run_curation(brand_id, chat_id, request)
    if res is None:
        return "the brand library is empty: nothing to choose from yet"
    sl, routed = res
    imgs = [i for e in [*sl["elements"], *sl["references"]] for i in [chat._img(e["png"], e["name"])] if i]
    chat.post(brand_id, chat_id, "step", f"What I'd use for: {request}"[:300], imgs[:12], step="Asset shortlist",
              kind="shortlist", shortlist=sl, gaps=routed)
    els = "; ".join(f"{e['name']} (id {e['id']}): {e['why']}" for e in sl["elements"])
    refs = "; ".join(f"{r['name']} (id {r['id']}): borrow {r['borrow']}" for r in sl["references"])
    gaps = "; ".join(f"{g['need']} → {g['resolution']}" for g in routed) or "none"
    return f"shortlist shown. Elements: {els or 'none'}. References: {refs or 'none'}. Gaps: {gaps}."
