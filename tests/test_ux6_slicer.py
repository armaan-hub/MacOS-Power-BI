"""UX6.5: slicer styles (Vertical list, Tile, Dropdown, Between), Single select, Select all, Search.

Expected figures are computed in plain Python from the synthetic rows below, never asked from the app. Power BI rules named in each test are
from the Format pane documentation (from docs, not measured).
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

ROWS = [
    ("North", "P1", "2024-01-05", 10, 100.5),
    ("North", "P2", "2024-02-10", 5, 20.0),
    ("South", "P1", "2024-03-01", 7, 300.0),
    ("East", "P1", "2024-03-15", 3, 15.25),
    ("East", "P2", "2024-04-20", 4, 40.0),
    ("West", "P2", "2024-06-30", 8, 50.0),
    ("West", "P1", "2024-12-01", 2, 75.0),
    ("West", "P1", "2024-12-31", 6, 5.0),
]
CSV = "Region,Product,OrderDate,Qty,Sales\n" + "".join(",".join(str(c) for c in row) + "\n" for row in ROWS)


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication(["ux6 slicer"])


def _controller(tmp_path: Path) -> StudioController:
    app = _qapp()
    source = tmp_path / "sales.csv"
    source.write_text(CSV, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _slicer(controller: StudioController, field: str, title: str = "Slicer") -> str:
    controller.add_visual("slicer", title, 700, 40, 260, 300)
    controller.add_field_to_well("Fields", field)
    return title


def _chart(controller: StudioController, title: str = "Totals") -> str:
    controller.add_visual("column", title, 40, 40, 400, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    return title


def _totals(controller: StudioController, title: str) -> dict[str, float]:
    return {row["label"]: float(row["value"]) for row in controller.visualSeries(title)}


def _want(keep) -> dict[str, float]:
    out: dict[str, float] = {}
    for row in ROWS:
        if keep(row):
            out[row[0]] = out.get(row[0], 0.0) + row[4]
    return out


def _approx(a: dict[str, float], b: dict[str, float]) -> bool:
    return a.keys() == b.keys() and all(abs(a[k] - b[k]) < 1e-6 for k in a)


def _visual(controller: StudioController, title: str) -> dict:
    return next(v for v in controller.activeVisualObjects if v["title"] == title)


# ---- A: model, saved keys, Format pane ----

def test_a_new_slicer_is_a_vertical_multi_select_list_without_new_keys(tmp_path: Path) -> None:
    """Old behaviour kept: a slicer without the new keys is a vertical multi-select list; clicking two values filters to both."""
    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Product")
    visual = _visual(controller, "Slicer")
    assert not [k for k in visual if k.startswith("slicer")]
    cfg = controller.slicerSettings("Slicer")
    assert (cfg["style"], cfg["selection"], cfg["selectAll"], cfg["search"]) == ("list", "multi", False, False)
    controller.toggle_cross_filter("Slicer", "P1")
    controller.toggle_cross_filter("Slicer", "P2")
    assert controller.selectedCrossFiltersForVisual("Slicer") == ["P1", "P2"]
    assert _approx(_totals(controller, "Totals"), _want(lambda r: True))


@pytest.mark.parametrize("label,key", [("Vertical list", "list"), ("Tile", "tile"), ("Dropdown", "dropdown")])
def test_a_style_is_saved_on_the_visual(tmp_path: Path, label: str, key: str) -> None:
    controller = _controller(tmp_path)
    _slicer(controller, "Product")
    controller.selectVisual("Slicer")
    controller.set_visual_property("slicerStyle", label)
    assert controller.slicerSettings("Slicer")["style"] == key
    if key != "list":
        assert _visual(controller, "Slicer")["slicerStyle"] == key


def test_a_format_pane_offers_the_slicer_settings_card(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _slicer(controller, "Product")
    controller.selectVisual("Slicer")
    card = next(g for g in controller.activeVisualPropertyGroups if g["name"] == "Slicer settings")
    props = {p["key"]: p for p in card["properties"]}
    assert props["slicerStyle"]["options"] == ["Vertical list", "Tile", "Dropdown", "Between"]
    assert props["slicerStyle"]["value"] == "Vertical list"
    assert props["slicerSelection"]["options"] == ["Multi-select", "Single select"]
    assert props["slicerSelectAll"]["type"] == "boolean" and props["slicerSearch"]["type"] == "boolean"


def test_a_between_is_refused_on_a_text_field(tmp_path: Path) -> None:
    """Power BI offers Between / Before / After only for number and date fields (from docs, not measured)."""
    controller = _controller(tmp_path)
    _slicer(controller, "Product")
    controller.selectVisual("Slicer")
    controller.set_visual_property("slicerStyle", "Between")
    assert controller.slicerSettings("Slicer")["style"] == "list"
    assert "number or date" in controller.statusMessage


def test_a_single_select_keeps_one_value_and_the_chart_total_is_that_value(tmp_path: Path) -> None:
    """Single select: a new click replaces the pick; clicking the picked value again clears it (from docs, not measured)."""
    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Product")
    controller.selectVisual("Slicer")
    controller.set_visual_property("slicerSelection", "Single select")
    controller.toggle_cross_filter("Slicer", "P1")
    controller.toggle_cross_filter("Slicer", "P2")
    assert controller.selectedCrossFiltersForVisual("Slicer") == ["P2"]
    assert _approx(_totals(controller, "Totals"), _want(lambda r: r[1] == "P2"))
    controller.toggle_cross_filter("Slicer", "P2")
    assert controller.selectedCrossFiltersForVisual("Slicer") == []
    assert _approx(_totals(controller, "Totals"), _want(lambda r: True))


def test_a_switching_to_single_select_trims_a_multi_pick_to_one_value(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _slicer(controller, "Product")
    controller.toggle_cross_filter("Slicer", "P1")
    controller.toggle_cross_filter("Slicer", "P2")
    controller.selectVisual("Slicer")
    controller.set_visual_property("slicerSelection", "Single select")
    assert controller.selectedCrossFiltersForVisual("Slicer") == ["P2"]


def test_a_select_all_clears_the_pick_and_every_chart_value_returns(tmp_path: Path) -> None:
    """Select all ticked = nothing is filtered out. Clicking it with a partial pick returns to that state."""
    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Product")
    controller.selectVisual("Slicer")
    controller.set_visual_property("slicerSelectAll", True)
    assert controller.slicerSettings("Slicer")["selectAll"] is True
    controller.toggle_cross_filter("Slicer", "P1")
    assert _approx(_totals(controller, "Totals"), _want(lambda r: r[1] == "P1"))
    controller.slicer_select_all("Slicer")
    assert controller.selectedCrossFiltersForVisual("Slicer") == []
    assert _approx(_totals(controller, "Totals"), _want(lambda r: True))


def test_a_changing_the_style_drops_the_old_pick(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Product")
    controller.toggle_cross_filter("Slicer", "P1")
    controller.selectVisual("Slicer")
    controller.set_visual_property("slicerStyle", "Tile")
    assert controller.selectedCrossFiltersForVisual("Slicer") == []
    assert _approx(_totals(controller, "Totals"), _want(lambda r: True))


def test_a_wrong_values_are_refused(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _slicer(controller, "Product")
    controller.selectVisual("Slicer")
    controller.set_visual_property("slicerStyle", "Carousel")
    controller.set_visual_property("slicerSelectAll", "yes")
    visual = _visual(controller, "Slicer")
    assert not [k for k in visual if k.startswith("slicer")]


# ---- A / C: the real window, driven with real mouse clicks and keys; dark and light PNGs ----

SHOTS = Path("/Users/armaan/pbi_scratch/ux6_shots")
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"


def _items(root):
    yield root
    for child in root.childItems():
        yield from _items(child)


class _Window:
    """The real Main.qml window over a controller; clicks go through QTest on the scene position of the QML item."""

    def __init__(self, controller: StudioController) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
        from PySide6.QtQuickControls2 import QQuickStyle

        QQuickStyle.setStyle("Basic")
        self.app = _qapp()
        self.controller = controller
        self.engine = QQmlApplicationEngine(self.app)
        self.component = QQmlComponent(self.engine)
        self.component.loadUrl(QUrl.fromLocalFile(str(QML)))
        assert not self.component.isError(), "; ".join(e.toString() for e in self.component.errors())
        self.window = self.component.createWithInitialProperties({"studioController": controller})
        assert self.window is not None
        self.window.resize(1600, 900)
        self.window.show()
        controller.setCurrentView("Report")
        self.settle(0.5)

    def settle(self, seconds: float = 0.3) -> None:
        import time

        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def find(self, name: str):
        return next((i for i in _items(self.window.contentItem()) if i.objectName() == name and i.isVisible()), None)

    def names(self, prefix: str) -> list[str]:
        return [i.objectName() for i in _items(self.window.contentItem()) if i.objectName().startswith(prefix) and i.isVisible()]

    def click(self, name: str) -> None:
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtTest import QTest

        item = self.find(name)
        assert item is not None, f"no visible item {name}"
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(point.x(), point.y()))
        self.settle(0.25)

    def type_into(self, name: str, text: str, press_enter: bool = True) -> None:
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtTest import QTest

        item = self.find(name)
        assert item is not None, f"no visible item {name}"
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(point.x(), point.y()))
        QTest.keyClick(self.window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(self.window, text)
        if press_enter:
            QTest.keyClick(self.window, Qt.Key.Key_Return)
        self.settle(0.3)

    def shot(self, name: str, palette: str) -> Path:
        from analytics_studio.drive.palettes import apply_simulated_palette

        apply_simulated_palette(self.app, palette)
        self.settle(0.4)
        SHOTS.mkdir(parents=True, exist_ok=True)
        path = SHOTS / f"ux6_5_{name}_{palette}.png"
        image = self.window.grabWindow()
        assert image.save(str(path))
        return path

    def close(self) -> None:
        self.window.hide()
        self.settle(0.1)


def _slicer_id(controller: StudioController, title: str) -> str:
    return str(_visual(controller, title)["id"])


@pytest.mark.parametrize("style", ["Vertical list", "Tile", "Dropdown"])
def test_a_ui_each_style_is_drawn_and_a_click_filters_the_chart(tmp_path: Path, style: str) -> None:
    """Real window, real clicks: the Format pane choice restyles the slicer, a click on a value filters the chart to that value."""
    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Product")
    controller.selectVisual("Slicer")
    controller.set_visual_property("slicerStyle", style)
    win = _Window(controller)
    try:
        sid = _slicer_id(controller, "Slicer")
        if style == "Dropdown":
            assert win.find("slicerDropdown_" + sid) is not None and win.find("slicerItem_P1") is None
            win.click("slicerDropdown_" + sid)  # opens the list
        prefix = "slicerTile_" if style == "Tile" else "slicerItem_"
        assert sorted(win.names(prefix)) == [prefix + "P1", prefix + "P2"]
        win.click(prefix + "P2")
        assert controller.selectedCrossFiltersForVisual("Slicer") == ["P2"]
        assert _approx(_totals(controller, "Totals"), _want(lambda r: r[1] == "P2"))
        for palette in ("dark", "light"):
            assert win.shot("style_" + style.replace(" ", "_").lower(), palette).stat().st_size > 5000
    finally:
        win.close()
        apply_simulated_palette(_qapp(), "light")


def test_a_ui_single_select_and_select_all_with_clicks(tmp_path: Path) -> None:
    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Region", "Region slicer")
    controller.selectVisual("Region slicer")
    controller.set_visual_property("slicerSelection", "Single select")
    controller.set_visual_property("slicerSelectAll", True)
    controller.set_visual_property("slicerStyle", "Tile")
    win = _Window(controller)
    try:
        sid = _slicer_id(controller, "Region slicer")
        win.click("slicerTile_North")
        win.click("slicerTile_South")
        assert controller.selectedCrossFiltersForVisual("Region slicer") == ["South"]
        win.click("slicerSelectAllTile_" + sid)
        assert controller.selectedCrossFiltersForVisual("Region slicer") == []
        assert _approx(_totals(controller, "Totals"), _want(lambda r: True))
        for palette in ("dark", "light"):
            win.shot("single_select_all", palette)
    finally:
        win.close()
        apply_simulated_palette(_qapp(), "light")
