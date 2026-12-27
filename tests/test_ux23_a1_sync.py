"""UX23.A1: synced slicers in drill through and Back, and a Between slicer is never a copy (OI-138, OI-487).
Expected values: plain Python on 900 rows, i = 0..899: Region = R{i%3}, N = (i//3)%10, Amount = 1."""
from __future__ import annotations

import json

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [[f"R{i % 3}", str((i // 3) % 10), "1", "1"] for i in range(900)]


def _count(picked=lambda n: True, region="R0"):
    return sum(1 for r in ROWS if (region is None or r[0] == region) and picked(int(r[1])))


@pytest.fixture(scope="module")
def numbers(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], ROWS, convert=[("N", "whole_number")])


def _between(c, title):
    c.selectVisual(title)
    c.set_visual_property("slicerStyle", "Between")
    assert c._slicer_visual(title).get("slicerStyle") == "between", c.statusMessage


def _bars(app, c, title):
    return {p["label"]: p["value"] for p in sweep.settle(app, c, lambda x: x.visualSeries(title))}


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("keep_all", [True, False], ids=["keep_on", "keep_off"])
def test_back_keeps_the_range_of_a_between_slicer_in_a_group(numbers, size, keep_all):
    app, c = numbers[0], numbers[size]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    source = c._active_page_id
    sweep.add(c, "slicer", [("Fields", "N")], title="s")
    _between(c, "s")
    c.add_page()
    target = c._active_page_id
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="t")
    sweep.add(c, "slicer", [("Fields", "N")], title="c")
    assert c.setSlicerSync("c", source, True), c.statusMessage
    c.setActivePage(0)
    c.setActivePage(1)  # the drill-through well takes no selected visual
    assert c.addDrillThroughField("Region"), c.statusMessage
    c.setDrillThroughKeepAll(keep_all)
    c.setActivePage(0)
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    assert c.set_slicer_range("s", "2", "3"), c.statusMessage
    in_range = _count(lambda n: 2 <= n <= 3)  # 60
    assert _bars(app, c, "r")["R0"] == in_range
    assert c.drillThrough("r", "R0", target), c.statusMessage
    assert c.drillThroughBack()
    assert _bars(app, c, "r")["R0"] == in_range, c._cross_filters
    settings = c.slicerSettings("s")
    assert (settings["rangeMin"], settings["rangeMax"]) == ("2", "3")


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_a_refused_drill_leaves_every_pick_and_page_as_it_was(numbers, size):
    app, c = numbers[0], numbers[size]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    source = c._active_page_id
    sweep.add(c, "slicer", [("Fields", "N")], title="s")
    c.add_page()
    target = c._active_page_id
    sweep.add(c, "slicer", [("Fields", "N")], title="c")
    assert c.setSlicerSync("c", source, True), c.statusMessage
    c.setActivePage(0)
    c.toggle_cross_filter("s", "8")
    before = (json.dumps(c._project["report"]["pages"], sort_keys=True, default=str), dict(c._cross_filters))
    assert not c.drillThrough("r", "R0", target)  # the target takes no field: refused
    assert (json.dumps(c._project["report"]["pages"], sort_keys=True, default=str), dict(c._cross_filters)) == before
    assert c._active_page_id == source
