"""`btrfs scrub status` fails if two run at the same moment, so btrfs-ui makes them take turns."""
import threading
import time

import pytest

from app import proc

B = "/usr/bin/btrfs"
REAL_SLEEP = time.sleep   # the tests below silence time.sleep, which the fake still needs


class Fake:
    """Stands in for the command: records how many run at once and answers from a script."""

    def __init__(self, answers=None, pause=0.05):
        self.answers = list(answers or [])
        self.pause = pause
        self.calls = []
        self.active = 0
        self.most = 0
        self.lock = threading.Lock()

    def __call__(self, args, timeout, check):
        with self.lock:
            self.calls.append(list(args))
            self.active += 1
            self.most = max(self.most, self.active)
        REAL_SLEEP(self.pause)
        with self.lock:
            self.active -= 1
            answer = self.answers.pop(0) if self.answers else (0, "ok", "")
        return answer


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(proc, "_run", f)
    f.waits = []
    monkeypatch.setattr(proc.time, "sleep", f.waits.append)   # no real waiting between tries
    return f


def together(commands):
    results = []
    threads = [threading.Thread(target=lambda c=c: results.append(proc.run(c, check=False))) for c in commands]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_the_same_filesystem_is_asked_one_at_a_time(fake):
    together([[B, "scrub", "status", "/mnt/tank"]] * 6)
    assert len(fake.calls) == 6 and fake.most == 1


def test_different_filesystems_do_not_wait_for_each_other(fake):
    together([[B, "scrub", "status", "/mnt/a"], [B, "scrub", "status", "/mnt/b"]])
    assert fake.most == 2


def test_other_commands_are_left_alone(fake):
    together([[B, "balance", "status", "/mnt/tank"]] * 4)
    assert fake.most > 1
    assert all(c[1:3] == ["balance", "status"] for c in fake.calls)


def test_a_busy_answer_is_asked_again(fake):
    busy = (1, "", "WARNING: failed to open status file: Resource temporarily unavailable\n")
    fake.answers = [busy, busy, (0, "UUID: x\nStatus: finished\n", "")]
    assert proc.run([B, "scrub", "status", "/mnt/tank"]) == (0, "UUID: x\nStatus: finished\n", "")
    assert len(fake.calls) == 3


def test_it_gives_up_after_a_few_busy_answers(fake):
    busy = (1, "", "WARNING: failed to open status file: Resource temporarily unavailable\n")
    fake.answers = [busy] * 10
    assert proc.run([B, "scrub", "status", "/mnt/tank"], check=False) == busy
    assert len(fake.calls) == proc.SCRUB_TRIES
    assert len(fake.waits) == proc.SCRUB_TRIES - 1      # no wait after the last try
    fake.answers, fake.calls = [busy] * 10, []
    with pytest.raises(proc.CmdError) as e:
        proc.run([B, "scrub", "status", "/mnt/tank"])
    assert "Resource temporarily unavailable" in e.value.message


def test_a_different_failure_is_not_asked_again(fake):
    fake.answers = [(1, "", "ERROR: cannot access '/mnt/gone': No such file or directory\n")]
    assert proc.run([B, "scrub", "status", "/mnt/gone"], check=False)[0] == 1
    assert len(fake.calls) == 1


def test_a_failure_still_raises_when_asked_to(fake):
    fake.answers = [(1, "", "ERROR: not a btrfs filesystem\n")]
    with pytest.raises(proc.CmdError) as e:
        proc.run([B, "scrub", "status", "/mnt/x"])
    assert e.value.rc == 1 and "not a btrfs filesystem" in e.value.message


def test_a_stuck_call_does_not_block_other_filesystems(fake):
    fake.pause = 0.2
    start = time.time()
    together([[B, "scrub", "status", f"/mnt/{n}"] for n in "abcd"])
    assert time.time() - start < 0.6    # four turns in a row would take 0.8
