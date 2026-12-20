"""UX6.5: slicer styles (Vertical list, Tile, Dropdown, Between), Single select, Select all, Search.

Expected figures are computed in plain Python from the synthetic rows below, never asked from the app. Power BI rules named in each test are
from the Format pane documentation (from docs, not measured).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")  # at import time, before any other test file can load QML under the native style (a later setStyle is ignored)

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

SHOTS = Path(os.environ.get("UX6_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux6_shots")  # PNG folder: env var, else a temp folder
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
        for character in text:
            QTest.keyClick(self.window, character)
        if press_enter:
            QTest.keyClick(self.window, Qt.Key.Key_Return)
        self.settle(0.3)

    def press(self, *keys) -> None:
        from PySide6.QtTest import QTest

        for key in keys:
            QTest.keyClick(self.window, key)
            self.settle(0.15)

    def shot(self, name: str, palette: str, folder: Path | None = None) -> Path:
        from analytics_studio.drive.palettes import apply_simulated_palette

        apply_simulated_palette(self.app, palette)
        self.settle(0.4)
        folder = folder or SHOTS
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"ux6_5_{name}_{palette}.png"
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


def test_a_ui_format_pane_style_and_selection_combos_are_usable_with_real_input(tmp_path: Path) -> None:
    """Round 2 MUST 1: in the real window at its default size the Slicer settings card shows the Style and Selection combos with a
    width, inside the pane, and a real click plus real keys change the saved slicerStyle / slicerSelection."""
    from PySide6.QtCore import Qt

    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Product")
    controller.selectVisual("Slicer")
    win = _Window(controller)
    try:
        win.click("visualTab_format")
        pane = win.find("visualizationsPane")
        assert pane is not None
        pane_bottom = pane.mapToScene(pane.boundingRect().bottomRight()).y()
        for name in ("formatProp_slicerStyle", "formatProp_slicerSelection"):
            combo = win.find(name)
            assert combo is not None and combo.width() > 40, name
            bottom = combo.mapToScene(combo.boundingRect().bottomLeft()).y()
            assert bottom <= pane_bottom, f"{name} lies below the pane"
        assert _visual(controller, "Slicer").get("slicerStyle") is None
        win.click("formatProp_slicerStyle")  # opens the list
        win.press(Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Return)  # Vertical list -> Tile -> Dropdown
        assert _visual(controller, "Slicer").get("slicerStyle") == "dropdown"
        win.click("formatProp_slicerSelection")
        win.press(Qt.Key.Key_Down, Qt.Key.Key_Return)  # Multi-select -> Single select
        assert _visual(controller, "Slicer").get("slicerSelection") == "single"
        assert win.find("formatProp_slicerStyle").property("currentText") == "Dropdown"
        for palette in ("dark", "light"):
            win.shot("format_pane", palette, SHOTS / "ux6_5_r2")
    finally:
        win.close()
        apply_simulated_palette(_qapp(), "light")


# ---- B: Between for numbers and dates ----

def _between(controller: StudioController, field: str, title: str = "Range") -> str:
    _slicer(controller, field, title)
    controller.selectVisual(title)
    controller.set_visual_property("slicerStyle", "Between")
    assert controller.slicerSettings(title)["style"] == "between", controller.statusMessage
    return title


@pytest.mark.parametrize("field,col,low,high", [
    ("Qty", 3, "3", "7"),
    ("Qty", 3, "6", "6"),
    ("Sales", 4, "15.25", "100.5"),
    ("Sales", 4, "20", "75"),
])
def test_b_number_range_chart_total_equals_the_python_total(tmp_path: Path, field: str, col: int, low: str, high: str) -> None:
    """Between keeps the values from the first box to the second, both ends included (from docs, not measured)."""
    controller = _controller(tmp_path)
    _chart(controller)
    title = _between(controller, field)
    assert controller.set_slicer_range(title, low, high), controller.statusMessage
    want = _want(lambda r: float(low) <= r[col] <= float(high))
    assert want  # the range really keeps rows
    assert _approx(_totals(controller, "Totals"), want)
    saved = _visual(controller, title)["slicerRange"]
    assert set(saved) == {"min", "max"}
    assert float(saved["min"]) == float(low) and float(saved["max"]) == float(high)


@pytest.mark.parametrize("low,high", [
    ("2024-03-01", "2024-06-30"),
    ("2024-12-01", "2024-12-31"),
    ("2024-01-05", "2024-01-05"),
    ("2024-03-02", "2024-03-14"),  # no order between these days
])
def test_b_date_range_chart_total_equals_the_python_total(tmp_path: Path, low: str, high: str) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    title = _between(controller, "OrderDate")
    assert controller.set_slicer_range(title, low, high), controller.statusMessage
    want = _want(lambda r: date.fromisoformat(low) <= date.fromisoformat(r[2]) <= date.fromisoformat(high))
    assert _approx(_totals(controller, "Totals"), want)


def test_b_an_empty_range_removes_the_filter(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    title = _between(controller, "Qty")
    assert controller.set_slicer_range(title, "3", "4")
    assert not _approx(_totals(controller, "Totals"), _want(lambda r: True))
    assert controller.set_slicer_range(title, "", "")
    assert "slicerRange" not in _visual(controller, title)
    assert _approx(_totals(controller, "Totals"), _want(lambda r: True))


def test_b_one_open_end_runs_to_the_end_of_the_values(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    title = _between(controller, "Qty")
    assert controller.set_slicer_range(title, "7", "")
    assert _approx(_totals(controller, "Totals"), _want(lambda r: r[3] >= 7))
    assert controller.set_slicer_range(title, "", "4")
    assert _approx(_totals(controller, "Totals"), _want(lambda r: r[3] <= 4))


@pytest.mark.parametrize("low,high,message", [
    ("9", "3", "after its end"),
    ("abc", "3", "number"),
    ("1", "x", "number"),
])
def test_b_bad_ranges_are_refused_and_nothing_changes(tmp_path: Path, low: str, high: str, message: str) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    title = _between(controller, "Qty")
    assert controller.set_slicer_range(title, "3", "7")
    before = _totals(controller, "Totals")
    assert controller.set_slicer_range(title, low, high) is False
    assert message in controller.statusMessage
    assert _approx(_totals(controller, "Totals"), before)
    assert _visual(controller, title)["slicerRange"] == {"min": "3", "max": "7"}


def test_b_a_range_that_holds_no_value_leaves_no_rows(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    title = _between(controller, "Qty")
    assert controller.set_slicer_range(title, "20", "30")
    assert _totals(controller, "Totals") == {}


def test_b_bad_date_text_is_refused(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    title = _between(controller, "OrderDate")
    assert controller.set_slicer_range(title, "March", "2024-06-30") is False
    assert "YYYY-MM-DD" in controller.statusMessage


def test_b_two_slicers_and_a_range_filter_together(tmp_path: Path) -> None:
    """A Between slicer and a list slicer of the same page both filter the chart (rows that pass both)."""
    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Product", "Product slicer")
    controller.toggle_cross_filter("Product slicer", "P1")
    title = _between(controller, "Qty")
    assert controller.set_slicer_range(title, "3", "7")
    assert _approx(_totals(controller, "Totals"), _want(lambda r: r[1] == "P1" and 3 <= r[3] <= 7))


def test_b_slider_positions_become_the_range(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    title = _between(controller, "OrderDate")
    start, end = date(2024, 3, 1).toordinal(), date(2024, 6, 30).toordinal()
    assert controller.slicer_range_from_slider(title, float(start), float(end))
    assert _visual(controller, title)["slicerRange"] == {"min": "2024-03-01", "max": "2024-06-30"}
    assert _approx(_totals(controller, "Totals"), _want(lambda r: date(2024, 3, 1) <= date.fromisoformat(r[2]) <= date(2024, 6, 30)))


def test_b_ui_the_two_boxes_and_the_slider_drive_the_chart(tmp_path: Path) -> None:
    """Real window: type 3 and 7 into the two boxes (real keys), then click the slider track; the chart follows each time."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest

    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    _chart(controller)
    title = _between(controller, "Qty")
    win = _Window(controller)
    try:
        sid = _slicer_id(controller, title)
        assert win.find("slicerFrom_" + sid) is not None and win.find("slicerTo_" + sid) is not None
        win.type_into("slicerFrom_" + sid, "3")
        win.type_into("slicerTo_" + sid, "7")
        assert controller.slicerSettings(title)["rangeMin"] == "3" and controller.slicerSettings(title)["rangeMax"] == "7"
        assert _approx(_totals(controller, "Totals"), _want(lambda r: 3 <= r[3] <= 7))
        for palette in ("dark", "light"):
            win.shot("between_boxes", palette)
        # a click on the slider track at 50 % moves the nearer handle there
        slider = win.find("slicerRange_" + sid)
        assert slider is not None
        point = slider.mapToScene(QPointF(slider.width() * 0.5, slider.height() / 2)).toPoint()
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(point.x(), point.y()))
        win.settle(0.4)
        saved = _visual(controller, title)["slicerRange"]
        low, high = float(saved["min"]), float(saved["max"])
        assert (low, high) != (3.0, 7.0)
        assert _approx(_totals(controller, "Totals"), _want(lambda r: low <= r[3] <= high))
    finally:
        win.close()
        apply_simulated_palette(_qapp(), "light")


# ---- B: the same range on a large table (the store path) ----

def _large_rows() -> list[tuple[str, int, str, float]]:
    import random

    rnd = random.Random(20261220)
    base = date(2024, 1, 1)
    out = []
    for _ in range(1200):
        out.append((
            ["North", "South", "East", "West"][rnd.randrange(4)],
            rnd.randrange(0, 12),
            date.fromordinal(base.toordinal() + rnd.randrange(0, 90)).isoformat(),
            rnd.randrange(100, 100000) / 100,
        ))
    return out


@pytest.fixture(scope="module")
def large_controller(tmp_path_factory):
    from tests.test_controller_dax_route_app import import_store_controller

    _qapp()
    folder = tmp_path_factory.mktemp("ux6_slicer_large")
    rows = _large_rows()
    path = folder / "sales.csv"
    path.write_text("region,qty,order_date,amount\n" + "".join(f"{r[0]},{r[1]},{r[2]},{r[3]:.2f}\n" for r in rows), encoding="utf-8")
    controller, _store = import_store_controller(path, folder)
    assert controller.create_measure("Sum Amount", "SUM(sales[amount])") is True, controller.statusMessage
    controller.add_visual("column", "By region", 0, 0, 400, 300)
    controller.add_field_to_well("X-axis", "region")
    controller.add_field_to_well("Y-axis", "__dax_measure__:Sum Amount")
    yield controller, rows
    controller._close_project_store()


def _large_totals(controller: StudioController) -> dict[str, float]:
    controller._report_filter_context_cache.clear()
    return {row["label"]: float(row["value"]) for row in controller.visualSeries("By region")}


def _large_want(rows, keep) -> dict[str, float]:
    out: dict[str, float] = {}
    for region, qty, day, amount in rows:
        if keep(qty, day):
            out[region] = out.get(region, 0.0) + float(f"{amount:.2f}")
    return out


def test_b_store_date_range_is_refused_with_the_date_filter_message_and_nothing_changes(large_controller) -> None:
    """A date column cannot be filtered on a large table yet (the rule a click on a date slicer value already meets), so a Between
    range on it is refused with that message: no range is saved and the chart keeps the unfiltered total."""
    controller, rows = large_controller
    assert controller._store_tables_loaded()
    title = "Range order_date"
    controller.add_visual("slicer", title, 700, 40, 260, 300)
    controller.add_field_to_well("Fields", "order_date")
    controller.selectVisual(title)
    controller.set_visual_property("slicerStyle", "Between")
    assert controller.slicerSettings(title)["style"] == "between", controller.statusMessage
    assert controller.set_slicer_range(title, "2024-02-01", "2024-02-29") is False
    assert "cannot be used on a large table yet" in controller.statusMessage
    assert "slicerRange" not in _visual(controller, title)
    assert controller.selectedCrossFiltersForVisual(title) == []
    got = _large_totals(controller)
    want = _large_want(rows, lambda qty, day: True)
    assert got.keys() == want.keys() and all(abs(got[k] - want[k]) < 0.005 for k in got)
    controller.remove_visual(_slicer_id(controller, title))


def test_b_store_number_field_cannot_be_a_slicer_field_yet(large_controller) -> None:
    """On a large table a slicer takes text, date or yes/no columns only (the existing grouping rule), so a number Between
    slicer is refused with that message when its field is added."""
    controller, _rows = large_controller
    controller.add_visual("slicer", "Qty range", 700, 40, 260, 300)
    controller.add_field_to_well("Fields", "qty")
    assert "text, date or yes/no" in controller.statusMessage
    assert not _visual(controller, "Qty range").get("fields")
    controller.remove_visual(_slicer_id(controller, "Qty range"))


# ---- C: Search box, save -> reopen, a project saved before this change ----

def test_c_search_keeps_the_values_that_contain_the_text_ignoring_case(tmp_path: Path) -> None:
    """Search narrows the list to the values that contain the text (from docs, not measured); the picked values stay picked."""
    controller = _controller(tmp_path)
    _slicer(controller, "Region")
    controller.toggle_cross_filter("Slicer", "West")
    assert [i["label"] for i in controller.slicerItems("Slicer", "")] == ["East", "North", "South", "West"]
    assert [i["label"] for i in controller.slicerItems("Slicer", "OR")] == ["North"]
    assert [i["label"] for i in controller.slicerItems("Slicer", "st")] == ["East", "West"]
    assert controller.slicerItems("Slicer", "zzz") == []
    assert [i["selected"] for i in controller.slicerItems("Slicer", "st")] == [False, True]


def test_c_ui_search_box_typed_with_real_keys_narrows_the_list_and_a_click_filters(tmp_path: Path) -> None:
    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Region", "Region slicer")
    controller.selectVisual("Region slicer")
    controller.set_visual_property("slicerSearch", True)
    win = _Window(controller)
    try:
        sid = _slicer_id(controller, "Region slicer")
        assert sorted(win.names("slicerItem_")) == ["slicerItem_East", "slicerItem_North", "slicerItem_South", "slicerItem_West"]
        win.type_into("slicerSearch_" + sid, "st", press_enter=False)
        assert sorted(win.names("slicerItem_")) == ["slicerItem_East", "slicerItem_West"]
        for palette in ("dark", "light"):
            win.shot("search", palette)
        win.click("slicerItem_West")
        assert controller.selectedCrossFiltersForVisual("Region slicer") == ["West"]
        assert _approx(_totals(controller, "Totals"), _want(lambda r: r[0] == "West"))
    finally:
        win.close()
        apply_simulated_palette(_qapp(), "light")


def test_c_styles_and_range_survive_save_and_reopen(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    _slicer(controller, "Product", "Product slicer")
    controller.selectVisual("Product slicer")
    for key, value in (("slicerStyle", "Dropdown"), ("slicerSelection", "Single select"), ("slicerSelectAll", True), ("slicerSearch", True)):
        controller.set_visual_property(key, value)
    title = _between(controller, "Qty")
    assert controller.set_slicer_range(title, "3", "7")
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved)
    raw = json.loads(saved.read_text(encoding="utf-8"))
    visuals = {v["title"]: v for p in raw["report"]["pages"] for v in p["visuals"]}
    assert {k: v for k, v in visuals["Product slicer"].items() if k.startswith("slicer")} == {
        "slicerStyle": "dropdown", "slicerSelection": "single", "slicerSelectAll": True, "slicerSearch": True}
    assert visuals[title]["slicerStyle"] == "between" and visuals[title]["slicerRange"] == {"min": "3", "max": "7"}

    reopened = StudioController(_qapp(), QSettings(str(tmp_path / "r.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(saved), reopened.statusMessage
    cfg = reopened.slicerSettings("Product slicer")
    assert (cfg["style"], cfg["selection"], cfg["selectAll"], cfg["search"]) == ("dropdown", "single", True, True)
    cfg = reopened.slicerSettings(title)
    assert (cfg["style"], cfg["rangeMin"], cfg["rangeMax"]) == ("between", "3", "7")
    assert _approx(_totals(reopened, "Totals"), _want(lambda r: 3 <= r[3] <= 7))  # the saved range filters the opened report again


def test_c_a_project_saved_before_the_slicer_keys_opens_with_the_same_values(tmp_path: Path) -> None:
    """tests/fixtures/ux65_old_project.npa was written by fix37 code (before the UX6.5 commits, synthetic, 8 rows): a column chart and
    two list slicers (Product, Qty). It opens as vertical multi-select lists with the lists and chart totals fix37 gave
    (ux65_old_expected_fix37.json, written by that run); a pick on the slicer filters the chart as before."""
    import shutil

    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("ux65_old_project.npa", "ux65_old_source.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    expected = json.loads((fixtures / "ux65_old_expected_fix37.json").read_text(encoding="utf-8"))
    controller = StudioController(_qapp(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux65_old_project.npa"), controller.statusMessage
    for title in ("Product slicer", "Qty slicer"):
        cfg = controller.slicerSettings(title)
        assert (cfg["style"], cfg["selection"], cfg["selectAll"], cfg["search"]) == ("list", "multi", False, False)
        assert not [k for k in _visual(controller, title) if k.startswith("slicer")]
    for title in ("Totals", "Product slicer", "Qty slicer"):
        assert [{"label": r["label"], "value": r["value"]} for r in controller.visualSeries(title)] == expected[title], title
    controller.toggle_cross_filter("Product slicer", "P1")
    assert [{"label": r["label"], "value": r["value"]} for r in controller.visualSeries("Totals")] == expected["Totals after P1"]
    assert _approx(_totals(controller, "Totals"), _want(lambda r: r[1] == "P1"))
