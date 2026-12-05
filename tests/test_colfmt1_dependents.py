"""COLFMT1 second fix round: a column format never ends up on other data.

Covers dependent queries (append, merge, reference), count_rows, reorder/keep columns and script edits. Each step
scenario runs through the direct commit path and the Power Query session path. Invented data only, no windows.
"""

from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import PowerQueryMEditorDialog
from analytics_studio.query_engine import append_candidates, merge_candidates
from tests.test_colfmt1_drops import VIAS, _append, _cell, _controller, _settings

ORDER = ["Category", "Amount", "Units", "Month"]
MORE_TEXT = "Category,Amount,Units,Month\nC,40,9,Mar\n"
# After these steps the column named Amount holds the Units values, in the original column order.
UNITS_AS_AMOUNT = [
    {"op": "duplicate_column", "column": "Units", "new_name": "t"},
    {"op": "remove_column", "column": "Amount"},
    {"op": "rename_column", "column": "t", "new_name": "Amount"},
    {"op": "reorder_columns", "columns": ORDER},
]
SORT = {"op": "sort_rows", "column": "Category", "direction": "desc"}


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["colfmt1 dependent tests"])


@pytest.fixture(autouse=True)
def no_message_boxes():
    with patch("analytics_studio.controller.QMessageBox"), \
            patch("analytics_studio.local_table_dialogs.QMessageBox"), \
            patch("analytics_studio.power_query_m.QMessageBox"):
        yield


def _table_of(controller: StudioController, source_id: str) -> dict:
    return next(item for item in controller._project["model"]["tables"] if item["source_id"] == source_id)


def _formats_of(controller: StudioController, source_id: str) -> dict:
    return _table_of(controller, source_id).get("column_formats", {})


def _derived(controller: StudioController, name: str, definition: dict, candidate: Any = None) -> str:
    source_ids = definition["source_ids"]
    candidate = candidate or controller._loaded_candidates[source_ids[0]]
    types = _table_of(controller, source_ids[0])["column_types"]
    assert controller._create_saved_query(
        name, source_ids, candidate, definition, {header: types.get(header, "text") for header in candidate.headers},
    ), controller.statusMessage
    return str(controller._project["data_sources"][-1]["id"])


def _reference(controller: StudioController, parent_id: str, name: str = "Ref") -> str:
    return _derived(controller, name, {"operation": "reference", "source_ids": [parent_id]})


def _two_tables(app: QApplication, tmp_path: Path) -> tuple[StudioController, str, str]:
    controller = _controller(app, tmp_path)
    first = controller._active_source_id
    more = tmp_path / "more.csv"
    more.write_text(MORE_TEXT, encoding="utf-8")
    assert controller._commit_import(more, parse_file(more))
    return controller, first, controller._active_source_id


def _format(controller: StudioController, source_id: str, column: str, pattern: str = "0.00%") -> None:
    assert controller.setColumnFormat(_table_of(controller, source_id)["id"], column, pattern), controller.statusMessage


def _edit(controller: StudioController, via: str, source_id: str, *steps: dict) -> None:
    assert controller.selectTable(source_id), controller.statusMessage
    assert _append(controller, via, *steps), controller.statusMessage


# ----------------------------------------------------------------- 1. dependents

@pytest.mark.parametrize("via", VIAS)
def test_append_and_its_reference_drop_formats_when_a_parent_changes_what_a_column_holds(
    app: QApplication, tmp_path: Path, via: str,
) -> None:
    controller, first, second = _two_tables(app, tmp_path)
    both = _derived(
        controller, "Both", {"operation": "append", "source_ids": [first, second]},
        append_candidates([controller._loaded_candidates[first], controller._loaded_candidates[second]]),
    )
    ref = _reference(controller, both)
    _format(controller, both, "Amount")
    _format(controller, ref, "Amount")
    _format(controller, second, "Amount")
    _edit(controller, via, first, *UNITS_AS_AMOUNT)
    assert controller._loaded_candidates[both].rows[0]["Amount"] == 3  # the Units value of the first parent
    assert _formats_of(controller, both) == {}
    assert _formats_of(controller, ref) == {}
    assert _formats_of(controller, second) == {"Amount": "0.00%"}  # not a dependent


@pytest.mark.parametrize("via", VIAS)
def test_a_merge_drops_its_formats_when_a_parent_changes_columns(app: QApplication, tmp_path: Path, via: str) -> None:
    controller, first, second = _two_tables(app, tmp_path)
    left, right = controller._loaded_candidates[first], controller._loaded_candidates[second]
    keys = {"left_keys": ["Category"], "right_keys": ["Category"], "join_kind": "left_outer"}
    merged = merge_candidates(left, right, right_name="more", **keys)
    both = _derived(
        controller, "Merged", {"operation": "merge", "source_ids": [first, second], "right_name": "more", **keys}, merged,
    )
    _format(controller, both, "Amount")
    _edit(controller, via, first, {"op": "add_custom_column", "name": "Double", "expression": "[Units] * 2"})
    assert _formats_of(controller, both) == {}


@pytest.mark.parametrize("via", VIAS)
def test_row_only_and_reorder_steps_on_a_parent_keep_the_dependent_format(
    app: QApplication, tmp_path: Path, via: str,
) -> None:
    controller = _controller(app, tmp_path)
    first = controller._active_source_id
    ref = _reference(controller, first)
    _format(controller, ref, "Amount")
    _edit(controller, via, first, SORT)
    _edit(controller, via, first, {"op": "reorder_columns", "columns": ["Units", "Amount"]})
    assert _formats_of(controller, ref) == {"Amount": "0.00%"}


@pytest.mark.parametrize("via", VIAS)
def test_a_dependent_that_names_columns_by_position_drops_its_formats_on_a_parent_reorder(
    app: QApplication, tmp_path: Path, via: str,
) -> None:
    controller = _controller(app, tmp_path)
    first = controller._active_source_id
    ref = _reference(controller, first)
    _edit(
        controller, via, ref,
        {"op": "demote_headers"},
        {"op": "remove_top_rows", "count": 1},
        {"op": "convert_type", "column": "Column2", "type": "decimal_number"},
    )
    _format(controller, ref, "Column2")
    _edit(controller, via, first, {"op": "reorder_columns", "columns": ["Units", "Amount"]})
    assert controller._loaded_candidates[ref].rows[0]["Column2"] == 3  # now the Units value
    assert _formats_of(controller, ref) == {}


# ----------------------------------------------------------------- 2. count_rows

@pytest.mark.parametrize("via", VIAS)
def test_count_rows_does_not_receive_the_format_of_a_column_named_count(
    app: QApplication, tmp_path: Path, via: str,
) -> None:
    controller = _controller(app, tmp_path, "Category,Count\nA,5\nB,6\nC,7\n")
    source_id = controller._active_source_id
    _format(controller, source_id, "Count")
    _edit(controller, via, source_id, {"op": "count_rows"})
    assert _cell(controller, 0, "Count") == "3"
    assert _formats_of(controller, source_id) == {}


# ----------------------------------------------------------------- 3. reorder and keep columns

@pytest.mark.parametrize("via", VIAS)
def test_reorder_columns_keeps_every_format(app: QApplication, tmp_path: Path, via: str) -> None:
    controller = _controller(app, tmp_path)
    source_id = controller._active_source_id
    _format(controller, source_id, "Amount")
    _format(controller, source_id, "Units", "#,0")
    _edit(controller, via, source_id, {"op": "reorder_columns", "columns": ["Units", "Amount"]})
    assert _formats_of(controller, source_id) == {"Amount": "0.00%", "Units": "#,0"}


@pytest.mark.parametrize("via", VIAS)
def test_keep_columns_drops_only_the_formats_of_columns_it_takes_away(
    app: QApplication, tmp_path: Path, via: str,
) -> None:
    controller = _controller(app, tmp_path)
    source_id = controller._active_source_id
    _format(controller, source_id, "Amount")
    _format(controller, source_id, "Units", "#,0")
    _edit(controller, via, source_id, {"op": "keep_columns", "columns": ["Category", "Amount"]})
    assert _formats_of(controller, source_id) == {"Amount": "0.00%"}


@pytest.mark.parametrize("via", VIAS)
def test_keep_columns_with_a_duplicate_that_takes_a_formatted_name_drops_that_name(
    app: QApplication, tmp_path: Path, via: str,
) -> None:
    """Guard: passes before this round too."""
    controller = _controller(app, tmp_path)
    source_id = controller._active_source_id
    _format(controller, source_id, "Amount")
    _edit(
        controller, via, source_id,
        {"op": "keep_columns", "columns": ["Category", "Units"]},
        {"op": "duplicate_column", "column": "Units", "new_name": "Amount"},
    )
    assert "Amount" in controller._headers
    assert _formats_of(controller, source_id) == {}


@pytest.mark.parametrize("via", VIAS)
def test_a_padded_rename_that_takes_a_formatted_name_drops_that_name(
    app: QApplication, tmp_path: Path, via: str,
) -> None:
    controller = _controller(app, tmp_path)
    source_id = controller._active_source_id
    _format(controller, source_id, "Amount")
    _edit(
        controller, via, source_id,
        {"op": "keep_columns", "columns": ["Category", "Units"]},
        {"op": "rename_column", "column": "Units", "new_name": " Amount "},
    )
    assert "Amount" in controller._headers
    assert _formats_of(controller, source_id) == {}


# ----------------------------------------------------------------- 4. script edit

def _script(names: str, values: str) -> str:
    columns = ", ".join(f"{name} = number" for name in names)
    return f"let S = #table(type table [{columns}], {{{{{values}}}}}) in S"


def _edit_script(controller: StudioController, source_id: str, script: str) -> None:
    """Advanced Editor from the Transform window: type the script, Done, Close & Apply."""
    queued: list = []

    def editor_exec(editor: PowerQueryMEditorDialog) -> QDialog.DialogCode:
        editor.editor.setPlainText(script)
        editor._preview_query()
        assert editor.done_button.isEnabled(), editor.status_label.text()
        editor._accept_query()
        return QDialog.DialogCode.Accepted

    def transform_exec(dialog: TransformDataDialog) -> QDialog.DialogCode:
        dialog._open_advanced_editor()
        while queued:
            queued.pop(0)()
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch("analytics_studio.controller.QTimer") as timer, \
            patch.object(PowerQueryMEditorDialog, "exec", new=editor_exec), \
            patch.object(TransformDataDialog, "exec", new=transform_exec):
        timer.singleShot.side_effect = lambda _ms, callback: queued.append(callback)
        controller._active_source_id = source_id
        assert controller.transform_data_dialog(), controller.statusMessage


def test_a_script_edit_drops_the_formats_of_the_query_and_of_its_dependents(app: QApplication, tmp_path: Path) -> None:
    controller = StudioController(app, _settings(tmp_path))
    assert controller.create_query_from_script("Base", _script("AB", "1, 2")), controller.statusMessage
    base = str(controller._project["data_sources"][-1]["id"])
    ref = _reference(controller, base)
    _format(controller, base, "A")
    _format(controller, ref, "A")
    before = deepcopy(controller._loaded_candidates[base].rows)
    _edit_script(controller, base, _script("BA", "1, 2"))
    assert before[0]["A"] == 1 and controller._loaded_candidates[base].rows[0]["A"] == 2
    assert _formats_of(controller, base) == {}
    assert _formats_of(controller, ref) == {}
