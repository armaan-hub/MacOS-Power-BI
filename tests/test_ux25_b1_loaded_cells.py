"""UX25.B1 MUST 1: a step that only compares, fills or replaces outputs the loaded cells of a new import, so a later
Merge / Append against a table that still holds text matches. Expected values are plain Python on the synthetic rows."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import AppendQueriesDialog, MergeQueriesDialog
from analytics_studio.query_engine import append_candidates
from analytics_studio.transformations import apply_transformations
from test_ux24_b6_replace_dialog import replace as dialog_replace
from test_ux25_b1_typed_cells import app, editor  # noqa: F401
from ux25_b1_options import new_import_options


def two_imports(tmp_path, left: str, right: str):
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    ids = []
    for name, text in (("left", left), ("right", right)):
        path = tmp_path / f"{name}.csv"
        path.write_text(text)
        assert controller._commit_import(path, parse_file(path, new_import_options())), controller.statusMessage
        ids.append(controller._active_source_id)
    assert controller.selectTable(ids[0]), controller.statusMessage
    return controller, ids


def clean(controller, monkeypatch, drive) -> None:
    def run(dialog):
        drive(dialog)
        dialog.apply_button.click()

    editor(controller, monkeypatch, run)


def combined(controller, monkeypatch, dialog_class, action):
    def accept(dialog):
        dialog.query_name_edit.setText("out")
        dialog._accept_query()
        assert dialog.result() == QDialog.DialogCode.Accepted
        return dialog.result()

    monkeypatch.setattr(dialog_class, "exec", accept)
    assert action(), controller.statusMessage
    return controller._loaded_candidates[controller._active_source_id].rows


LEFT = "qty,name\n2,b\n1,a\n3,c\n"
RIGHT = "qty,label\n1,one\n2,two\n3,three\n"


@pytest.mark.parametrize("step", [
    {"op": "sort_rows", "column": "qty", "direction": "asc"},
    {"op": "sort_rows_by_columns", "sorts": [{"column": "qty", "direction": "asc"}]},
    {"op": "filter_rows", "column": "qty", "operator": "greater_than", "value": "0"},
    {"op": "filter_rows_advanced", "clauses": [
        {"column": "qty", "operator": "greater_than", "value": "0", "join": "and"}]},
    {"op": "remove_duplicates", "columns": ["qty"]},
    {"op": "remove_blank_rows"},
    {"op": "fill_down", "columns": ["qty"]},
    {"op": "fill_up", "columns": ["qty"]},
], ids=lambda step: step["op"])
def test_merge_after_a_comparing_step_matches(app, tmp_path, monkeypatch, step) -> None:
    controller, _ids = two_imports(tmp_path, LEFT, RIGHT)
    clean(controller, monkeypatch, lambda dialog: dialog._add_step(dict(step)))
    rows = combined(controller, monkeypatch, MergeQueriesDialog, controller.merge_queries_dialog)
    label = next(name for name in rows[0] if "label" in name)
    assert sorted(str(row[label]) for row in rows) == ["one", "three", "two"]


def test_append_after_sort_then_remove_duplicates(app, tmp_path, monkeypatch) -> None:
    controller, _ids = two_imports(tmp_path, LEFT, "qty,name\n1,a\n2,b\n3,c\n")
    clean(controller, monkeypatch,
          lambda dialog: dialog._add_step({"op": "sort_rows", "column": "qty", "direction": "asc"}))
    rows = combined(controller, monkeypatch, AppendQueriesDialog, controller.append_queries_dialog)
    assert len(rows) == 6
    clean(controller, monkeypatch, lambda dialog: dialog._add_step({"op": "remove_duplicates"}))
    assert len(controller._loaded_candidates[controller._active_source_id].rows) == 3


@pytest.mark.parametrize("command", ["fill", "replace"])
def test_fill_and_replace_then_merge_on_the_key(app, tmp_path, monkeypatch, command) -> None:
    left = "qty,name\n1,a\n,b\n3,c\n" if command == "fill" else "qty,name\n1,a\n2,b\n9,c\n"
    controller, _ids = two_imports(tmp_path, left, RIGHT)

    def drive(dialog):
        if command == "fill":
            assert dialog._add_step({"op": "fill_down", "columns": ["qty"]})
        else:
            assert dialog_replace(dialog, "qty", "9", "3") == ""

    clean(controller, monkeypatch, drive)
    rows = combined(controller, monkeypatch, MergeQueriesDialog, controller.merge_queries_dialog)
    label = next(name for name in rows[0] if "label" in name)
    expected = ["one", "one", "three"] if command == "fill" else ["one", "three", "two"]
    assert sorted(str(row[label]) for row in rows) == expected


def test_engine_append_of_a_sorted_table_then_remove_duplicates(tmp_path) -> None:
    path = tmp_path / "e.csv"
    path.write_text("qty,name\n2,b\n1,a\n3,c\n")
    loaded = parse_file(path, new_import_options())
    ordered = apply_transformations(loaded, [{"op": "sort_rows", "column": "qty", "direction": "asc"}])
    appended = append_candidates([ordered, loaded])
    assert len(apply_transformations(appended, [{"op": "remove_duplicates"}]).rows) == 3
