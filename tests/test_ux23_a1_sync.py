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


# ---- OI-487: a Between slicer is never a member of a sync group and never a copy ---------------------------------------
def _card(app, c, title):
    found = sweep.settle(app, c, lambda x: x.visualCardData(title))
    return float(str(found["value"]).replace(",", ""))


def _between_on_the_target(c):
    """Page 0: chart "r" and list slicer "s"; page 1: chart "t", card "k" and Between slicer "b" (no range), "s" synced there."""
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    c.add_page()
    target = c._active_page_id
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="t")
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _between(c, "b")
    c.setActivePage(0)
    sweep.add(c, "slicer", [("Fields", "N")], title="s")
    assert c.setSlicerSync("s", target, True), c.statusMessage
    c.toggle_cross_filter("s", "8")
    return target


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_a_between_slicer_does_not_join_and_the_page_keeps_the_group_pick(numbers, size):
    app, c = numbers[0], numbers[size]
    target = _between_on_the_target(c)
    between = c._project["report"]["pages"][1]["visuals"][-1]
    assert "sync" not in between and "slicerPicked" not in between
    c.setActivePage(1)
    assert _bars(app, c, "t")["R0"] == _count(lambda n: n == 8)  # 30
    assert _card(app, c, "k") == _count(lambda n: n == 8, region=None)  # 90


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("keep_all", [True, False], ids=["keep_on", "keep_off"])
def test_a_drill_to_a_page_with_a_between_slicer_keeps_the_group_pick(numbers, size, keep_all):
    app, c = numbers[0], numbers[size]
    target = _between_on_the_target(c)
    c.setActivePage(0)
    c.setActivePage(1)
    assert c.addDrillThroughField("Region"), c.statusMessage
    c.setDrillThroughKeepAll(keep_all)
    c.setActivePage(0)
    assert c.drillThrough("r", "R0", target), c.statusMessage
    assert _bars(app, c, "t")["R0"] == _count(lambda n: n == 8)  # 30


def test_the_pane_and_the_visible_tick_do_not_count_a_between_slicer(numbers):
    app, c = numbers[0], numbers[1]
    target = _between_on_the_target(c)
    c.selectVisual("s")
    row = next(r for r in c.syncSlicersPane["rows"] if r["pageId"] == target)
    assert (row["sync"], row["visible"]) == (True, False)
    assert c.setSlicerVisibleOn("s", target, True), c.statusMessage
    slicers = [v for v in c._project["report"]["pages"][1]["visuals"] if v["type"] == "slicer"]
    assert [(v.get("slicerStyle", "list"), v.get("slicerPicked")) for v in slicers] == [("between", None), ("list", ["8"])]
    assert c.setSlicerVisibleOn("s", target, False), c.statusMessage
    assert [v["title"] for v in c._project["report"]["pages"][1]["visuals"] if v["type"] == "slicer"] == ["b"]


def _old_project(c, out):
    """A file as an older build wrote it: the Between slicer of page 1 carries the `sync` key of the list slicer's group."""
    target = _between_on_the_target(c)
    pages = c._project["report"]["pages"]
    group = [str(pages[0]["id"]), str(target)]
    pages[0]["visuals"][-1]["sync"] = list(group)
    pages[1]["visuals"][-1]["sync"] = list(group)
    assert c._save_to(out), c.statusMessage


def _saved_between(c, out):
    assert c._save_to(out), c.statusMessage
    pages = json.loads(out.read_text(encoding="utf-8"))["report"]["pages"]
    return next(v for v in pages[1]["visuals"] if v["title"] == "b")


@pytest.mark.parametrize("change", ["range", "style"])
def test_an_old_between_slicer_with_a_sync_key_is_not_synced_and_loses_the_key_on_a_change(numbers, tmp_path, change):
    app, c = numbers[0], numbers[1]
    _old_project(c, tmp_path / "old.npa")
    assert c.open_project_path(tmp_path / "old.npa"), c.statusMessage
    assert not c._dirty
    assert _saved_between(c, tmp_path / "unchanged.npa").get("sync"), "opening it changes nothing"
    c.setActivePage(1)
    assert _bars(app, c, "t")["R0"] == _count(lambda n: n == 8)  # 30: the group's pick filters the page
    c.selectVisual("b")
    assert c.syncSlicersPane["rows"] and not any(r["sync"] for r in c.syncSlicersPane["rows"])
    c.add_page()
    third = str(c._active_page_id)
    c.setActivePage(1)
    assert not c.setSlicerVisibleOn("b", third, True)  # no copy of a Between slicer
    assert c._project["report"]["pages"][2]["visuals"] == []
    if change == "range":
        sweep.settle(app, c, lambda x: x.visualSeries("b"))
        assert c.set_slicer_range("b", "8", "9"), c.statusMessage
    else:
        c.selectVisual("b")
        c.set_visual_property("slicerStyle", "Vertical list")
        assert c._slicer_visual("b").get("slicerStyle") == "list", c.statusMessage
    saved = _saved_between(c, tmp_path / "changed.npa")
    assert "sync" not in saved and "slicerPicked" not in saved, saved
