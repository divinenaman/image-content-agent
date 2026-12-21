"""Planning progress: the stage a plan is at ("pitching ideas", "designing 2
concepts", ...), sent to whoever listens (the chat writes it on the proposal
card so the user sees something is happening). Report from the planning
thread: a context variable does not reach worker threads."""
from __future__ import annotations

import contextlib
import logging
from contextvars import ContextVar
from typing import Callable, Iterator

log = logging.getLogger(__name__)

_LISTENER: ContextVar[Callable[[str], None] | None] = ContextVar("plan_progress", default=None)


@contextlib.contextmanager
def reporting(listener: Callable[[str], None]) -> Iterator[None]:
    """Stages reported inside this block go to `listener`."""
    token = _LISTENER.set(listener)
    try:
        yield
    finally:
        _LISTENER.reset(token)


def report(stage: str) -> None:
    """Tell the listener (if any) the stage planning is at; a listener that
    fails is logged and never stops the plan."""
    listener = _LISTENER.get()
    if listener is None:
        return
    try:
        listener(stage)
    except Exception as e:  # noqa: BLE001 - progress is a courtesy, never a blocker
        log.warning("[plan] progress listener failed: %s", str(e)[:120])
