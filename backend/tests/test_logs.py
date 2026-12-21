"""Terminal logging: polls stay quiet, everything else shows, timings are logged."""
import logging

import pytest

from app import logs


def access(method, status):
    return logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                             ("127.0.0.1:1", method, "/api/jobs/x", "1.1", status), None)


def test_successful_get_polls_are_dropped_but_posts_and_errors_show():
    f = logs.QuietPolls()
    assert not f.filter(access("GET", 200))
    assert f.filter(access("POST", 200))
    assert f.filter(access("GET", 500))


def test_timed_logs_start_and_duration(caplog):
    log = logging.getLogger("t")
    with caplog.at_level(logging.INFO, logger="t"):
        with logs.timed(log, "image generate"):
            pass
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs[0] == "image generate ..." and msgs[1].startswith("image generate done in")


def test_timed_logs_a_failure_and_reraises(caplog):
    log = logging.getLogger("t")
    with caplog.at_level(logging.INFO, logger="t"), pytest.raises(RuntimeError):
        with logs.timed(log, "text call"):
            raise RuntimeError("boom")
    assert "failed after" in caplog.records[-1].getMessage()
