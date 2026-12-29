"""UX30.B2 chart and look rows, on the real window with real input."""
from __future__ import annotations

import pytest

import test_ux8_tooltip_pages as ux85
from test_ux19_a3_large import pair, sweep

ROWS = [[f"R{i % 3}", "", "1", "2"] for i in range(900)]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], ROWS, convert=[("E", "text")])


def keys(win) -> list[str]:
    return [i.objectName() for i in ux85._items(win.window.contentItem())
            if i.objectName() in ("chartLegendTop", "chartLegendBottom") and i.isVisible()]


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_oi753_a_series_without_a_value_has_no_legend_key(both, size):
    controller = both[size]
    sweep.reset(controller)
    sweep.add(controller, "column", [("X-axis", "Region"), ("Legend", "E")])
    assert sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))  # bars are drawn
    assert controller._active_page()["visuals"][0]["show_legend"]  # the Legend well turned it on
    win = ux85._Win(controller)
    try:
        controller.setCurrentView("Report")
        for position in ("top", "bottom"):
            controller._active_page()["visuals"][0]["legend_position"] = position
            controller.stateChanged.emit()
            win.settle(0.8)
            assert keys(win) == [], position
        sweep.reset(controller)  # with a value the key is there and names it
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])
        controller._active_page()["visuals"][0]["show_legend"] = True
        controller.stateChanged.emit()
        sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))
        win.settle(0.8)
        assert keys(win) == ["chartLegendTop"]
    finally:
        win.close()
