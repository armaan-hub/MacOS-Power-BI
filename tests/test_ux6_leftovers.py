"""UX6.1: the gaps UX5 left open (CL and CG rows). Each test failed on fix37 before its fix.

Expected values come from a named Power BI rule or are computed in plain Python from the synthetic rows, never from the code under test.
"""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux6 leftovers"])


# ---- CL-006 / CL-020: the formula bar after a Changed Type ----

@pytest.mark.parametrize("aggregation", [
    {"operation": "sum", "column": "Qty", "new_name": "Total"},
    {"operation": "average", "column": "Qty", "new_name": "Total"},
    {"operation": "count_rows", "new_name": "Rows"},
])
def test_group_by_after_changed_type_has_an_m_formula(aggregation) -> None:
    """CL-006 / CL-020. Group By after a Changed Type to a number: the writer adds `type number` from the column type, the parsed step then
    carried an m_type the saved step lacked, and the round-trip probe said "The editor would change this step" (the formula bar read
    "M formula unavailable"). Power BI shows the step's M text ((from docs, not measured))."""
    from analytics_studio.power_query_m import m_compatibility_issues, steps_to_m_script

    steps = [
        {"op": "promote_headers"},
        {"op": "transform_column_types", "columns": [["Qty", "whole_number"]]},
        {"op": "group_by", "columns": ["Region"], "aggregations": [aggregation]},
    ]
    types = {"Region": "text", "Qty": "text"}
    assert m_compatibility_issues(steps, initial_column_types=types, query_name="Q") == []
    assert "Table.Group" in steps_to_m_script(steps, "Q", initial_column_types=types)


# ---- CL-003: Merge Columns merges in the order the columns were ticked ----

def _merge_dialog(app):
    from analytics_studio.file_import import ImportCandidate
    from analytics_studio.local_table_dialogs import TransformDataDialog

    rows = [{"Code": "A1", "Region": "North"}, {"Code": "B2", "Region": "South"}]
    dialog = TransformDataDialog(ImportCandidate("inline", ["Code", "Region"], rows, {}, []))
    dialog.resize(1200, 700)
    dialog.show()
    app.processEvents()
    return dialog


def _tick(dialog, *names) -> None:
    from PySide6.QtCore import Qt

    lst = dialog.keep_columns_list
    for name in names:
        for index in range(lst.count()):
            if lst.item(index).text() == name:
                lst.item(index).setCheckState(Qt.CheckState.Checked)


def test_merge_columns_follows_the_order_the_columns_were_ticked(app) -> None:
    """CL-003. Region is ticked first, then Code, which sits left of it: the merged text is `North A1`, not `A1 North`.
    Power BI merges in the order the columns were selected ((from docs, not measured))."""
    dialog = _merge_dialog(app)
    dialog._select_ribbon_operation("merge_columns")
    app.processEvents()
    sub = dialog._operation_dialog
    assert sub is not None
    _tick(dialog, "Region", "Code")
    dialog.delimiter_edit.setText(" ")
    dialog.value_edit.setText("Merged")
    sub.ok_button.click()
    app.processEvents()
    step = dialog._steps[-1]
    assert step["op"] == "merge_columns" and step["columns"] == ["Region", "Code"]
    assert "Table.CombineColumns" in dialog.formula_bar.text() and '{"Region", "Code"}' in dialog.formula_bar.text()
    candidate = dialog._selected_preview_candidate()
    assert [row["Merged"] for row in candidate.rows] == ["North A1", "South B2"]   # plain Python on the two input rows
    dialog.reject()


def test_merge_columns_ticked_in_displayed_order_is_unchanged(app) -> None:
    dialog = _merge_dialog(app)
    dialog._select_ribbon_operation("merge_columns")
    app.processEvents()
    sub = dialog._operation_dialog
    _tick(dialog, "Code", "Region")
    dialog.delimiter_edit.setText("-")
    dialog.value_edit.setText("M")
    sub.ok_button.click()
    app.processEvents()
    assert dialog._steps[-1]["columns"] == ["Code", "Region"]
    assert [row["M"] for row in dialog._selected_preview_candidate().rows] == ["A1-North", "B2-South"]
    dialog.reject()


# ---- CL-016: a null cell is empty in the Data view and "(Blank)" on a chart axis ----

def test_data_view_shows_a_null_cell_as_empty_in_both_table_models(app) -> None:
    """CL-016. Power BI's Data view shows an empty cell for null (from docs, not measured; planner decision 2026-12-18); the text cell
    '' and the number 0 are not null and keep their own text."""
    from analytics_studio.controller import CsvTableModel

    model = CsvTableModel()
    model.replace_data(["Id", "Name", "Qty"], [{"Id": "1", "Name": None, "Qty": None}, {"Id": "2", "Name": "", "Qty": 0}], "t", {"Qty": "whole_number"})
    cells = [[model.data(model.index(r, c)) for c in range(3)] for r in range(2)]
    assert cells == [["1", "", ""], ["2", "", "0"]]


# ---- CL-018: the applied step of Split Column by Positions is named like Power BI's ----

def test_split_column_by_positions_step_is_named_split_column_by_position() -> None:
    """CL-018. The applied step is `Split Column by Position` (Power BI step list; (guess), from docs, not measured); the dialog title keeps
    `Split Column by Positions` (tests/test_ux207_ribbon_cleanup.py)."""
    from analytics_studio.power_query_step_names import power_bi_step_name

    assert power_bi_step_name({"op": "split_column_by_positions", "column": "Code", "positions": [0, 4]}) == "Split Column by Position"


# ---- Time and Date commands in the real editor (real input on the real widgets) ----

def test_time_menu_in_the_editor_with_a_real_header_click(app) -> None:
    """Click a cell of the column with the mouse, open the Transform > Time menu, run Hour: the column holds the plain-Python hours, the formula
    bar shows Time.Hour, and the Time menu is greyed on a text column. Saves a PNG of the editor (ux6_shots/ux6_1_time_editor.png)."""
    from pathlib import Path

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QToolButton

    from analytics_studio.file_import import ImportCandidate
    from analytics_studio.local_table_dialogs import TransformDataDialog

    stamps = ["2024-03-05 14:30:07", "2024-12-31 00:15:00", "2023-02-28 23:59:59"]
    rows = [{"Name": n, "When": s} for n, s in zip(["a", "b", "c"], stamps)]
    dialog = TransformDataDialog(ImportCandidate("inline", ["Name", "When"], rows, {}, []))
    dialog.resize(1280, 760)
    dialog.show()
    app.processEvents()
    try:
        assert dialog._add_step({"op": "transform_column_types", "columns": [["When", "datetime"]]})
        for column in (0, 1):
            rect = dialog.preview.visualRect(dialog.preview.model().index(0, column))
            QTest.mouseClick(dialog.preview.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
            app.processEvents()
            assert dialog._selected_preview_columns() == [["Name", "When"][column]]
            button = dialog.findChild(QToolButton, "powerQueryTransformTimeButton")
            assert button is not None
            dialog._column_command_menu_state(button.menu())
            hour = next(a for a in button.menu().actions() if a.objectName() == "pqColumnCommand_transform_time_hour")
            assert hour.isEnabled() == (column == 1)
        hour.trigger()
        app.processEvents()
        assert [row["When"] for row in dialog._preview_candidate.rows] == [14, 0, 23]
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "Time.Hour" in dialog.formula_bar.text()
        out = Path(os.environ.get("UX6_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux6_shots")
        out.mkdir(parents=True, exist_ok=True)
        assert dialog.grab().save(str(out / "ux6_1_time_editor.png"))
    finally:
        dialog.reject()


# ---- CL-019: Combine Files is on for a Folder source ----

def _folder_editor(app, tmp_path, kind="folder"):
    from analytics_studio.file_import import ImportCandidate
    from analytics_studio.folder_import import default_folder_options, parse_folder
    from analytics_studio.local_table_dialogs import TransformDataDialog

    folder = tmp_path / "monthly"
    folder.mkdir()
    (folder / "north.csv").write_text("id,amount\nN1,10\nN2,20\n", encoding="utf-8")
    (folder / "south.csv").write_text("id,amount\nS1,30\n", encoding="utf-8")
    options = default_folder_options()
    options.update(name_contains="north", sample_file="north.csv")
    candidate = parse_folder(folder, options)
    record = {"id": "src1", "name": "monthly", "query_name": "monthly", "kind": kind, "path": str(folder),
              "parser_options": dict(candidate.options), "transform_steps": []}
    calls: list[dict] = []

    def edit_source(source_record):
        calls.append(source_record)
        both = dict(options, name_contains="")   # the user widens the file filter in the combine dialog
        combined = parse_folder(folder, both)
        return combined, {**source_record, "parser_options": dict(combined.options)}

    from analytics_studio.transformations import source_column_types as source_types_of_candidate

    types = source_types_of_candidate(candidate)
    queries = [{"id": "src1", "name": "monthly", "display_name": "monthly", "candidate": candidate, "source_candidate": candidate,
                "source_column_types": types, "column_types": dict(types), "steps": [], "is_new_query": False, "is_new_source": False, "source_record": record}]
    def refresh(query_id, states, _parameters):   # the controller re-reads the folder with the staged options; the stub hands back the staged table
        return states[query_id]["source_candidate"], dict(types), {}

    dialog = TransformDataDialog(candidate, [], query_name="monthly", queries=queries, active_query_id="src1",
                                 edit_source_candidate=edit_source, refresh_candidate=refresh)
    dialog.resize(1280, 760)
    dialog.show()
    app.processEvents()
    return dialog, calls


def test_combine_files_is_enabled_for_a_folder_source_and_appends_the_files(app, tmp_path) -> None:
    """CL-019. Home > Combine Files on a Folder query opens the folder's combine recipe; after the user widens the filter the two files are
    appended with a Source.Name column (Power BI: Combine Files on a folder query, from docs, not measured). Rows are plain-Python expectations."""
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QToolButton

    dialog, calls = _folder_editor(app, tmp_path)
    try:
        button = dialog.findChild(QToolButton, "powerQueryCombineFilesButton")
        assert button.isEnabled() and "Source.Name" in button.toolTip()
        assert dialog._preview_candidate.headers == ["Source.Name", "id", "amount"]
        assert [r["Source.Name"] for r in dialog._preview_candidate.rows] == ["north.csv", "north.csv"]
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        app.processEvents()
        assert len(calls) == 1, dialog.error_label.text()
        rows = [(r["Source.Name"], r["id"], r["amount"]) for r in dialog._preview_candidate.rows]
        assert sorted(rows) == [("north.csv", "N1", "10"), ("north.csv", "N2", "20"), ("south.csv", "S1", "30")]
    finally:
        dialog.reject()


def test_combine_files_stays_greyed_for_a_file_source(app, tmp_path) -> None:
    from PySide6.QtWidgets import QToolButton

    dialog, _calls = _folder_editor(app, tmp_path, kind="csv")
    try:
        button = dialog.findChild(QToolButton, "powerQueryCombineFilesButton")
        assert not button.isEnabled() and "needs a Folder source" in button.toolTip()
    finally:
        dialog.reject()


# ---- CG-001 (rest): a measure on a pie or donut is sorted largest first ----

@pytest.mark.parametrize("v_type", ["pie", "donut"])
def test_pie_with_a_measure_is_sorted_largest_first(tmp_path, v_type) -> None:
    """CG-001. A pie or donut with a Legend field and a measure: slices largest first (Learn, "Change how a chart is sorted in a Power BI
    report", from docs, not measured). The measure path listed them alphabetically. Expected totals: plain Python on the synthetic rows."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from analytics_studio.controller import _visual_measure_binding
    from test_ux2_chart_axis_wells import _chart, _controller

    csv_text = "Region,Sales\nEast,10\nEast,5\nNorth,100\nSouth,40\nWest,20\nWest,25\n"
    controller = _controller(tmp_path, csv_text)
    series = _chart(controller, v_type, f"CG001 {v_type}", [("Legend", "Region"), ("Y-axis", _visual_measure_binding("Total Sales"))])
    totals: dict[str, float] = {}
    for line in csv_text.splitlines()[1:]:
        region, sales = line.split(",")
        totals[region] = totals.get(region, 0.0) + float(sales)
    assert [(row["label"], row["value"]) for row in series] == sorted(totals.items(), key=lambda item: -item[1])
    assert [row["label"] for row in series] != sorted(totals)


# ---- Part C: an old project opens with the same values ----

def test_old_project_opens_with_the_same_cell_values(app, tmp_path) -> None:
    """tests/fixtures/ux61_old_project.npa was written by fix37 code before the UX6.1 commits (synthetic, 3 rows): Changed Type, Merge Columns
    (Region, Tag), Split Column by Positions, Text After Delimiter on a value with and without the delimiter. It must open on this branch
    with the cells fix37 gave (ux61_old_expected.json, written by that run): the saved Merge Columns step keeps its saved column order
    (Region, Tag), and every saved step still has an M text (CL-006 probe change)."""
    import json
    import shutil
    from pathlib import Path

    from analytics_studio.controller import StudioController
    from analytics_studio.power_query_m import m_compatibility_issues

    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("ux61_old_project.npa", "ux61_old_source.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    expected = json.loads((fixtures / "ux61_old_expected.json").read_text(encoding="utf-8"))
    controller = StudioController()
    assert controller.open_project_path(tmp_path / "ux61_old_project.npa"), controller.statusMessage
    table = controller._project["model"]["tables"][0]
    candidate = controller._loaded_candidates[table["source_id"]]
    assert list(candidate.headers) == expected["headers"]
    assert [{h: row[h] for h in candidate.headers} for row in candidate.rows] == expected["rows"]
    assert table["column_types"] == expected["types"]
    steps = controller._project["data_sources"][0]["transform_steps"]
    assert [s["op"] for s in steps] == ["transform_column_types", "merge_columns", "split_column_by_positions", "extract_text_by_delimiter"]
    assert steps[1]["columns"] == ["Region", "Tag"]
    assert m_compatibility_issues(steps, initial_column_types={h: "text" for h in ["Id", "Region", "Code", "Qty", "Tag", "When"]}, query_name="Q") == []


# ---- CG-010: a scatter and a map aggregate like Power BI (sums by default) ----

_SCATTER_CSV = "Region,Channel,Sales,Cost\nEast,Online,100,40\nEast,Store,50,20\nWest,Online,30,10\nWest,Store,70,35\nNorth,Online,10,5\n"


def _scatter_points(tmp_path, fields):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, _SCATTER_CSV)
    controller.add_visual("scatter", "CG010 scatter", 40, 40, 360, 240)
    for well, field in fields:
        controller.add_field_to_well(well, field)
    return controller.visualScatterData("CG010 scatter")


def _rows():
    return [line.split(",") for line in _SCATTER_CSV.splitlines()[1:]]


def test_scatter_without_details_or_legend_is_one_point_of_sums(tmp_path) -> None:
    """CG-010. Power BI sums X and Y by default; with no Details and no Legend the scatter is ONE point (from docs, not measured: scatter
    chart, aggregation). The app drew one point per source row. Expected: plain Python sums of the synthetic rows."""
    points = _scatter_points(tmp_path, [("X-axis", "Sales"), ("Y-axis", "Cost")])
    assert len(points) == 1
    assert points[0]["x"] == sum(float(r[2]) for r in _rows())
    assert points[0]["y"] == sum(float(r[3]) for r in _rows())


def test_scatter_with_details_has_one_point_per_details_value(tmp_path) -> None:
    """CG-010. One point per distinct Details value, X and Y summed per value (from docs, not measured). A saved scatter whose Details
    values are unique keeps one point per row."""
    points = _scatter_points(tmp_path, [("X-axis", "Sales"), ("Y-axis", "Cost"), ("Details", "Region")])
    want: dict[str, list[float]] = {}
    for region, _, sales, cost in _rows():
        entry = want.setdefault(region, [0.0, 0.0])
        entry[0] += float(sales)
        entry[1] += float(cost)
    assert {p["label"]: (p["x"], p["y"]) for p in points} == {k: tuple(v) for k, v in want.items()}
    assert len(points) == len(want) == 3


def test_scatter_with_a_legend_has_one_point_per_legend_value(tmp_path) -> None:
    """CG-010. One point per Legend value (from docs, not measured)."""
    points = _scatter_points(tmp_path, [("X-axis", "Sales"), ("Y-axis", "Cost"), ("Legend", "Channel")])
    want: dict[str, float] = {}
    for _, channel, sales, _ in _rows():
        want[channel] = want.get(channel, 0.0) + float(sales)
    assert {p["group"]: p["x"] for p in points} == want


def test_map_has_one_bubble_per_distinct_location(tmp_path) -> None:
    """CG-010. A map with Latitude and Longitude draws one bubble per distinct location, Size summed (from docs, not measured: map visual).
    The app drew one bubble per source row."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_ux2_chart_axis_wells import _controller

    csv_text = "City,Lat,Lon,Sales\nA,10,20,5\nA,10,20,7\nB,30,40,1\nB,30,40,2\nC,50,60,4\n"
    controller = _controller(tmp_path, csv_text)
    controller.add_visual("map", "CG010 map", 40, 40, 360, 240)
    for well, field in [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Lon"), ("Size", "Sales")]:
        controller.add_field_to_well(well, field)
    points = controller.visualMapData("CG010 map")
    want: dict[tuple[str, float, float], float] = {}
    for city, lat, lon, sales in (line.split(",") for line in csv_text.splitlines()[1:]):
        want[(city, float(lat), float(lon))] = want.get((city, float(lat), float(lon)), 0.0) + float(sales)
    assert {(p["label"], p["latitude"], p["longitude"]): p["size"] for p in points} == want
    assert len(points) == 3


# ---- CG-009: a table groups by its text columns and sums its number columns ----

_TABLE_CSV = "Region,Channel,Sales,Units\nEast,Online,100,2\nEast,Online,50,1\nEast,Store,30,3\nWest,Online,70,4\nWest,Online,10,1\n"


def _table(tmp_path, fields):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_ux2_chart_axis_wells import _controller

    controller = _controller(tmp_path, _TABLE_CSV)
    controller.add_visual("table", "CG009 table", 40, 40, 400, 240)
    for field in fields:
        controller.add_field_to_well("Fields", field)
    return controller.visualTableData("CG009 table")


def test_table_of_text_and_number_columns_has_one_row_per_text_combination(tmp_path) -> None:
    """CG-009. Text columns + a number column: one row per distinct text combination, the number summed (from docs, not measured: table
    visual). The app listed one row per source row. Expected: plain Python on the synthetic rows."""
    data = _table(tmp_path, ["Region", "Channel", "Sales", "Units"])
    want: dict[tuple[str, str], list[float]] = {}
    for region, channel, sales, units in (line.split(",") for line in _TABLE_CSV.splitlines()[1:]):
        entry = want.setdefault((region, channel), [0.0, 0.0])
        entry[0] += float(sales)
        entry[1] += float(units)
    assert data["total_rows"] == len(want) == 3
    assert [tuple(row["values"]) for row in data["rows"]] == [(r, c, f"{s:g}", f"{u:g}") for (r, c), (s, u) in want.items()]


def test_table_of_only_text_columns_has_one_row_per_distinct_combination(tmp_path) -> None:
    data = _table(tmp_path, ["Region", "Channel"])
    assert [tuple(row["values"]) for row in data["rows"]] == [("East", "Online"), ("East", "Store"), ("West", "Online")]


def test_table_of_only_number_columns_is_one_row_of_sums(tmp_path) -> None:
    """CG-009: with no text column there is one row (from docs, not measured)."""
    data = _table(tmp_path, ["Sales", "Units"])
    assert data["total_rows"] == 1
    assert data["rows"][0]["values"] == ["260", "11"]


# ---- CG-004: a ribbon chart has a value axis with tick numbers ----

def test_ribbon_draws_a_value_axis_over_its_tallest_column(app) -> None:
    """CG-004. A ribbon chart draws a value axis with tick numbers (Power BI draws one by default; from docs, not measured); the sweep saw
    no tick text on 11 shapes. The columns are absolute stacks, so the axis reaches the tallest column (200 here), not 100%.
    Expected: plain Python on the series below."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_ux3_charts_wells import _bare_card, _list_property

    series = [
        {"label": "A", "value": 100.0, "segments": [{"label": "p", "value": 60.0}, {"label": "q", "value": 40.0}]},
        {"label": "B", "value": 200.0, "segments": [{"label": "p", "value": 150.0}, {"label": "q", "value": 50.0}]},
    ]
    view, root = _bare_card("ribbon", {"series": series, "showLegend": False})
    try:
        ticks = [str(text) for text in _list_property(root, "valueTickTexts")]
        assert ticks and ticks[0] == "0", ticks
        assert max(float(text) for text in ticks) >= max(sum(s["value"] for s in row["segments"]) for row in series), ticks
        assert all("%" not in text for text in ticks), ticks
    finally:
        view.close()


# ---- CG-001 (S13): a Legend + Details pie or donut is sorted largest first, slices keep their Legend colour ----

@pytest.mark.parametrize("v_type", ["pie", "donut"])
def test_pie_with_legend_and_details_is_sorted_largest_first(tmp_path, v_type) -> None:
    """CG-001. A pie or donut split by a Legend and Details field: slices largest first (Learn, "Change how a chart is sorted in a Power BI
    report", from docs, not measured). They were listed by Legend then Details. A slice keeps the colour of its Legend value."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_ux2_chart_axis_wells import _chart, _controller

    csv_text = "Region,Channel,Sales\nEast,Online,10\nEast,Store,50\nNorth,Online,100\nNorth,Store,5\nWest,Online,20\nWest,Store,25\n"
    controller = _controller(tmp_path, csv_text)
    series = _chart(controller, v_type, f"CG001 {v_type} details", [("Legend", "Region"), ("Details", "Channel"), ("Y-axis", "Sales")])
    totals: dict[str, float] = {}
    colour_of_region: dict[str, set[object]] = {}
    for region, channel, sales in (line.split(",") for line in csv_text.splitlines()[1:]):
        totals[f"{region} / {channel}"] = float(sales)
    assert [(row["label"], row["value"]) for row in series] == sorted(totals.items(), key=lambda item: -item[1])
    for row in series:
        colour_of_region.setdefault(str(row["label"]).split(" / ")[0], set()).add(row["colorIndex"])
    assert all(len(indexes) == 1 for indexes in colour_of_region.values()), colour_of_region
    assert len({next(iter(i)) for i in colour_of_region.values()}) == 3
