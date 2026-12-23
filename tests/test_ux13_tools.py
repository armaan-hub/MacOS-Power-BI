"""UX13.5: the sweep and timing tools (OI-214 change counting and load time, OI-130 the click spot of a mark)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import chart_sweep  # noqa: E402
import large_timing  # noqa: E402
from daily import j_large  # noqa: E402


@pytest.mark.parametrize("command,args,expected", [
    ("key", {"keys": "Delete"}, True),
    ("key", {"keys": "Ctrl+Z"}, True),
    ("key", {"keys": "Down", "on": "name=typeValueCombo"}, False),
    ("type", {"locator": "name=slicerFrom_x", "text": "5"}, True),
    ("type", {"locator": "name=pageFilterValueCombo", "text": "500"}, False),  # the Apply click is the change
    ("call", {"name": "add_blank_visual"}, True),
])
def test_is_change_knows_key_type_and_call(command, args, expected):
    assert j_large.is_change(command, args) is expected


def test_targets_are_counted_per_step_beside_per_command():
    state = {"changes": [("table", "drag a", 1.5), ("table", "drag b", 1.5), ("card", "drag c", 1.0)], "seconds": {"load": 2.0}}
    got = j_large.targets_of("D83", state)
    assert (got["changes"], got["within"]) == (3, 3)
    assert (got["steps"], got["steps_within"]) == (2, 1)  # the table step: 3 s of app time, target 2 s


def test_load_app_time_is_never_below_the_polled_wait():
    assert large_timing.app_time(0.4, 6.5) == 6.5
    assert large_timing.app_time(7.0, 6.5) == 7.0
    assert large_timing.app_time(0.4, None) == 0.4


def test_the_click_spot_is_the_centre_of_a_region_mark_in_the_snapshot():
    text = ('  Canvas#chartCanvas_Sales @10,20 400x300 plot=@50,30 300x250 bar[North]@60,100 40x80 bar[South]@120,140 40x40')
    assert chart_sweep.mark_spot(text, "chartCanvas_Sales", {"North": 1.0, "South": 2.0}) == (80, 140)
    assert chart_sweep.mark_spot(text, "chartCanvas_Sales", {"West": 1.0}) is None
    assert chart_sweep.mark_spot("Canvas#chartCanvas_Sales @10,20 400x300", "chartCanvas_Sales", {"North": 1.0}) is None
