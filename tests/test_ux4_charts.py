"""UX4.3: stacked charts with a category and several values, small multiples, a date axis on large tables.

Drives the real StudioController and the real ChartCard (offscreen) on the synthetic rows of tools/ui_charts.py.
Expected figures come from the CSV rows, never from the paint code.
"""

from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tools import ui_charts
from tools.ui_charts import CELL, _list_property, _settle

from test_ux3_charts_stacked import _canvas_image, _chromatic, studio  # noqa: F401  (the studio fixture)

STACKED = ["stackedColumn", "stackedBar", "column100", "bar100"]
TWO_BY_CATEGORY_CSV = "Region,Sales,Cost\nA,10,4\nA,2,1\nB,5,2\nC,7,3\n"


def _controller(tmp_path: Path, csv_text: str) -> StudioController:
    app = QApplication.instance() or QApplication(["ux4 charts"])
    source = tmp_path / "sales.csv"
    source.write_text(csv_text, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


# ------------------------------------------------------------------ Part A: a category and two values

@pytest.mark.parametrize("v_type", STACKED)
def test_category_and_two_values_give_a_segment_per_value_per_category(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path, TWO_BY_CATEGORY_CSV)
    controller.add_visual(v_type, "two values", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    series = controller.visualSeries("two values")
    # UX5.5 CG-001: a text axis is sorted by the first value field, largest first (Sales 12, 7, 5; Learn, "Change how a chart is
    # sorted in a Power BI report"; from docs, not measured)
    assert [row["label"] for row in series] == ["A", "C", "B"]
    assert [[(s["label"], s["value"]) for s in row["segments"]] for row in series] == [
        [("Sales", 12.0), ("Cost", 5.0)], [("Sales", 7.0), ("Cost", 3.0)], [("Sales", 5.0), ("Cost", 2.0)]]
    assert [row["value"] for row in series] == [17.0, 10.0, 7.0]


def test_clustered_column_with_category_and_two_values_draws_a_series_per_value(tmp_path: Path) -> None:
    """UX5.5 CG-002 changes the UX4.3 expectation (it pinned one series): Power BI draws one clustered series per value
    field, each with its own sum per category (Learn, clustered column charts; from docs, not measured)."""
    controller = _controller(tmp_path, TWO_BY_CATEGORY_CSV)
    controller.add_visual("column", "clustered", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    series = controller.visualSeries("clustered")
    assert [[(s["label"], s["value"]) for s in row["segments"]] for row in series] == [
        [("Sales", 12.0), ("Cost", 5.0)], [("Sales", 7.0), ("Cost", 3.0)], [("Sales", 5.0), ("Cost", 2.0)]]  # largest Sales first (UX5.5 CG-001)


@pytest.mark.parametrize("v_type", STACKED)
def test_category_and_two_values_render_two_segments_per_bar_and_a_legend(studio, v_type) -> None:  # noqa: F811
    run, _ = studio
    run.clear()
    title = f"UX43 {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well("X-axis", "Region")
    run.controller.add_field_to_well("Y-axis", "Sales")
    run.controller.add_field_to_well("Y-axis", "Cost")
    run.controller.set_visual_property("show_legend", True)
    _settle(run.app, 0.6)
    series = run.controller.visualSeries(title)
    assert len(series) == 4 and all(len(row["segments"]) == 2 for row in series)
    card, plot, image, scale = _canvas_image(run, title)
    entries = [dict(e) for e in _list_property(card, "legendEntries") if isinstance(e, dict)]
    assert [e["text"] for e in entries] == ["Sales", "Cost"], entries
    assert entries[0]["colour"] != entries[1]["colour"]
    import numpy as np
    from ui_contrast import image_channels

    rgb = image_channels(image)[:, :, [2, 1, 0]].astype(int)
    for entry in entries:  # pixel colour count: each value's colour is painted (once per bar, at least 4 bars)
        colour = np.array([int(entry["colour"][i:i + 2], 16) for i in (1, 3, 5)])
        close = (np.abs(rgb - colour).max(axis=2) <= 6)
        assert close.sum() > 200, (entry, int(close.sum()))
    mask = _chromatic(image)
    assert mask.mean() > 0.1
    run.clear()


# ------------------------------------------------------------------ UX4.3 r2: the legend is on by default for two values

@pytest.mark.parametrize("v_type", STACKED)
def test_stacked_legend_is_on_by_default_with_two_values_and_follows_the_wells(studio, v_type) -> None:  # noqa: F811
    run, _ = studio
    run.clear()
    title = f"UX43 legend {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well("X-axis", "Region")
    run.controller.add_field_to_well("Y-axis", "Sales")
    visual = next(v for v in run.controller._active_page()["visuals"] if v.get("title") == title)
    assert visual.get("show_legend") is False  # one value, no Legend field
    run.controller.add_field_to_well("Y-axis", "Cost")  # no set_visual_property("show_legend", ...) call anywhere
    _settle(run.app, 0.6)
    assert visual["show_legend"] is True
    card, plot, image, scale = _canvas_image(run, title)
    entries = [dict(e) for e in _list_property(card, "legendEntries") if isinstance(e, dict)]
    assert [e["text"] for e in entries] == ["Sales", "Cost"], entries
    run.controller.remove_field_from_well("Y-axis", "Cost")
    assert visual["show_legend"] is False
    run.controller.add_field_to_well("Y-axis", "Cost")
    assert visual["show_legend"] is True
    run.controller.set_visual_property("show_legend", False)  # the user's own toggle wins, also over a later add
    run.controller.remove_field_from_well("Y-axis", "Cost")
    run.controller.add_field_to_well("Y-axis", "Cost")
    assert visual["show_legend"] is False and visual["show_legend_user_set"] is True
    run.clear()


@pytest.mark.parametrize("v_type", STACKED)
def test_blank_category_is_labelled_blank_in_a_stacked_chart(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path, "Region,Sales,Cost\nA,10,4\n,5,2\n")
    controller.add_visual(v_type, "blank cat", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    assert sorted(row["label"] for row in controller.visualSeries("blank cat")) == ["(Blank)", "A"]  # (from docs, not measured)


def test_blank_small_multiples_panel_is_titled_blank(tmp_path: Path) -> None:
    controller = _controller(tmp_path, "Region,Product,Sales\nA,P1,10\n,P1,5\n")
    controller.add_visual("column", "blank panel", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Small multiples", "Region")
    assert sorted(p["label"] for p in controller.visualPanels("blank panel")["panels"]) == ["(Blank)", "A"]


# ------------------------------------------------------------------ NEW-8: two values, no category

@pytest.mark.parametrize("v_type", ["stackedColumn", "stackedBar"])
def test_two_values_no_category_has_a_legend_and_a_category_label(studio, v_type) -> None:  # noqa: F811
    run, charts = studio
    run.clear()
    title = f"UX43 nocat {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well("Y-axis", "Sales")
    run.controller.add_field_to_well("Y-axis", "Cost")
    run.controller.set_visual_property("show_legend", True)
    _settle(run.app, 0.6)
    card, plot, image, scale = _canvas_image(run, title)
    entries = [dict(e) for e in _list_property(card, "legendEntries") if isinstance(e, dict)]
    assert [e["text"] for e in entries] == ["Sales", "Cost"], entries
    series = run.controller.visualSeries(title)
    assert [row["label"] for row in series] == ["(Blank)"]  # the blank category, as Power BI (from docs, not measured)
    run.clear()


# ------------------------------------------------------------------ Part C: Small multiples

def _items_named(root, prefix):
    from tools.ui_charts import _items
    return [item for item in _items(root) if str(item.objectName()).startswith(prefix)]


def test_small_multiples_controller_panels_have_the_right_sums(tmp_path: Path) -> None:
    csv_text = "Region,Product,Sales\n" + "".join(
        f"{region},{product},{amount}\n" for region, product, amount in [
            ("North", "P1", 10), ("North", "P2", 5), ("South", "P1", 7), ("East", "P1", 3),
            ("East", "P2", 4), ("West", "P2", 8), ("West", "P1", 1), ("West", "P1", 2)])
    controller = _controller(tmp_path, csv_text)
    controller.add_visual("column", "multiples", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Small multiples", "Region")
    result = controller.visualPanels("multiples")
    assert result["more"] == 0
    panels = {p["label"]: {row["label"]: row["value"] for row in p["series"]} for p in result["panels"]}
    assert list(panels) == ["East", "North", "South", "West"]  # alphabetical, no model sort order
    assert panels == {
        "East": {"P1": 3.0, "P2": 4.0}, "North": {"P1": 10.0, "P2": 5.0},
        "South": {"P1": 7.0}, "West": {"P1": 3.0, "P2": 8.0}}


def test_small_multiples_pages_after_nine_panels(tmp_path: Path) -> None:
    csv_text = "Region,Product,Sales\n" + "".join(f"R{i:02d},P1,{i + 1}\n" for i in range(12))
    controller = _controller(tmp_path, csv_text)
    controller.add_visual("bar", "many", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Small multiples", "Region")
    result = controller.visualPanels("many")
    assert len(result["panels"]) == 9 and result["more"] == 3


# UX6.2 changes the UX4.3 expectation (it pinned a refusal on the stacked, 100%, area and scatter types): Power BI offers the Small
# multiples well on bar, column, line, area and combo charts, and the plan asks for ribbon and scatter too (Learn, "Create small
# multiples in Power BI"; from docs, not measured). Only the types without an axis keep the refusal.
@pytest.mark.parametrize("v_type", ["pie", "donut", "treemap", "funnel", "waterfall"])
def test_other_types_keep_the_small_multiples_refusal(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path, TWO_BY_CATEGORY_CSV)
    controller.add_visual(v_type, "other", 40, 40, 360, 240)
    assert "Small multiples" not in [well["name"] for well in controller.activeVisualWells]
    controller.add_field_to_well("Small multiples", "Region")
    assert not controller._active_page()["visuals"][-1].get("fields", {}).get("Small multiples")


@pytest.mark.parametrize("v_type", ["column", "bar", "line"])
def test_small_multiples_render_a_grid_with_one_shared_axis(studio, v_type) -> None:  # noqa: F811
    run, _ = studio
    run.clear()
    title = f"UX43 sm {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well("X-axis", "Product")
    run.controller.add_field_to_well("Y-axis", "Sales")
    run.controller.add_field_to_well("Small multiples", "Region")
    _settle(run.app, 0.9)
    expected = {}
    for row in run.rows:
        expected[row["Region"]] = expected.get(row["Region"], 0) + float(row["Sales"])
    panels = run.controller.visualPanels(title)["panels"]
    assert [p["label"] for p in panels] == sorted(expected) and len(panels) == 4
    for panel in panels:
        assert round(sum(r["value"] for r in panel["series"]), 2) == round(expected[panel["label"]], 2)
    from tools.ui_charts import _find_card

    card = _find_card(run.window, title)
    loaders = _items_named(card, "smallMultiplePanel_")
    assert len(loaders) == 4
    cards = [loader.property("item") for loader in loaders]
    assert all(c is not None for c in cards)
    assert [c.property("title") for c in cards] == sorted(expected)
    _settle(run.app, 0.5)
    ticks = [list(c.property("valueTickTexts").toVariant()) if hasattr(c.property("valueTickTexts"), "toVariant")
             else list(c.property("valueTickTexts")) for c in cards]
    assert ticks[0] and all(t == ticks[0] for t in ticks), ticks  # one shared value axis
    assert list(_list_property(card, "valueTickTexts")) == ticks[0]  # the card reports the shared axis (chart tool)
    # the panels lie in 2 columns and 2 rows, inside the card
    xs = sorted({round(loader.mapToItem(card, 0, 0).x()) for loader in loaders})
    ys = sorted({round(loader.mapToItem(card, 0, 0).y()) for loader in loaders})
    assert len(xs) == 2 and len(ys) == 2
    assert not _items_named(card, "smallMultiplesMore")[0].isVisible()
    run.clear()


# ------------------------------------------------------------------ Part D: a Date axis on a large table

def _large_dates_csv(path: Path, first: str, days: int, rows: int = 1500) -> list[tuple[str, float]]:
    """Synthetic table above the (patched) large-file threshold; returns (iso day, amount) per row."""
    import csv
    import datetime
    import random

    rnd = random.Random(7)
    start = datetime.date.fromisoformat(first)
    data = []
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "region", "product", "amount", "qty", "order_date", "is_paid"])
        for i in range(rows):
            day = (start + datetime.timedelta(days=rnd.randrange(days))).isoformat()
            amount = rnd.randrange(1, 500)
            data.append((day, float(amount)))
            writer.writerow([i + 1, "N", "P", amount, 1, day, "TRUE"])
    return data


def _store_column_chart(tmp_path: Path, first: str, days: int):
    from tests.test_controller_dax_route_app import import_store_controller

    QApplication.instance() or QApplication(["ux4 store dates"])
    csv_path = tmp_path / "sales.csv"
    data = _large_dates_csv(csv_path, first, days)
    controller, _store = import_store_controller(csv_path, tmp_path)
    assert controller.create_measure("Sum Amount", "SUM(sales[amount])")
    assert controller.create_measure("Avg Amount", "AVERAGE(sales[amount])")
    return controller, data


def _plot(controller, title: str, measure: str) -> list[dict]:
    controller.add_visual("column", title, 0, 0, 300, 200)
    controller.add_field_to_well("X-axis", "order_date")
    controller.add_field_to_well("Y-axis", f"__dax_measure__:{measure}")
    controller._report_filter_context_cache.clear()
    return controller.visualSeries(title)


def test_large_table_date_axis_groups_by_year(tmp_path: Path) -> None:
    controller, data = _store_column_chart(tmp_path, "2022-01-01", 900)
    series = _plot(controller, "years", "Sum Amount")
    years = sorted({day[:4] for day, _ in data})
    assert len(years) > 1
    assert [row["label"] for row in series] == years  # one bar per Year, no daily points
    for row in series:
        assert row["value"] == sum(a for day, a in data if day[:4] == row["label"])
    # a measure that is not a sum is asked again for each year (an average of day totals would be wrong)
    averages = _plot(controller, "years avg", "Avg Amount")
    for row in averages:
        amounts = [a for day, a in data if day[:4] == row["label"]]
        assert abs(row["value"] - sum(amounts) / len(amounts)) < 1e-6
    controller._close_project_store()


def test_large_table_date_axis_in_one_year_groups_by_month_in_calendar_order(tmp_path: Path) -> None:
    controller, data = _store_column_chart(tmp_path, "2024-01-01", 300)
    series = _plot(controller, "months", "Sum Amount")
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    expected = {}
    for day, amount in data:
        month = names[int(day[5:7]) - 1]
        expected[month] = expected.get(month, 0) + amount
    assert [row["label"] for row in series] == [m for m in names if m in expected]
    assert {row["label"]: row["value"] for row in series} == expected
    controller._close_project_store()


@pytest.mark.parametrize("v_type", ["column", "bar"])
def test_small_multiples_at_the_default_card_size_drop_the_axis_labels(studio, v_type) -> None:  # noqa: F811
    run, _ = studio
    run.clear()
    title = f"UX43 smsmall {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, 300, 230)
    _settle(run.app, 0.2)
    run.controller.add_field_to_well("X-axis", "Product")
    run.controller.add_field_to_well("Y-axis", "Sales")
    run.controller.add_field_to_well("Small multiples", "Region")
    _settle(run.app, 1.0)
    from tools.ui_charts import _find_card

    card = _find_card(run.window, title)
    loaders = _items_named(card, "smallMultiplePanel_")
    assert len(loaders) == 4
    for loader in loaders:
        panel = loader.property("item")
        assert loader.width() >= 110  # a panel keeps its minimum width (the columns that fit)
        assert not panel.property("showXAxis") and not panel.property("showYAxis")  # compact: title and bars only
    run.clear()
