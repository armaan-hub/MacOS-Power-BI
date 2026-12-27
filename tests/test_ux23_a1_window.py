"""UX23.A1: the real window (offscreen) after drill through and Back with synced slicers. Expected values: plain Python on
900 rows (Region = R{i%3}, N = (i//3)%10, Amount = 1). Pictures go to UX23_A1_PNG_DIR (the app has one light theme, UX1.8:
the dark and light files are the same picture)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

import test_ux8_bookmarks as bm
from test_ux19_a3_large import pair, sweep

ROWS = [[f"R{i % 3}", str((i // 3) % 10), "1", "1"] for i in range(900)]


def _count(picked):
    return sum(1 for r in ROWS if r[0] == "R0" and picked(int(r[1])))


@pytest.fixture(scope="module")
def numbers(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], ROWS, convert=[("N", "whole_number")])


def _shot(win, folder: Path, name: str) -> None:
    out = Path(os.environ.get("UX23_A1_PNG_DIR") or folder)
    out.mkdir(parents=True, exist_ok=True)
    for palette in ("dark", "light"):
        assert win.window.grabWindow().save(str(out / f"a1_{name}_{palette}.png"))


def _bars(app, c, title):
    return {p["label"]: p["value"] for p in sweep.settle(app, c, lambda x: x.visualSeries(title))}


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_the_copy_on_the_target_and_the_range_after_back(numbers, tmp_path, size):
    app, c = numbers[0], numbers[size]
    name = "memory" if size == 1 else "large"
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    source = c._active_page_id
    sweep.add(c, "slicer", [("Fields", "N")], title="s", props={"slicerStyle": "Between"})
    c._active_page()["visuals"][-1].update(x=660, y=20, width=260, height=200)
    c.add_page()
    target = c._active_page_id
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="t")
    sweep.add(c, "slicer", [("Fields", "N")], title="c")
    c._active_page()["visuals"][-1].update(x=660, y=20, width=220, height=380)
    assert c.setSlicerSync("c", source, True), c.statusMessage
    c.setActivePage(0)
    c.setActivePage(1)
    assert c.addDrillThroughField("Region"), c.statusMessage
    c.setDrillThroughKeepAll(True)
    c.setActivePage(0)
    assert c.set_slicer_range("s", "2", "3"), c.statusMessage
    c.selectVisual("")
    win = bm._Win(c)
    try:
        assert c.drillThrough("r", "R0", target), c.statusMessage
        assert _bars(app, c, "t")["R0"] == _count(lambda n: 2 <= n <= 3)  # 60: the source range is carried
        win.settle(0.8)
        _shot(win, tmp_path, f"target_{name}")
        assert c.drillThroughBack()
        assert _bars(app, c, "r")["R0"] == _count(lambda n: 2 <= n <= 3)
        win.settle(0.8)
        _shot(win, tmp_path, f"source_after_back_{name}")
    finally:
        win.close()


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_the_synced_copy_on_the_target(numbers, tmp_path, size):
    app, c = numbers[0], numbers[size]
    name = "memory" if size == 1 else "large"
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    c.add_page()
    target = c._active_page_id
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="t")
    c.setActivePage(0)
    c.setActivePage(1)
    assert c.addDrillThroughField("Region"), c.statusMessage
    c.setDrillThroughKeepAll(True)
    c.setActivePage(0)
    sweep.add(c, "slicer", [("Fields", "N")], title="s")
    c._active_page()["visuals"][-1].update(x=660, y=20, width=220, height=380)
    assert c.setSlicerVisibleOn("s", target, True), c.statusMessage
    c.toggle_cross_filter("s", "8")
    c.selectVisual("")
    win = bm._Win(c)
    try:
        assert c.drillThrough("r", "R0", target), c.statusMessage
        assert _bars(app, c, "t")["R0"] == _count(lambda n: n == 8)  # 30
        win.settle(0.8)
        _shot(win, tmp_path, f"copy_on_target_{name}")
    finally:
        win.close()
