"""UX6.7: Analytics pane lines (constant, average, min, max, median, percentile, trend).

Expected figures are plain Python on the synthetic rows, never asked from the app. Power BI rules are from docs, not
measured: Min / Max / Average / Median over the plotted values, Percentile by linear interpolation between ranks, Trend =
least squares over the plotted points. PNGs (dark and light) go to $UX6_SHOT_DIR (default: the temp folder) /ux6_7_*, never into the repo.
"""

from __future__ import annotations

import os
import tempfile
import statistics
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")  # at import time, before any other test file loads QML under the native style

SHOTS = Path(os.environ.get("UX6_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux6_shots")  # PNG folder: env var, else a temp folder
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"
ROWS = [
    ("2024-01-10", "North", 10), ("2024-01-20", "North", 7), ("2024-02-05", "South", 5), ("2024-02-18", "South", 8),
    ("2024-03-03", "East", 3), ("2024-03-30", "East", 9), ("2024-04-14", "West", 12), ("2024-04-21", "West", 1),
    ("2024-05-09", "Central", 4), ("2024-06-01", "North", 6),
]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June"]


def _app() -> QApplication:
    return QApplication.instance() or QApplication(["ux6 analytics"])


def _controller(tmp_path: Path, rows=ROWS) -> StudioController:
    source = tmp_path / "sales.csv"
    source.write_text("Date,Region,Sales\n" + "".join(f"{a},{b},{c}\n" for a, b, c in rows), encoding="utf-8")
    controller = StudioController(_app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _chart(controller: StudioController, v_type: str = "column", x_field: str = "Region", title: str = "lines") -> None:
    controller.add_visual(v_type, title, 40, 40, 520, 340)
    controller.add_field_to_well("X-axis", x_field)
    controller.add_field_to_well("Y-axis", "Sales")
    controller.selectVisual(title)


def _plain_by_region(rows=ROWS) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for _when, region, sales in rows:
        out[region] += sales
    return dict(out)


def _plain_percentile(values: list[float], percent: float) -> float:
    ordered = sorted(values)
    rank = percent / 100 * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def _lines(controller: StudioController, title: str = "lines") -> dict[str, dict]:
    return {item["kind"]: item for item in controller.visualAnalyticsLines(title)}


@pytest.mark.parametrize("v_type", ["column", "bar", "line"])
def test_a_value_lines_come_from_the_plotted_totals(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path)
    _chart(controller, v_type)
    for kind in ("constant", "average", "min", "max"):
        controller.addAnalyticsLine(kind)
    controller.setAnalyticsLineProperty(0, "value", "9.5")
    totals = list(_plain_by_region().values())
    got = _lines(controller)
    assert got["constant"]["value"] == 9.5
    assert got["average"]["value"] == pytest.approx(sum(totals) / len(totals))
    assert got["min"]["value"] == min(totals)
    assert got["max"]["value"] == max(totals)
    assert all(item["ok"] for item in got.values())
    # the plotted series is what the lines were taken from
    assert sorted(row["value"] for row in controller.visualSeries("lines")) == sorted(totals)


def test_a_lines_follow_a_slicer(tmp_path: Path) -> None:
    """A slicer on Region keeps two regions: the chart plots those two and the average / max / min lines move with them."""
    controller = _controller(tmp_path)
    _chart(controller, "column", "Date")
    controller.add_visual("slicer", "Pick", 700, 40, 260, 300)
    controller.add_field_to_well("Fields", "Region")
    controller.selectVisual("lines")
    controller.addAnalyticsLine("average")
    controller.addAnalyticsLine("max")
    controller.addAnalyticsLine("min")

    def plain(keep) -> list[float]:
        out: dict[str, float] = defaultdict(float)
        for when, region, sales in ROWS:
            if keep(region):
                out[when[:7]] += sales
        return list(out.values())

    everything = plain(lambda r: True)
    got = _lines(controller)
    assert got["average"]["value"] == pytest.approx(sum(everything) / len(everything))
    controller.toggle_cross_filter("Pick", "North")
    controller.toggle_cross_filter("Pick", "South")
    kept = plain(lambda r: r in {"North", "South"})
    assert sorted(row["value"] for row in controller.visualSeries("lines")) == sorted(kept)
    got = _lines(controller)
    assert got["average"]["value"] == pytest.approx(sum(kept) / len(kept))
    assert got["max"]["value"] == max(kept) and got["min"]["value"] == min(kept)


def test_a_add_remove_and_bad_values(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    controller.addAnalyticsLine("constant")
    controller.addAnalyticsLine("average")
    pane = controller.analyticsPane()
    assert pane["supported"] and [item["kind"] for item in pane["lines"]] == ["constant", "average"]
    assert [item["kind"] for item in pane["kinds"]] == ["constant", "average", "min", "max", "median", "percentile", "trend"]  # UX7.4: column offers the trend line too
    controller.setAnalyticsLineProperty(0, "value", "not a number")
    assert controller._drill_visual("lines")["analyticsLines"][0]["value"] == 0
    controller.setAnalyticsLineProperty(0, "color", "red")
    controller.setAnalyticsLineProperty(0, "style", "wavy")
    controller.setAnalyticsLineProperty(0, "transparency", 130)
    controller.setAnalyticsLineProperty(1, "value", 5)  # an average line has no value
    saved = controller._drill_visual("lines")["analyticsLines"]
    assert (saved[0]["color"], saved[0]["style"], saved[0]["transparency"]) == ("#E66C37", "dashed", 0)
    assert "value" not in saved[1]
    controller.setAnalyticsLineProperty(0, "value", "12")
    controller.setAnalyticsLineProperty(0, "color", "#112233")
    controller.setAnalyticsLineProperty(0, "style", "dotted")
    controller.setAnalyticsLineProperty(0, "transparency", "40")
    controller.setAnalyticsLineProperty(0, "position", "behind")
    controller.setAnalyticsLineProperty(0, "label", True)
    first = controller._drill_visual("lines")["analyticsLines"][0]
    assert (first["value"], first["color"], first["style"], first["transparency"], first["position"], first["label"]) == (
        12, "#112233", "dotted", 40, "behind", True)
    controller.removeAnalyticsLine(0)
    assert [item["kind"] for item in controller.analyticsPane()["lines"]] == ["average"]
    controller.removeAnalyticsLine(0)
    assert "analyticsLines" not in controller._drill_visual("lines")  # no line left: saved as before
    controller.removeAnalyticsLine(3)  # out of range: nothing happens


def test_a_types_without_lines_say_so(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller, "pie")
    pane = controller.analyticsPane()
    assert pane["supported"] is False and "no analytics lines" in pane["emptyText"].lower()
    controller.addAnalyticsLine("constant")
    assert "analyticsLines" not in controller._drill_visual("lines")
    assert "cannot draw" in controller.statusMessage
    controller._selected_visual = ""
    assert controller.analyticsPane()["hasVisual"] is False


def test_a_lines_are_saved_and_reopened(tmp_path: Path) -> None:
    from analytics_studio.project import ProjectFileError, load_project, validate_project

    controller = _controller(tmp_path)
    _chart(controller)
    controller.addAnalyticsLine("constant")
    controller.setAnalyticsLineProperty(0, "value", 8)
    controller.addAnalyticsLine("max")
    path = tmp_path / "p.npa"
    assert controller._save_to(path)
    reopened = StudioController(_app(), QSettings(str(tmp_path / "r.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(path), reopened.statusMessage
    assert _lines(reopened)["constant"]["value"] == 8
    assert _lines(reopened)["max"]["value"] == max(_plain_by_region().values())
    project, _ = load_project(path)
    visual = project["report"]["pages"][0]["visuals"][0]
    validate_project(project)
    good = visual["analyticsLines"]
    for bad in ("x", [1], [{"kind": "wavy"}], [{"kind": "constant"}], [{"kind": "constant", "value": True}],
                [{"kind": "percentile", "value": 101}], [{"kind": "average", "color": "red"}],
                [{"kind": "average", "style": "wavy"}], [{"kind": "average", "transparency": -1}],
                [{"kind": "average", "label": 1}], [{"kind": "average"}] * 21):
        visual["analyticsLines"] = bad
        with pytest.raises(ProjectFileError):
            validate_project(project)
    visual["analyticsLines"] = good
    validate_project(project)


def test_a_a_visual_without_lines_is_unchanged(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller)
    before = [dict(row) for row in controller.visualSeries("lines")]
    assert controller.visualAnalyticsLines("lines") == []
    controller.addAnalyticsLine("average")
    controller.removeAnalyticsLine(0)
    assert [dict(row) for row in controller.visualSeries("lines")] == before
    assert "analyticsLines" not in controller._drill_visual("lines")


# ---- the real window: the Analytics tab and the lines drawn on the chart (offscreen, real clicks and keys) ----
def _items(root):
    yield root
    for child in root.childItems():
        yield from _items(child)


class _Window:
    def __init__(self, controller: StudioController) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

        self.app = _app()
        self.saved_palette = self.app.palette()  # the dark shots change the application palette; close() puts this one back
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

    def _scene_point(self, item, fx: float = 0.5, fy: float = 0.5):
        from PySide6.QtCore import QPoint, QPointF

        point = item.mapToScene(QPointF(item.width() * fx, item.height() * fy)).toPoint()
        return QPoint(point.x(), point.y())

    def click(self, name: str, fx: float = 0.5, fy: float = 0.5) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        item = self.find(name)
        assert item is not None, f"no visible item {name}"
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, self._scene_point(item, fx, fy))
        self.settle(0.3)

    def type_into(self, name: str, text: str) -> None:
        """Real input: click the field, select what is there, type, press Enter."""
        from PySide6.QtCore import QMetaObject, Qt
        from PySide6.QtTest import QTest

        self.click(name)
        QMetaObject.invokeMethod(self.find(name), "selectAll")
        for char in text:
            QTest.keyClick(self.window, char)
        QTest.keyClick(self.window, Qt.Key.Key_Return)
        self.settle(0.3)

    def key(self, key) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.keyClick(self.window, key)
        self.settle(0.3)

    def card(self, title: str = "lines"):
        return self.find("chartCard_" + title)

    def drawn(self, title: str = "lines") -> list[dict]:
        value = self.card(title).property("analyticsDrawn")
        return [dict(item) for item in (value.toVariant() if hasattr(value, "toVariant") else value)]

    def shot(self, name: str, palette: str) -> Path:
        from analytics_studio.drive.palettes import apply_simulated_palette

        if palette == "light":
            self.app.setPalette(self.app.style().standardPalette())  # apply_simulated_palette does not undo the dark palette
        apply_simulated_palette(self.app, palette)
        self.settle(0.4)
        SHOTS.mkdir(parents=True, exist_ok=True)
        path = SHOTS / f"ux6_7_{name}_{palette}.png"
        assert self.window.grabWindow().save(str(path))
        return path

    def pixel_near(self, x: float, y: float, rgb: str, reach: int = 2) -> bool:
        """Is a pixel within `reach` px of (x, y) (scene coordinates) the line colour (a dash may sit between samples)?"""
        from PySide6.QtGui import QColor

        image = self.window.grabWindow()
        want = QColor(rgb)
        ratio = image.devicePixelRatio()
        reach_limit = 0.6 * ((255 - want.red()) ** 2 + (255 - want.green()) ** 2 + (255 - want.blue()) ** 2) ** 0.5  # an anti-aliased 2 px line is a blend with white
        for dy in range(-reach, reach + 1):
            for dx in range(-reach, reach + 1):
                color = image.pixelColor(int((x + dx) * ratio), int((y + dy) * ratio))
                if ((color.red() - want.red()) ** 2 + (color.green() - want.green()) ** 2 + (color.blue() - want.blue()) ** 2) ** 0.5 < reach_limit:
                    return True
        return False

    def close(self) -> None:
        self.window.hide()
        self.settle(0.1)
        self.app.setPalette(self.saved_palette)


def _scene_xy(win: _Window, title: str, x: float, y: float) -> tuple[float, float]:
    """Canvas coordinates (what analyticsDrawn holds) to window coordinates."""
    from PySide6.QtCore import QPointF

    canvas = win.find("chartCanvas_" + title)
    mapped = canvas.mapToScene(QPointF(x, y))
    return mapped.x(), mapped.y()


def test_ui_analytics_tab_adds_edits_and_removes_lines_with_real_input(tmp_path: Path) -> None:
    from PySide6.QtCore import Qt

    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    _chart(controller, "column")
    win = _Window(controller)
    try:
        assert win.find("visualTab_analytics").isEnabled()
        win.click("visualTab_analytics")
        assert win.find("analyticsSection") is not None
        assert win.find("analyticsNoLines") is not None
        win.click("analyticsAddLine")  # the first kind of the list: a constant line
        assert [line["kind"] for line in controller.analyticsPane()["lines"]] == ["constant"]
        win.type_into("analyticsValue_0", "14")
        assert controller._drill_visual("lines")["analyticsLines"][0]["value"] == 14
        win.click("analyticsKindCombo")  # opens the list; close it and use the keys
        win.key(Qt.Key.Key_Escape)
        win.key(Qt.Key.Key_Down)
        win.click("analyticsAddLine")
        assert [line["kind"] for line in controller.analyticsPane()["lines"]] == ["constant", "average"]
        totals = list(_plain_by_region().values())
        shown = {item["kind"]: item for item in win.drawn()}
        assert set(shown) == {"constant", "average"}
        # each drawn line sits at its own height: the constant 14 above the average 11.8, both horizontal and inside the plot
        assert shown["constant"]["y1"] == shown["constant"]["y2"] and shown["average"]["y1"] == shown["average"]["y2"]
        assert shown["constant"]["y1"] < shown["average"]["y1"]
        low, high = shown["average"]["plot"]["top"], shown["average"]["plot"]["top"] + shown["average"]["plot"]["height"]
        assert low <= shown["constant"]["y1"] <= high and low <= shown["average"]["y1"] <= high
        # the two heights are in the ratio of the values on the axis (a linear value axis from zero): 14 : 11.8
        base = high
        ratio = (base - shown["average"]["y1"]) / (base - shown["constant"]["y1"])
        assert ratio == pytest.approx((sum(totals) / len(totals)) / 14, rel=0.02)
        # pixels: the constant line is painted in its colour at that height
        sx, sy = _scene_xy(win, "lines", (shown["constant"]["x1"] + shown["constant"]["x2"]) / 2, shown["constant"]["y1"])
        assert win.pixel_near(sx, sy, "#E66C37")
        for palette in ("dark", "light"):
            win.shot("pane_two_lines", palette)
        apply_simulated_palette(_app(), "light")
        win.type_into("analyticsColor_0", "#CC0000")
        win.settle(0.4)
        assert controller._drill_visual("lines")["analyticsLines"][0]["color"] == "#CC0000"
        now = {item["kind"]: item for item in win.drawn()}["constant"]
        assert now["color"] == "#CC0000"
        sx, sy = _scene_xy(win, "lines", (now["x1"] + now["x2"]) / 2, now["y1"])
        assert win.pixel_near(sx, sy, "#CC0000")
        win.click("analyticsRemove_0")
        assert [line["kind"] for line in controller.analyticsPane()["lines"]] == ["average"]
        assert {item["kind"] for item in win.drawn()} == {"average"}
        win.click("analyticsRemove_0")
        assert win.find("analyticsNoLines") is not None and win.drawn() == []
    finally:
        win.close()
        apply_simulated_palette(_app(), "light")


def test_ui_a_visual_type_without_lines_shows_the_empty_text(tmp_path: Path) -> None:
    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    _chart(controller, "pie")
    win = _Window(controller)
    try:
        win.click("visualTab_analytics")
        text = win.find("analyticsEmptyText")
        assert text is not None and "no analytics lines" in text.property("text").lower()
        assert win.find("analyticsAddLine") is None
        for palette in ("dark", "light"):
            win.shot("pane_no_lines_for_pie", palette)
    finally:
        win.close()
        apply_simulated_palette(_app(), "light")


# ---- Part B: trend line (line, scatter), median and percentile, data labels, follows slicers ----
SCATTER_ROWS = [("I0", 1, 2), ("I1", 2, 3.5), ("I2", 3, 3), ("I3", 4, 6), ("I4", 5, 5.5), ("I5", 6, 8), ("I6", 7, 6.5)]


def _scatter_controller(tmp_path: Path) -> StudioController:
    source = tmp_path / "pts.csv"
    source.write_text("Item,Price,Qty\n" + "".join(f"{a},{b},{c}\n" for a, b, c in SCATTER_ROWS), encoding="utf-8")
    controller = StudioController(_app(), QSettings(str(tmp_path / "u2.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    controller.add_visual("scatter", "lines", 40, 40, 520, 340)
    controller.add_field_to_well("X-axis", "Price")
    controller.add_field_to_well("Y-axis", "Qty")
    controller.add_field_to_well("Details", "Item")
    controller.selectVisual("lines")
    return controller


def _regression(xs: list[float], ys: list[float]) -> tuple[float, float]:
    fit = statistics.linear_regression(xs, ys)  # the standard library, not the code under test
    return fit.slope, fit.intercept


def test_b_trend_line_on_a_line_chart_is_the_least_squares_line_over_the_plotted_points(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller, "line", "Date")  # months in date order
    controller.addAnalyticsLine("trend")
    per_month: dict[str, float] = defaultdict(float)
    for when, _region, sales in ROWS:
        per_month[when[:7]] += sales
    labels = [row["label"] for row in controller.visualSeries("lines")]
    assert len(labels) == len(per_month)
    ys = [row["value"] for row in controller.visualSeries("lines")]
    assert sorted(ys) == sorted(per_month.values())
    slope, intercept = _regression(list(range(len(ys))), ys)
    trend = _lines(controller)["trend"]
    assert trend["ok"] and trend["x0"] == 0 and trend["x1"] == len(ys) - 1
    assert trend["slope"] == pytest.approx(slope) and trend["intercept"] == pytest.approx(intercept)
    assert trend["y0"] == pytest.approx(intercept) and trend["y1"] == pytest.approx(slope * (len(ys) - 1) + intercept)


def test_b_trend_line_on_a_scatter_uses_the_x_and_y_values(tmp_path: Path) -> None:
    controller = _scatter_controller(tmp_path)
    assert [item["kind"] for item in controller.analyticsPane()["kinds"]] == ["trend"]
    controller.addAnalyticsLine("trend")
    slope, intercept = _regression([r[1] for r in SCATTER_ROWS], [r[2] for r in SCATTER_ROWS])
    trend = _lines(controller)["trend"]
    assert (trend["x0"], trend["x1"]) == (1, 7)
    assert trend["slope"] == pytest.approx(slope) and trend["intercept"] == pytest.approx(intercept)
    assert trend["y0"] == pytest.approx(slope * 1 + intercept) and trend["y1"] == pytest.approx(slope * 7 + intercept)


def test_b_trend_needs_two_points_and_other_types_do_not_offer_it(tmp_path: Path) -> None:
    controller = _controller(tmp_path, rows=[("2024-01-10", "North", 10)])
    _chart(controller, "line", "Region")
    controller.addAnalyticsLine("trend")
    pane = controller.analyticsPane()
    assert pane["lines"][0]["ok"] is False and "at least two points" in pane["lines"][0]["message"]
    controller._drill_visual("lines")["type"] = "pie"  # a trend line is saved on a line chart; a pie chart does not draw it (UX7.4: column and bar do now)
    assert controller.visualAnalyticsLines("lines") == []
    controller.addAnalyticsLine("trend")
    assert "cannot draw" in controller.statusMessage


def test_b_median_and_percentile(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller, "column")
    controller.addAnalyticsLine("median")
    controller.addAnalyticsLine("percentile")
    controller.setAnalyticsLineProperty(1, "value", 90)
    totals = list(_plain_by_region().values())
    got = _lines(controller)
    assert got["median"]["value"] == statistics.median(totals)
    assert got["percentile"]["value"] == pytest.approx(_plain_percentile(totals, 90))
    assert got["percentile"]["name"] == "Percentile line (90%)"
    controller.setAnalyticsLineProperty(1, "value", 0)
    assert _lines(controller)["percentile"]["value"] == min(totals)
    controller.setAnalyticsLineProperty(1, "value", 100)
    assert _lines(controller)["percentile"]["value"] == max(totals)
    controller.setAnalyticsLineProperty(1, "value", 101)  # refused
    assert controller._drill_visual("lines")["analyticsLines"][1]["value"] == 100


def test_b_lines_follow_a_slicer_on_a_line_chart(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _chart(controller, "line", "Date")
    controller.add_visual("slicer", "Pick", 700, 40, 260, 300)
    controller.add_field_to_well("Fields", "Region")
    controller.selectVisual("lines")
    controller.addAnalyticsLine("trend")
    controller.addAnalyticsLine("median")
    controller.toggle_cross_filter("Pick", "North")
    controller.toggle_cross_filter("Pick", "East")
    kept: dict[str, float] = defaultdict(float)
    for when, region, sales in ROWS:
        if region in {"North", "East"}:
            kept[when[:7]] += sales
    ys = [row["value"] for row in controller.visualSeries("lines")]
    assert sorted(ys) == sorted(kept.values())
    slope, intercept = _regression(list(range(len(ys))), ys)
    got = _lines(controller)
    assert got["trend"]["slope"] == pytest.approx(slope) and got["trend"]["intercept"] == pytest.approx(intercept)
    assert got["median"]["value"] == statistics.median(kept.values())


def test_ui_b_trend_median_and_data_labels_on_a_line_chart(tmp_path: Path) -> None:
    from PySide6.QtCore import Qt

    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _controller(tmp_path)
    _chart(controller, "line", "Date")
    win = _Window(controller)
    try:
        win.click("visualTab_analytics")
        assert [k["kind"] for k in controller.analyticsPane()["kinds"]] == ["constant", "average", "min", "max", "median", "percentile", "trend"]
        win.click("analyticsKindCombo")  # focus the list, close its popup, then use the keys
        win.key(Qt.Key.Key_Escape)
        for _ in range(6):
            win.key(Qt.Key.Key_Down)  # the Trend line is the last kind of a line chart
        win.click("analyticsAddLine")
        assert [line["kind"] for line in controller.analyticsPane()["lines"]] == ["trend"]
        win.type_into("analyticsColor_0", "#CC0000")
        win.click("analyticsLabel_0")
        assert controller._drill_visual("lines")["analyticsLines"][0]["label"] is True
        seg = win.drawn()[0]
        assert seg["kind"] == "trend" and seg["showLabel"] is True and seg["labelText"].startswith("Trend line: ")
        plotted = [r["value"] for r in controller.visualSeries("lines")]
        slope, _intercept = _regression(list(range(len(plotted))), plotted)
        # the drawn trend slopes the way the data does: y (pixels) falls as the value rises
        assert (seg["y2"] < seg["y1"]) == (slope > 0)
        mx, my = _scene_xy(win, "lines", (seg["x1"] + seg["x2"]) / 2, (seg["y1"] + seg["y2"]) / 2)
        assert win.pixel_near(mx, my, "#CC0000")
        # a median line next to it
        win.click("analyticsKindCombo")
        win.key(Qt.Key.Key_Escape)
        for _ in range(2):
            win.key(Qt.Key.Key_Up)  # from Trend line back to Median line
        win.click("analyticsAddLine")
        kinds = [line["kind"] for line in controller.analyticsPane()["lines"]]
        assert kinds == ["trend", "median"]
        for palette in ("dark", "light"):
            win.shot("line_trend_and_second_line", palette)
    finally:
        win.close()
        apply_simulated_palette(_app(), "light")


def test_ui_b_trend_line_on_a_scatter(tmp_path: Path) -> None:
    from PySide6.QtCore import Qt

    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _scatter_controller(tmp_path)
    win = _Window(controller)
    try:
        win.click("visualTab_analytics")
        win.click("analyticsAddLine")  # a scatter offers only the trend line
        win.type_into("analyticsColor_0", "#CC0000")
        seg = win.drawn()[0]
        slope, _ = _regression([r[1] for r in SCATTER_ROWS], [r[2] for r in SCATTER_ROWS])
        assert seg["kind"] == "trend" and seg["x2"] > seg["x1"] and (seg["y2"] < seg["y1"]) == (slope > 0)
        mx, my = _scene_xy(win, "lines", (seg["x1"] + seg["x2"]) / 2, (seg["y1"] + seg["y2"]) / 2)
        assert win.pixel_near(mx, my, "#CC0000")
        for palette in ("dark", "light"):
            win.shot("scatter_trend", palette)
    finally:
        win.close()
        apply_simulated_palette(_app(), "light")


def _card_call(card, name: str, *args):
    from PySide6.QtCore import QMetaObject, Q_ARG, Q_RETURN_ARG, Qt

    result = QMetaObject.invokeMethod(card, name, Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"), *[Q_ARG("QVariant", a) for a in args])
    return result.toVariant() if hasattr(result, "toVariant") else result


def test_ui_b_scatter_trend_line_passes_through_the_fitted_values_of_the_painted_points(tmp_path: Path) -> None:
    """MUST 1 (UX6.7 r2): the line is placed with the canvas size the points are painted with. Expected figures: statistics.linear_regression
    on the rows (slope 25/28, intercept 1.357: the line passes through (4, 4.93) and starts at (1, 2.25)); pixel positions from the painted
    markers' own affine map (two painted points give data-to-pixel), never from the line under test."""
    from analytics_studio.drive.palettes import apply_simulated_palette

    controller = _scatter_controller(tmp_path)
    win = _Window(controller)
    try:
        win.click("visualTab_analytics")
        win.click("analyticsAddLine")
        win.type_into("analyticsColor_0", "#CC0000")
        xs = [float(r[1]) for r in SCATTER_ROWS]
        ys = [float(r[2]) for r in SCATTER_ROWS]
        slope, intercept = _regression(xs, ys)
        assert slope == pytest.approx(25 / 28) and intercept == pytest.approx(1.357, abs=1e-3)
        seg = win.drawn()[0]
        card = win.card()
        canvas = win.find("chartCanvas_lines")
        layout = _card_call(card, "scatterLayout", [dict(x) for x in card.property("scatterPoints")], canvas.width(), canvas.height())
        painted = {round(float(p["valueX"]), 9): (float(p["x"]), float(p["y"]), float(p["valueY"])) for p in layout["points"]}
        assert len(painted) == len(SCATTER_ROWS)
        # data-to-pixel from the painted markers: two points fix the affine maps in x and in y
        (xa, (pxa, pya, ya)), (xb, (pxb, pyb, yb)) = sorted(painted.items())[0], sorted(painted.items())[-1]
        px_of_x = lambda x: pxa + (pxb - pxa) * (x - xa) / (xb - xa)
        py_of_y = lambda y: pya + (pyb - pya) * (y - ya) / (yb - ya)
        # the drawn segment ends are the fitted values at the first and last x, at the painted marker positions
        assert seg["x1"] == pytest.approx(px_of_x(1.0), abs=0.5) and seg["x2"] == pytest.approx(px_of_x(7.0), abs=0.5)
        assert seg["y1"] == pytest.approx(py_of_y(slope * 1 + intercept), abs=0.5) and seg["y2"] == pytest.approx(py_of_y(slope * 7 + intercept), abs=0.5)
        # at every painted marker's x the drawn line is at the fitted value, so it runs through (4, 4.93)
        for x, (px, _py, _y) in painted.items():
            along = seg["y1"] + (seg["y2"] - seg["y1"]) * (px - seg["x1"]) / (seg["x2"] - seg["x1"])
            assert along == pytest.approx(py_of_y(slope * x + intercept), abs=0.5), x
        assert slope * 4 + intercept == pytest.approx(4.93, abs=0.01)
        # and the pixels really carry the line colour there (the picture, not only the list)
        for x in (2.0, 4.0, 6.0):
            mx, my = _scene_xy(win, "lines", px_of_x(x), py_of_y(slope * x + intercept))
            assert win.pixel_near(mx, my, "#CC0000"), x
    finally:
        win.close()
        apply_simulated_palette(_app(), "light")


def test_ui_a_value_lines_sit_at_the_painted_bar_heights(tmp_path: Path) -> None:
    """MUST 1 (UX6.7 r2): a column chart's Average and Constant lines sit at the pixel height of that value on the painted axis. Expected
    values: plain Python on the rows; the pixel map comes from the painted bars (two bars of known value give pixels per unit)."""
    from PySide6.QtGui import QColor

    from analytics_studio.drive.palettes import apply_simulated_palette

    rows = [("2024-01-10", "North", 50), ("2024-02-05", "South", 150), ("2024-03-03", "East", 300), ("2024-04-14", "West", 800), ("2024-05-09", "Central", 900)]
    controller = _controller(tmp_path, rows)
    controller.add_visual("column", "lines", 40, 40, 380, 340)  # narrow enough to be fully inside the offscreen window, so the grab holds every bar
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.selectVisual("lines")
    controller.addAnalyticsLine("average")
    controller.addAnalyticsLine("constant")
    controller.setAnalyticsLineProperty(1, "value", 500)
    win = _Window(controller)
    try:
        mean = sum(r[2] for r in rows) / len(rows)
        got = {d["kind"]: d for d in win.drawn()}
        assert got["average"]["labelText"].startswith("Average line: ") and mean == 440
        win.settle(0.6)
        canvas = win.find("chartCanvas_lines")
        image = win.window.grabWindow()
        ratio = image.devicePixelRatio()

        def bar_top(canvas_x: float) -> float | None:
            """Canvas row of the top of the painted bar at that canvas x: the first row from the top that starts a solid run of series
            blue (a 2 px line crossing the bar is not a run). The canvas is scaled in the window, so every point goes through mapToScene."""
            want = QColor("#0078D4")

            def blue(y: float) -> bool:
                sx, sy = _scene_xy(win, "lines", canvas_x, y)
                color = image.pixelColor(int(sx * ratio), int(sy * ratio))
                return abs(color.red() - want.red()) + abs(color.green() - want.green()) + abs(color.blue() - want.blue()) < 12

            for y in range(int(canvas.height()) - 8):
                if all(blue(y + k * 0.5) for k in range(6)):
                    return float(y)
            return None

        plot = got["average"]["plot"]
        slot = plot["width"] / len(rows)
        tops = {}
        values = {row["label"]: row["value"] for row in controller.visualSeries("lines")}
        order = sorted(values, key=lambda label: -values[label])  # the chart paints its bars from the largest to the smallest
        for index, label in enumerate(order):
            tops[label] = (bar_top(plot["left"] + slot * (index + 0.5)), values[label])
        assert all(top is not None for top, _v in tops.values()), (tops, plot, ratio, canvas.width(), canvas.height(), got["average"]["color"])
        lo = min(tops.values(), key=lambda t: t[1])
        hi = max(tops.values(), key=lambda t: t[1])
        assert hi[1] > lo[1] and [tops[label][0] for label in order] == sorted(top for top, _v in tops.values())  # painted tallest first, as assumed
        px_per_unit = (lo[0] - hi[0]) / (hi[1] - lo[1])  # pixels per unit from two painted bars
        for kind, want_value in (("average", mean), ("constant", 500.0)):
            expected_y = hi[0] + (hi[1] - want_value) * px_per_unit
            assert got[kind]["y1"] == pytest.approx(expected_y, abs=2.0), kind  # bar tops are read to the nearest pixel
    finally:
        win.close()
        apply_simulated_palette(_app(), "light")


# ---- Part C: old projects, empty states ----
def test_c_a_project_saved_before_the_lines_opens_with_the_same_values(tmp_path: Path) -> None:
    """tests/fixtures/ux67_old_project.npa was written by fix37 code (before UX6.7, synthetic, 10 rows): a column, a line and a bar
    chart. It opens with no analyticsLines key and the series fix37 gave (ux67_old_expected_fix37.json); lines can then be
    added to each, and removing them again writes the visual back without the key."""
    import json
    import shutil

    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("ux67_old_project.npa", "ux67_old_source.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    expected = json.loads((fixtures / "ux67_old_expected_fix37.json").read_text(encoding="utf-8"))
    controller = StudioController(_app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux67_old_project.npa"), controller.statusMessage
    for title in ("By region", "By month", "Bar by region"):
        assert "analyticsLines" not in controller._drill_visual(title)
        assert controller.visualAnalyticsLines(title) == []
        assert [{"label": r["label"], "value": r["value"]} for r in controller.visualSeries(title)] == expected[title], title
        controller.selectVisual(title)
        controller.addAnalyticsLine("max")
        want = max(row["value"] for row in expected[title])
        assert controller.visualAnalyticsLines(title)[0]["value"] == want
        controller.removeAnalyticsLine(0)
        assert "analyticsLines" not in controller._drill_visual(title)
        assert [{"label": r["label"], "value": r["value"]} for r in controller.visualSeries(title)] == expected[title], title


def test_c_the_pane_says_what_is_missing(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    assert controller.analyticsPane()["hasVisual"] is False and "Select a visual" in controller.analyticsPane()["emptyText"]
    for v_type in ("pie", "donut", "funnel", "treemap", "waterfall", "kpi", "gauge", "map", "stackedColumn", "area"):
        controller.add_visual(v_type, f"v_{v_type}", 40, 40, 300, 200)
        controller.selectVisual(f"v_{v_type}")
        pane = controller.analyticsPane()
        assert pane["supported"] is False and pane["kinds"] == [] and "no analytics lines" in pane["emptyText"].lower(), v_type
        controller.addAnalyticsLine("average")
        assert "analyticsLines" not in controller._drill_visual(f"v_{v_type}"), v_type
    # a saved line the type cannot draw (a hand-edited project) is kept, listed as not drawn, and nothing is drawn
    _chart(controller, "column", title="hand")
    controller.addAnalyticsLine("average")
    controller._drill_visual("hand")["type"] = "pie"
    assert controller.visualAnalyticsLines("hand") == []
    assert controller.analyticsPane()["supported"] is False
