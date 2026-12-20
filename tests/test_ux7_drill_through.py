"""UX7.7: drill through to a detail page (setup on a page, right click on a data point, filtered detail page, Back).

Expected figures are plain Python on the synthetic rows below, never asked from the app. PNGs go to UX7_7_PNG_DIR
(default: a temp folder), never into the repo. Old-project fixture: tests/fixtures/ux77_drill_old_project.npa was written by
code before the UX7.7 commits (git worktree of the parent commit). Power BI behaviour is from docs, not measured.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import test_ux6_analytics as ux6
from analytics_studio import drill_through
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")

PNG_DIR = Path(os.environ.get("UX7_7_PNG_DIR") or Path(tempfile.gettempdir()) / "ux7_7_png")
FIXTURES = Path(__file__).resolve().parent / "fixtures"
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"

# Region, Product, Units, Sales
ROWS = [
    ("North", "A", 2, 10), ("North", "B", 3, 7), ("South", "A", 1, 5), ("South", "B", 4, 8), ("East", "A", 2, 3),
    ("East", "B", 5, 9), ("West", "A", 6, 12), ("West", "B", 1, 1), ("Central", "A", 2, 4),
]
REGIONS = sorted({r[0] for r in ROWS})  # Central, East, North, South, West


def _sales(keep=lambda row: True) -> int:
    return sum(row[3] for row in ROWS if keep(row))


def _text(number: float) -> str:
    return f"{number:,}"


def _controller(tmp_path: Path) -> StudioController:
    source = tmp_path / "sales.csv"
    source.write_text("Region,Product,Units,Sales\n" + "".join(",".join(str(v) for v in row) + "\n" for row in ROWS), encoding="utf-8")
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _build_report(controller: StudioController) -> str:
    """Page 1: a column chart by Region, a Product slicer, a Region table. Page 2 "Detail": a Sales card and a table. Returns page 2's id.
    Page 1 is active at the end."""
    controller.add_visual("column", "by region", 20, 20, 420, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("slicer", "product slicer", 470, 20, 200, 200)
    controller.add_field_to_well("Fields", "Product")
    controller.add_visual("table", "region table", 20, 340, 420, 200)
    controller.add_field_to_well("Fields", "Region")
    controller.add_field_to_well("Fields", "Sales")
    controller.add_page()
    detail_id = controller._active_page_id
    controller.rename_page(detail_id, "Detail")
    controller.add_visual("card", "total", 20, 20, 200, 120)
    controller.add_field_to_well("Fields", "Sales")
    controller.add_visual("table", "detail table", 20, 160, 420, 260)
    for name in ("Region", "Product", "Sales"):
        controller.add_field_to_well("Fields", name)
    controller.setActivePage(0)  # switching a page leaves no visual selected, as in the app
    controller.setActivePage(1)
    assert controller.addDrillThroughField("Region")
    controller.setActivePage(0)
    return detail_id


def _card_total(controller: StudioController) -> str:
    return str(controller.visualCardData("total")["value"])


def _detail_rows(controller: StudioController) -> list[tuple[str, str, str]]:
    data = controller.visualTableData("detail table")
    return [tuple(row["values"]) for row in data["rows"]]  # type: ignore[return-value]


# ---- Part A: the setup on a page ----------------------------------------------------------------------------------------
def test_a_setup_is_saved_on_the_page_and_a_normal_page_has_no_key(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    pages = controller._project["report"]["pages"]
    assert "drillThrough" not in pages[0]
    table_id = controller._active_model_table_id()
    assert pages[1]["drillThrough"] == {"fields": [{"table_id": table_id, "column": "Region"}], "keepAllFilters": True}
    controller.setActivePage(1)
    assert controller.activePageDrillThrough["keepAllFilters"] is True
    assert [f["column"] for f in controller.activePageDrillThrough["fields"]] == ["Region"]
    controller.setDrillThroughKeepAll(False)
    assert pages[1]["drillThrough"]["keepAllFilters"] is False
    assert controller.addDrillThroughField("Region") is False  # once only
    assert controller.addDrillThroughField("Product")
    assert [f["column"] for f in controller.activePageDrillThrough["fields"]] == ["Region", "Product"]
    assert controller.removeDrillThroughField(0)
    assert [f["column"] for f in controller.activePageDrillThrough["fields"]] == ["Product"]
    assert controller.removeDrillThroughField(0)
    controller.setDrillThroughKeepAll(True)
    assert "drillThrough" not in pages[1], "no field and the default switch: the page is a normal page again"
    assert detail_id == pages[1]["id"]


def test_a_the_well_takes_no_measure_and_no_unknown_field_and_not_while_a_visual_is_selected(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.setActivePage(1)
    controller.selectVisual("total")
    assert controller.addDrillThroughField("Product") is False  # a visual is selected: the page well is not shown
    controller.setActivePage(0)
    controller.setActivePage(1)  # a page tab leaves no visual selected
    assert controller.addDrillThroughField("__dax_measure__:Total") is False
    assert controller.addDrillThroughField("No such column") is False
    assert [f["column"] for f in controller.activePageDrillThrough["fields"]] == ["Region"]


def test_a_saved_setup_opens_again_and_a_bad_one_is_refused(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.setActivePage(1)
    controller.setDrillThroughKeepAll(False)
    out = tmp_path / "dt.npa"
    assert controller._save_to(out), controller.statusMessage
    other = tmp_path / "again"
    other.mkdir()
    shutil.copy(tmp_path / "sales.csv", other / "sales.csv")
    reopened = StudioController(ux6._app(), QSettings(str(other / "u.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(out), reopened.statusMessage
    reopened.setActivePage(1)
    assert reopened.activePageDrillThrough["keepAllFilters"] is False
    assert [f["column"] for f in reopened.activePageDrillThrough["fields"]] == ["Region"]
    assert drill_through.validate({"fields": [{"table_id": "t", "column": "c"}], "keepAllFilters": "yes"})
    assert drill_through.validate({"fields": [{"table_id": "t", "column": "c"}, {"table_id": "t", "column": "c"}]})
    assert drill_through.validate({"fields": [{"column": "c"}]})
    assert not drill_through.validate({"fields": [], "keepAllFilters": True})


def test_a_an_old_project_opens_unchanged(tmp_path: Path) -> None:
    for name in ("ux77_drill_old_project.npa", "ux77_drill_old_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    saved = json.loads((tmp_path / "ux77_drill_old_project.npa").read_text(encoding="utf-8"))
    assert all("drillThrough" not in page for page in saved["report"]["pages"])  # written before UX7.7
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux77_drill_old_project.npa"), controller.statusMessage
    assert [page["name"] for page in controller.pages] == ["Overview", "Page 2"]
    assert controller.activePageDrillThrough == {"fields": [], "keepAllFilters": True}
    assert not controller.drillThroughActive and not controller.activeDrillThroughFilters
    want = {region: sum(r[3] for r in ROWS if r[0] == region) for region in REGIONS}
    got = {row["label"]: float(row["value"]) for row in controller.visualSeries("Sales by region")}
    assert got == {region: float(value) for region, value in want.items()}
    assert controller.drillThroughTargets("Sales by region", "North") == []  # no page takes a drill-through field


# ---- Part B: drill through from a data point ----------------------------------------------------------------------------
def test_b_targets_are_the_pages_whose_fields_contain_the_clicked_field(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    assert controller.drillThroughTargets("by region", "North") == [{"id": detail_id, "name": "Detail"}]
    assert controller.drillThroughTargets("region table", "North") == [{"id": detail_id, "name": "Detail"}]
    assert controller.drillThroughTargets("product slicer", "A") == []  # Product is on no page's drill-through well
    assert controller.drillThroughTargets("by region", "") == []
    assert controller.drillThroughTargets("no visual", "North") == []
    controller.setActivePage(1)
    assert controller.drillThroughTargets("total", "x") == []  # the page itself is never its own target


@pytest.mark.parametrize("region", REGIONS)
def test_b_the_target_page_shows_plain_python_values_for_the_clicked_value(tmp_path: Path, region: str) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    assert controller.drillThrough("by region", region, detail_id)
    assert controller.drillThroughActive and controller.drillThroughSourcePageName == "Overview"
    assert _card_total(controller) == _text(_sales(lambda r: r[0] == region))
    want = sorted((r[0], r[1], _text(r[3])) for r in ROWS if r[0] == region)
    assert sorted(_detail_rows(controller)) == want
    assert controller.activeDrillThroughFilters == [{
        "kind": "Drill through", "tableName": "sales", "column": "Region", "displayValue": f"is {region}",
    }]
    assert controller.filterActive


def test_b_keep_all_filters_on_carries_the_slicer_and_the_page_filter_and_off_drops_them(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    controller.toggle_cross_filter("product slicer", "A")  # the source page's slicer: Product is A
    assert controller.addPageFilterRule(controller._active_model_table_id(), "Units", "greater_than", "1", "", "", "and")  # and Units > 1
    keep = lambda r: r[0] == "North" and r[1] == "A" and r[2] > 1  # noqa: E731
    assert controller.drillThrough("by region", "North", detail_id)  # Keep all filters is on by default
    assert _card_total(controller) == _text(_sales(keep))
    assert _detail_rows(controller) == [(r[0], r[1], _text(r[3])) for r in ROWS if keep(r)]
    assert controller.drillThroughBack()
    controller.setActivePage(1)
    controller.setDrillThroughKeepAll(False)
    controller.setActivePage(0)
    assert controller.drillThrough("by region", "North", detail_id)
    assert _card_total(controller) == _text(_sales(lambda r: r[0] == "North")), "only the drill-through filter"
    assert sorted(_detail_rows(controller)) == sorted((r[0], r[1], _text(r[3])) for r in ROWS if r[0] == "North")


def test_b_back_returns_to_the_source_page_with_its_state(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    controller.toggle_cross_filter("product slicer", "B")
    before = {row["label"]: float(row["value"]) for row in controller.visualSeries("by region")}
    assert before == {region: float(sum(r[3] for r in ROWS if r[0] == region and r[1] == "B")) for region in REGIONS if region != "Central"}  # Central has no B row
    controller.selectVisual("by region")
    assert controller.drillThrough("by region", "South", detail_id)
    assert controller.activePageIndex == 1
    assert controller.drillThroughBack()
    assert controller.activePageIndex == 0 and not controller.drillThroughActive and not controller.activeDrillThroughFilters
    assert controller.selectedCrossFiltersForVisual("product slicer") == ["B"]
    assert controller.selectedVisual == "by region"
    after = {row["label"]: float(row["value"]) for row in controller.visualSeries("by region")}
    assert after == before
    assert controller.drillThroughBack() is False  # nothing to go back to


def test_b_leaving_the_target_page_by_its_tab_ends_the_filter(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    assert controller.drillThrough("by region", "West", detail_id)
    controller.setActivePage(0)
    controller.setActivePage(1)  # the page's own tab: unfiltered, no Back button
    assert not controller.drillThroughActive and not controller.activeDrillThroughFilters
    assert _card_total(controller) == _text(_sales())
    assert sorted(_detail_rows(controller)) == sorted((r[0], r[1], _text(r[3])) for r in ROWS)


def test_b_a_refused_drill_changes_nothing(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    assert controller.drillThrough("by region", "North", "no-such-page") is False
    assert controller.drillThrough("product slicer", "A", detail_id) is False  # Product is not a drill-through field
    assert controller.drillThrough("by region", "North", controller._active_page_id) is False
    assert controller.activePageIndex == 0 and not controller.drillThroughActive


def test_b_save_and_reopen_on_a_target_page_shows_the_page_unfiltered(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    assert controller.drillThrough("by region", "East", detail_id)
    out = tmp_path / "on_target.npa"
    assert controller._save_to(out), controller.statusMessage
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["report"]["active_page_id"] == detail_id
    assert saved["report"]["pages"][1]["filters"] == [], "the drill-through filter is not saved"
    assert "East" not in json.dumps(saved["report"]["pages"][1])
    other = tmp_path / "again"
    other.mkdir()
    shutil.copy(tmp_path / "sales.csv", other / "sales.csv")
    reopened = StudioController(ux6._app(), QSettings(str(other / "u.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(out), reopened.statusMessage
    assert reopened._active_page_id == detail_id
    assert not reopened.drillThroughActive and not reopened.activeDrillThroughFilters
    assert _card_total(reopened) == _text(_sales())


# ---- Part C: a large table (store) -----------------------------------------------------------------------------------
def test_c_a_large_table_goes_through_the_page_filter_route_or_says_why_not(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    asked: list[object] = []

    class Route:
        class RouteRefusal:  # noqa: D106
            def __init__(self, message: str) -> None:
                self.message = message

        verdict: object = None

        @classmethod
        def route_filter_context(cls, project, filters, candidates=None):  # noqa: ANN001
            asked.append(filters)
            return cls.verdict

    controller._store_tables_loaded = lambda: True  # type: ignore[method-assign]
    controller._dax_route = lambda: Route  # type: ignore[method-assign]
    controller._store_s1 = lambda: True  # type: ignore[method-assign]
    Route.verdict = Route.RouteRefusal("The filter on Region cannot be used on a large table yet.")
    assert controller.drillThrough("by region", "North", detail_id) is False
    assert controller.statusMessage == "The filter on Region cannot be used on a large table yet."
    assert not controller.drillThroughActive and controller.activePageIndex == 0
    assert asked[-1] == [drill_through.value_filter(controller._active_model_table_id(), "Region", ["North"])]
    Route.verdict = ("[Region] = \"North\"",)
    assert controller.drillThrough("by region", "North", detail_id) is True
    assert controller.drillThroughActive
    filters, refusal = controller._store_filter_list(None)
    assert refusal == "" and filters[-1] == drill_through.value_filter(controller._active_model_table_id(), "Region", ["North"])
    controller._store_s1 = lambda: False  # type: ignore[method-assign]
    controller.drillThroughBack()
    assert controller.drillThrough("by region", "North", detail_id) is False
    assert "large" in controller.statusMessage.lower() or "Drill through" in controller.statusMessage


# ---- the real window (offscreen), real mouse buttons ------------------------------------------------------------------
def _items(root):
    yield root
    for child in root.childItems():
        yield from _items(child)


class _Win:
    def __init__(self, controller: StudioController) -> None:
        from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

        self.app = ux6._app()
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
        self.settle(0.6)

    def settle(self, seconds: float = 0.3) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def find(self, name: str):
        return next((i for i in _items(self.window.contentItem()) if i.objectName() == name and i.isVisible()), None)

    def popup(self, name: str):
        """A Menu (not an item): the object named `name`, or None."""
        from PySide6.QtCore import QObject

        return self.window.findChild(QObject, name)

    def popup_open(self, name: str) -> bool:
        popup = self.popup(name)
        return popup is not None and bool(popup.property("visible"))

    def popup_item(self, popup_name: str, text: str):
        """The visible menu item with this text inside a Menu."""
        popup = self.popup(popup_name)
        if popup is None or not popup.property("visible"):
            return None
        return next((i for i in _items(popup.property("contentItem")) if i.isVisible() and "MenuItem" in i.metaObject().className() and i.property("text") == text), None)

    def point(self, item, fx: float = 0.5, fy: float = 0.5) -> QPoint:
        scene = item.mapToScene(QPointF(item.width() * fx, item.height() * fy))
        return QPoint(round(scene.x()), round(scene.y()))

    def click_at(self, point: QPoint, button=Qt.MouseButton.LeftButton) -> None:
        QTest.mouseClick(self.window, button, Qt.KeyboardModifier.NoModifier, point)
        self.settle(0.35)

    def click(self, name: str, fx: float = 0.5, fy: float = 0.5, button=Qt.MouseButton.LeftButton) -> None:
        item = self.find(name)
        assert item is not None, f"no visible item {name}"
        self.click_at(self.point(item, fx, fy), button)

    def drag(self, source_name: str, target_name: str) -> None:
        source, target = self.find(source_name), self.find(target_name)
        assert source is not None and target is not None, (source_name, target_name)
        start, end = self.point(source), self.point(target)
        QTest.mousePress(self.window, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(self.window, QPoint(start.x() + 12, start.y() + 2), delay=80)
        QTest.mouseMove(self.window, end, delay=120)
        QTest.mouseRelease(self.window, Qt.MouseButton.LeftButton, pos=end)
        self.settle(0.4)

    def column_point(self, card_name: str, index: int, count: int) -> QPoint:
        """The middle of category `index` of a column chart: plot left 38 (+ axis title pad), right 8, from the painted rules."""
        card = self.find(card_name)
        assert card is not None
        pad = float(card.property("axisTitleLeftPad") or 0)
        left, right = 38 + pad, card.width() - 8
        slot = (right - left) / count
        scene = card.mapToScene(QPointF(left + slot * (index + 0.5), card.height() * 0.6))
        return QPoint(round(scene.x()), round(scene.y()))

    def shot(self, name: str) -> Path:
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        path = PNG_DIR / f"ux7_7_{name}.png"
        assert self.window.grabWindow().save(str(path))
        return path

    def close(self) -> None:
        self.window.hide()
        self.settle(0.1)


def test_ui_a_a_field_dragged_into_the_well_is_saved_and_the_switch_toggles(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.add_page()  # Page 3: a blank page, nothing selected
    page_id = controller._active_page_id
    win = _Win(controller)
    try:
        assert win.find("drillThroughWell") is not None and win.find("drillThroughKeepAllSwitch") is not None
        win.drag("reportFieldSelect_Region", "drillThroughWell")
        page = next(p for p in controller._project["report"]["pages"] if p["id"] == page_id)
        assert [f["column"] for f in page["drillThrough"]["fields"]] == ["Region"]
        assert page["drillThrough"]["keepAllFilters"] is True
        win.settle(0.3)
        texts = [i.property("text") for i in _items(win.window.contentItem()) if i.objectName() == "drillThroughField" and i.isVisible()]
        assert texts == ["Region"]
        win.shot("a_well")
        win.click("drillThroughKeepAllSwitch")
        assert page["drillThrough"]["keepAllFilters"] is False
        win.shot("a_switch_off")
        win.click("drillThroughKeepAllSwitch")
        assert page["drillThrough"]["keepAllFilters"] is True
        win.click("drillThroughFieldRemove")
        assert "drillThrough" not in page
    finally:
        win.close()


def test_ui_b_right_click_on_a_bar_opens_the_menu_and_the_page_opens_filtered_and_back_returns(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    win = _Win(controller)
    try:
        controller.selectVisual("")
        win.settle(0.4)
        labels = [row["label"] for row in controller.visualSeries("by region")]
        assert sorted(labels) == REGIONS  # the chart lists them in its own order (largest first); the index below follows it
        index = labels.index("South")
        win.click_at(win.column_point("chartCard_by region", index, len(labels)), Qt.MouseButton.RightButton)
        assert win.popup_open("drillThroughMenu"), "the right click opens the menu"
        win.shot("b_menu")
        item = win.popup_item("drillThroughMenu", "Drill through")
        assert item is not None
        win.click_at(win.point(item))
        target = win.popup_item("drillThroughSubmenu", "Detail")
        assert target is not None, "the submenu lists the page"
        win.shot("b_submenu")
        assert controller.drillThroughActive is False, "a right click alone does not open a page or filter"
        assert controller.statusMessage != "" and controller.selectedCrossFiltersForVisual("by region") == []
        win.click_at(win.point(target))
        assert controller.drillThroughActive and controller._active_page_id == detail_id
        assert _card_total(controller) == _text(_sales(lambda r: r[0] == "South"))
        assert win.find("drillThroughBackButton") is not None
        row = win.find("drillThroughFilterText")
        assert row is not None and row.property("text") == "Region is South"
        win.shot("b_target_page")
        win.click("drillThroughBackButton")
        assert controller._active_page_id == controller._project["report"]["pages"][0]["id"]
        assert win.find("drillThroughBackButton") is None
        win.shot("b_back")
    finally:
        win.close()


def test_ui_b_right_click_on_a_table_row_and_a_left_click_still_cross_filters(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    win = _Win(controller)
    try:
        rows = controller.visualTableData("region table")["rows"]
        assert sorted(r["category"] for r in rows) == REGIONS
        row_items = [i for i in _items(win.window.contentItem()) if i.isVisible() and i.objectName().startswith("tableRow_region table")]
        assert row_items, "table rows exist"
        win.click_at(win.point(row_items[0]), Qt.MouseButton.LeftButton)
        assert controller.selectedCrossFiltersForVisual("region table") == [rows[0]["category"]], "a left click filters as before"
        win.click_at(win.point(row_items[0]), Qt.MouseButton.LeftButton)  # off again
        win.click_at(win.point(row_items[1]), Qt.MouseButton.RightButton)
        assert controller.selectedCrossFiltersForVisual("region table") == []
        assert win.popup_open("drillThroughMenu")
        win.shot("b_table_menu")
    finally:
        win.close()


def test_ui_b_a_point_whose_field_no_page_takes_opens_no_menu(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.setActivePage(1)
    controller.setDrillThroughKeepAll(True)
    assert controller.removeDrillThroughField(0)  # no page takes a drill-through field now
    controller.setActivePage(0)
    win = _Win(controller)
    try:
        controller.selectVisual("")
        win.click_at(win.column_point("chartCard_by region", 0, len(REGIONS)), Qt.MouseButton.RightButton)
        assert not win.popup_open("drillThroughMenu")
    finally:
        win.close()
