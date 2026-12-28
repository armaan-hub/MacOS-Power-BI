"""UX27.A1 OI-551: a Between box the user did not type in stays an open end.

Expected values: plain Python on 6,000 rows, N = i = 0..5999, Region = R{i % 6}."""
from __future__ import annotations

import pytest

from test_ux23_a4_slicer_table import _big, _card, _reset, _style, big, sweep  # noqa: F401
from test_ux6_slicer import _Window


def _setup(app, c):
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    assert c.addPageFilter(c._active_model_table_id(), "Region", "R0"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    return next(v["id"] for v in c._active_page()["visuals"] if v["title"] == "b")


def _saved(c):
    return next(v for v in c._active_page()["visuals"] if v["title"] == "b").get("slicerRange")


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("typed, saved, low, high", [
    ([("From", "10")], {"min": "10", "max": ""}, 10, 10**9),
    ([("To", "100")], {"min": "", "max": "100"}, 0, 100),
    ([("From", "10"), ("To", "100")], {"min": "10", "max": "100"}, 10, 100),
    ([("From", "10"), ("From", "")], None, 0, 10**9),
], ids=["from", "to", "both", "cleared"])
def test_an_untyped_between_box_stays_open(big, size, typed, saved, low, high, tmp_path):
    app, c = big[0], big[size]
    sid = _setup(app, c)
    window = _Window(c)
    try:
        for box, text in typed:
            name = f"slicer{box}_{sid}"
            if text:
                window.type_into(name, text)
            else:  # select all, delete, Enter
                from PySide6.QtCore import Qt
                from PySide6.QtTest import QTest

                window.click(name)
                QTest.keyClick(window.window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClick(window.window, Qt.Key.Key_Delete)
                QTest.keyClick(window.window, Qt.Key.Key_Return)
                window.settle(0.3)
    finally:
        window.window.hide()
    assert _saved(c) == saved, c.statusMessage
    assert c.removePageFilter(0)
    assert _card(app, c, "k") == _big(low, high)
    out = tmp_path / "p.astudio"
    assert c._save_to(out), c.statusMessage
    assert c.open_project_path(out), c.statusMessage
    assert _saved(c) == saved
    assert _card(app, c, "k") == _big(low, high)


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_the_range_slider_leaves_the_unmoved_end_open(big, size):
    app, c = big[0], big[size]
    _setup(app, c)
    assert c.slicer_range_from_slider("b", 10.0, c.slicerSettings("b")["highValue"]), c.statusMessage
    assert _saved(c) == {"min": "10", "max": ""}
    assert c.removePageFilter(0)
    assert _card(app, c, "k") == _big(10, 10**9)
