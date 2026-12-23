"""UX8.5: report page tooltips (a tooltip page, a chart's Tooltips card, hover popup, save / reopen).

Expected figures are plain Python on the synthetic rows below, never asked from the app. PNGs go to UX8_5_PNG_DIR
(default: a temp folder), never into the repo. Old-project fixture: tests/fixtures/ux85_old_project.npa was written by
fix37 code (git worktree of fix37). Power BI behaviour is not measured here (NEEDS-PBI-CHECK lines are in the task report).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

import test_ux6_analytics as ux6
from analytics_studio import tooltip_pages
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")

PNG_DIR = Path(os.environ.get("UX8_5_PNG_DIR") or Path(tempfile.gettempdir()) / "ux8_5_png")
FIXTURES = Path(__file__).resolve().parent / "fixtures"
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"

# Region, Product, Units, Sales
ROWS = [
    ("North", "A", 2, 10), ("North", "B", 3, 7), ("South", "A", 1, 5), ("South", "B", 4, 8), ("East", "A", 2, 3),
    ("East", "B", 5, 9), ("West", "A", 6, 12), ("West", "B", 1, 1), ("Central", "A", 2, 4),
]
REGIONS = sorted({r[0] for r in ROWS})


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


def _build_report(controller: StudioController, *, make_tip: bool = True, choose: bool = True) -> str:
    """Page 1 "Overview": a column chart "by region", a Product slicer. Page 2 "Tip": a Sales card "tip total" and a Units card
    "tip units" (a tooltip page when make_tip). Page 1 is active at the end. Returns the tooltip page's id."""
    controller.add_visual("column", "by region", 20, 20, 420, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("slicer", "product slicer", 470, 20, 200, 200)
    controller.add_field_to_well("Fields", "Product")
    controller.add_page()
    tip_id = controller._active_page_id
    controller.rename_page(tip_id, "Tip")
    controller.add_visual("card", "tip total", 20, 20, 200, 120)
    controller.add_field_to_well("Fields", "Sales")
    controller.add_visual("card", "tip units", 240, 20, 200, 120)
    controller.add_field_to_well("Fields", "Units")
    if make_tip:
        controller.setActivePage(1)
        controller.setPageTooltip(True)
    controller.setActivePage(0)
    if choose:
        controller.selectVisual("by region")
        controller.set_visual_property("tooltip_type", "Report page")
        controller.set_visual_property("tooltip_page", "Tip")
        controller.selectVisual("")
    return tip_id


def _card(content: dict, title: str) -> str:
    return str(next(v for v in content["visuals"] if v["title"] == title)["cardData"]["value"])


# ---- Part A: the page type -------------------------------------------------------------------------------------------
def test_a_a_tooltip_page_is_saved_on_the_page_and_a_normal_page_has_no_key(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    tip_id = _build_report(controller, choose=False)
    pages = controller._project["report"]["pages"]
    assert "tooltipPage" not in pages[0]
    assert pages[1]["tooltipPage"] == {"width": tooltip_pages.DEFAULT_WIDTH, "height": tooltip_pages.DEFAULT_HEIGHT}
    assert [p["tooltip"] for p in controller.pages] == [False, True]
    assert controller.activePageTooltip == {"enabled": False, "width": 320, "height": 240}
    controller.setActivePage(1)
    assert controller.activePageTooltip["enabled"] is True
    assert [v["title"] for v in controller.activeVisualObjects] == ["tip total", "tip units"], "a tooltip page keeps its visuals and edits like any page"
    assert controller.visualCardData("tip total")["value"] == _text(_sales())
    controller.setPageTooltip(False)
    assert "tooltipPage" not in pages[1] and [p["tooltip"] for p in controller.pages] == [False, False]
    assert pages[1]["id"] == tip_id


def test_a_validation_of_the_saved_page_and_visual_keys() -> None:
    assert not tooltip_pages.validate_page({"width": 320, "height": 240})
    assert not tooltip_pages.validate_page({})
    assert tooltip_pages.validate_page("yes")
    assert tooltip_pages.validate_page({"width": 5, "height": 240})
    assert tooltip_pages.validate_page({"width": 320, "height": True})
    assert tooltip_pages.validate_page({"width": 320.5, "height": 240})
    assert not tooltip_pages.validate_visual({"tooltip_type": "Report page", "tooltip_page": "page-2"})
    assert tooltip_pages.validate_visual({"tooltip_type": "Fancy"})
    assert tooltip_pages.validate_visual({"tooltip_page": ""})


# ---- Part B: the Tooltips card of the chart ---------------------------------------------------------------------------
def _tooltip_card(controller: StudioController) -> dict | None:
    return next((g for g in controller.activeVisualPropertyGroups if g["name"] == "Tooltips"), None)


def test_b_default_type_and_the_card_only_on_column_and_bar_types(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller, choose=False)
    controller.selectVisual("by region")
    card = _tooltip_card(controller)
    assert card is not None and [p["key"] for p in card["properties"]] == ["tooltip_type"]
    assert card["properties"][0]["value"] == "Default" and card["properties"][0]["options"] == ["Default", "Report page"]
    assert "tooltip_type" not in next(v for v in controller.activeVisualObjects if v["title"] == "by region"), "Default saves nothing"
    assert controller.visualTooltipPageId("by region") == ""
    controller.selectVisual("product slicer")
    assert _tooltip_card(controller) is None
    for visual_type in ("bar", "stackedColumn", "stackedBar", "column100", "bar100"):
        title = f"v_{visual_type}"
        controller.add_visual(visual_type, title, 20, 400, 200, 150)
        assert _tooltip_card(controller) is not None, visual_type
    for visual_type in ("line", "area", "pie", "donut"):  # UX9.4 B4: line points and pie slices have the Tooltips card too
        controller.add_visual(visual_type, f"w_{visual_type}", 20, 400, 200, 150)
        assert _tooltip_card(controller) is not None, visual_type
    for visual_type in ("table", "card"):
        controller.add_visual(visual_type, f"w_{visual_type}", 20, 400, 200, 150)
        assert _tooltip_card(controller) is None, visual_type


def test_b_report_page_type_shows_the_page_choice_with_the_tooltip_pages_only(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    tip_id = _build_report(controller, choose=False)
    controller.add_page()
    controller.rename_page(controller._active_page_id, "Plain")
    controller.setActivePage(0)
    controller.selectVisual("by region")
    controller.set_visual_property("tooltip_type", "Report page")
    card = _tooltip_card(controller)
    assert [p["key"] for p in card["properties"]] == ["tooltip_type", "tooltip_page"]
    assert card["properties"][1]["options"] == ["Tip"], "only tooltip pages; Plain is a normal page"
    controller.set_visual_property("tooltip_page", "Plain")  # refused
    assert controller.visualTooltipPageId("by region") == ""
    assert "tooltip page" in controller.statusMessage.lower()
    controller.set_visual_property("tooltip_page", "Tip")
    assert controller.visualTooltipPageId("by region") == tip_id
    assert _tooltip_card(controller)["properties"][1]["value"] == "Tip"
    controller.set_visual_property("tooltip_type", "Nonsense")
    assert controller.visualTooltipPageId("by region") == tip_id and "Default or Report page" in controller.statusMessage
    controller.set_visual_property("tooltip_type", "Default")
    assert controller.visualTooltipPageId("by region") == ""


def test_b_a_page_that_stops_being_a_tooltip_page_ends_the_hover_page(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    assert controller.visualTooltipPageId("by region") != ""
    controller.setActivePage(1)
    controller.setPageTooltip(False)
    controller.setActivePage(0)
    assert controller.visualTooltipPageId("by region") == ""
    assert controller.tooltipPageContent("by region", "North")["visuals"] == []


# ---- Part C: the popup content (values plain Python) ------------------------------------------------------------------
@pytest.mark.parametrize("region", REGIONS)
def test_c_the_popup_shows_the_values_of_the_hovered_category(tmp_path: Path, region: str) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    content = controller.tooltipPageContent("by region", region)
    assert content["ok"] and content["pageName"] == "Tip" and (content["width"], content["height"]) == (320, 240)
    assert _card(content, "tip total") == _text(_sales(lambda r: r[0] == region))
    assert _card(content, "tip units") == _text(sum(r[2] for r in ROWS if r[0] == region))


def test_c_the_source_visuals_filters_come_with_the_hovered_category(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.toggle_cross_filter("product slicer", "A")
    content = controller.tooltipPageContent("by region", "North")
    assert _card(content, "tip total") == _text(_sales(lambda r: r[0] == "North" and r[1] == "A"))
    controller.toggle_cross_filter("product slicer", "A")  # off again
    assert controller.addPageFilterRule(controller._active_model_table_id(), "Units", "greater_than", "1", "", "", "and")
    content = controller.tooltipPageContent("by region", "North")
    assert _card(content, "tip total") == _text(_sales(lambda r: r[0] == "North" and r[2] > 1))
    assert _card(controller.tooltipPageContent("by region", "South"), "tip total") == _text(_sales(lambda r: r[0] == "South" and r[2] > 1))


def test_c_building_the_popup_changes_nothing_on_the_page_the_user_is_on(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.toggle_cross_filter("product slicer", "B")
    before = ([row["label"] for row in controller.visualSeries("by region")], controller._active_page_id, dict(controller._cross_filters))
    for region in ("North", "East"):
        controller.tooltipPageContent("by region", region)
    after = ([row["label"] for row in controller.visualSeries("by region")], controller._active_page_id, dict(controller._cross_filters))
    assert after == before
    assert not controller.drillThroughActive and not controller.activeDrillThroughFilters
    controller.setActivePage(1)
    assert controller.visualCardData("tip total")["value"] == _text(_sales()), "the tooltip page itself shows no hover filter"


def test_c_a_category_the_chart_cannot_name_and_a_default_chart_give_an_empty_popup(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    assert controller.tooltipPageContent("no such visual", "North")["visuals"] == []
    assert controller.tooltipPageContent("product slicer", "A")["visuals"] == []  # a slicer has no Report page tooltip
    controller.selectVisual("by region")
    controller.set_visual_property("tooltip_type", "Default")
    assert controller.tooltipPageContent("by region", "North") == {"ok": False, "message": "", "pageName": "", "width": 0, "height": 0, "visuals": []}


def test_c_a_large_table_says_why_in_the_popup(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller._store_tables_loaded = lambda: True  # type: ignore[method-assign]
    content = controller.tooltipPageContent("by region", "North")
    assert content["ok"] is False and content["visuals"] == []
    assert content["message"] == controller._large_data_refusal("A report page tooltip") and "large-data" in content["message"]


# ---- Part D: save, reopen, old project ----------------------------------------------------------------------------------
def test_d_save_and_reopen_keep_the_page_type_and_the_visual_setting(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    tip_id = _build_report(controller)
    out = tmp_path / "tip.npa"
    assert controller._save_to(out), controller.statusMessage
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["report"]["pages"][1]["tooltipPage"] == {"width": 320, "height": 240}
    by_region = next(v for v in saved["report"]["pages"][0]["visuals"] if v["title"] == "by region")
    assert by_region["tooltip_type"] == "Report page" and by_region["tooltip_page"] == tip_id
    other = tmp_path / "again"
    other.mkdir()
    shutil.copy(tmp_path / "sales.csv", other / "sales.csv")
    reopened = StudioController(ux6._app(), QSettings(str(other / "u.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(out), reopened.statusMessage
    assert [p["tooltip"] for p in reopened.pages] == [False, True]
    assert reopened.visualTooltipPageId("by region") == tip_id
    assert _card(reopened.tooltipPageContent("by region", "East"), "tip total") == _text(_sales(lambda r: r[0] == "East"))


def test_d_a_bad_saved_value_is_refused_when_the_project_opens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    out = tmp_path / "ok.npa"
    assert controller._save_to(out)
    saved = json.loads(out.read_text(encoding="utf-8"))
    saved["report"]["pages"][1]["tooltipPage"] = {"width": "wide"}
    bad = tmp_path / "bad.npa"
    bad.write_text(json.dumps(saved), encoding="utf-8")
    other = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    shown: list[str] = []
    monkeypatch.setattr("analytics_studio.controller.QMessageBox.critical", lambda *args: shown.append(str(args[-1])))  # the refusal dialog
    assert other.open_project_path(bad) is False
    assert shown and "tooltipPage width" in shown[0]


def test_d_an_old_project_opens_unchanged(tmp_path: Path) -> None:
    for name in ("ux85_old_project.npa", "ux85_old_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    saved = json.loads((tmp_path / "ux85_old_project.npa").read_text(encoding="utf-8"))
    assert all("tooltipPage" not in page for page in saved["report"]["pages"])  # written by fix37 code
    assert all("tooltip_type" not in v for page in saved["report"]["pages"] for v in page["visuals"])
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux85_old_project.npa"), controller.statusMessage
    assert [(p["name"], p["tooltip"]) for p in controller.pages] == [("Overview", False), ("Tip", False)]
    assert controller.visualTooltipPageId("by region") == ""
    want = {r: float(sum(row[3] for row in ROWS if row[0] == r)) for r in REGIONS}
    assert {row["label"]: float(row["value"]) for row in controller.visualSeries("by region")} == want
    controller.selectVisual("by region")
    assert _tooltip_card(controller)["properties"][0]["value"] == "Default"


# ---- the real window (offscreen), real mouse -------------------------------------------------------------------------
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
        from PySide6.QtCore import QObject

        return self.window.findChild(QObject, name)

    def popup_open(self, name: str) -> bool:
        popup = self.popup(name)
        return popup is not None and bool(popup.property("visible"))

    def popup_items(self, name: str):
        popup = self.popup(name)
        if popup is None or not popup.property("visible"):
            return []
        return list(_items(popup.property("contentItem")))

    def point(self, item, fx: float = 0.5, fy: float = 0.5) -> QPoint:
        scene = item.mapToScene(QPointF(item.width() * fx, item.height() * fy))
        return QPoint(round(scene.x()), round(scene.y()))

    def click(self, name: str) -> None:
        item = self.find(name)
        assert item is not None, f"no visible item {name}"
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, self.point(item))
        self.settle(0.35)

    def column_point(self, card_name: str, index: int, count: int) -> QPoint:
        card = self.find(card_name)
        assert card is not None
        pad = float(card.property("axisTitleLeftPad") or 0)
        left, right = 38 + pad, card.width() - 8
        slot = (right - left) / count
        scene = card.mapToScene(QPointF(left + slot * (index + 0.5), card.height() * 0.6))
        return QPoint(round(scene.x()), round(scene.y()))

    def hover(self, point: QPoint, wait: float = 0.7) -> None:
        QTest.mouseMove(self.window, point + QPoint(3, 0), delay=30)
        QTest.mouseMove(self.window, point, delay=30)
        self.settle(wait)

    def popup_card_value(self, title: str) -> str | None:
        item = next((i for i in self.popup_items("tooltipPopup") if i.objectName() == f"tooltipCard_{title}" and i.isVisible()), None)
        return None if item is None else str(item.property("cardData")["value"])

    def popup_table_rows(self, title: str) -> list[list[str]] | None:
        item = next((i for i in self.popup_items("tooltipPopup") if i.objectName() == f"tooltipTable_{title}" and i.isVisible()), None)
        return None if item is None else [[str(v) for v in row["values"]] for row in item.property("rows")]

    def popup_chart_labels(self, title: str) -> list[str] | None:
        item = next((i for i in self.popup_items("tooltipPopup") if i.objectName() == f"tooltipChart_{title}" and i.isVisible()), None)
        return None if item is None else [str(row["label"]) for row in item.property("series")]

    def shot(self, name: str) -> Path:
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        path = PNG_DIR / f"ux8_5_{name}.png"
        assert self.window.grabWindow().save(str(path))
        return path

    def close(self) -> None:
        self.window.hide()
        self.settle(0.1)


def test_ui_a_the_page_switch_marks_the_tab_and_saves_the_page_type(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller, make_tip=False, choose=False)
    controller.setActivePage(1)
    win = _Win(controller)
    try:
        assert win.find("pageTooltipSwitch") is not None
        win.shot("a_before")
        win.click("pageTooltipSwitch")
        assert controller._project["report"]["pages"][1]["tooltipPage"] == {"width": 320, "height": 240}
        win.settle(0.3)
        assert win.find("reportPageTab_Tip") is not None
        label = [i.property("text") for i in _items(win.window.contentItem()) if "Text" in i.metaObject().className() and i.property("text") == "Tip (tooltip)"]
        assert label, "the tab of a tooltip page says so"
        win.shot("a_on")
        win.click("pageTooltipSwitch")
        assert "tooltipPage" not in controller._project["report"]["pages"][1]
    finally:
        win.close()


def test_ui_c_hover_shows_the_page_for_the_bar_re_renders_on_another_bar_and_hides_on_leave(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    win = _Win(controller)
    try:
        controller.selectVisual("")
        win.settle(0.4)
        labels = [row["label"] for row in controller.visualSeries("by region")]
        assert sorted(labels) == REGIONS
        assert not win.popup_open("tooltipPopup")
        east = labels.index("East")
        win.hover(win.column_point("chartCard_by region", east, len(labels)))
        assert win.popup_open("tooltipPopup"), "after the delay the tooltip page shows"
        assert win.popup_card_value("tip total") == _text(_sales(lambda r: r[0] == "East"))
        assert win.popup_card_value("tip units") == _text(sum(r[2] for r in ROWS if r[0] == "East"))
        win.shot("c_east")
        west = labels.index("West")
        win.hover(win.column_point("chartCard_by region", west, len(labels)))
        assert win.popup_open("tooltipPopup")
        assert win.popup_card_value("tip total") == _text(_sales(lambda r: r[0] == "West")), "another bar: the popup is built again"
        win.shot("c_west")
        assert controller.selectedCrossFiltersForVisual("by region") == [], "a hover is not a click"
        QTest.mouseMove(win.window, QPoint(win.window.width() - 5, win.window.height() - 5), delay=30)
        win.settle(0.5)
        assert not win.popup_open("tooltipPopup"), "leaving the chart hides it"
        win.shot("c_left")
    finally:
        win.close()


def test_ui_c_a_default_chart_shows_no_popup_and_a_large_table_shows_the_refusal(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller, choose=False)
    win = _Win(controller)
    try:
        controller.selectVisual("")
        win.settle(0.4)
        labels = [row["label"] for row in controller.visualSeries("by region")]
        win.hover(win.column_point("chartCard_by region", 0, len(labels)))
        assert not win.popup_open("tooltipPopup"), "Default: today's behaviour"
        controller.selectVisual("by region")
        controller.set_visual_property("tooltip_type", "Report page")
        controller.set_visual_property("tooltip_page", "Tip")
        controller.selectVisual("")
        win.settle(0.4)
        QTest.mouseMove(win.window, QPoint(win.window.width() - 5, win.window.height() - 5), delay=30)
        win.settle(0.5)
        assert not win.popup_open("tooltipPopup")
        controller._store_tables_loaded = lambda: True  # type: ignore[method-assign]
        win.hover(win.column_point("chartCard_by region", 0, len(labels)))
        assert win.popup_open("tooltipPopup")
        message = next(i for i in win.popup_items("tooltipPopup") if i.objectName() == "tooltipPopupMessage")
        assert "large-data" in str(message.property("text"))
        win.shot("c_large")
    finally:
        win.close()


# ---- UX8.5 r2: a table and a chart on the tooltip page are drawn in the popup -------------------------------------------
def _add_table_and_chart_to_tip(controller: StudioController) -> None:
    controller.setActivePage(1)
    controller.add_visual("table", "tip table", 20, 150, 200, 80)
    controller.add_field_to_well("Fields", "Product")
    controller.add_field_to_well("Fields", "Sales")
    controller.add_visual("column", "tip chart", 240, 150, 70, 80)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    layout = {"tip total": (10, 10, 150, 60), "tip units": (165, 10, 145, 60), "tip table": (10, 80, 210, 150), "tip chart": (230, 80, 80, 150)}
    for visual in controller._project["report"]["pages"][1]["visuals"]:  # everything fits the 320 x 240 tooltip canvas
        visual["x"], visual["y"], visual["width"], visual["height"] = layout[visual["title"]]
    controller.setActivePage(0)
    controller.selectVisual("")


def _expected_rows(region: str) -> list[list[str]]:
    products = sorted({r[1] for r in ROWS if r[0] == region})
    return [[p, _text(_sales(lambda r: r[0] == region and r[1] == p))] for p in products]


def test_c_the_popup_content_holds_the_table_rows_of_the_hovered_category(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    _add_table_and_chart_to_tip(controller)
    for region in REGIONS:
        content = controller.tooltipPageContent("by region", region)
        table = next(v for v in content["visuals"] if v["title"] == "tip table")
        assert [[str(x) for x in row["values"]] for row in table["tableData"]["rows"]] == _expected_rows(region), region
        assert _card(content, "tip total") == _text(_sales(lambda r: r[0] == region))
        chart = next(v for v in content["visuals"] if v["title"] == "tip chart")
        assert sorted(row["label"] for row in chart["series"]) == sorted({r[1] for r in ROWS if r[0] == region})


def test_c_a_visual_type_the_popup_cannot_draw_says_so_and_a_slicer_draws_nothing(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.setActivePage(1)
    controller.add_visual("slicer", "tip slicer", 20, 150, 100, 80)
    controller.add_field_to_well("Fields", "Product")
    controller.add_visual("shape", "tip shape", 130, 150, 80, 80)
    controller.setActivePage(0)
    visuals = {v["title"]: v for v in controller.tooltipPageContent("by region", "East")["visuals"]}
    assert visuals["tip slicer"]["note"] == "A slicer is not drawn in a tooltip." and not {"cardData", "series", "tableData"} & set(visuals["tip slicer"])
    assert visuals["tip shape"]["note"] == "shape is not drawn in a tooltip yet"


def test_ui_c_the_popup_draws_the_table_with_the_hovered_categorys_rows(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    _add_table_and_chart_to_tip(controller)
    win = _Win(controller)
    try:
        win.settle(0.4)
        labels = [row["label"] for row in controller.visualSeries("by region")]
        east, north = labels.index("East"), labels.index("North")
        assert win.popup_table_rows("tip table") is None
        win.hover(win.column_point("chartCard_by region", east, len(labels)))
        assert win.popup_open("tooltipPopup")
        assert win.popup_table_rows("tip table") == _expected_rows("East") == [["A", "3"], ["B", "9"]]
        assert win.popup_card_value("tip total") == _text(_sales(lambda r: r[0] == "East"))
        assert win.popup_chart_labels("tip chart") == ["A", "B"] or sorted(win.popup_chart_labels("tip chart") or []) == ["A", "B"]
        win.shot("c_east_table")
        win.hover(win.column_point("chartCard_by region", north, len(labels)))
        assert win.popup_table_rows("tip table") == _expected_rows("North") == [["A", "10"], ["B", "7"]], "another bar: other rows"
        assert win.popup_card_value("tip total") == _text(_sales(lambda r: r[0] == "North"))
        win.shot("c_north_table")
        QTest.mouseMove(win.window, QPoint(win.window.width() - 5, win.window.height() - 5), delay=30)
        win.settle(0.5)
        assert not win.popup_open("tooltipPopup") and win.popup_table_rows("tip table") is None, "leaving hides it"
    finally:
        win.close()


def test_ui_b_the_format_pane_tooltips_card_with_report_page_and_a_page_chosen(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller, choose=False)
    win = _Win(controller)
    try:
        controller.selectVisual("by region")
        win.settle(0.4)
        win.click("visualTab_format")
        win.click("formatTabVisual")
        for name, key_presses in (("formatProp_tooltip_type", 1), ("formatProp_tooltip_page", 1)):
            win.click(name)  # opens the list
            for _ in range(key_presses):
                QTest.keyClick(win.window, Qt.Key.Key_Down)
            QTest.keyClick(win.window, Qt.Key.Key_Return)
            win.settle(0.4)
        assert controller.visualTooltipPageId("by region") != "", controller.statusMessage
        assert win.find("formatProp_tooltip_type").property("currentText") == "Report page"
        assert win.find("formatProp_tooltip_page").property("currentText") == "Tip"
        win.settle(0.3)
        win.shot("format_tooltips")
    finally:
        win.close()


def test_ui_a_the_editing_canvas_of_a_tooltip_page_is_the_small_size(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    win = _Win(controller)
    try:
        body = win.find("reportPageBody")
        assert (body.width(), body.height()) == (1280, 720), "a normal page is unchanged"
        controller.setActivePage(1)
        win.settle(0.5)
        body = win.find("reportPageBody")
        assert (body.width(), body.height()) == (320, 240), "a tooltip page edits on its small canvas"
        win.shot("small_canvas")
        controller.setPageTooltip(False)
        win.settle(0.5)
        body = win.find("reportPageBody")
        assert (body.width(), body.height()) == (1280, 720)
    finally:
        win.close()
