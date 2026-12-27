"""UX22.A2 OI-009: a Custom Column with mixed answers keeps its numbers in the query and is text in the model.

Expected values are plain Python on the synthetic rows a = 1, 5, 10; n = 7, 8, 9; k = "k"; parameter p = 3;
c = `if [a] > 1 then "x" else 2` (briefs/UX19_pbi_answers.md oi009_mixed: the first cell is the number 2)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.import_preview_dialog import FileImportPreviewDialog
from analytics_studio.local_table_dialogs import (
    AppendQueriesDialog,
    ManageQueryParametersDialog,
    MergeQueriesDialog,
    TransformDataDialog,
)

A, N = [1, 5, 10], [7, 8, 9]
C = ["2", "x", "x"]
MIXED = {"op": "add_custom_column", "name": "c", "expression": 'if [a] > 1 then "x" else 2', "output_type": "any"}
M = {"op": "add_custom_column", "name": "m", "expression": "[a] * p", "output_type": "whole_number"}


def _columns(controller, source_id):
    """Text stays text; in a column of another type the cell is read as its number ("1" and Decimal(1) alike). So a
    number left in a text column does not compare equal to its text."""
    candidate = controller._loaded_candidates[source_id]
    types = _types(controller, source_id)

    def cell(header, value):
        if value is None or types.get(header, "text") not in ("whole_number", "decimal_number", "boolean"):
            return value
        return float(value)

    return {header: [cell(header, row.get(header)) for row in candidate.rows] for header in candidate.headers}


def _types(controller, source_id):
    return dict(controller._model_table_for_source(controller._project, source_id)["column_types"])


def _nums(values):
    return [None if v is None else float(v) for v in values]


@pytest.fixture
def studio(tmp_path):
    app = QApplication.instance() or QApplication(["ux22 a2"])
    made = []

    def make(name="a"):
        controller = StudioController(app, QSettings(str(tmp_path / f"{name}.ini"), QSettings.Format.IniFormat))
        made.append(controller)
        return controller

    with patch("analytics_studio.controller.QMessageBox"), patch("analytics_studio.local_table_dialogs.QMessageBox"):
        yield make


def _import(controller, path: Path) -> str:
    def choose(dialog):
        dialog._accept_candidate("load")
        return QDialog.DialogCode.Accepted

    with patch.object(FileImportPreviewDialog, "exec", new=choose):
        assert controller._import_file_path(path), controller.statusMessage
    return controller.activeTableId


def _edit(controller, steps, *, parameter=None, check=None):
    def params(dialog):
        dialog._accepted_parameters = [{"name": "p", "type": "whole_number", "current_value": parameter, "description": ""}]
        return QDialog.DialogCode.Accepted

    def session(dialog):
        if parameter:
            with patch.object(ManageQueryParametersDialog, "exec", new=params):
                dialog._manage_query_parameters()
        for step in steps:
            assert dialog._add_step(dict(step)), dialog.error_label.text()
        if check:
            check(dialog)
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(TransformDataDialog, "exec", new=session):
        assert controller.transform_data_dialog(), controller.statusMessage


def _source(tmp_path: Path, controller) -> str:
    path = tmp_path / "base.csv"
    path.write_text("a,n,k\n1,7,k\n5,8,k\n10,9,k\n", encoding="utf-8")
    return _import(controller, path)


def _three_ways(tmp_path: Path, studio, controller, source_id, expected, types):
    """Contract (d): Close & Apply, Refresh, save and reopen all hold the same cells and types."""

    def check(current, when):
        got = _columns(current, source_id)
        for header, values in expected.items():
            assert got[header] == values, (when, header, got[header])
        held = _types(current, source_id)
        for header, kind in types.items():
            assert held[header] == kind, (when, header, held[header])
        assert "any" not in held.values(), (when, held)

    check(controller, "apply")
    controller.refresh_all_sources()
    check(controller, "refresh")
    path = tmp_path / "p.npa"
    assert controller._save_to(path), controller.statusMessage
    reopened = studio("reopened")
    assert reopened.open_project_path(path), reopened.statusMessage
    check(reopened, "reopen")
    reopened.refresh_all_sources()
    check(reopened, "reopen + refresh")
    return reopened


BASE = {"a": _nums(A), "n": _nums(N), "c": C}
BASE_TYPES = {"a": "whole_number", "n": "whole_number", "c": "text"}
CASES = {
    "plain": ([], None, BASE, BASE_TYPES),
    "param": ([M], "3", {**BASE, "m": _nums([3, 15, 30])}, {**BASE_TYPES, "m": "whole_number"}),
    "unpivot_param": (
        [M, {"op": "unpivot_columns", "columns": ["a", "c"], "attribute_name": "f", "value_name": "v"}], "3",
        {"n": _nums([7, 7, 8, 8, 9, 9]), "m": _nums([3, 3, 15, 15, 30, 30]), "v": ["1", "2", "5", "x", "10", "x"]},
        {"n": "whole_number", "m": "whole_number", "v": "text"},
    ),
    "pivot_param": (
        [M, {"op": "pivot_column", "attribute_column": "k", "value_column": "c", "aggregation": "none"}], "3",
        {"a": _nums(A), "m": _nums([3, 15, 30]), "k": C}, {"a": "whole_number", "k": "text"},
    ),
    "to_any": ([{"op": "convert_type", "column": "c", "type": "any"}], None, BASE, BASE_TYPES),
    "to_number": (
        [{"op": "convert_type", "column": "c", "type": "whole_number"}], None,
        {**BASE, "c": [2.0, None, None]}, {**BASE_TYPES, "c": "whole_number"},
    ),
    "concat": (
        [{"op": "add_custom_column", "name": "d", "expression": '[c] & "!"', "output_type": "text"}], None,
        {**BASE, "d": [None, "x!", "x!"]}, {**BASE_TYPES, "d": "text"},
    ),
    "compare": (
        [{"op": "add_custom_column", "name": "d", "expression": '[c] = "2"', "output_type": "boolean"}], None,
        {**BASE, "d": [0.0, 0.0, 0.0]}, BASE_TYPES,
    ),
    "copy": (
        [{"op": "add_custom_column", "name": "e", "expression": "[c]", "output_type": "any"}], None,
        {**BASE, "e": C}, {**BASE_TYPES, "e": "text"},
    ),
    "duplicate": ([{"op": "duplicate_column", "column": "c", "new_name": "e"}], None,
                  {**BASE, "e": C}, {**BASE_TYPES, "e": "text"}),
    "fill": ([{"op": "fill_down", "columns": ["c"]}], None, BASE, BASE_TYPES),
    "split": ([{"op": "split_column", "column": "c", "delimiter": "."}], None,
              {"c.1": C, "c.2": [None, None, None]}, {"c.1": "text"}),
    "group_max": (
        [{"op": "group_by", "columns": ["a"], "aggregations": [{"column": "c", "operation": "max", "new_name": "g"}]}],
        None, {"a": _nums(A), "g": C}, {"a": "whole_number", "g": "text"},
    ),
    "rename": ([{"op": "rename_column", "column": "c", "new_name": "r"}], None,
               {"a": _nums(A), "r": C}, {"r": "text"}),
    "merge_columns": (
        [{"op": "merge_columns", "columns": ["a", "c"], "new_name": "g", "separator": "-"}], None,
        {"n": _nums(N), "g": ["1-2", "5-x", "10-x"]}, {"g": "text"},
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_model_after_apply_refresh_and_reopen(name, tmp_path: Path, studio) -> None:
    steps, parameter, expected, types = CASES[name]
    controller = studio()
    source_id = _source(tmp_path, controller)

    def preview(dialog):
        if not steps:  # the preview keeps the number: the model is the only place that writes it as text
            first = dialog._preview_candidate.rows[0]["c"]
            assert not isinstance(first, str) and first == 2, repr(first)

    _edit(controller, [MIXED, *steps], parameter=parameter, check=preview)
    _three_ways(tmp_path, studio, controller, source_id, expected, types)


def test_editing_another_query_keeps_the_cells(tmp_path: Path, studio) -> None:
    controller = studio()
    source_id = _source(tmp_path, controller)
    _edit(controller, [MIXED])
    other = tmp_path / "other.csv"
    other.write_text("z\nq\n", encoding="utf-8")
    other_id = _import(controller, other)
    _edit(controller, [{"op": "uppercase_text", "column": "z"}])
    assert _columns(controller, other_id) == {"z": ["Q"]}
    assert _columns(controller, source_id)["c"] == C and _types(controller, source_id)["c"] == "text"


@pytest.mark.parametrize("kind", ["append", "merge", "reference"])
def test_queries_over_a_mixed_query(kind, tmp_path: Path, studio) -> None:
    controller = studio()
    source_id = _source(tmp_path, controller)
    _edit(controller, [MIXED])
    before = set(controller._loaded_candidates)
    if kind == "reference":
        parent = controller._loaded_candidates[source_id]
        assert controller._create_saved_query(
            "Ref", [source_id], parent, {"operation": "reference", "source_ids": [source_id]},
            _types(controller, source_id)), controller.statusMessage
    else:
        other = tmp_path / "other.csv"
        other.write_text("a,n,k,c\n20,1,k,y\n" if kind == "append" else "a,z\n1,7\n5,8\n10,9\n", encoding="utf-8")
        _import(controller, other)
        dialog_class = AppendQueriesDialog if kind == "append" else MergeQueriesDialog

        def accept(dialog):
            dialog._accept_query()
            return QDialog.DialogCode.Accepted

        with patch.object(dialog_class, "exec", new=accept):
            opened = controller.append_queries_dialog() if kind == "append" else controller.merge_queries_dialog()
            assert opened, controller.statusMessage
        before |= {controller._project["data_sources"][1]["id"]}
    child = next(key for key in controller._loaded_candidates if key not in before)
    columns = _columns(controller, child)
    expected_c = [*C, "y"] if kind == "append" else C
    assert columns["c"] == expected_c and _types(controller, child)["c"] == "text"
    kept = {k: v for k, v in _types(controller, child).items() if k != "c"}
    assert kept["a"] == "whole_number" and kept["n"] == "whole_number", kept
    reopened = _three_ways(tmp_path, studio, controller, child, columns, _types(controller, child))
    if kind != "append":  # the child's steps read the parent's type (any), not the model's (text)
        for current in (controller, reopened):
            source = next(s for s in current._project["data_sources"] if s["id"] == child)
            candidate = current._raw_candidates[child]
            assert current._query_input_column_types(source, current._project, candidate=candidate)["c"] == "any"
    controller.selectTable(child)
    _edit(controller, [{"op": "add_custom_column", "name": "d", "expression": '[c] & "!"', "output_type": "text"}])
    shown = [None, "x!", "x!", "y!"] if kind == "append" else [None, "x!", "x!"]
    columns = {**columns, "d": shown}
    _three_ways(tmp_path, studio, controller, child, columns, {"c": "text", "d": "text", "a": "whole_number"})
    # a change of the parent reaches the child through the dependent rebuild
    controller.selectTable(source_id)
    _edit(controller, [{"op": "add_custom_column", "name": "e", "expression": "[n]", "output_type": "whole_number"}])
    assert _columns(controller, child)["c"] == expected_c and _types(controller, child)["c"] == "text"


def test_calculated_column_and_table_over_a_mixed_query(tmp_path: Path, studio) -> None:
    controller = studio()
    source_id = _source(tmp_path, controller)
    _edit(controller, [MIXED])
    table = controller._model_table_for_source(controller._project, source_id)
    name = table["name"]
    assert not controller.save_calculated_column("Two", "[a] * 2"), controller.statusMessage
    expected = {"c": C, "Two": [2.0, 10.0, 20.0]}
    assert _columns(controller, source_id)["c"] == C and _columns(controller, source_id)["Two"] == expected["Two"]
    assert not controller.save_calculated_table_formula("Copy", f"DISTINCT('{name}'[c])"), controller.statusMessage
    child = next(key for key in controller._loaded_candidates if key != source_id)
    assert _columns(controller, child) == {"c": ["2", "x"]}
    reopened = _three_ways(tmp_path, studio, controller, source_id, expected, {"c": "text"})
    assert _columns(reopened, child) == {"c": ["2", "x"]}


def test_old_project_opens_unchanged(tmp_path: Path, studio) -> None:
    import json
    import shutil

    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("ux21_b1_old_project.npa", "ux21_b1_old_source.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    expected = json.loads((fixtures / "ux21_b1_old_expected.json").read_text(encoding="utf-8"))
    controller = studio()
    assert controller.open_project_path(tmp_path / "ux21_b1_old_project.npa"), controller.statusMessage
    table = controller._project["model"]["tables"][0]
    candidate = controller._loaded_candidates[table["source_id"]]
    assert [{h: row[h] for h in candidate.headers} for row in candidate.rows] == expected["rows"]
    assert table["column_types"] == expected["types"]


def test_one_way_into_the_model() -> None:
    """Every load goes through _load_into_model: the old function is called nowhere else in controller.py."""
    text = (Path(__file__).resolve().parents[1] / "analytics_studio" / "controller.py").read_text(encoding="utf-8")
    body = re.search(r"\n    def _load_into_model\(.*?(?=\n    def |\n    @)", text, re.S)
    assert body, "_load_into_model is missing"
    outside = text.replace(body.group(0), "")
    calls = re.findall(r"(?<!def )_model_candidate_with_format_errors_as_blank\(", outside)
    assert not calls, len(calls)


@pytest.mark.parametrize("kind", ["reference", "append", "merge", "merge_right"])
def test_replace_of_the_number_is_refused_over_a_mixed_query(kind, tmp_path: Path, studio) -> None:
    """An inherited mixed column answers Replace Values as in its own query: refused in words, never a silent no-op."""
    controller = studio()
    source_id = _source(tmp_path, controller)
    _edit(controller, [MIXED])
    before = set(controller._loaded_candidates)
    if kind == "reference":
        assert controller._create_saved_query(
            "Ref", [source_id], controller._loaded_candidates[source_id],
            {"operation": "reference", "source_ids": [source_id]},
            _types(controller, source_id)), controller.statusMessage
    else:
        other = tmp_path / "other.csv"
        other.write_text("a,n,k,c\n20,1,k,y\n" if kind == "append" else "a,z\n1,7\n5,8\n10,9\n", encoding="utf-8")
        other_id = _import(controller, other)
        before.add(other_id)
        if kind == "merge_right":
            controller.selectTable(other_id)  # the mixed query is the right side: c is an expanded column
        else:
            controller.selectTable(source_id)
        dialog_class = AppendQueriesDialog if kind == "append" else MergeQueriesDialog

        def accept(dialog):
            if kind == "merge_right":
                dialog.left_combo.setCurrentIndex(dialog.left_combo.findData(other_id))
                dialog.right_combo.setCurrentIndex(dialog.right_combo.findData(source_id))
            dialog._accept_query()
            return QDialog.DialogCode.Accepted

        with patch.object(dialog_class, "exec", new=accept):
            opened = controller.append_queries_dialog() if kind == "append" else controller.merge_queries_dialog()
            assert opened, controller.statusMessage
    child = next(key for key in controller._loaded_candidates if key not in before)
    column = next(h for h in controller._loaded_candidates[child].headers if h == "c" or h.endswith(".c"))
    held = _columns(controller, child)[column]
    assert held == ([*C, "y"] if kind == "append" else C), held
    replace = {"op": "replace_value", "column": column, "value": "2", "replacement": "z"}

    def refused(dialog):
        assert not dialog._add_step(dict(replace)), [row[column] for row in dialog._preview_candidate.rows]
        assert "holds numbers and text" in dialog.error_label.text(), dialog.error_label.text()

    def check(current):
        current.selectTable(child)
        _edit(current, [], check=refused)
        assert _columns(current, child)[column] == held

    check(controller)
    controller.refresh_all_sources()
    check(controller)
    path = tmp_path / "p.npa"
    assert controller._save_to(path), controller.statusMessage
    reopened = studio("reopened")
    assert reopened.open_project_path(path), reopened.statusMessage
    check(reopened)
    # a text cell is still replaced
    _edit(reopened, [{"op": "replace_value", "column": column, "value": "x", "replacement": "w"}])
    assert _columns(reopened, child)[column] == ["w" if v == "x" else v for v in held]


def test_replace_over_an_unpivot_with_no_mixed_column_answers_as_before(tmp_path: Path, studio) -> None:
    """UX22.B5: unpivot gives type any, but no mixed Custom Column: the text "2" becomes "z", the numbers stay."""
    controller = studio()
    path = tmp_path / "base.csv"
    path.write_text("id,tx,n\n1,q,2\n2,2,3\n", encoding="utf-8")
    source_id = _import(controller, path)
    _edit(controller, [
        {"op": "add_custom_column", "name": "w", "expression": "[n]", "output_type": "whole_number"},
        {"op": "remove_column", "column": "n"},
        {"op": "unpivot_columns", "columns": ["tx", "w"], "attribute_name": "f", "value_name": "c"},
        {"op": "replace_value", "column": "c", "value": "2", "replacement": "z"},
    ])
    assert _columns(controller, source_id)["c"] == ["q", 2, "z", 3]  # as fix37: q, number 2, the text 2 as z, 3


def test_replace_of_the_number_is_refused_when_unpivot_takes_a_mixed_column_in(tmp_path: Path, studio) -> None:
    controller = studio()
    source_id = _source(tmp_path, controller)
    unpivot = {"op": "unpivot_columns", "columns": ["a", "c"], "attribute_name": "f", "value_name": "v"}

    def refused(dialog):
        assert not dialog._add_step({"op": "replace_value", "column": "v", "value": "2", "replacement": "z"})
        assert "holds numbers and text" in dialog.error_label.text(), dialog.error_label.text()

    _edit(controller, [MIXED, unpivot])
    controller.selectTable(source_id)
    _edit(controller, [], check=refused)
