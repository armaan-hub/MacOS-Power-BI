"""UX21.B3 OI-234: a large-journey step is judged without the drive server's own reading time, and only without that."""

from __future__ import annotations

import json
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
    d = SimpleNamespace(driver_log=[(99.0, 50.0, 0.0)])  # a read that ended before the step is never subtracted

    def wait(*args, **kwargs):
        clock[0] += app_s

    def probe() -> str:
        clock[0] += read_s
        d.driver_log.append((clock[0], counted_s, max(0.0, read_s - counted_s)))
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


def _steps(monkeypatch, tmp_path, app_s: float, requests: list, wrong_first: int = 0) -> None:
    """A probe of several requests (seconds, server reading time or None for a click / wait / key, window wait)."""
    clock, calls = [100.0], []
    monkeypatch.setattr(J, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda s: None))
    d = SimpleNamespace(driver_log=[], wait=lambda *a, **k: None if calls else clock.__setitem__(0, clock[0] + app_s))
    monkeypatch.setattr(J, "refusal", lambda d: "")

    def probe() -> str:
        calls.append(1)
        for seconds, spent, waited in requests:
            clock[0] += seconds
            d.driver_log.append((clock[0], spent, waited))
        return "not yet" if len(calls) <= wrong_first else ""

    def check(ok, message):
        assert ok, message

    J.until(d, SimpleNamespace(state={}, out=tmp_path, jid="D83", check=check), "table", clock[0], 10.0, probe)


CLICKS = [(2.0, None, 0.0), (2.0, None, 1.5), (1.0, 1.0, 0.0), (2.0, None, 1.5), (2.0, None, 0.0)]


def test_the_final_probes_clicks_and_waits_do_not_count_against_the_app(monkeypatch, tmp_path, capsys) -> None:
    _steps(monkeypatch, tmp_path, 8.0, CLICKS)  # app 8 s, probe 9 s of which the server read 1 s
    assert "driver slow" in capsys.readouterr().out


def test_an_earlier_probes_reading_time_is_taken_off_and_its_clicks_are_not(monkeypatch, tmp_path) -> None:
    _steps(monkeypatch, tmp_path, 4.0, [(5.0, 5.0, 0.0)], wrong_first=1)  # seen 9 s, earlier read 5 s
    with pytest.raises(AssertionError, match="not shown|took"):
        _steps(monkeypatch, tmp_path, 4.0, [(7.0, None, 0.0)], wrong_first=1)  # seen 11 s, no read time


@pytest.mark.parametrize("requests", [[(8.0, None, 8.0), (0.1, 0.1, 0.0)],   # blocked at the probe's first click
                                      [(0.1, None, 0.0), (8.1, 0.1, 8.0)]])  # blocked at a read
def test_a_window_thread_blocked_in_the_final_probe_fails(monkeypatch, tmp_path, requests) -> None:
    with pytest.raises(AssertionError, match="took"):
        _steps(monkeypatch, tmp_path, 3.0, requests)


@pytest.mark.parametrize("command", ["snapshot", "logs", "shot", "pq_state"])
def test_the_real_handlers_reply_with_the_read_time_exactly_for_driver_reads(monkeypatch, tmp_path, command) -> None:
    """The real handlers: `shot` and `pq_state` reply later, from a timer on the event loop."""
    from PySide6.QtWidgets import QApplication

    from analytics_studio.drive import snapshot

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(snapshot, "snapshot", lambda **kwargs: {})
    sent = []
    driver = server.DriveServer.__new__(server.DriveServer)
    driver.app, driver._current, driver._queue = app, None, deque()
    driver.logs = server.LogBuffer()
    driver.is_idle = lambda quiet_ms: True
    driver.main_window = lambda: (_ for _ in ()).throw(RuntimeError("no window"))
    driver._send = lambda key, reply: sent.append(reply)
    line = {"id": 1, "cmd": command, "path": str(tmp_path / "a.png"), "sent": time.time() - 2.0}
    driver._run(1, json.dumps(line).encode())
    deadline = time.monotonic() + 5
    while not sent and time.monotonic() < deadline:
        app.processEvents()
    assert ("driver_s" in sent[0]) == (command in server.DRIVER_READS)
    assert 2.0 <= sent[0]["wait_s"] < 3.0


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
