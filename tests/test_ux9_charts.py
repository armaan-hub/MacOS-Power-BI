"""UX9.4: charts. B1 the Default hover popup (OI-096), B4 Report page tooltips on line points and pie / donut slices (OI-108),
B5 the Small multiples reopen test compares panel values (OI-103).

Values are plain Python on the synthetic rows of test_ux8_tooltip_pages. Pictures (dark and light, the app has one light theme so
both are the same picture) go to UX9_4_PNG_DIR, never into the repo.
"""

from __future__ import annotations

import os
import tempfile
import time
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest

import test_ux8_tooltip_pages as ux85
from analytics_studio.controller import StudioController
from analytics_studio import tooltip_pages

PNG_DIR = Path(os.environ.get("UX9_4_PNG_DIR") or Path(tempfile.gettempdir()) / f"ux9_4_png_{os.getpid()}")
ROWS = ux85.ROWS


def _shot(win: "ux85._Win", name: str) -> None:
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    for palette in ("dark", "light"):
        assert win.window.grabWindow().save(str(PNG_DIR / f"{name}_{palette}.png"))


def _popup_text(win: "ux85._Win") -> str | None:
    popup = win.popup("defaultTooltipPopup")
    if popup is None or not popup.property("visible"):
        return None
    return str(popup.property("plainText"))


def _wait_until(win: "ux85._Win", condition, timeout: float = 10.0) -> bool:
    """Process events until `condition()` is true or `timeout` seconds pass; True when it became true."""
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            return False
        win.settle(0.05)
    return True


def _sum(index: int, keep) -> int:
    return sum(row[index] for row in ROWS if keep(row))


def _fmt(number: int) -> str:
    return f"{number:,}"


def _away(win: "ux85._Win") -> None:
    QTest.mouseMove(win.window, QPoint(win.window.width() - 5, win.window.height() - 5), delay=30)
    win.settle(0.5)


def _plot_point(win: "ux85._Win", card_name: str, index: int, count: int) -> QPoint:
    """The middle of slot `index` of the card's plot rectangle (as the chart paint reports it), in window pixels."""
    card = win.find(card_name)
    assert card is not None, card_name
    chart = next(i for i in ux85._items(card) if i.objectName().startswith("chartCanvas_"))
    plot = chart.property("plotRect").toVariant()
    scene = chart.mapToScene(QPointF(plot["x"] + plot["w"] / count * (index + 0.5), plot["y"] + plot["h"] * 0.6))
    return QPoint(round(scene.x()), round(scene.y()))


def _pie_point(win: "ux85._Win", card_name: str, label: str, series: list[dict]) -> QPoint:
    """The middle of the slice `label` (pie / donut), from the chart's own geometry rule (centre, radius, clockwise from the top)."""
    import math

    card = win.find(card_name)
    assert card is not None
    chart = next(i for i in ux85._items(card) if i.objectName().startswith("chartCanvas_"))
    width, height = chart.width(), chart.height()
    with_legend = bool(card.property("showLegend"))
    centre_x = width * 0.30 if with_legend else width / 2
    radius = max(8, min(width * 0.60 if with_legend else width, height) * 0.40)
    total = sum(float(item["value"]) for item in series if float(item["value"]) > 0)
    start = 0.0
    for item in series:
        value = float(item["value"])
        if value <= 0:
            continue
        sweep = value / total * 2 * math.pi
        if str(item["label"]) == label:
            angle = start + sweep / 2 - math.pi / 2
            scene = chart.mapToScene(QPointF(centre_x + math.cos(angle) * radius * 0.75, height / 2 + math.sin(angle) * radius * 0.75))
            return QPoint(round(scene.x()), round(scene.y()))
        start += sweep
    raise AssertionError(f"no slice {label}")


def _chart_report(controller: StudioController) -> None:
    """Page 1: a column "by region" (Sales), a line "line by region" and a pie "pie by region" (all Region / Sales)."""
    controller.add_visual("column", "by region", 20, 20, 420, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("line", "line by region", 470, 20, 420, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("pie", "pie by region", 20, 340, 420, 300)
    controller.add_field_to_well("Legend", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.selectVisual("")


# ---- B1: the Default hover popup -----------------------------------------------------------------------------------------------
def test_b1_content_is_the_category_then_each_value_field(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    controller.add_visual("column", "two values", 20, 20, 420, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Units")
    content = controller.defaultTooltipContent("two values", "East")
    assert content["ok"] is True
    assert content["rows"] == [
        {"name": "Region", "value": "East"},
        {"name": "Sales", "value": _fmt(_sum(3, lambda r: r[0] == "East"))},
        {"name": "Units", "value": _fmt(_sum(2, lambda r: r[0] == "East"))},
    ]
    assert controller.defaultTooltipContent("two values", "Atlantis")["ok"] is False, "a label that is not a point of the chart"
    assert controller.defaultTooltipContent("nobody", "East")["ok"] is False


def test_b1_a_legend_gives_one_row_per_legend_value(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    controller.add_visual("stackedColumn", "by product", 20, 20, 420, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Legend", "Product")
    content = controller.defaultTooltipContent("by product", "North")
    assert content["rows"] == [
        {"name": "Region", "value": "North"},
        {"name": "Sales (A)", "value": _fmt(_sum(3, lambda r: r[0] == "North" and r[1] == "A"))},
        {"name": "Sales (B)", "value": _fmt(_sum(3, lambda r: r[0] == "North" and r[1] == "B"))},
    ]


def test_b1_a_visual_without_a_default_popup_gives_nothing(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    controller.add_visual("card", "a card", 20, 20, 200, 120)
    controller.add_field_to_well("Fields", "Sales")
    assert controller.defaultTooltipContent("a card", "x")["ok"] is False
    controller._store_tables_loaded = lambda: True  # type: ignore[method-assign]
    controller.add_visual("column", "big", 20, 200, 420, 300)
    assert controller.defaultTooltipContent("big", "East")["ok"] is False, "a large table: no default popup"


def test_b1_hover_two_bars_reads_the_popup_text_and_leaving_hides_it(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    ux85._build_report(controller, choose=False)  # a Default column chart "by region" (Region / Sales)
    win = ux85._Win(controller)
    try:
        controller.selectVisual("")
        win.settle(0.4)
        labels = [row["label"] for row in controller.visualSeries("by region")]
        assert sorted(labels) == ux85.REGIONS
        assert _popup_text(win) is None
        for region in ("East", "West"):
            win.hover(win.column_point("chartCard_by region", labels.index(region), len(labels)))
            assert _popup_text(win) == f"Region: {region}\nSales: {_fmt(_sum(3, lambda r, g=region: r[0] == g))}"
            assert not win.popup_open("tooltipPopup"), "the Default popup is not the Report page popup"
            _shot(win, f"b1_default_{region.lower()}")
        assert controller.selectedCrossFiltersForVisual("by region") == [], "a hover is not a click"
        _away(win)
        assert _popup_text(win) is None, "gone when the pointer leaves"
    finally:
        win.close()


def test_b1_a_line_point_and_a_pie_slice_show_the_default_popup(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    _chart_report(controller)
    win = ux85._Win(controller)
    try:
        win.settle(0.5)
        labels = [row["label"] for row in controller.visualSeries("line by region")]
        win.hover(_plot_point(win, "chartCard_line by region", labels.index("South"), len(labels)))
        assert _popup_text(win) == f"Region: South\nSales: {_fmt(_sum(3, lambda r: r[0] == 'South'))}"
        _shot(win, "b1_default_line")
        _away(win)
        assert _popup_text(win) is None
        win.hover(_pie_point(win, "chartCard_pie by region", "West", controller.visualSeries("pie by region")))
        assert _popup_text(win) == f"Region: West\nSales: {_fmt(_sum(3, lambda r: r[0] == 'West'))}"
        _shot(win, "b1_default_pie")
        _away(win)
    finally:
        win.close()


def test_b1_a_report_page_tooltip_chart_keeps_its_page_and_shows_no_default_popup(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    ux85._build_report(controller)  # "by region" shows the Report page "Tip"
    win = ux85._Win(controller)
    try:
        controller.selectVisual("")
        win.settle(0.4)
        labels = [row["label"] for row in controller.visualSeries("by region")]
        # OI-133: wait for the popup state itself, not for a fixed pause (a loaded machine opens it later than 0.7 s)
        win.hover(win.column_point("chartCard_by region", labels.index("East"), len(labels)), wait=0.0)
        assert _wait_until(win, lambda: win.popup_open("tooltipPopup")), "the tooltip page popup did not open within 10 s"
        assert _popup_text(win) is None
    finally:
        win.close()


# ---- B4: Report page tooltips on line / area points and pie / donut slices ------------------------------------------------------
def _report_with_tip_charts(controller: StudioController) -> None:
    """Overview: a column "by region", a slicer, a line "line by region", an area "area by region", a pie "pie by region", a donut "donut by region"
    (all Region / Sales), each choosing the Report page "Tip" (a Sales card and a Units card)."""
    ux85._build_report(controller, choose=False)
    controller.add_visual("line", "line by region", 700, 20, 330, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("area", "area by region", 470, 340, 300, 300)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("pie", "pie by region", 20, 340, 420, 300)
    controller.add_field_to_well("Legend", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("donut", "donut by region", 800, 340, 300, 300)
    controller.add_field_to_well("Legend", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    for title in ("line by region", "area by region", "pie by region", "donut by region"):
        controller.selectVisual(title)
        controller.set_visual_property("tooltip_type", "Report page")
        controller.set_visual_property("tooltip_page", "Tip")
    controller.selectVisual("")


@pytest.mark.parametrize("title", ["line by region", "area by region", "pie by region", "donut by region"])
@pytest.mark.parametrize("region", ux85.REGIONS)
def test_b4_the_tooltip_page_is_filtered_to_the_hovered_point(tmp_path: Path, title: str, region: str) -> None:
    controller = ux85._controller(tmp_path)
    _report_with_tip_charts(controller)
    assert controller.visualTooltipPageId(title) != ""
    content = controller.tooltipPageContent(title, region)
    assert content["ok"] is True
    assert ux85._card(content, "tip total") == _fmt(_sum(3, lambda r: r[0] == region))
    assert ux85._card(content, "tip units") == _fmt(_sum(2, lambda r: r[0] == region))


def test_b4_the_card_is_offered_on_line_area_pie_and_donut_with_both_choices(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    _report_with_tip_charts(controller)
    for title in ("line by region", "area by region", "pie by region", "donut by region"):
        controller.selectVisual(title)
        card = ux85._tooltip_card(controller)
        assert card is not None, title
        assert [p["key"] for p in card["properties"]] == ["tooltip_type", "tooltip_page"]
        assert card["properties"][0]["options"] == ["Default", "Report page"]
        assert card["properties"][1]["value"] == "Tip"


def test_b4_hover_a_line_point_and_a_pie_slice_shows_the_tooltip_page(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    _report_with_tip_charts(controller)
    win = ux85._Win(controller)
    try:
        win.settle(0.5)
        labels = [row["label"] for row in controller.visualSeries("line by region")]
        win.hover(_plot_point(win, "chartCard_line by region", labels.index("East"), len(labels)))
        assert win.popup_open("tooltipPopup"), "after the delay the tooltip page shows for the line point"
        assert win.popup_card_value("tip total") == _fmt(_sum(3, lambda r: r[0] == "East"))
        assert win.popup_card_value("tip units") == _fmt(_sum(2, lambda r: r[0] == "East"))
        assert _popup_text(win) is None, "a chart with a Report page shows no Default popup"
        _shot(win, "b4_line_east")
        assert controller.selectedCrossFiltersForVisual("line by region") == [], "a hover is not a click"
        _away(win)
        assert not win.popup_open("tooltipPopup")
        win.hover(_pie_point(win, "chartCard_pie by region", "West", controller.visualSeries("pie by region")))
        assert win.popup_open("tooltipPopup"), "the tooltip page shows for the pie slice"
        assert win.popup_card_value("tip total") == _fmt(_sum(3, lambda r: r[0] == "West"))
        assert win.popup_card_value("tip units") == _fmt(_sum(2, lambda r: r[0] == "West"))
        _shot(win, "b4_pie_west")
        _away(win)
        assert controller.selectedCrossFiltersForVisual("pie by region") == []
    finally:
        win.close()


# ---- OI-132: an old project (written by the fix37 code) with Type Default charts ---------------------------------------------------
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _open_default_tooltip_project(tmp_path: Path) -> StudioController:
    import shutil

    from PySide6.QtCore import QSettings

    import test_ux6_analytics as ux6

    for name in ("ux132_default_tooltip_project.npa", "ux132_default_tooltip_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux132_default_tooltip_project.npa"), controller.statusMessage
    return controller


def test_old_project_with_default_tooltip_charts_opens_with_the_same_visuals(tmp_path: Path) -> None:
    """tests/fixtures/ux132_default_tooltip_project.npa was written by the fix37 code (before UX9.4): a column, a line, a pie and a donut
    (Region / Sales, 9 synthetic rows), all of Tooltip type Default. It opens with the series fix37 drew (ux132_..._expected_fix37.json,
    the same as plain-Python sums of the rows) and with no tooltip key saved on any visual."""
    import json

    saved = json.loads((FIXTURES / "ux132_default_tooltip_project.npa").read_text(encoding="utf-8"))
    assert not [key for v in saved["report"]["pages"][0]["visuals"] for key in v if "tooltip" in key]  # written before the popup existed
    controller = _open_default_tooltip_project(tmp_path)
    expected = json.loads((FIXTURES / "ux132_default_tooltip_expected_fix37.json").read_text(encoding="utf-8"))
    by_region = {region: float(_sum(3, lambda r, g=region: r[0] == g)) for region in ux85.REGIONS}  # plain Python on ROWS
    for title in ("by region", "line by region", "pie by region", "donut by region"):
        got = {row["label"]: float(row["value"]) for row in controller.visualSeries(title)}
        assert got == by_region == {row["label"]: float(row["value"]) for row in expected[title]}, title
        assert controller.visualTooltipPageId(title) == "", title
        assert controller.defaultTooltipContent(title, "East")["ok"] is True, title  # Type Default: the popup text is available


def test_ui_old_default_tooltip_project_shows_no_popup_until_hovered(tmp_path: Path) -> None:
    controller = _open_default_tooltip_project(tmp_path)
    win = ux85._Win(controller)
    try:
        win.settle(0.6)
        assert _popup_text(win) is None and not win.popup_open("tooltipPopup"), "no popup before any hover"
        labels = [row["label"] for row in controller.visualSeries("by region")]
        win.hover(win.column_point("chartCard_by region", labels.index("East"), len(labels)), wait=0.0)
        assert _wait_until(win, lambda: _popup_text(win) is not None), "the Default popup did not open within 10 s"
        assert _popup_text(win) == f"Region: East\nSales: {_fmt(_sum(3, lambda r: r[0] == 'East'))}"
        assert not win.popup_open("tooltipPopup")
        _away(win)
        assert _wait_until(win, lambda: _popup_text(win) is None), "the popup stayed after the pointer left"
    finally:
        win.close()
