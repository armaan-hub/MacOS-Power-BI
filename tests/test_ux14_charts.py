"""UX14.2: charts on the canvas (OI-247, OI-248, OI-249, OI-005, OI-010, OI-029, OI-028, OI-110, CH-018, OI-086).

The REAL app offscreen with real mouse input; expected numbers are plain Python on the synthetic rows. PNGs (dark and
light) go to UX14_2_PNG_DIR (default: a temp folder), never into the repo. Old-project fixture:
tests/fixtures/ux142_charts_project.npa was written by the fix37 code. Power BI behaviour is not measured here.
"""

from __future__ import annotations

import os
import random
import shutil
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import test_ux8_tooltip_pages as ux85  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from analytics_studio.conditional_format import contrast_ratio  # noqa: E402  (the UX7.5 contrast helper)
from analytics_studio.drive.palettes import apply_simulated_palette  # noqa: E402

PNG_DIR = Path(os.environ.get("UX14_2_PNG_DIR") or Path(tempfile.gettempdir()) / "ux14_2_png")
FIXTURES = ROOT / "tests" / "fixtures"
ROWS = ux85.ROWS  # (Region, Product, Units, Sales)
TOTAL_SALES = sum(r[3] for r in ROWS)
TOTAL_UNITS = sum(r[2] for r in ROWS)


def _by_region(index):
    out = defaultdict(int)
    for row in ROWS:
        out[row[0]] += row[index]
    return dict(out)


def _from_csv(tmp_path, header, rows, name="d"):
    source = tmp_path / f"{name}.csv"
    source.write_text(header + "\n" + "".join(",".join(str(v) for v in r) + "\n" for r in rows), encoding="utf-8")
    controller = ux85.StudioController(ux85.ux6._app(), QSettings(str(tmp_path / f"{name}.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, ux85.parse_file(source))
    return controller


def _add(controller, kind, title, x, y, w, h, *fields):
    controller.add_visual(kind, title, x, y, w, h)
    for well, field in fields:
        controller.add_field_to_well(well, field)


class _Win(ux85._Win):
    def close(self) -> None:
        self.app.setPalette(self.app.style().standardPalette())
        apply_simulated_palette(self.app, "light")
        super().close()

    def shots(self, name: str) -> None:
        """The window in the dark and in the light palette."""
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        for palette in ("dark", "light"):
            self.app.setPalette(self.app.style().standardPalette())
            apply_simulated_palette(self.app, palette)
            self.settle(0.4)
            assert self.window.grabWindow().save(str(PNG_DIR / f"{name}_{palette}.png"))

    def canvas(self, title: str):
        item = self.find("chartCanvas_" + title)
        assert item is not None, title
        return item

    def card(self, title: str):
        item = self.canvas(title)
        while item.property("legendEntries") is None:
            item = item.parentItem()
        return item

    def tap(self, item, x: float, y: float, wait: float = 1.0) -> None:
        scene = item.mapToScene(QPointF(x, y))
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(round(scene.x()), round(scene.y())))
        self.settle(wait)

    def menu(self, title: str, entry: str, wait: float = 1.0) -> None:
        """The header menu of the visual `title`: one item."""
        self.controller.selectVisual("")
        self.controller.selectVisual(title)
        QTest.mouseMove(self.window, QPoint(5, 890), delay=20)  # a hovered visual would take the header
        self.settle(0.4)
        self.click("visualHeader_more")
        item = next(i for i in self.popup_items("visualHeader_menu") if i.objectName() == entry)
        assert item.property("enabled"), f"{entry} is greyed for {title}"
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, self.point(item))
        self.settle(wait)

    def table_cells(self) -> list[list[str]]:
        rows = self.find("visualHeader_tableRows")
        assert rows is not None, "Show as table did not open"
        return [[str(i.property("text")) for i in ux85._items(row) if i.isVisible() and i.property("truncated") is not None]
                for row in ux85._items(rows) if row.property("rowData") is not None]


def _prop(item, name):
    value = item.property(name)
    return value.toVariant() if hasattr(value, "toVariant") else value


def _marks(win) -> list[str]:
    found: list[str] = []
    for item in ux85._items(win.window.contentItem()):
        if item.isVisible() and item.property("lastPickMarks") is not None:
            found += _prop(item, "lastPickMarks")
    return found


def _value(controller, title: str) -> str:
    return str(controller.visualCardData(title)["value"])


# OI-247: a click on a Small multiples panel's bar
def test_a_click_on_a_panel_bar_picks_it_and_a_second_click_clears(tmp_path):
    for name in ("ux142_charts_project.npa", "ux142_charts_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    controller = ux85.StudioController(ux85.ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux142_charts_project.npa"), controller.statusMessage
    win = _Win(controller)
    try:
        win.settle(1.5)
        assert _value(controller, "k") == str(TOTAL_SALES)

        def click_bar() -> str:
            panel = win.canvas("sm::B")
            bar = _prop(panel, "barRects")[0]
            win.tap(panel, bar["x"] + bar["w"] / 2, bar["y"] + bar["h"] / 2)
            return bar["label"]

        label = click_bar()
        assert controller.selectedCrossFiltersForVisual("sm") == [label], controller.statusMessage
        assert _value(controller, "k") == str(_by_region(3)[label])
        assert set(_marks(win)) == {label}
        win.shots("oi247_panel_pick")
        click_bar()
        assert controller.selectedCrossFiltersForVisual("sm") == []
        assert _value(controller, "k") == str(TOTAL_SALES)
        assert not _marks(win)
    finally:
        win.close()


# OI-248: two measures, no axis
@pytest.mark.parametrize("vtype", ["funnel", "treemap"])
def test_two_measures_without_an_axis_have_a_legend_and_a_pick_filters_nothing(tmp_path, vtype):
    controller = ux85._controller(tmp_path)
    assert controller.create_measure("Total Sales", "SUM(sales[Sales])"), controller.statusMessage
    assert controller.create_measure("Total Units", "SUM(sales[Units])"), controller.statusMessage
    names = ["Total Sales", "Total Units"]
    _add(controller, vtype, "v", 40, 40, 560, 380, *[("Y-axis", f"__dax_measure__:{n}") for n in names])
    _add(controller, "card", "k", 640, 40, 250, 150, ("Fields", "Sales"))
    win = _Win(controller)
    try:
        win.settle(1.5)
        assert {p["label"]: p["value"] for p in controller.visualSeries("v")} == {"Total Sales": TOTAL_SALES, "Total Units": TOTAL_UNITS}
        card = win.card("v")
        entries = _prop(card, "legendEntries")
        assert [e["text"] for e in entries] == names, entries
        win.shots(f"oi248_{vtype}")
        canvas = win.canvas("v")
        # the funnel's first tier is at the top; the treemap's larger tile (Total Sales) is on the left
        spot = (canvas.width() * 0.5, canvas.height() * 0.28) if vtype == "funnel" else (canvas.width() * 0.3, canvas.height() * 0.6)
        win.tap(canvas, *spot)
        assert controller.selectedCrossFiltersForVisual("v") == ["Total Sales"], controller.statusMessage
        assert set(_marks(win)) == {"Total Sales"}
        assert _value(controller, "k") == str(TOTAL_SALES)
        assert not controller.filterActive, "the Filters pane shows a filter on a measure name"
        win.shots(f"oi248_{vtype}_picked")
        win.tap(canvas, *spot)
        assert controller.selectedCrossFiltersForVisual("v") == [] and not _marks(win)
    finally:
        win.close()


# OI-249: a missing legend and category combination is an empty cell, a real 0 stays 0
MISSING = [("North", "A", 10), ("North", "B", 0), ("South", "A", 5)]  # South has no B row; North B is a real 0


@pytest.mark.parametrize("vtype", ["column", "stackedColumn"])
@pytest.mark.parametrize("measure", [False, True])
def test_a_missing_combination_is_an_empty_cell(tmp_path, vtype, measure):
    controller = _from_csv(tmp_path, "Region,Product,Sales", MISSING, "gaps")
    if measure:
        assert controller.create_measure("Total", "SUM(gaps[Sales])"), controller.statusMessage
    _add(controller, vtype, "v", 40, 40, 600, 420, ("X-axis", "Region"),
         ("Y-axis", "__dax_measure__:Total" if measure else "Sales"), ("Legend", "Product"))
    assert controller.export_visual_data_path("v", tmp_path / "out.csv"), controller.statusMessage
    lines = [line.split(",") for line in (tmp_path / "out.csv").read_text(encoding="utf-8-sig").splitlines()]
    cells = {line[0]: dict(zip(lines[0][1:], line[1:])) for line in lines[1:]}
    assert cells == {"North": {"A": "10", "B": "0"}, "South": {"A": "5", "B": ""}}, lines
    win = _Win(controller)
    try:
        win.settle(1.2)
        win.menu("v", "visualHeader_showAsTable")
        shown = {row[0]: row[1:] for row in win.table_cells()}
        assert shown == {"North": ["10", "0"], "South": ["5", ""]}, shown
        win.shots(f"oi249_{vtype}{'_measure' if measure else ''}")
    finally:
        win.close()


# OI-005: Show as table for every chart named, and the mode ends with the page
PLACES = [("Alpha", 25.0, 55.0, 10), ("Beta", 24.0, 54.0, 7)]


def test_show_as_table_works_for_map_scatter_gauge_kpi_and_two_lines(tmp_path):
    controller = ux85._controller(tmp_path)
    _add(controller, "scatter", "scatter", 20, 20, 400, 300, ("Details", "Region"), ("X-axis", "Units"), ("Y-axis", "Sales"))
    _add(controller, "gauge", "gauge", 440, 20, 400, 300, ("Value", "Sales"), ("Target", "Units"))
    _add(controller, "kpi", "kpi", 860, 20, 400, 300, ("Indicator", "Sales"), ("Trend axis", "Region"), ("Target goals", "Units"))
    _add(controller, "line", "line", 20, 340, 400, 300, ("X-axis", "Region"), ("Y-axis", "Sales"), ("Y-axis", "Units"))
    sales, units = _by_region(3), _by_region(2)
    want = {
        "scatter": sorted([r, str(units[r]), str(sales[r])] for r in sales),
        "gauge": [[str(TOTAL_SALES), str(TOTAL_UNITS)]],
        "kpi": sorted([r, str(sales[r]), str(units[r])] for r in sales),
        "line": sorted([r, str(sales[r]), str(units[r])] for r in sales),
    }
    win = _Win(controller)
    try:
        win.settle(1.5)
        for title, expected in want.items():
            win.menu(title, "visualHeader_showAsTable")
            assert sorted(win.table_cells()) == expected, title
            win.shots(f"oi005_table_{title}")
            win.window.setProperty("headerMode", "")
            win.settle(0.3)
        assert controller.export_visual_data_path("gauge", tmp_path / "g.csv"), controller.statusMessage
        assert (tmp_path / "g.csv").read_text(encoding="utf-8-sig").splitlines()[1] == f"{TOTAL_SALES},{TOTAL_UNITS}"
    finally:
        win.close()


def test_show_as_table_works_for_a_map(tmp_path):
    controller = _from_csv(tmp_path, "City,Lat,Long,Size", PLACES, "m")
    _add(controller, "map", "map", 40, 40, 500, 340, ("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Size"))
    win = _Win(controller)
    try:
        win.settle(1.5)
        win.menu("map", "visualHeader_showAsTable")
        assert sorted(win.table_cells()) == [["Alpha", "10"], ["Beta", "7"]]
        win.shots("oi005_table_map")
    finally:
        win.close()


@pytest.mark.parametrize("entry", ["visualHeader_showAsTable", "focus"])
def test_focus_and_table_mode_do_not_come_back_with_the_page(tmp_path, entry):
    controller = ux85._controller(tmp_path)
    _add(controller, "column", "v", 40, 40, 500, 340, ("X-axis", "Region"), ("Y-axis", "Sales"))
    win = _Win(controller)
    try:
        win.settle(1.0)
        if entry == "focus":
            controller.selectVisual("v")
            win.settle(0.4)
            win.click("visualHeader_focus")
        else:
            win.menu("v", entry)
        assert win.window.property("activeHeaderMode") != ""
        controller.add_page()
        win.settle(0.6)
        assert win.window.property("activeHeaderMode") == ""
        controller.setActivePage(0)
        win.settle(0.8)
        assert win.window.property("activeHeaderMode") == ""
    finally:
        win.close()


def test_one_sort_click_in_the_header_menu_is_one_undo_step(tmp_path):
    controller = ux85._controller(tmp_path)
    _add(controller, "column", "v", 40, 40, 500, 340, ("X-axis", "Region"), ("Y-axis", "Sales"))
    win = _Win(controller)
    try:
        win.settle(1.0)
        before = len(controller._history.undo_steps)
        order = [p["label"] for p in controller.visualSeries("v")]
        win.menu("v", "visualHeader_sortAsc")
        ascending = sorted(_by_region(3), key=_by_region(3).get)
        assert [p["label"] for p in controller.visualSeries("v")] == ascending
        assert len(controller._history.undo_steps) == before + 1
        assert controller.undo()
        win.settle(0.6)
        assert [p["label"] for p in controller.visualSeries("v")] == order
    finally:
        win.close()


# OI-010: the gauge's Target text, and area markers on a crowded axis
def test_the_gauge_target_text_stays_inside_the_card(tmp_path):
    controller = ux85._controller(tmp_path)
    controller.add_blank_visual("gauge")
    title = controller._active_page()["visuals"][-1]["title"]
    controller.selectVisual(title)
    controller.add_field_to_well("Value", "Sales")
    controller.add_field_to_well("Target", "Units")
    controller.selectVisual("")
    win = _Win(controller)
    try:
        win.settle(1.5)
        canvas = win.canvas(title)
        image = win.window.grabWindow()
        ratio = image.devicePixelRatio()

        def inked(above: float, below: float) -> int:
            """Dark pixels in the middle of the canvas between `above` and `below` (canvas units up from the bottom edge;
            the page is zoomed, so the corners are mapped to the window)."""
            top = canvas.mapToScene(QPointF(canvas.width() * 0.3, canvas.height() - above))
            end = canvas.mapToScene(QPointF(canvas.width() * 0.7, canvas.height() - below))
            return sum(image.pixelColor(x, y).lightness() < 190
                       for y in range(int(top.y() * ratio), int(end.y() * ratio))
                       for x in range(int(top.x() * ratio), int(end.x() * ratio)))

        win.shots("oi010_gauge")
        assert inked(16, 3) > 20, "no Target text above the bottom edge"
        assert inked(3, 0) == 0, "the Target text runs into the bottom edge"
    finally:
        win.close()


@pytest.mark.parametrize("categories", [600, 5])
def test_area_markers_follow_the_line_chart_rule(tmp_path, categories):
    controller = _from_csv(tmp_path, "Name,Sales", [(f"n{i:03d}", i % 17 + 1) for i in range(categories)], "a")
    _add(controller, "area", "area", 40, 40, 500, 340, ("X-axis", "Name"), ("Y-axis", "Sales"))
    _add(controller, "line", "line", 600, 40, 500, 340, ("X-axis", "Name"), ("Y-axis", "Sales"))
    win = _Win(controller)
    try:
        win.settle(2.0)
        area, line = (int(win.card(t).property("lastLineMarkerCount")) for t in ("area", "line"))
        assert (area, line) == ((0, 0) if categories == 600 else (5, 5))
        if categories == 600:
            assert int(win.card("area").property("lastMarkCount")) < 600
        win.shots(f"oi010_area_{categories}")
    finally:
        win.close()


# OI-029: the Average line over blue bars
def test_a_new_average_line_reads_against_the_bars_and_the_background(tmp_path):
    controller = ux85._controller(tmp_path)
    _add(controller, "column", "v", 40, 40, 560, 380, ("X-axis", "Region"), ("Y-axis", "Sales"))
    controller.selectVisual("v")
    controller.addAnalyticsLine("average")
    line = controller._active_page()["visuals"][0]["analyticsLines"][0]
    assert line["style"] == "dashed"
    bar, background = "#0078D4", "#FFFFFF"
    assert contrast_ratio(line["color"], bar) >= 3, contrast_ratio(line["color"], bar)
    assert contrast_ratio(line["color"], background) >= 3
    win = _Win(controller)
    try:
        win.settle(1.5)
        assert str(win.card("v").property("seriesColor").name()).upper() == bar  # the colours measured are the drawn ones
        win.shots("oi029_average")
    finally:
        win.close()


# OI-028: the drill buttons' tooltip, and a saved drill path that matches no member
def _dated(tmp_path):
    rows = [(f"2024-{m:02d}-05", m) for m in (1, 2, 3)] + [("2025-01-05", 9)]
    controller = _from_csv(tmp_path, "OrderDate,Sales", rows, "t")
    _add(controller, "column", "v", 40, 40, 560, 380, ("X-axis", "OrderDate"), ("Y-axis", "Sales"))
    return controller


def test_the_drill_tooltip_looks_like_the_chart_tooltip(tmp_path):
    controller = _dated(tmp_path)
    win = _Win(controller)
    try:
        win.settle(1.2)
        controller.selectVisual("v")
        win.settle(0.5)
        button = win.find("visualHeader_drillNext")
        assert button is not None
        win.hover(win.point(button), 1.2)
        tip = win.window.findChild(ux85_qobject(), "drillTip_visualHeader_drillNext")
        assert tip is not None and tip.property("visible"), "the drill button has no tooltip of its own"
        background = tip.property("background")
        assert background.property("color").name() == "#ffffff"
        assert float(tip.property("height")) <= 30, tip.property("height")
        win.shots("oi028_drill_tooltip")
    finally:
        win.close()


def ux85_qobject():
    from PySide6.QtCore import QObject

    return QObject


def test_a_saved_drill_path_that_matches_nothing_says_so(tmp_path):
    controller = _dated(tmp_path)
    visual = controller._active_page()["visuals"][0]
    visual.update(drillLevel=1, drillPath=["1999"])
    controller._report_filter_context_cache.clear()
    assert controller.visualSeries("v") == []
    assert controller.visualNotice("v") == "The saved drill position matches no data. Use Drill up."
    visual.update(drillPath=["2024"])
    controller._report_filter_context_cache.clear()
    assert controller.visualSeries("v") and controller.visualNotice("v") == ""


# OI-110: a tooltip page
def test_a_slicer_on_a_tooltip_page_says_why_it_is_not_drawn(tmp_path):
    controller = ux85._controller(tmp_path)
    ux85._build_report(controller)
    controller.setActivePage(1)
    _add(controller, "slicer", "tip slicer", 20, 140, 200, 90, ("Fields", "Region"))
    controller.setActivePage(0)
    content = controller.tooltipPageContent("by region", "North")
    entry = next(v for v in content["visuals"] if v["title"] == "tip slicer")
    assert entry["note"] == "A slicer is not drawn in a tooltip."
    win = _Win(controller)
    try:
        win.settle(1.2)
        win.hover(win.column_point("chartCanvas_by region", 2, 5), 1.5)
        note = next((i for i in win.popup_items("tooltipPopup") if i.objectName() == "tooltipNote_tip slicer"), None)
        assert note is not None and note.isVisible()
        win.shots("oi110_slicer_note")
    finally:
        win.close()


def test_a_visual_moved_or_added_past_a_tooltip_page_stays_inside_it(tmp_path):
    controller = ux85._controller(tmp_path)
    controller.add_page()
    controller.setActivePage(1)
    controller.setPageTooltip(True)  # 320 x 240
    visuals = lambda: controller._active_page()["visuals"]
    inside = lambda v: v["x"] >= 0 and v["y"] >= 0 and v["x"] + v["width"] <= 320 and v["y"] + v["height"] <= 240
    controller.add_visual("card", "a", 900, 600, 200, 120)
    assert inside(visuals()[0]), visuals()[0]
    controller.move_visual(visuals()[0]["id"], 700, 500)
    assert (visuals()[0]["x"], visuals()[0]["y"]) == (120, 120)
    controller.resize_visual(visuals()[0]["id"], 900, 900)
    assert inside(visuals()[0]), visuals()[0]
    controller.add_blank_visual("column")
    assert inside(visuals()[-1]), visuals()[-1]
    controller.setActivePage(0)  # a normal page keeps its 1280 x 720
    controller.add_visual("card", "n", 900, 500, 200, 120)
    assert (controller._active_page()["visuals"][-1]["x"], controller._active_page()["visuals"][-1]["y"]) == (900, 500)


# CH-018: a scatter with no pick has one ring per marker
def test_a_scatter_without_a_pick_draws_no_highlight_ring(tmp_path):
    rnd = random.Random(1)
    rows = [(f"n{i}", f"G{i % 3}", rnd.randint(1, 1000), rnd.randint(1, 1000)) for i in range(239)]
    controller = _from_csv(tmp_path, "Name,Group,X,Y", rows, "s")
    _add(controller, "scatter", "v", 20, 20, 700, 500, ("X-axis", "X"), ("Y-axis", "Y"), ("Legend", "Group"), ("Details", "Name"))
    assert len(controller.visualScatterData("v")) == 239
    assert controller.visualScatterData("v", True) == []
    win = _Win(controller)
    try:
        win.settle(2.0)
        win.shots("ch018_239_points")
    finally:
        win.close()


# OI-086 (tool): the sweep clicks the three map types
def test_the_sweep_clicks_the_map_types():
    import chart_sweep

    assert {"map", "filledMap", "shapeMap"} <= chart_sweep.CLICK_TYPES
