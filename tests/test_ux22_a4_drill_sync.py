"""UX22.A4 OI-138: drill through treats synced slicers as a page change does. Plain Python on 900 rows:
i = 0..899, Region = R{i%3}, k = (i//3)%10, K = A (k 0-4), empty (5-7), B (8-9), Amount = 1."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [[f"R{i % 3}", "A" if (i // 3) % 10 < 5 else ("" if (i // 3) % 10 < 8 else "B"), "1", "1"] for i in range(900)]


def _count(k=None):
    return sum(1 for r in ROWS if r[0] == "R0" and (k is None or r[1] == k))


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "K", "Amount", "Qty"], ROWS)


def _setup(c, keep_all, copy, hidden=False):
    """Source (page 0): chart "r" by Region and the K slicer "s"; `hidden` puts "s" on a third page, synced to the source.
    Target (page 1): chart "t" by Region; `copy` adds a K slicer "c" of the same group."""
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    source = c._active_page_id
    c.add_page()
    target = c._active_page_id
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="t")
    if copy:
        sweep.add(c, "slicer", [("Fields", "K")], title="c")
    c.setActivePage(0)
    c.setActivePage(1)  # a page change clears the selection; the drill-through well takes no selected visual
    assert c.addDrillThroughField("Region"), c.statusMessage
    c.setDrillThroughKeepAll(keep_all)
    if hidden:
        c.add_page()
    else:
        c.setActivePage(0)
    sweep.add(c, "slicer", [("Fields", "K")], title="s")
    if hidden:
        assert c.setSlicerSync("s", source, True)
    if copy:
        assert c.setSlicerSync("s", target, True), c.statusMessage
    c.toggle_cross_filter("s", "B")
    c.setActivePage(0)
    return target


def _values(app, c):
    return {p["label"]: p["value"] for p in sweep.settle(app, c, lambda x: x.visualSeries("t"))}


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("hidden", [False, True], ids=["on_source", "hidden_on_source"])
@pytest.mark.parametrize("keep_all", [True, False], ids=["keep_on", "keep_off"])
def test_a_synced_copy_on_the_target_holds_the_pick(both, size, keep_all, hidden):
    app, c = both[0], both[size]
    target = _setup(c, keep_all, copy=True, hidden=hidden)
    assert c.drillThrough("r", "R0", target), c.statusMessage
    assert _values(app, c) == {"R0": _count("B")}  # 60
    assert c._cross_filters.get("c") == ["B"], c._cross_filters


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("keep_all", [True, False], ids=["keep_on", "keep_off"])
def test_no_copy_and_not_synced_to_the_target(both, size, keep_all):
    app, c = both[0], both[size]
    target = _setup(c, keep_all, copy=False)
    assert c.drillThrough("r", "R0", target), c.statusMessage
    assert _values(app, c) == {"R0": _count("B") if keep_all else _count()}  # 60 / 300


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("new", ["A", None], ids=["changed", "cleared"])
@pytest.mark.parametrize("keep_all", [True, False], ids=["keep_on", "keep_off"])
def test_a_pick_changed_on_the_target_stays_after_back(both, size, keep_all, new):
    app, c = both[0], both[size]
    target = _setup(c, keep_all, copy=True)
    assert c.drillThrough("r", "R0", target), c.statusMessage
    c.toggle_cross_filter("c", "B")  # off
    if new:
        c.toggle_cross_filter("c", new)
    assert _values(app, c) == {"R0": _count(new)}  # 150 / 300: no carried pick fights the copy
    assert c.drillThroughBack()
    assert c._cross_filters.get("s", []) == ([new] if new else []), c._cross_filters
    source = {p["label"]: p["value"] for p in sweep.settle(app, c, lambda x: x.visualSeries("r"))}
    assert source["R0"] == _count(new)
