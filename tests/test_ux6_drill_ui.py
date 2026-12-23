"""UX6.6 B: the drill buttons in the visual header, in the real Analytics Studio window (offscreen), real clicks.

Expected figures are plain Python on the synthetic rows. Power BI drill rules are from docs, not measured.
PNGs (dark and light) go to $UX6_SHOT_DIR (default: the temp folder) /ux6_6_*, never into the repo.
"""

from __future__ import annotations

import os
import tempfile
from collections import defaultdict
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")  # at import time, before any other test file loads QML under the native style

SHOTS = Path(os.environ.get("UX6_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux6_shots")
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"
ROWS = [
    ("2023-02-10", 10), ("2023-05-03", 5), ("2023-05-20", 7), ("2023-11-30", 3), ("2023-12-05", 6),
    ("2024-01-15", 4), ("2024-02-28", 8), ("2024-04-01", 1), ("2024-04-09", 2), ("2024-08-22", 6), ("2024-12-31", 9),
]


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication(["ux6 drill ui"])


def _items(root):
    yield root
    for child in root.childItems():
        yield from _items(child)


class _Window:
    def __init__(self, controller: StudioController) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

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

    def click(self, name: str, fx: float = 0.5, fy: float = 0.5) -> None:
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtTest import QTest

        item = self.find(name)
        assert item is not None, f"no visible item {name}"
        point = item.mapToScene(QPointF(item.width() * fx, item.height() * fy)).toPoint()
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(point.x(), point.y()))
        self.settle(0.3)

    def shot(self, name: str, palette: str) -> Path:
        from analytics_studio.drive.palettes import apply_simulated_palette

        apply_simulated_palette(self.app, palette)
        self.settle(0.4)
        SHOTS.mkdir(parents=True, exist_ok=True)
        path = SHOTS / f"ux6_6_{name}_{palette}.png"
        assert self.window.grabWindow().save(str(path))
        return path

    def close(self) -> None:
        self.window.hide()
        self.settle(0.1)


def _controller(tmp_path: Path) -> StudioController:
    source = tmp_path / "sales.csv"
    source.write_text("Date,Sales\n" + "".join(f"{d},{s}\n" for d, s in ROWS), encoding="utf-8")
    controller = StudioController(_qapp(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    controller.add_visual("column", "trend", 40, 40, 520, 340)
    controller.add_field_to_well("X-axis", "Date")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.selectVisual("trend")
    return controller


def _totals(controller: StudioController) -> dict[str, float]:
    return {row["label"]: float(row["value"]) for row in controller.visualSeries("trend")}


def _plain(label, keep=lambda d: True) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for when, sales in ROWS:
        day = date.fromisoformat(when)
        if keep(day):
            out[label(day)] += sales
    return dict(out)


def _qtr(d: date) -> str:
    return f"Qtr {(d.month - 1) // 3 + 1}"


def test_ui_header_buttons_walk_the_hierarchy_with_real_clicks(tmp_path: Path) -> None:
    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    win = _Window(controller)
    try:
        for name in ("visualHeader_drillUp", "visualHeader_drillMode", "visualHeader_drillNext", "visualHeader_drillExpand"):
            assert win.find(name) is not None, name
        assert not win.find("visualHeader_drillUp").isEnabled()  # first level
        assert _totals(controller) == _plain(lambda d: str(d.year))
        for palette in ("dark", "light"):
            win.shot("year", palette)
        win.click("visualHeader_drillNext")
        assert _totals(controller) == _plain(_qtr)
        assert win.find("visualHeader_drillUp").isEnabled()
        for palette in ("dark", "light"):
            win.shot("next_level", palette)
        win.click("visualHeader_drillUp")
        assert _totals(controller) == _plain(lambda d: str(d.year))
        win.click("visualHeader_drillExpand")
        assert _totals(controller) == _plain(lambda d: f"{d.year} {_qtr(d)}")
        for palette in ("dark", "light"):
            win.shot("expand_all", palette)
        win.click("visualHeader_drillUp")
        assert _totals(controller) == _plain(lambda d: str(d.year))
    finally:
        win.close()
        apply_simulated_palette(_qapp(), "light")


def test_ui_drill_mode_and_a_click_on_a_column_drills_into_it(tmp_path: Path) -> None:
    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    win = _Window(controller)
    try:
        win.click("visualHeader_drillMode")
        assert controller.visualDrillState("trend")["mode"] is True
        item_name = next(i.objectName() for i in _items(win.window.contentItem())
                         if i.objectName().startswith("reportVisual_") and i.isVisible())
        win.click(item_name, 0.25, 0.7)  # the 2023 column (first of two categories)
        state = controller.visualDrillState("trend")
        assert state["levelName"] == "Quarter", state
        assert controller._cross_filters == {}
        assert _totals(controller) == _plain(_qtr, lambda d: d.year == 2023)
        for palette in ("dark", "light"):
            win.shot("drilled_into_2023", palette)
        win.click("visualHeader_drillUp")
        assert _totals(controller) == _plain(lambda d: str(d.year))
    finally:
        win.close()
        apply_simulated_palette(_qapp(), "light")
