"""COLFMT1 fix round: column formats after step changes (drop rule), reopen pruning and display.

Each scenario runs through the direct commit path (_commit_transform_steps) and the Power Query session path
(_commit_transform_session, driven through the Transform data dialog).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController, _column_format_drops
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.file_import import parse_file
from analytics_studio.project import save_project
from tests.ux2_4b_support import with_import_steps
from analytics_studio.query_parameters import parameter_values
from analytics_studio.transformations import apply_transformations, validate_steps

CSV_TEXT = "Category,Amount,Units,Month\nA,1250,3,Jan\nB,25.5,7,Feb\nA,12,2,Feb\n"
NUMBER_CSV_TEXT = "Category,Amount,Units,Month\nA,1250,3,Jan\nB,25,7,Feb\nA,12,2,Feb\n"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["colfmt1 drop tests"])


def _settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


def _controller(app: QApplication, tmp_path: Path, text: str = CSV_TEXT) -> StudioController:
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text(text, encoding="utf-8")
    controller = StudioController(app, _settings(tmp_path))
    assert controller._commit_import(csv_path, parse_file(csv_path))
    return controller


def _table(controller: StudioController) -> dict:
    return controller._project["model"]["tables"][0]


def _formats(controller: StudioController) -> dict:
    return _table(controller).get("column_formats", {})


def _cell(controller: StudioController, row: int, header: str) -> str:
    model = controller._table_model
    return str(model.data(model.index(row, model._headers.index(header))))


def _current_steps(controller: StudioController) -> list[dict[str, Any]]:
    source = next(item for item in controller._project["data_sources"] if item.get("id") == controller._active_source_id)
    return validate_steps(source.get("transform_steps", []))


def _commit_steps(controller: StudioController, steps: list[dict[str, Any]]) -> bool:
    """Direct commit path: the full new step list of the active table."""
    source = next(item for item in controller._project["data_sources"] if item.get("id") == controller._active_source_id)
    raw = controller._raw_candidate_for_edit(source)
    steps = validate_steps(steps)
    transformed = apply_transformations(
        raw, steps,
        parameters=parameter_values(controller._project.get("query_parameters", []), controller._project.get("query_functions", [])),
        initial_types=controller._source_initial_column_types(source, controller._project, raw),
    )
    return controller._commit_transform_steps(controller._active_source_id, steps, transformed, previewed_source=raw)


def _session_steps(controller: StudioController, steps: list[dict[str, Any]]) -> bool:
    """Power Query session path: the Transform data dialog stages the new step list and accepts it."""
    source_id = controller._active_source_id

    def stage_and_accept(dialog: TransformDataDialog) -> QDialog.DialogCode:
        dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
        state = dialog._query_states[source_id]
        state["steps"] = validate_steps(with_import_steps(controller, source_id, steps, expect=False))  # UX2.4b: import steps are listed first
        state["preview_candidate"] = apply_transformations(
            state["source_candidate"], state["steps"],
            parameters=parameter_values(controller._project.get("query_parameters", []), controller._project.get("query_functions", [])),
            initial_types=state.get("source_column_types") or None,
        )
        dialog._save_active_query_state = lambda: None  # keep the staged steps; the widget list is not the edit
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(TransformDataDialog, "exec", new=stage_and_accept):
        return controller.transform_data_dialog()


VIAS = ["commit", "session"]


def _apply(controller: StudioController, via: str, steps: list[dict[str, Any]]) -> bool:
    if via == "commit":
        return _commit_steps(controller, steps)
    return _session_steps(controller, steps)


def _append(controller: StudioController, via: str, *new_steps: dict[str, Any]) -> bool:
    return _apply(controller, via, [*_current_steps(controller), *new_steps])


# ----------------------------------------------------------------- drop rule, both paths

@pytest.mark.parametrize("via", VIAS)
def test_rename_then_sort_keeps_the_format_of_the_renamed_column(app: QApplication, tmp_path: Path, via: str) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    assert _append(controller, via, {"op": "rename_column", "column": "Amount", "new_name": "Sales"})
    assert _formats(controller) == {}  # the rename itself drops the format of the old name
    assert controller.setColumnFormat(_table(controller)["id"], "Sales", "#,0.00")
    assert _append(controller, via, {"op": "sort_rows", "column": "Sales", "direction": "asc"})
    assert _formats(controller) == {"Sales": "#,0.00"}


@pytest.mark.parametrize("via", VIAS)
def test_swapping_two_columns_with_three_renames_drops_the_format_when_steps_are_removed(
    app: QApplication, tmp_path: Path, via: str,
) -> None:
    controller = _controller(app, tmp_path)
    table_id = _table(controller)["id"]
    assert _append(controller, via, {"op": "rename_column", "column": "Amount", "new_name": "Tmp"})
    assert _append(controller, via, {"op": "rename_column", "column": "Units", "new_name": "Amount"})
    assert _append(controller, via, {"op": "rename_column", "column": "Tmp", "new_name": "Units"})
    assert controller.setColumnFormat(table_id, "Amount", "0.00%")
    assert _apply(controller, via, [])  # removing all three renames
    assert _formats(controller) == {}


@pytest.mark.parametrize("via", VIAS)
def test_appending_a_remove_and_a_duplicate_named_as_the_formatted_column_drops_it(
    app: QApplication, tmp_path: Path, via: str,
) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0")
    assert _append(
        controller, via,
        {"op": "remove_column", "column": "Amount"},
        {"op": "duplicate_column", "column": "Units", "new_name": "Amount"},
    )
    assert "Amount" in controller._headers
    assert _formats(controller) == {}


@pytest.mark.parametrize("via", VIAS)
def test_appending_an_unrelated_custom_column_keeps_the_format(app: QApplication, tmp_path: Path, via: str) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    assert _append(controller, via, {"op": "add_custom_column", "name": "Double", "expression": "[Units] * 2"})
    assert _formats(controller) == {"Amount": "#,0.00"}


@pytest.mark.parametrize("via", VIAS)
def test_removing_a_sort_step_keeps_the_format(app: QApplication, tmp_path: Path, via: str) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    assert _append(controller, via, {"op": "sort_rows", "column": "Amount", "direction": "desc"})
    assert _formats(controller) == {"Amount": "#,0.00"}
    assert _apply(controller, via, [])
    assert _formats(controller) == {"Amount": "#,0.00"}


# ----------------------------------------------------------------- reopen and display

def test_reopen_prunes_a_format_whose_column_became_text_and_shows_the_raw_text(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path, NUMBER_CSV_TEXT)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    assert _cell(controller, 0, "Amount") == "1,250.00"

    path = tmp_path / "colfmt-reopen.aproj"
    save_project(path, controller._project)
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text(
        "Category,Amount,Units,Month\nA,007,3,Jan\nB,0012345678901,7,Feb\nC,x1,2,Feb\n", encoding="utf-8",
    )

    reopened = StudioController(app, _settings(tmp_path / "reopen"))
    assert reopened.open_project_path(path), reopened.statusMessage
    assert _table(reopened)["column_types"]["Amount"] == "text"
    assert "column_formats" not in _table(reopened)
    assert _cell(reopened, 0, "Amount") == "007"
    assert _cell(reopened, 2, "Amount") == "x1"


def test_a_format_on_a_numeric_column_still_shows_after_reopen(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path, NUMBER_CSV_TEXT)
    assert controller.setColumnFormat(_table(controller)["id"], "Amount", "#,0.00")
    path = tmp_path / "colfmt-kept.aproj"
    save_project(path, controller._project)
    reopened = StudioController(app, _settings(tmp_path / "reopen"))
    assert reopened.open_project_path(path), reopened.statusMessage
    assert _table(reopened)["column_formats"] == {"Amount": "#,0.00"}
    assert _cell(reopened, 0, "Amount") == "1,250.00"


# ----------------------------------------------------------------- the pure rule

def _rename(old: str, new: str) -> dict[str, str]:
    return {"op": "rename_column", "column": old, "new_name": new}


def test_drop_rule_keeps_formats_when_only_rows_are_removed_or_added() -> None:
    sort = {"op": "sort_rows", "column": "Amount", "direction": "asc"}
    keep = {"op": "filter_rows", "column": "Amount", "operator": "greater_than", "value": "10"}
    assert _column_format_drops([_rename("A", "B"), sort], [_rename("A", "B")]) == (False, frozenset())
    assert _column_format_drops([_rename("A", "B")], [_rename("A", "B"), sort, keep]) == (False, frozenset())
    assert _column_format_drops([sort], []) == (False, frozenset())


def test_drop_rule_drops_all_formats_when_a_removed_step_changes_columns() -> None:
    assert _column_format_drops([_rename("A", "B")], []) == (True, frozenset())
    assert _column_format_drops([_rename("A", "B"), _rename("C", "D")], [_rename("A", "B")]) == (True, frozenset())


def test_drop_rule_names_only_the_columns_an_appended_column_step_touches() -> None:
    assert _column_format_drops([], [_rename("Amount", "Sales")]) == (False, frozenset({"Amount", "Sales"}))
    assert _column_format_drops([], [{"op": "duplicate_column", "column": "Units", "new_name": "Amount"}]) == (
        False, frozenset({"Amount"}),
    )


@pytest.mark.parametrize("step", [
    {"op": "pivot_column", "attribute_column": "Month", "value_column": "Amount", "aggregation": "sum"},
    {"op": "split_column", "column": "Month", "delimiter": "-"},
    {"op": "unknown_future_step", "column": "Amount"},
])
def test_drop_rule_drops_all_formats_for_a_step_whose_names_come_from_the_data_or_are_unknown(step: dict) -> None:
    assert _column_format_drops([], [step]) == (True, frozenset())
