"""COLFMT1: a loaded whole or decimal source column can carry a number format (display only).

Invented data only. The format shows in the Data view and in table visual values. Rows, sorting, filtering, export,
category text and DAX results do not change. Excel cell formats are not copied on import.
"""

from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMetaObject, QObject, QPointF, QSettings, Qt, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.query_parameters import parameter_values
from analytics_studio.relationship_dialog import RelationshipDialog
from analytics_studio.transformations import apply_transformations, validate_steps
from analytics_studio.file_import import parse_file
from analytics_studio.project import (
    FORMAT_VERSION,
    MAX_FORMAT_VERSION,
    ProjectFileError,
    UnsupportedProjectVersion,
    load_project,
    new_project,
    save_project,
    validate_project,
)

QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"
CSV_TEXT = "Category,Amount,Units,Month\nA,1250,3,Jan\nB,25.5,7,Feb\nA,12,2,Feb\n"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["colfmt1 tests"])


def _controller(app: QApplication, tmp_path: Path) -> StudioController:
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text(CSV_TEXT, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(csv_path, parse_file(csv_path))
    return controller


def _table(controller: StudioController) -> dict:
    return controller._project["model"]["tables"][0]


def _cell(controller: StudioController, row: int, header: str) -> str:
    model = controller._table_model
    return str(model.data(model.index(row, model._headers.index(header))))


def _pump(app: QApplication) -> None:
    for _ in range(4):
        app.processEvents()
        QTest.qWait(10)


# ----------------------------------------------------------------- versions

def test_the_version_constants_are_95_written_and_97_read() -> None:
    assert FORMAT_VERSION == 95
    assert MAX_FORMAT_VERSION == 100  # UX4.7: conditional formats are written at 100


def test_a_project_without_formats_is_written_as_95_and_a_measure_format_alone_as_96() -> None:
    plain = new_project("plain")
    assert validate_project(plain)["format_version"] == 95
    measured = new_project("measured")
    measured["format_version"] = MAX_FORMAT_VERSION  # as the setters write it; validate_project then picks the version
    measured["model"]["measures"] = [{"name": "Total", "expression": "SUM([Amount])", "format_string": "0.00"}]
    assert validate_project(measured)["format_version"] == 96


def test_a_column_format_is_written_as_97_and_a_version_96_file_with_a_measure_format_still_opens() -> None:
    document = new_project("colformat")
    document["format_version"] = MAX_FORMAT_VERSION
    document["model"]["tables"] = [{
        "id": "t1", "name": "Sales", "source_id": "t1", "column_types": {"Amount": "whole_number"},
        "column_formats": {"Amount": "#,0.00"},
    }]
    assert validate_project(deepcopy(document))["format_version"] == 97

    older = new_project("older")
    older["format_version"] = 96
    older["model"]["measures"] = [{"name": "Total", "expression": "SUM([Amount])", "format_string": "0.00"}]
    loaded = validate_project(older)
    assert loaded["format_version"] == 96
    assert loaded["model"]["measures"][0]["format_string"] == "0.00"


def test_a_column_format_in_an_older_file_is_refused_and_a_98_file_is_too_new() -> None:
    document = new_project("refused")
    document["format_version"] = 96
    document["model"]["tables"] = [{
        "id": "t1", "name": "Sales", "source_id": "t1", "column_types": {"Amount": "whole_number"},
        "column_formats": {"Amount": "#,0"},
    }]
    with pytest.raises(ProjectFileError, match="column number format needs format version 97"):
        validate_project(deepcopy(document))

    document["format_version"] = 101  # UX4.7: 100 is now the newest version this build reads
    with pytest.raises(UnsupportedProjectVersion):
        validate_project(document)


def test_a_bad_column_format_pattern_is_refused_by_the_project_check() -> None:
    document = new_project("bad")
    document["model"]["tables"] = [{
        "id": "t1", "name": "Sales", "source_id": "t1", "column_types": {"Amount": "whole_number"},
        "column_formats": {"Amount": "0.0.0"},
    }]
    with pytest.raises(ProjectFileError):
        validate_project(document)


# ----------------------------------------------------------------- set, save, reopen

def test_setting_a_column_format_saves_and_reopens(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    assert controller.setColumnFormat(table_id, "Amount", "#,0.00")
    assert _table(controller)["column_formats"] == {"Amount": "#,0.00"}
    assert controller._dirty

    path = tmp_path / "colfmt.aproj"
    save_project(path, controller._project)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["format_version"] == 97
    reopened, recovered = load_project(path)
    assert recovered is False
    assert reopened["model"]["tables"][0]["column_formats"] == {"Amount": "#,0.00"}


def test_a_project_without_column_formats_is_written_as_before(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    path = tmp_path / "plain.aproj"
    save_project(path, controller._project)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["format_version"] == 95
    assert "column_formats" not in saved["model"]["tables"][0]


def test_clearing_the_format_removes_it_and_the_same_value_changes_nothing(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    assert controller.setColumnFormat(table_id, "Amount", "0")
    controller._dirty = False
    assert controller.setColumnFormat(table_id, "Amount", "0")
    assert controller._dirty is False
    assert controller.setColumnFormat(table_id, "Amount", "")
    assert "column_formats" not in _table(controller)
    assert controller._project["format_version"] == 95


# ----------------------------------------------------------------- refusals

@pytest.mark.parametrize("pattern", ["0.0.0", "General", "$#,0", "#,0.0000000000000000"])
def test_an_unsupported_pattern_is_refused_and_nothing_changes(app: QApplication, tmp_path: Path, pattern: str) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    before = deepcopy(controller._project)
    assert controller.setColumnFormat(table_id, "Amount", pattern) is False
    assert controller._project == before


def test_text_and_unknown_columns_are_refused(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    assert controller.setColumnFormat(table_id, "Category", "0") is False
    assert controller.setColumnFormat(table_id, "Missing", "0") is False
    assert controller.setColumnFormat("no-such-table", "Amount", "0") is False
    assert "column_formats" not in _table(controller)


# ----------------------------------------------------------------- Data view, rows, sort, export

def test_the_data_view_shows_the_format_and_the_rows_do_not_change(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    raw_before = deepcopy(controller._rows)
    assert controller.setColumnFormat(table_id, "Amount", "#,0.00")

    assert _cell(controller, 0, "Amount") == "1,250.00"
    assert _cell(controller, 1, "Amount") == "25.50"
    assert _cell(controller, 0, "Category") == "A"  # text is never formatted
    assert _cell(controller, 0, "Units") == "3"  # another column keeps its own text
    assert controller._rows == raw_before


def test_export_writes_raw_values_not_the_format(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    assert controller.setColumnFormat(table_id, "Amount", "#,0.00")
    out = tmp_path / "out.csv"
    assert controller.export_data_path(out)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert "1250" in lines[1]
    assert "1,250.00" not in out.read_text(encoding="utf-8")


def test_sorting_follows_the_raw_numbers(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    assert controller.setColumnFormat(table_id, "Amount", "0.00")
    model = controller._table_model
    model.sortByColumn(model._headers.index("Amount"))
    values = [float(model._rows[i]["Amount"]) for i in range(model.rowCount())]
    assert values == sorted(values)
    assert _cell(controller, 0, "Amount") == "12.00"  # the lowest raw value, shown formatted


# ----------------------------------------------------------------- drop rules

def test_the_drop_rule_removes_gone_text_renamed_and_calculated_columns_only() -> None:
    from analytics_studio.controller import StudioController

    project = new_project("drop")
    project["model"]["tables"] = [{
        "id": "t1", "name": "Sales", "source_id": "t1",
        "column_types": {"Amount": "whole_number", "Units": "decimal_number", "Category": "text", "Old": "whole_number"},
        "column_formats": {"Amount": "0", "Units": "0.00", "Category": "0", "Old": "0", "Gone": "0"},
    }]
    StudioController._prune_column_formats(project, {"t1": ["Amount", "Units", "Category", "Old"]}, {"t1": (False, frozenset({"Old"}))})
    assert project["model"]["tables"][0]["column_formats"] == {"Amount": "0", "Units": "0.00"}

    StudioController._prune_column_formats(project, {"t1": ["Units"]})
    assert project["model"]["tables"][0]["column_formats"] == {"Units": "0.00"}

    StudioController._prune_column_formats(project, {"t1": []})
    assert "column_formats" not in project["model"]["tables"][0]


def test_a_later_column_that_reuses_a_dropped_name_gets_no_format() -> None:
    from analytics_studio.controller import StudioController

    project = new_project("reuse")
    project["model"]["tables"] = [{
        "id": "t1", "name": "Sales", "source_id": "t1",
        "column_types": {"Amount": "whole_number"}, "column_formats": {"Amount": "0"},
    }]
    # Amount was renamed away by a step (old name Amount): the format must not follow a later Amount.
    StudioController._prune_column_formats(project, {"t1": ["Amount"]}, {"t1": (False, frozenset({"Amount"}))})
    assert "column_formats" not in project["model"]["tables"][0]
    assert validate_project(project)["format_version"] == 95


def test_a_type_change_to_text_drops_the_format() -> None:
    from analytics_studio.controller import StudioController

    project = new_project("type")
    project["model"]["tables"] = [{
        "id": "t1", "name": "Sales", "source_id": "t1",
        "column_types": {"Amount": "text"}, "column_formats": {"Amount": "0"},
    }]
    StudioController._prune_column_formats(project, {"t1": ["Amount"]})
    assert "column_formats" not in project["model"]["tables"][0]


# ----------------------------------------------------------------- table visual text

def test_table_visual_values_are_formatted_per_binding_table_and_category_is_raw(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    assert controller.setColumnFormat(table_id, "Amount", "#,0.00")
    visual = {"type": "table", "table_id": table_id}
    binding = {"table_id": table_id, "column": "Amount"}
    assert controller._visual_column_text(visual, binding, "Amount", 1250) == "1,250.00"
    # the same column name on a different table id is not formatted
    other = {"table_id": "other-table", "column": "Amount"}
    assert controller._visual_column_text(visual, other, "Amount", 1250) == "1250"
    assert controller._visual_column_text(visual, binding, "Units", 3) == "3"


# ----------------------------------------------------------------- ribbon (real QML)

@pytest.fixture
def ribbon(app: QApplication, tmp_path: Path):
    controller = _controller(app, tmp_path)
    QQuickStyle.setStyle("Basic")
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(QML)))
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None, "\n".join(e.toString() for e in component.errors())
    window.resize(1500, 900)
    window.show()
    window.requestActivate()
    QTest.qWaitForWindowExposed(window)
    controller.setCurrentView("Data")
    _pump(app)
    yield SimpleNamespace(controller=controller, window=window, app=app)
    controller._dirty = False
    window.close()
    window.deleteLater()
    component.deleteLater()
    engine.deleteLater()
    _pump(app)


def _child(window, name: str):
    walked: list = []

    def walk(parent) -> None:
        for candidate in parent.childItems():
            if candidate.objectName() == name:
                walked.append(candidate)
            walk(candidate)

    walk(window.contentItem())
    assert walked, name
    return next((m for m in walked if m.isVisible()), walked[0])


def _select_header(ribbon: SimpleNamespace, index: int) -> None:
    header = _child(ribbon.window, f"dataColumnHeaderName_{index}")
    center = header.mapToScene(header.boundingRect().center()).toPoint()
    QTest.mouseClick(ribbon.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    _pump(ribbon.app)


def test_the_ribbon_format_box_is_enabled_for_a_numeric_column_and_shows_the_saved_format(ribbon: SimpleNamespace) -> None:
    controller = ribbon.controller
    _select_header(ribbon, 1)  # Amount
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    _pump(ribbon.app)
    box = _child(ribbon.window, "columnToolsFormat")
    assert box.property("enabled")
    assert box.property("currentIndex") == 2  # Decimal number
    assert _child(ribbon.window, "columnDecimalBox").property("enabled")


def test_the_ribbon_format_box_is_disabled_for_a_text_column(ribbon: SimpleNamespace) -> None:
    _select_header(ribbon, 0)  # Category
    box = _child(ribbon.window, "columnToolsFormat")
    assert not box.property("enabled")
    assert box.property("currentIndex") == 0


def test_the_ribbon_lets_a_column_that_still_carries_a_format_be_set_back_to_general(ribbon: SimpleNamespace) -> None:
    controller = ribbon.controller
    table_id = _table(controller)["id"]
    _select_header(ribbon, 1)  # Amount
    assert controller.setColumnFormat(table_id, "Amount", "#,0.00")
    _table(controller)["column_types"]["Amount"] = "text"  # a column that can no longer carry a format, still formatted
    controller._refresh_model_view()
    controller._refresh_report()
    _pump(ribbon.app)
    _select_header(ribbon, 1)
    box = _child(ribbon.window, "columnToolsFormat")
    assert box.property("enabled")
    assert box.property("currentIndex") == 2
    assert controller.setColumnFormat(table_id, "Amount", "")
    assert "column_formats" not in _table(controller)


def _type_decimals(ribbon: SimpleNamespace, text: str) -> QObject:
    """Click into the column Decimals box like a user and replace its text without confirming it."""
    spin = _child(ribbon.window, "columnDecimalBox")
    editor = spin.property("contentItem")
    centre = editor.mapToScene(QPointF(editor.width() / 2, editor.height() / 2)).toPoint()
    QTest.mouseClick(ribbon.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centre)
    _pump(ribbon.app)
    QTest.keyClick(ribbon.window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(ribbon.window, Qt.Key.Key_Backspace)
    for character in text:
        QTest.keyClick(ribbon.window, character)
    _pump(ribbon.app)
    assert editor.property("text") == text
    return spin


def _leave_decimals(ribbon: SimpleNamespace) -> None:
    _child(ribbon.window, "columnToolsFormat").forceActiveFocus()
    _pump(ribbon.app)


def _click(ribbon: SimpleNamespace, name: str) -> None:
    button = _child(ribbon.window, name)
    QMetaObject.invokeMethod(button, "click")
    _pump(ribbon.app)


def _shown_decimals(spin: QObject) -> str:
    return spin.property("contentItem").property("text")


@pytest.mark.parametrize("button, after_click, after_leave", [
    ("columnFormatPercentButton", "#,0.00%", "#,0.00000%"),
    ("columnFormatSeparatorButton", "0.00", "0.00000"),
])
def test_pending_decimals_do_not_commit_before_a_toggle_is_clicked(
    ribbon: SimpleNamespace, button: str, after_click: str, after_leave: str
) -> None:
    controller = ribbon.controller
    _select_header(ribbon, 1)  # Amount
    table_id = _table(controller)["id"]
    assert controller.setColumnFormat(table_id, "Amount", "#,0.00")
    _pump(ribbon.app)
    toggle = _child(ribbon.window, button)
    assert toggle.property("focusPolicy") == Qt.FocusPolicy.TabFocus
    spin = _type_decimals(ribbon, "5")
    _click(ribbon, button)  # no click focus, as on macOS
    assert _table(controller).get("column_formats", {}).get("Amount") == after_click
    assert _shown_decimals(spin) == "5"
    _leave_decimals(ribbon)
    assert _table(controller).get("column_formats", {}).get("Amount") == after_leave
    assert _shown_decimals(spin) == "5"


# ----------------------------------------------------------------- drop rules, end to end

def _step(controller: StudioController, step: dict) -> bool:
    """Apply one Power Query step to the active table the way the Power Query steps do, then commit it."""
    source = next(item for item in controller._project["data_sources"] if item.get("id") == controller._active_source_id)
    raw = controller._raw_candidate_for_edit(source)
    steps = validate_steps([*source.get("transform_steps", []), step])
    transformed = apply_transformations(
        raw, steps,
        parameters=parameter_values(controller._project.get("query_parameters", []), controller._project.get("query_functions", [])),
        initial_types=controller._source_initial_column_types(source, controller._project, raw),
    )
    return controller._commit_transform_steps(controller._active_source_id, steps, transformed, previewed_source=raw)


def test_a_rename_drops_the_format_and_a_later_column_with_the_old_name_has_none(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    assert _step(controller, {"op": "rename_column", "column": "Amount", "new_name": "Total"})
    assert _table(controller).get("column_formats", {}) == {}
    assert _step(controller, {"op": "rename_column", "column": "Units", "new_name": "Amount"})
    assert _table(controller).get("column_formats", {}) == {}
    assert _cell(controller, 0, "Amount") == "3"  # the later Amount column is raw


def test_a_type_change_to_text_drops_the_format(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    assert controller.setColumnType("Amount", "text")
    assert _table(controller).get("column_formats", {}) == {}
    assert controller._project["format_version"] == 95


def test_deleting_the_column_drops_the_format_and_a_later_column_with_its_name_has_none(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    assert _step(controller, {"op": "remove_column", "column": "Amount"})
    assert "Amount" not in controller._headers
    assert _table(controller).get("column_formats", {}) == {}
    assert _step(controller, {"op": "rename_column", "column": "Units", "new_name": "Amount"})
    assert _table(controller).get("column_formats", {}) == {}


def test_a_refresh_drops_a_format_whose_column_is_gone_and_keeps_one_that_is_not(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    assert controller.setColumnFormat(table_id, "Amount", "#,0.00")
    assert controller.setColumnFormat(table_id, "Units", "0")
    csv_path = tmp_path / "sales.csv"
    with patch("analytics_studio.controller.QMessageBox"):
        csv_path.write_text("Category,Units,Month\nA,3,Jan\nB,7,Feb\n", encoding="utf-8")
        controller.refresh_source()
    assert _table(controller).get("column_formats", {}) == {"Units": "0"}
    assert _cell(controller, 0, "Units") == "3"


# ----------------------------------------------------------------- table visual, end to end

def test_a_single_table_visual_shows_the_format_and_a_raw_category(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    controller.add_visual("table", "Amounts", 40, 40, 420, 240)
    controller.add_field_to_well("Fields", "Amount")
    data = controller.visualTableData("Amounts")
    assert "error" not in data, data
    # UX6.1 CG-009: a table of one number column is one row, the numbers summed (from docs, not measured: table visual)
    want = sum(float(line.split(",")[1]) for line in CSV_TEXT.splitlines()[1:])  # 1250 + 25.5 + 12, plain Python
    assert len(data["rows"]) == 1
    assert data["rows"][0]["values"] == [f"{want:,.2f}"]
    assert float(data["rows"][0]["category"]) == want  # the category drives sort and cross-filter: raw


def test_a_grouped_table_visual_formats_the_column_values_and_keeps_the_category_raw(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    assert controller.create_measure("Total", "SUM([Amount])")
    controller.add_visual("table", "Grouped", 40, 40, 420, 240)
    controller.add_field_to_well("Fields", "Category")
    controller.add_field_to_well("Fields", "Amount")
    controller.add_field_to_well("Fields", "__dax_measure__:Total")
    data = controller.visualTableData("Grouped")
    assert "error" not in data, data
    # A non-measure field is a dimension too, so the groups are (Category, Amount); the Amount text is formatted and
    # the category text is the raw value.
    assert [(row["category"], row["values"][1]) for row in data["rows"]] == [
        ("A", "1,250.00"), ("B", "25.50"), ("A", "12.00"),
    ]
    assert data["rows"][0]["values"][2] == "1,250"  # the measure keeps its own (General) text


def _relate(controller: StudioController, from_source: str, from_column: str, to_source: str, to_column: str) -> bool:
    dialog = RelationshipDialog(
        controller._table_catalog,
        controller._project["model"].get("relationships", []),
        lambda items: controller._validate_relationship_candidate(items),
    )
    source_ids = {str(s["name"]): str(s["id"]) for s in controller._project["data_sources"]}
    dialog.from_table.setCurrentIndex(dialog.from_table.findData(source_ids[from_source]))
    dialog.from_column.setCurrentIndex(dialog.from_column.findData(from_column))
    dialog.to_table.setCurrentIndex(dialog.to_table.findData(source_ids[to_source]))
    dialog.to_column.setCurrentIndex(dialog.to_column.findData(to_column))
    dialog.cardinality.setCurrentIndex(dialog.cardinality.findData("one_to_many"))
    dialog.cross_filter.setCurrentIndex(dialog.cross_filter.findData("single"))
    dialog.active_check.setChecked(True)
    dialog._apply_form()

    def save_and_return():
        dialog._save()
        return dialog.result()

    with (
        patch("analytics_studio.controller.RelationshipDialog", return_value=dialog),
        patch.object(dialog, "exec", side_effect=save_and_return),
    ):
        saved = controller.manage_relationships()
    dialog.deleteLater()
    return bool(saved)


def test_a_cross_table_visual_formats_the_related_column_and_keeps_its_category_raw(app: QApplication, tmp_path: Path) -> None:
    # A related-table field takes one measure and no other table's fields, so the formatted column is a numeric
    # field of the related (dimension) table; it is the first dimension, which is the raw category.
    regions = tmp_path / "Regions.csv"
    regions.write_text("RegionID,Region,Score\n1,East,1250\n2,West,20\n", encoding="utf-8")
    orders = tmp_path / "Orders.csv"
    orders.write_text("OrderID,RegionID,Amount\n100,1,10\n102,2,20\n", encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "cross.ini"), QSettings.Format.IniFormat))
    for path in (regions, orders):
        assert controller._commit_import(path, parse_file(path))
    orders_id = next(s["id"] for s in controller._project["data_sources"] if s["name"] == "Orders.csv")
    regions_id = next(s["id"] for s in controller._project["data_sources"] if s["name"] == "Regions.csv")
    regions_table = controller._model_table_for_source(controller._project, regions_id)
    assert controller.setColumnFormat(regions_table["id"], "Score", "#,0.00")
    assert _relate(controller, "Regions.csv", "RegionID", "Orders.csv", "RegionID")  # one region to many orders
    assert controller.selectTable(orders_id)
    assert controller.create_measure("Order Amount", "SUM('Orders'[Amount])")
    controller.add_visual("table", "Orders by region", 40, 40, 420, 240)
    controller.add_field_to_well("Fields", "__dax_measure__:Order Amount")
    assert controller.selectTable(regions_id)
    controller.selectVisual("Orders by region")
    controller.add_field_to_well("Fields", "Score")
    data = controller.visualTableData("Orders by region")
    assert "error" not in data, data
    assert [(row["category"], row["values"][1]) for row in data["rows"]] == [("1250", "1,250.00"), ("20", "20.00")]


# ----------------------------------------------------------------- ribbon, table switch to a same-named column

@pytest.fixture
def ribbon_two(app: QApplication, tmp_path: Path):
    controller = _controller(app, tmp_path)  # Sales: Category, Amount, Units, Month
    other = tmp_path / "other.csv"
    other.write_text("Amount,Code\n5,X\n", encoding="utf-8")
    assert controller._commit_import(other, parse_file(other))  # Other: Amount, Code; now active
    QQuickStyle.setStyle("Basic")
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(QML)))
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None, "\n".join(e.toString() for e in component.errors())
    window.resize(1500, 900)
    window.show()
    window.requestActivate()
    QTest.qWaitForWindowExposed(window)
    controller.setCurrentView("Data")
    _pump(app)
    yield SimpleNamespace(controller=controller, window=window, app=app)
    controller._dirty = False
    window.close()
    window.deleteLater()
    component.deleteLater()
    engine.deleteLater()
    _pump(app)


def test_a_table_switch_to_a_same_named_column_shows_and_receives_no_stray_format(ribbon_two: SimpleNamespace) -> None:
    controller = ribbon_two.controller
    sales = next(s["id"] for s in controller._project["data_sources"] if s["name"] == "sales.csv")
    other = next(s["id"] for s in controller._project["data_sources"] if s["name"] == "other.csv")
    sales_table = controller._model_table_for_source(controller._project, sales)
    assert controller.setColumnFormat(sales_table["id"], "Amount", "#,0.00")

    assert controller.selectTable(sales)
    _pump(ribbon_two.app)
    _select_header(ribbon_two, 1)  # Amount of Sales
    box = _child(ribbon_two.window, "columnToolsFormat")
    assert box.property("enabled")
    assert box.property("currentIndex") == 2

    assert controller.selectTable(other)
    _pump(ribbon_two.app)
    _select_header(ribbon_two, 0)  # Amount of Other: same name, no format
    box = _child(ribbon_two.window, "columnToolsFormat")
    assert box.property("enabled")
    assert box.property("currentIndex") == 0
    assert _child(ribbon_two.window, "columnDecimalBox").property("enabled") is False

    _pick(ribbon_two, box, Qt.Key.Key_Down)  # Whole number, applied to Other only
    _pump(ribbon_two.app)
    assert _table_by_source(controller, other).get("column_formats") == {"Amount": "#,0"}
    assert _table_by_source(controller, sales).get("column_formats") == {"Amount": "#,0.00"}


def _table_by_source(controller: StudioController, source_id: str) -> dict:
    return controller._model_table_for_source(controller._project, source_id)


def _pick(ribbon, box, key) -> None:
    box.forceActiveFocus()
    _pump(ribbon.app)
    QTest.keyClick(ribbon.window, key)
    _pump(ribbon.app)
