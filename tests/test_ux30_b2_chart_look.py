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


PANEL_ROWS = [[f"R{i % 3}", "P" if i % 2 else "Q", str(1 + i % 5), "2"] for i in range(900)]


@pytest.fixture(scope="module")
def panelled(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"],
                [[r, m, a if m == "P" else str(int(a) * 10), q] for r, m, a, q in PANEL_ROWS])


def panel_total(member: str, region: str) -> int:
    factor = 1 if member == "P" else 10
    return sum(int(a) * factor for r, m, a, _q in PANEL_ROWS if m == member and r == region)


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("kind", ["column", "bar", "line", "stackedColumn"])
def test_oi751_a_hover_on_a_small_multiples_panel_shows_that_panels_values(panelled, size, kind):
    controller = panelled[size]
    sweep.reset(controller)
    sweep.add(controller, kind, [("X-axis", "Region"), ("Y-axis", "Amount"), ("Small multiples", "E")])
    sweep.settle(panelled[0], controller, lambda c: c.visualPanels("v"))
    win = ux85._Win(controller)
    try:
        controller.setCurrentView("Report")
        controller.stateChanged.emit()
        win.settle(0.8)
        for number, member in enumerate(("P", "Q")):
            panel = win.find(f"smallMultiplePanel_v_{number}")
            shown = ""
            for fy, fx in [(y, x) for y in (0.72, 0.6, 0.5) for x in (0.2, 0.3, 0.45, 0.6, 0.75)]:
                win.hover(win.point(panel, fx, fy), 0.5)
                if win.popup_open("defaultTooltipPopup"):
                    shown = win.popup("defaultTooltipPopup").property("plainText")
                    break
            region = shown.split("\n")[0].removeprefix("Region: ")
            assert region in ("R0", "R1", "R2"), (member, shown)
            assert shown.split("\n")[1].rsplit(": ", 1)[1].replace(",", "") == str(panel_total(member, region)), shown
            win.hover(win.point(panel, 0.5, 0.02), 0.4)  # the panel's title: no point, no popup
            assert not win.popup_open("defaultTooltipPopup")
    finally:
        win.close()
