"""UX33.A1 (OI-799): a Text column with a cell that is not a number is counted, never added up.

Expected values are counted and added by hand. A Text column of only numbers is still added up on a small table; a large
table cannot add up a Text column, so it keeps counting there (its own open row)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, QSettings, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow  # noqa: F401 - so the root object is a QQuickWindow
from PySide6.QtWidgets import QMessageBox

import test_ux11_store_relationship as star
from analytics_studio import file_import
from analytics_studio.controller import StudioController
from ux28_b4_large_pair import pair, settle

COL = "Account Balance"
MIXED = f"q,{COL}\na,5\nb,7\nc,x\n"
NUMBERS = f"q,{COL}\na,5\nb,7\nc,8\n"
SIZES = ("small", "large")
CARDS = {"card", "multiRowCard"}


def sides(text: str, typed: str | None = None):
    app, small, large = pair(text)
    assert large._store_tables_loaded() and not small._store_tables_loaded()
    if typed:
        for controller in (small, large):
            controller.setColumnType(COL, typed)
            settle(app, controller)
    return app, {"small": small, "large": large}


def add(controller, vtype: str, title: str, wells) -> dict:
    star.add(controller, vtype, title, [(well, "sales", field) for well, field in wells])
    return next(v for v in controller._active_page()["visuals"] if v["title"] == title)


def read(app, controller, getter: str, title: str):
    return star.pump(app, controller, lambda c: getattr(c, getter)(title))


def points(data) -> dict:
    return {p["label"]: p["value"] for p in data}


def cells(data) -> dict:
    return {row["values"][0]: row["values"][1] for row in data["rows"]}


def reopen(app, controller, tmp_path: Path, name: str) -> StudioController:
    path = tmp_path / f"{name}.npa"
    assert controller._save_to(path), controller.statusMessage
    large = controller._store_tables_loaded()
    if large:
        controller._close_project_store()
    again = StudioController(app, QSettings(str(tmp_path / f"{name}.ini"), QSettings.Format.IniFormat))
    (tmp_path / name).mkdir()
    again._effective_app_data_dir = lambda: str(tmp_path / name)
    with patch("analytics_studio.controller.QMessageBox"):
        assert again.open_project_path(path), again.statusMessage
    settle(app, again)
    assert again._store_tables_loaded() == large
    return again


@pytest.mark.parametrize("size", SIZES)
def test_every_visual_counts_a_text_column_with_a_word(size):
    app, both = sides(MIXED)
    c = both[size]
    add(c, "card", "card", [("Fields", COL)])
    data = read(app, c, "visualCardData", "card")
    assert (data["value"], data["aggregation"]) == ("3", "Count")
    assert c.visualFieldAggregation("Fields", COL) == "Count"
    add(c, "multiRowCard", "multi", [("Fields", COL)])  # a Text field alone: the card lists its values
    assert [row["title"] for row in read(app, c, "visualCardData", "multi")["rows"]] == ["5", "7", "x"]
    add(c, "card", "two", [("Fields", "q"), ("Fields", COL)])
    tile = read(app, c, "visualCardData", "two")["tiles"][1]
    assert (tile["value"], tile["aggregation"]) == ("3", "Count")
    for vtype, wells in (("column", [("X-axis", "q"), ("Y-axis", COL)]), ("line", [("X-axis", "q"), ("Y-axis", COL)]),
                         ("pie", [("Legend", "q"), ("Y-axis", COL)])):
        add(c, vtype, vtype, wells)
        assert points(read(app, c, "visualSeries", vtype)) == {"a": 1, "b": 1, "c": 1}, vtype
        assert c.visualFieldAggregation("Y-axis", COL) == "Count"
    add(c, "matrix", "matrix", [("Rows", "q"), ("Values", COL)])
    assert cells(read(app, c, "visualMatrixData", "matrix")) == {"a": "1", "b": "1", "c": "1"}
    add(c, "table", "table", [("Fields", "q"), ("Fields", COL)])
    assert cells(read(app, c, "visualTableData", "table")) == {"a": "5", "b": "7", "c": "x"}  # a table lists the cells
    add(c, "gauge", "gauge", [("Value", COL)])
    assert read(app, c, "visualGaugeData", "gauge")["value"] == 3
    add(c, "kpi", "kpi", [("Indicator", COL), ("Trend axis", "q")])
    assert read(app, c, "visualKpiData", "kpi")["value"] == 1  # the last point of the trend


@pytest.mark.parametrize("size", SIZES)
def test_blanks_are_not_counted_and_a_filter_that_hides_the_word_keeps_the_count(size):
    app, both = sides(f"q,{COL}\na,5\nb,\nc,x\nd,7\n")
    c = both[size]
    add(c, "card", "card", [("Fields", COL)])
    assert read(app, c, "visualCardData", "card")["value"] == "3"
    table_id = c._active_model_table_id()
    c._active_page().setdefault("filters", []).append(
        {"table_id": table_id, "column": "q", "clauses": [{"operator": "not_equals", "value": "c"}], "logic": "and"})
    c._report_filter_context_cache.clear()
    add(c, "column", "column", [("X-axis", "q"), ("Y-axis", COL)])
    data = read(app, c, "visualCardData", "card")
    assert (data["value"], data["aggregation"]) == ("2", "Count")
    assert points(read(app, c, "visualSeries", "column")).get("a") == 1


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("word", ["Sum", "Average"])
def test_picking_sum_or_average_is_refused_in_words_and_changes_nothing(size, word):
    app, both = sides(MIXED)
    c = both[size]
    visual = add(c, "column", "column", [("X-axis", "q"), ("Y-axis", COL)])
    c.selectVisual("column")
    before = json.dumps(visual, default=str)
    c._dirty = False
    c.set_field_aggregation("Y-axis", COL, word)
    assert c.statusMessage == (
        f"{COL} is a text column, so it can only be counted. Change its type to a number to add it up.")
    assert json.dumps(visual, default=str) == before and not c._dirty
    assert c.visualFieldAggregation("Y-axis", COL) == "Count"


@pytest.mark.parametrize("size", SIZES)
def test_a_saved_sum_on_a_text_column_opens_as_count_and_works_again_for_numbers(size, tmp_path):
    app, both = sides(MIXED)
    c = both[size]
    visual = add(c, "card", "card", [("Fields", COL)])
    visual["field_aggregations"] = {COL: "sum"}  # what the old code saved
    again = reopen(app, c, tmp_path, "old")
    again.selectVisual("card")
    data = read(app, again, "visualCardData", "card")
    assert (data["value"], data["aggregation"]) == ("3", "Count")
    saved = next(v for v in again._active_page()["visuals"] if v["title"] == "card")
    assert saved["field_aggregations"] == {COL: "sum"}  # not rewritten
    if size == "small":  # x becomes a number in the source: the saved Sum is back
        path = Path(next(s for s in again._project["data_sources"])["path"])
        path.write_text(MIXED.replace("x", "9"))
        again.refresh_source()
        data = read(app, again, "visualCardData", "card")
        assert (data["value"], data["aggregation"]) == ("21", "Sum")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("body,total", [(NUMBERS, "20"), (f"q,{COL}\na,AED 1200\nb,(500)\n", "700"),
                                        (f'q,{COL}\na,"AED 1,200"\nb,(500)\n', "700")])
def test_a_text_column_of_only_numbers_keeps_its_result_and_saves_no_aggregation(size, body, total, tmp_path):
    app, both = sides(body)
    c = both[size]
    assert c._active_column_type_map()[COL] == "text" or body == NUMBERS
    if body == NUMBERS:
        c.setColumnType(COL, "text")
        settle(app, c)
    visual = add(c, "card", "card", [("Fields", COL)])
    assert visual.get("field_aggregations", {}) == {}
    again = reopen(app, c, tmp_path, "numbers")
    data = read(app, again, "visualCardData", "card")
    rows = str(body.count("\n") - 1)
    assert (data["value"], data["aggregation"]) == ((total, "Sum") if size == "small" else (rows, "Count"))


@pytest.mark.parametrize("size", SIZES)
def test_add_then_change_the_type_to_a_number_and_the_card_shows_sum(size):
    app, both = sides(NUMBERS, typed="text")
    c = both[size]
    visual = add(c, "card", "card", [("Fields", COL)])
    assert visual.get("field_aggregations", {}) == {}
    c.setColumnType(COL, "whole_number")
    settle(app, c)
    data = read(app, c, "visualCardData", "card")
    assert (data["value"], data["aggregation"]) == ("20", "Sum")


@pytest.mark.parametrize("size", SIZES)
def test_a_picked_count_is_kept_when_the_column_becomes_a_number(size):
    app, both = sides(MIXED)
    c = both[size]
    visual = add(c, "card", "card", [("Fields", COL)])
    c.selectVisual("card")
    c._dirty = False
    c.set_field_aggregation("Fields", COL, "Count")  # the Count already shown is still a pick: it is saved
    assert visual["field_aggregations"] == {COL: "count"} and c._dirty
    c.setColumnType(COL, "whole_number")
    settle(app, c)
    data = read(app, c, "visualCardData", "card")
    assert data["aggregation"] == "Count", (data, c.statusMessage)


@pytest.mark.parametrize("size", SIZES)
def test_picking_the_sum_already_shown_changes_nothing(size):
    app, both = sides(NUMBERS, typed="text")
    c = both[size]
    c.setColumnType(COL, "whole_number")  # a large table shows Sum once the type is a number
    settle(app, c)
    visual = add(c, "card", "card", [("Fields", COL)])
    c.selectVisual("card")
    assert c.visualFieldAggregation("Fields", COL) == "Sum"
    before = json.dumps(visual.get("field_aggregations", {}))
    c._dirty = False
    c.set_field_aggregation("Fields", COL, "Sum")
    assert json.dumps(visual.get("field_aggregations", {})) == before and not c._dirty


@pytest.mark.parametrize("size", SIZES)
def test_a_number_column_and_measures_are_unchanged_beside_a_counted_text_column(size):
    app, both = sides(f"q,{COL},n\na,5,1\nb,7,2\nc,x,4\n")
    c = both[size]
    c.create_measure("S", "SUM(sales[n])")
    c.create_measure("K", f"COUNTA(sales[{COL}])")
    visual = add(c, "card", "card", [("Fields", "n"), ("Fields", COL)])
    visual["field_aggregations"][COL] = "sum"  # an older save
    tiles = read(app, c, "visualCardData", "card")["tiles"]
    assert [(t["value"], t["aggregation"]) for t in tiles] == [("7", "Sum"), ("3", "Count")]
    for title, measure, value in (("s", "S", "7"), ("k", "K", "3")):  # one measure to a card
        add(c, "card", title, [("Fields", f"__dax_measure__:{measure}")])
        data = read(app, c, "visualCardData", title)
        assert (data["value"], data["aggregation"]) == (value, "Measure"), data


@pytest.mark.parametrize("size", SIZES)
def test_maps_count_the_text_column_and_small_multiples_too(size, tmp_path):
    app, both = sides(MIXED)
    c = both[size]
    boundary = tmp_path / "b.geojson"
    boundary.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"id": k},
         "geometry": {"type": "Polygon", "coordinates": [[[i, 0], [i + 1, 0], [i + 1, 1], [i, 0]]]}}
        for i, k in enumerate("abc")]}))
    star.add(c, "shapeMap", "map", [("Location", "sales", "q"), ("Values", "sales", COL)],
             shape_map_file=str(boundary), shape_map_key="id")
    assert [d["value"] for d in read(app, c, "visualShapeMapData", "map")] == [1, 1, 1]
    add(c, "column", "panels", [("X-axis", "q"), ("Y-axis", COL), ("Small multiples", "q")])
    panels = read(app, c, "visualPanels", "panels")["panels"]
    assert [points(p["series"]) for p in panels] == [{"a": 1}, {"b": 1}, {"c": 1}]


@pytest.mark.parametrize("size", SIZES)
def test_the_table_of_the_field_decides_in_a_chart_over_two_tables(size, tmp_path):
    app = pair("q\n1\n")[0]
    controller = StudioController(app, QSettings(str(tmp_path / "two.ini"), QSettings.Format.IniFormat))
    controller._effective_app_data_dir = lambda: str(tmp_path)
    customers = star._write(tmp_path / "customers.csv",
                            [["CustomerID", "Segment"], ["C1", "Retail"], ["C2", "Retail"], ["C3", "Trade"]])
    sales = star._write(tmp_path / "sales.csv", [["CustomerID", COL], ["C1", "5"], ["C2", "x"], ["C3", "7"],
                                                 ["C1", "8"], ["C2", "9"], ["C3", "y"]])
    assert controller._commit_import(customers, file_import.parse_file(customers))
    if size == "large":
        with patch.object(file_import, "MAX_DATA_ROWS", 4), \
                patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=star.LargeDialog), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch.object(StudioController, "_run_store_summary_dialog", lambda *a: None):
            assert controller._import_file_path(sales), controller.statusMessage
            settle(app, controller)
    else:
        assert controller._commit_import(sales, file_import.parse_file(sales))
    assert controller._store_tables_loaded() == (size == "large")
    star.relate(controller)
    star.add(controller, "column", "c", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", COL)])
    assert points(read(app, controller, "visualSeries", "c")) == {"Retail": 4, "Trade": 2}, controller.statusMessage
    assert controller.visualFieldAggregation("Y-axis", COL) == "Count"


@pytest.mark.parametrize("size", SIZES)
def test_the_pill_and_the_menu_show_count_after_sum_is_picked(size):
    app, both = sides(MIXED)
    c = both[size]
    add(c, "column", "column", [("X-axis", "q"), ("Y-axis", COL)])
    c.selectVisual("column")
    c._dirty = False
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml")))
    window = component.createWithInitialProperties({"studioController": c})
    assert window is not None, "\n".join(error.toString() for error in component.errors())

    def items(item):
        yield item
        for child in item.childItems():
            yield from items(child)

    try:
        window.show()
        c.setCurrentView("Report")
        app.processEvents()
        pill = next(i for i in items(window.contentItem())
                    if i.objectName() == "visualFieldAggregation" and i.isVisible())
        assert pill.property("text") == "Count"
        pill.click()
        app.processEvents()
        menu = window.findChild(QObject, "visualAggregationMenu")
        assert menu.property("aggregation") == "Count"
        menu.chooseAggregation("Sum")
        app.processEvents()
        assert menu.property("aggregation") == "Count"
        assert menu.property("targetButton").property("text") == "Count"
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
