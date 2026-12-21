"""Terminal logging for the dev server.

LOG_LEVEL (default INFO) sets the level. HTTP access lines for successful GETs
are dropped by default because the UI polls job and chat status every second;
LOG_ACCESS=all shows every request.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from contextlib import contextmanager
from typing import Iterator

FORMAT = "%(asctime)s %(levelname)-5s %(name)-14s %(message)s"
DATEFMT = "%H:%M:%S"


class QuietPolls(logging.Filter):
    """Drop uvicorn access lines for successful GETs (status polling)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        if len(args) >= 5:
            method, status = str(args[1]), args[4]
            if method == "GET" and isinstance(status, int) and status < 400:
                return False
        return True


def setup() -> None:
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(FORMAT, DATEFMT))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for noisy in ("httpx", "httpcore", "openai", "PIL", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if os.getenv("LOG_ACCESS", "").lower() != "all":
        logging.getLogger("uvicorn.access").addFilter(QuietPolls())


@contextmanager
def timed(log: logging.Logger, what: str) -> Iterator[None]:
    """Log `what` when it starts and how long it took (or how it failed)."""
    t0 = time.monotonic()
    log.info("%s ...", what)
    try:
        yield
    except Exception as e:
        log.warning("%s failed after %.1fs: %s", what, time.monotonic() - t0, str(e)[:200])
        raise
    log.info("%s done in %.1fs", what, time.monotonic() - t0)
