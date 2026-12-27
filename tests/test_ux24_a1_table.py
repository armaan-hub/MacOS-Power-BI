"""UX24.A1 OI-548 to OI-550: a slicer pick belongs to its page, whatever changes the page that is shown.

Family table: {add, duplicate, delete current, undo, redo, reorder} x {list, dropdown, tile, Between, hierarchy} x both sizes.
The app has no relative date slicer style (not drawable). Expected values: plain Python on the 900 rows of the A2 table."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import sweep
from test_ux23_a2_table import _card, _count, _marked, _ranged, _reset, _style, numbers  # noqa: F401

SIZES = [1, 2]
IDS = ["memory", "large"]
KINDS = ["list", "dropdown", "tile", "between", "hierarchy"]
PATHS = ["add", "duplicate", "delete", "undo", "redo", "reorder"]
EIGHT = _count(lambda k: k == 8)  # 90
R0 = _count(region="R0")  # 300


def _slicer(app, c, kind) -> None:
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="sc")
    wells = [("Fields", "Region"), ("Fields", "N")] if kind == "hierarchy" else [("Fields", "N")]
    sweep.add(c, "slicer", wells, title="s")
    if kind in ("dropdown", "tile", "between"):
        _style(c, "s", {"dropdown": "Dropdown", "tile": "Tile", "between": "Between"}[kind])
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    if kind == "hierarchy" and c._store_tables_loaded():
        c.toggle_cross_filter("s", "R0")
        assert c.statusMessage == "A selection in s cannot be used on a large table yet.", c.statusMessage
        pytest.skip("not drawable: a large table refuses a slicer with two grouping fields")


def _pick(c, kind) -> None:
    if kind == "between":
        assert c.set_slicer_range("s", "8", "8"), c.statusMessage
    else:
        c.toggle_cross_filter("s", "R0" if kind == "hierarchy" else "8")


def _clear(c, kind) -> None:
    if kind == "between":
        assert c.set_slicer_range("s", "", ""), c.statusMessage
    else:
        c.toggle_cross_filter("s", "R0" if kind == "hierarchy" else "8")


def _shows(app, c, kind, picked) -> None:
    want = (R0 if kind == "hierarchy" else EIGHT) if picked else _count()
    assert _card(app, c, "sc") == want, c._cross_filters
    if kind == "between":
        _ranged(c, "s", "8" if picked else "", "8" if picked else "")
    elif kind == "hierarchy":
        assert bool(c._cross_filters.get("s")) is picked, c._cross_filters
    else:
        _marked(app, c, "s", ["8"] if picked else [])


def _run(app, c, kind, path, picked) -> None:
    """Page 0 holds the slicer and the card; the pick (or its clearing) is made; `path` changes the page; page 0 must show it."""
    _slicer(app, c, kind)
    c.add_page()
    other = str(c._project["report"]["pages"][1]["id"])
    c.setActivePage(0)
    first = str(c._active_page_id)
    if path == "redo":
        c._reset_report_history()
    _pick(c, kind)
    if not picked:
        _clear(c, kind)
    _shows(app, c, kind, picked)
    if path == "add":
        c.add_page()
        c.setActivePage(0)
    elif path == "duplicate":
        c.duplicate_page(first)
        assert c._active_page_id != first
        if kind == "between":  # a range is a saved setting of the copy, so the copy applies it
            _shows(app, c, kind, picked)
        else:
            _shows(app, c, kind, False)  # the copy starts without a pick
        c.setActivePage(0)
    elif path == "delete":
        c.setActivePage(1)
        c.delete_page(other)
        assert str(c._active_page_id) == first
    elif path == "reorder":
        c.reorder_page(other, 0)
        _shows(app, c, kind, picked)
        c.setActivePage(0)
        c.setActivePage(1)
    else:  # undo / redo: a card added on page 2 is the step; taking it shows page 2
        c._reset_report_history()
        c.setActivePage(1)
        sweep.add(c, "card", [("Fields", "Amount")], title="n")
        c._record_report_step()
        c.setActivePage(0)
        _shows(app, c, kind, picked)
        assert c.undo(), c.statusMessage
        assert str(c._active_page_id) == other
        if path == "redo":
            c.setActivePage(0)
            _shows(app, c, kind, picked)
            assert c.redo(), c.statusMessage
            assert str(c._active_page_id) == other
        c.setActivePage(0)
    _shows(app, c, kind, picked)


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("path", PATHS)
def test_a_pick_stays_on_its_page(numbers, path, kind, size):
    _run(numbers[0], numbers[size], kind, path, True)


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("kind", ["list", "between"])
@pytest.mark.parametrize("path", PATHS)
def test_a_cleared_pick_stays_cleared(numbers, path, kind, size):
    _run(numbers[0], numbers[size], kind, path, False)


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("redo", [False, True], ids=["undo", "redo"])
def test_a_step_that_returns_to_the_picked_page_shows_the_pick(numbers, redo, size):
    """The change is on page 0 itself; the user is on page 2 when undoing or redoing it."""
    app, c = numbers[0], numbers[size]
    _slicer(app, c, "list")
    c.add_page()
    c.setActivePage(0)
    c._reset_report_history()
    sweep.add(c, "card", [("Fields", "Amount")], title="n")
    c._record_report_step()
    _pick(c, "list")
    if redo:
        assert c.undo(), c.statusMessage
    c.setActivePage(1)
    assert (c.redo() if redo else c.undo()), c.statusMessage
    assert c.activePageIndex == 0
    _shows(app, c, "list", True)


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("kind", ["list", "between"])
@pytest.mark.parametrize("path", ["undo_added_page", "undo_deleted_page", "bookmark"])
def test_a_page_brought_back_or_left_for_a_bookmark_keeps_the_pick(numbers, path, kind, size):
    app, c = numbers[0], numbers[size]
    _slicer(app, c, kind)
    made = ""
    if path == "bookmark":
        c.add_page()
        made = c.addBookmark()
        c.setActivePage(0)
    c._reset_report_history()
    _pick(c, kind)
    _shows(app, c, kind, True)
    if path == "undo_added_page":
        c.add_page()
        assert c.undo(), c.statusMessage
    elif path == "undo_deleted_page":
        first = str(c._active_page_id)
        c.add_page()
        c.setActivePage(0)
        c._record_report_step()
        c.delete_page(first)
        assert c.undo(), c.statusMessage
    else:
        assert c.applyBookmark(made), c.statusMessage
        assert c.activePageIndex == 1
    c.setActivePage(0)
    _shows(app, c, kind, True)
