"""Question cards: the agent (or the planner, for a missing asset) asks the user.

A question is an assistant message with kind "question":
  {"id", "role": "assistant", "kind": "question", "question", "options",
   "allow_text", "blocking", "status": "open"|"answered", "answer"}
A gap question also carries "proposal_id" and "gap" (the missing need).
"""
from __future__ import annotations

import logging

from . import chat

log = logging.getLogger("crux.chat")

MAX_BEFORE_PROPOSAL = 3  # the agent asks at most this many before it proposes
MAX_OPTIONS = 6
MAX_ANSWER = 1000
UPLOAD_IT, GO_WITHOUT = "Upload it", "Go without"
GAP_OPTIONS = [UPLOAD_IT, GO_WITHOUT]


class QuestionError(ValueError):
    """The question cannot take this answer (unknown, already answered, not an option)."""


def post_question(brand_id: str, chat_id: str, question: str, options: list | None = None,
                  allow_text: bool = True, blocking: bool = True, **extra) -> dict:
    """Post an open question card; returns the message."""
    text = str(question or "").strip()[:500]
    if not text:
        raise QuestionError("the question is empty")
    opts = [str(o).strip()[:80] for o in options or [] if str(o).strip()][:MAX_OPTIONS]
    return chat.post(brand_id, chat_id, "assistant", text, kind="question", question=text, options=opts,
                     allow_text=bool(allow_text) or not opts, blocking=bool(blocking), status="open", answer="", **extra)


def asked_since_proposal(chat_doc: dict) -> int:
    """Agent questions asked since the last design proposal."""
    n = 0
    for m in reversed(chat_doc.get("messages", [])):
        if m.get("kind") == "proposal":
            break
        if m.get("kind") == "question" and not m.get("proposal_id"):
            n += 1
    return n


def open_gap_questions(chat_doc: dict, proposal_id: str) -> list[dict]:
    return [m for m in chat_doc.get("messages", []) if m.get("kind") == "question"
            and m.get("proposal_id") == proposal_id and m.get("status") == "open"]


def _check(m: dict, answer: str) -> None:
    if m.get("status") != "open":
        raise QuestionError("this question is already answered")
    if not m.get("allow_text") and answer not in (m.get("options") or []):
        raise QuestionError("pick one of the options")


def answer_question(brand_id: str, chat_id: str, msg_id: str, answer: str) -> dict:
    """Mark the question answered (once, atomically) and post the answer as the
    user's message; returns the question as answered."""
    text = str(answer or "").strip()[:MAX_ANSWER]
    if not text:
        raise QuestionError("the answer is empty")
    found: dict = {}

    def apply(doc):
        m = next((m for m in doc["messages"] if m["id"] == msg_id and m.get("kind") == "question"), None)
        if m is None:
            raise QuestionError("no such question")
        _check(m, text)
        m.update(status="answered", answer=text)
        found.update(m)

    chat._update(brand_id, chat_id, apply)
    chat.post(brand_id, chat_id, "user", text, answer_to=msg_id)
    log.info("[%s] question %s answered", chat_id, msg_id)
    return found
