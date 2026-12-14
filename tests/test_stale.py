"""The cache that keeps Overview quick while a scrub makes the btrfs commands slow."""
import threading
import time

import pytest

from app.stale import StaleCache


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def wait_for(cond, seconds=3):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_first_ask_waits_and_computes():
    c = StaleCache(clock=Clock())
    assert c.get("a", lambda: 1) == (1, False)


def test_a_recent_answer_is_reused_without_computing_again():
    clk, calls = Clock(), []
    c = StaleCache(fresh=15, clock=clk)
    c.get("a", lambda: calls.append(1) or "x")
    clk.now += 10
    assert c.get("a", lambda: calls.append(1) or "y") == ("x", False)
    assert len(calls) == 1


def test_keys_are_kept_apart():
    c = StaleCache(clock=Clock())
    assert c.get("a", lambda: 1)[0] == 1
    assert c.get("b", lambda: 2)[0] == 2


def test_an_old_answer_comes_back_at_once_and_is_refreshed_in_the_background():
    clk = Clock()
    c = StaleCache(fresh=15, clock=clk)
    c.get("a", lambda: "old")
    clk.now += 20
    gate, started = threading.Event(), []

    def slow():
        started.append(1)
        gate.wait(3)
        return "new"

    assert c.get("a", slow) == ("old", True)            # no waiting for the slow one
    assert c.get("a", slow) == ("old", True)            # and it is not started twice
    assert wait_for(lambda: started)
    gate.set()
    assert wait_for(lambda: c.get("a", lambda: "never")[0] == "new")
    assert c.get("a", lambda: "never") == ("new", False)
    assert len(started) == 1


def test_a_failed_refresh_drops_the_old_answer_so_the_error_shows():
    clk = Clock()
    c = StaleCache(fresh=15, clock=clk)
    c.get("a", lambda: "old")
    clk.now += 20

    def broken():
        raise RuntimeError("device missing")

    assert c.get("a", broken) == ("old", True)
    assert wait_for(lambda: "a" not in c._items)
    with pytest.raises(RuntimeError):
        c.get("a", broken)


def test_an_answer_not_asked_for_in_a_long_time_is_worked_out_again_first():
    clk = Clock()
    c = StaleCache(fresh=15, keep=600, clock=clk)
    c.get("a", lambda: "old")
    clk.now += 601
    assert c.get("a", lambda: "new") == ("new", False)
