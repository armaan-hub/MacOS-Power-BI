"""UX21.B3 OI-234: a large-journey step is judged without the drive server's own reading time, and only without that."""

from __future__ import annotations

import sys
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest

from analytics_studio.drive import actions, server

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from daily import j_large as J  # noqa: E402


def _judge(monkeypatch, tmp_path, app_s: float, read_s: float, counted_s: float) -> None:
    """One step of 10 s limit: `wait` takes app_s, the read takes read_s of which the server reports counted_s."""
    clock = [100.0]
    monkeypatch.setattr(J, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda s: None))
    d = SimpleNamespace(driver_log=[(99.0, 50.0)])  # a read that ended before the step is never subtracted

    def wait(*args, **kwargs):
        clock[0] += app_s

    def probe() -> str:
        clock[0] += read_s
        if counted_s:
            d.driver_log.append((clock[0], counted_s))
        return ""

    def check(ok, message):
        assert ok, message

    d.wait = wait
    ctx = SimpleNamespace(state={}, out=tmp_path, jid="D90", check=check)
    J.until(d, ctx, "matrix", clock[0], 10.0, probe)


def test_a_slow_read_passes_and_is_printed_as_driver_slow(monkeypatch, tmp_path, capsys) -> None:
    _judge(monkeypatch, tmp_path, app_s=4.0, read_s=9.0, counted_s=9.0)
    assert "driver slow" in capsys.readouterr().out


def test_a_slow_app_step_still_fails(monkeypatch, tmp_path) -> None:
    with pytest.raises(AssertionError, match="took"):
        _judge(monkeypatch, tmp_path, app_s=11.0, read_s=2.0, counted_s=2.0)


def test_a_blocked_window_thread_still_fails(monkeypatch, tmp_path) -> None:
    # the read waits 12 s for the window thread and takes 0.1 s once the server has it
    with pytest.raises(AssertionError, match="took"):
        _judge(monkeypatch, tmp_path, app_s=0.0, read_s=12.1, counted_s=0.1)


@pytest.mark.parametrize("command, counted", [("snapshot", True), ("click", False), ("wait", False), ("call", False)])
def test_the_server_times_its_own_reading_only(monkeypatch, command, counted) -> None:
    sent = []
    driver = server.DriveServer.__new__(server.DriveServer)
    driver._current, driver._queue = None, deque()
    driver._send = lambda key, reply: sent.append(reply)
    monkeypatch.setitem(actions.COMMANDS, command, lambda ctx, args, finish: (time.sleep(0.05), finish({})))
    time.sleep(0.3)  # the window thread was busy before the server got the line: not the server's time
    driver._run(1, f'{{"id": 1, "cmd": "{command}"}}'.encode())
    assert ("driver_s" in sent[0]) == counted
    if counted:
        assert 0.04 <= sent[0]["driver_s"] < 0.3
