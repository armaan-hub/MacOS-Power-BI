"""UX20.A3 OI-234: a slow large-journey step is judged by the app's seconds; the driver's read time is told apart.

The driver here is a stand-in with planted delays; the limit (LIMIT) is the test's own.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from daily import core, j_large  # noqa: E402

LIMIT = 0.2
SLOW = 0.4


class PlantedDriver:
    def __init__(self, **delays: float) -> None:
        self.delays = delays

    def request(self, command: str, **args):
        time.sleep(self.delays.get(command, 0.0))
        return {"busy_s": 0.01, "text": ""} if command == "drag" else {"text": ""}

    def wait(self, what: str, **args):
        return self.request("wait", what=what, **args)

    def snapshot(self, **args):
        return self.request("snapshot", **args)


def step(tmp_path: Path, driver: PlantedDriver, probe=None):
    ctx = core.Ctx(jid="D90", palette="dark", data=tmp_path, out=tmp_path)
    j_large.watch_changes(driver, ctx)
    started = time.monotonic()
    driver.request("drag", locator="a", to="b")
    driver.snapshot()  # the journey reads the screen between its actions (add_chart, pane_table)
    j_large.until(driver, ctx, "matrix", started, LIMIT, probe or (lambda: driver.snapshot() and ""))


def test_a_slow_driver_read_is_not_an_app_defect(tmp_path, capsys):
    step(tmp_path, PlantedDriver(snapshot=SLOW))
    told = capsys.readouterr().out
    assert "driver slow: matrix" in told, told
    assert " app 0.01 driver 0.4" in told, told


@pytest.mark.parametrize("command", ["drag", "wait"])
def test_a_slow_app_step_still_fails(tmp_path, command):
    with pytest.raises(AssertionError, match="app defect: matrix took"):
        step(tmp_path, PlantedDriver(**{command: SLOW}))


def test_a_value_that_stays_wrong_still_fails_with_a_slow_driver(tmp_path):
    driver = PlantedDriver(snapshot=0.1)
    with pytest.raises(AssertionError, match="app defect: matrix not shown"):
        step(tmp_path, driver, lambda: driver.snapshot() and "" or "wrong value")


def test_the_read_after_the_clock_stopped_is_not_taken_off_the_app_seconds(tmp_path):
    with pytest.raises(AssertionError, match="app defect: matrix took"):
        driver = PlantedDriver(drag=SLOW, logs=SLOW)
        step(tmp_path, driver, lambda: driver.request("logs") and "")
