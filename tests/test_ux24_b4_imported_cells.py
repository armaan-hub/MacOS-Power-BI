"""UX24.B4 OI-604, OI-609, OI-608: a typed column of an imported CSV holds the text of the file; a new step reads it.
Expected values: true is 1 (saved Power BI answers tests/pq_change_type_answers.json c0603, c0621), false is 0, the day
of a date and time is its date, a blank is null (plain Python)."""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio import transformations
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import PowerQueryMEditorDialog, TransformDataDialog

CSV = ("id,flag,at,n,d\n1,true,2026-01-05 08:30:00,5,2026-01-05\n2,false,2026-01-06 08:30:00,,\n"
       "3,,,7,2026-01-07\n4,true,2026-01-08 00:00:00,8,2026-01-08\n")


CSV_OF_THE_FIXTURE = ("id,flag,at,n\n1,true,2026-01-05 08:30:00,5\n2,false,2026-01-06 08:30:00,\n"
                      "3,,,7\n4,true,2026-01-08 00:00:00,8\n")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["b4 cells"])


def apply_in_editor(tmp_path, monkeypatch, steps):
    """Import as a new CSV import does, add ``steps`` in the editor, Close & Apply: (model rows, saved steps, source)."""
    path = tmp_path / "t.csv"
    path.write_text(CSV)
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    parsed = parse_file(path, {"power_bi_cells": True, "power_bi_dates": True})
    assert controller._commit_import(path, parsed), controller.statusMessage
    seen = {}

    def drive(dialog):
        for step in steps:
            assert dialog._add_step(dict(step)), dialog.error_label.text()
        seen["steps"], seen["source"] = list(dialog._steps), dialog._source_candidate
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(TransformDataDialog, "exec", drive)
    assert controller.transform_data_dialog(), controller.statusMessage
    return controller._loaded_candidates[controller._active_source_id].rows, seen["steps"], seen["source"]


def to(column, type_name):
    return {"op": "convert_type", "column": column, "type": type_name}


UNPIVOT = {"op": "unpivot_columns", "columns": ["n"], "attribute_name": "A", "value_name": "V"}


@pytest.mark.parametrize("step,column,expected", [
    pytest.param(to("flag", "whole_number"), "flag", [1, 0, None, 1], id="604-whole"),
    pytest.param(to("flag", "decimal_number"), "flag", [Decimal(1), Decimal(0), None, Decimal(1)], id="604-decimal"),
    pytest.param(to("at", "date"), "at", [date(2026, 1, 5), date(2026, 1, 6), None, date(2026, 1, 8)], id="609"),
    pytest.param(to("n", "text"), "n", ["5", None, "7", "8"], id="608-number-text"),
    pytest.param(to("d", "text"), "d", [None], id="608-date-text"),
    pytest.param(to("flag", "text"), "flag", ["true", "false", None, "true"], id="608-flag-text"),
    pytest.param(UNPIVOT, "V", [5, 7, 8], id="608-unpivot"),
    pytest.param({"op": "fill_down", "columns": ["n"]}, "n", ["5", "5", "7", "8"], id="608-fill"),
])
def test_step_on_an_imported_typed_column(app, tmp_path, monkeypatch, step, column, expected) -> None:
    rows, _steps, _source = apply_in_editor(tmp_path, monkeypatch, [step])
    cells = [row[column] for row in rows]
    if column == "d":  # date to text form is not measured (saved answer c0537 formats a date as 1/5/2024)
        cells, expected = cells[1:2], [None]  # row 2 is the blank one
    assert cells == expected


@pytest.mark.parametrize("step", [to("flag", "whole_number"), to("at", "date"), to("n", "text"), UNPIVOT],
                         ids=["604", "609", "608-text", "608-unpivot"])
def test_a_step_saved_without_the_mark_gives_what_it_gave_before(app, tmp_path, monkeypatch, step) -> None:
    """A project saved by fix37 holds these steps as written here: its cells must not change on reopen."""
    _rows, steps, source = apply_in_editor(tmp_path, monkeypatch, [step])
    old = [{key: value for key, value in item.items() if key != "cells"} for item in steps]
    result = transformations.apply_transformations(source, old)
    column = "V" if step["op"] == "unpivot_columns" else step["column"]
    cells = [None if transformations.is_cell_error(row[column]) else row[column] for row in result.rows]
    assert cells == {"flag": [None] * 4, "at": [None] * 4, "n": ["5", "", "7", "8"], "V": ["5", "", "7", "8"]}[column]


def test_the_read_cells_survive_save_and_reopen(app, tmp_path, monkeypatch) -> None:
    path = tmp_path / "t.csv"
    path.write_text(CSV)
    first = StudioController()
    first._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert first._commit_import(path, parse_file(path, {"power_bi_cells": True, "power_bi_dates": True}))

    def drive(dialog):
        for step in (to("flag", "whole_number"), to("at", "date"), to("n", "text")):
            assert dialog._add_step(dict(step)), dialog.error_label.text()
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(TransformDataDialog, "exec", drive)
    assert first.transform_data_dialog(), first.statusMessage
    saved = tmp_path / "p.npa"
    assert first._save_to(saved), first.statusMessage
    second = StudioController()
    second._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert second.open_project_path(saved), second.statusMessage
    rows = second._loaded_candidates[second._active_source_id].rows
    assert [row["flag"] for row in rows] == [1, 0, None, 1]
    assert [row["at"] for row in rows] == [date(2026, 1, 5), date(2026, 1, 6), None, date(2026, 1, 8)]
    assert [row["n"] for row in rows] == ["5", None, "7", "8"]


def test_a_project_saved_by_the_old_code_opens_unchanged(app, tmp_path, monkeypatch) -> None:
    """tests/fixtures/ux24_b4_fix37_project.npa was written by fix37 (893c7723): true/false to whole number and
    date/time to date loaded as blanks, and a blank number changed to text stayed empty text."""
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    fixture = Path(__file__).parent / "fixtures" / "ux24_b4_fix37_project.npa"
    path = tmp_path / "p.npa"
    # the fixture stores a bare file name (no absolute path): point it at this run's copy
    path.write_text(fixture.read_text().replace('"path": "t.csv"', f'"path": {json.dumps(str((tmp_path / "t.csv").resolve()))}'))
    (tmp_path / "t.csv").write_text(CSV_OF_THE_FIXTURE)  # the project holds the file's name, not its rows
    boxes = []  # a box waits for a click; record it instead
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: boxes.append(args[1:]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: boxes.append(args[1:]))
    assert controller.open_project_path(path), controller.statusMessage
    assert boxes == []
    rows = controller._loaded_candidates[controller._active_source_id].rows
    assert {name: [row[name] for row in rows] for name in ("flag", "at", "n")} == {
        "flag": [None] * 4, "at": [None] * 4, "n": ["5", "", "7", "8"]}


def drive_editor(tmp_path, monkeypatch, steps, then):
    """apply_in_editor, with ``then(dialog)`` run after the steps and before Close & Apply."""
    path = tmp_path / "t.csv"
    path.write_text(CSV)
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    parsed = parse_file(path, {"power_bi_cells": True, "power_bi_dates": True})
    assert controller._commit_import(path, parsed), controller.statusMessage
    seen = {}

    def drive(dialog):
        for step in steps:
            assert dialog._add_step(dict(step)), dialog.error_label.text()
        then(dialog)
        seen["steps"] = list(dialog._steps)
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(TransformDataDialog, "exec", drive)
    assert controller.transform_data_dialog(), controller.statusMessage
    return controller._loaded_candidates[controller._active_source_id].rows, seen["steps"]


def edit_formula(index, old, new):
    def then(dialog):
        dialog._select_step_row(index)
        text = dialog.formula_bar.text()
        assert old in text, text
        dialog.formula_bar.setText(text.replace(old, new))
        dialog._apply_formula_bar()
        assert not dialog.error_label.text(), dialog.error_label.text()

    return then


@pytest.mark.parametrize("edited", [1, 0], ids=["edit-the-step", "edit-an-earlier-step"])
def test_a_formula_bar_edit_keeps_a_marked_step_reading_the_cells(app, tmp_path, monkeypatch, edited) -> None:
    steps = [to("at", "date"), to("flag", "whole_number")]
    then = (edit_formula(3, "Int64.Type", "type number") if edited else edit_formula(2, "type date", "type date"))
    rows, saved = drive_editor(tmp_path, monkeypatch, steps, then)
    expected = [Decimal(1), Decimal(0), None, Decimal(1)] if edited else [1, 0, None, 1]
    assert [row["flag"] for row in rows] == expected
    assert [row["at"] for row in rows] == [date(2026, 1, 5), date(2026, 1, 6), None, date(2026, 1, 8)]
    assert [step.get("cells") for step in saved if step["op"] == "convert_type"] == ["power_bi", "power_bi"]


def test_a_formula_bar_edit_marks_an_old_step_it_changes(app, tmp_path, monkeypatch) -> None:
    def then(dialog):
        dialog._steps = [{key: value for key, value in step.items() if key != "cells"} for step in dialog._steps]
        dialog._render_steps()
        edit_formula(2, "Int64.Type", "type number")(dialog)

    rows, saved = drive_editor(tmp_path, monkeypatch, [to("flag", "whole_number")], then)
    assert [step.get("cells") for step in saved] == [None] * (len(saved) - 1) + ["power_bi"]  # UX25.B2: an edit is a new step
    assert [row["flag"] for row in rows] == [Decimal(1), Decimal(0), None, Decimal(1)]


def test_settings_save_keeps_a_marked_step_reading_the_cells(app, tmp_path, monkeypatch) -> None:
    def then(dialog):
        dialog._select_step(2)  # as Edit Settings does: the form takes the step's values
        assert dialog._update_selected_step(), dialog.error_label.text()

    rows, saved = drive_editor(tmp_path, monkeypatch, [to("flag", "whole_number")], then)
    assert saved[2].get("cells") == "power_bi"
    assert [row["flag"] for row in rows] == [1, 0, None, 1]


def test_advanced_editor_opens_and_accepts_a_marked_step(app, tmp_path, monkeypatch) -> None:
    opened = []

    def accept(editor):
        opened.append(editor.windowTitle())
        editor._accept_query()
        return editor.result()

    monkeypatch.setattr(PowerQueryMEditorDialog, "exec", accept)

    def then(dialog):
        dialog._open_advanced_editor()
        assert not dialog.error_label.text(), dialog.error_label.text()

    rows, saved = drive_editor(tmp_path, monkeypatch, [to("flag", "whole_number")], then)
    assert len(opened) == 1
    assert saved[2].get("cells") == "power_bi"
    assert [row["flag"] for row in rows] == [1, 0, None, 1]
