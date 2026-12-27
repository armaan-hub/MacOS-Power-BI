"""UX24.A1 OI-542 and OI-543: opening a saved Between range does not mark the project; a new status replaces the old refusal.

Expected values: plain Python on the 900 rows of the A2 table."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import sweep
from test_ux23_a2_table import _card, _count, _reset, _style, numbers  # noqa: F401

SIZES = [1, 2]
IDS = ["memory", "large"]


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("where", ["first_page", "other_page"])
def test_opening_a_saved_range_does_not_mark_the_project(numbers, tmp_path, where, size):
    app, c = numbers[0], numbers[size]
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="sc")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    sweep.add(c, "slicer", [("Fields", "Region")], title="s")
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    assert c.set_slicer_range("b", "8", "9"), c.statusMessage
    c.toggle_cross_filter("s", "R0")
    if where == "other_page":
        c.add_page()
    out = tmp_path / "r.npa"
    assert c._save_to(out), c.statusMessage
    assert c.open_project_path(out), c.statusMessage
    app.processEvents()
    assert c._dirty is False
    c.setActivePage(0)  # a page change marks the project, as before
    want = _count(lambda k: k in (8, 9), region="R0")
    assert _card(app, c, "sc") == want, c._cross_filters
    c._dirty = False
    assert c.set_slicer_range("b", "8", "8"), c.statusMessage
    assert c._dirty is True
    assert _card(app, c, "sc") == _count(lambda k: k == 8, region="R0")  # also lets the refresh finish


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("low", ["8", ""], ids=["set", "cleared"])
def test_the_next_range_that_works_replaces_the_refusal(numbers, low, size):
    app, c = numbers[0], numbers[size]
    _reset(c)
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    c._set_status("The range was not applied: N cannot be listed just now.")
    assert c.set_slicer_range("b", low, low), c.statusMessage
    assert not c.statusMessage.startswith("The range was not applied"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("b"))  # let the refresh finish
