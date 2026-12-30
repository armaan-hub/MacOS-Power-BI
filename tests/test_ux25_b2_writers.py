"""UX25.B2 OI-604, OI-608: every writer of a step sets the mark on a table imported before the typed-cell option.
tests/fixtures/ux25_b2_fix37_project.npa was written by fix37 20aeb96c. Expected values are plain Python on its file:
true is 1, false is 0, the day of a date and time is its date, a blank is null."""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import PowerQueryMEditorDialog, TransformDataDialog
from analytics_studio.power_query_m import _canonical_m_steps

FILE = ("id,flag,at,n,V\n1,true,2026-01-05 08:30:00,5,5\n2,false,2026-01-06 08:30:00,,x\n"
        "3,,,7,7\n4,true,2026-01-08 00:00:00,8,9\n")
FIXTURES = Path(__file__).parent / "fixtures"
OLD = FIXTURES / "ux25_b2_fix37_project.npa"
# the saved steps sort by V (1, 3, 4, then 2, whose V is an error)
FLAG_NUMBERS = [1, None, 1, 0]
AT_DAYS = [date(2026, 1, 5), None, date(2026, 1, 8), date(2026, 1, 6)]
N_TEXT = ["5", "70", "8", None]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["b2 writers"])


@pytest.fixture
def studio(app, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: None)

    def make(folder="app"):
        controller = StudioController()
        controller._effective_app_data_dir = lambda: str(tmp_path / folder)  # type: ignore[method-assign]
        return controller

    return make


def open_fixture(studio, tmp_path, fixture=OLD, text=FILE):
    (tmp_path / "t.csv").write_text(text)
    path = tmp_path / "p.npa"
    quoted = json.dumps(str((tmp_path / "t.csv").resolve()))
    path.write_text(fixture.read_text().replace('"path": "t.csv"', f'"path": {quoted}'))
    controller = studio()
    assert controller.open_project_path(path), controller.statusMessage
    return controller


def new_import(studio, tmp_path):
    """A new import (option ``power_bi_typed``) with the fixture's saved steps."""
    (tmp_path / "t.csv").write_text(FILE)
    controller = studio()
    parsed = parse_file(tmp_path / "t.csv", {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True})
    assert controller._commit_import(tmp_path / "t.csv", parsed), controller.statusMessage
    # the fixture's result with no step over a failed cell (a new sort there is refused, OI-616): V is sorted as text first
    steps = [{"op": "sort_rows", "column": "V", "direction": "asc"}, to("V", "whole_number"),
             {"op": "replace_value", "column": "n", "value": "7", "replacement": "70", "replacer": "value"}]
    edit(controller, lambda dialog: [add(dialog, step) for step in steps])
    return controller


def add(dialog, step):
    assert dialog._add_step(dict(step)), dialog.error_label.text()


def edit(controller, then):
    def drive(dialog):
        then(dialog)
        dialog.apply_button.click()
        return dialog.result()

    original = TransformDataDialog.exec
    TransformDataDialog.exec = drive
    try:
        assert controller.transform_data_dialog(), controller.statusMessage
    finally:
        TransformDataDialog.exec = original


def column(controller, name, source_id=None):
    return [row[name] for row in controller._loaded_candidates[source_id or controller._active_source_id].rows]


def steps_of(controller, source_id=None):
    wanted = source_id or controller._active_source_id
    return next(s for s in controller._project["data_sources"] if s["id"] == wanted).get("transform_steps", [])


def to(name, type_name):
    return {"op": "convert_type", "column": name, "type": type_name}


def advanced_editor_adds(monkeypatch, m_type, name):
    """The Advanced Editor with one Change Type step typed at the end of the script."""
    def accept(editor):
        text = editor.editor.toPlainText()
        head, last = re.split(r"\nin\n\s*", text)
        editor.editor.setPlainText(
            f'{head},\n    #"Typed by hand" = Table.TransformColumnTypes({last}, {{{{"{name}", {m_type}}}}})'
            '\nin\n    #"Typed by hand"')
        editor._accept_query()
        assert editor.result() == QDialog.DialogCode.Accepted, editor.status_label.text()
        return editor.result()

    monkeypatch.setattr(PowerQueryMEditorDialog, "exec", accept)

    def then(dialog):
        dialog._open_advanced_editor()
        assert not dialog.error_label.text(), dialog.error_label.text()

    return then


def check_old_steps_kept(controller, source_id=None):
    saved = json.loads(OLD.read_text())["data_sources"][0]["transform_steps"]
    now = steps_of(controller, source_id)[:len(saved)]
    assert [step.get("cells") for step in now] == [step.get("cells") for step in saved]  # no old step gets a mark
    assert _canonical_m_steps(now) == _canonical_m_steps(saved)  # the Advanced Editor spells a sort another way


IMPORTS = ["old", "new"]


def source_of(which, studio, tmp_path):
    return open_fixture(studio, tmp_path) if which == "old" else new_import(studio, tmp_path)


@pytest.mark.parametrize("which", IMPORTS)
@pytest.mark.parametrize("name,type_name,expected", [
    ("flag", "whole_number", FLAG_NUMBERS), ("at", "date", AT_DAYS), ("n", "text", N_TEXT),
], ids=["604", "609", "608"])
def test_report_view_change_type(studio, tmp_path, which, name, type_name, expected) -> None:
    controller = source_of(which, studio, tmp_path)
    assert controller.setColumnType(name, type_name), controller.statusMessage
    assert column(controller, name) == expected
    if which == "old":
        check_old_steps_kept(controller)
        assert steps_of(controller)[-1] == {**to(name, type_name), "cells": "pbi_decimal" if type_name == "text" else "power_bi"}  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md): a to-text step added now is marked pbi_decimal


@pytest.mark.parametrize("which", IMPORTS)
def test_advanced_editor_step(studio, tmp_path, monkeypatch, which) -> None:
    controller = source_of(which, studio, tmp_path)
    edit(controller, advanced_editor_adds(monkeypatch, "Int64.Type", "flag"))
    assert column(controller, "flag") == FLAG_NUMBERS
    if which == "old":
        check_old_steps_kept(controller)
    path = tmp_path / "again.npa"
    assert controller._save_to(path), controller.statusMessage
    reopened = studio("reopened")
    assert reopened.open_project_path(path), reopened.statusMessage
    assert column(reopened, "flag") == FLAG_NUMBERS
    reopened.refresh_all_sources()
    assert column(reopened, "flag") == FLAG_NUMBERS


@pytest.mark.parametrize("which", IMPORTS)
def test_step_on_a_reference_query(studio, tmp_path, which) -> None:
    controller = source_of(which, studio, tmp_path)
    before = set(controller._loaded_candidates)

    def then(dialog):
        dialog._create_reference_query()
        add(dialog, to("flag", "whole_number"))

    edit(controller, then)
    child = next(key for key in controller._loaded_candidates if key not in before)
    assert column(controller, "flag", child) == FLAG_NUMBERS
    controller.refresh_all_sources()
    assert column(controller, "flag", child) == FLAG_NUMBERS


def test_a_step_on_a_text_column_gets_no_mark(studio, tmp_path) -> None:
    controller = open_fixture(studio, tmp_path)
    edit(controller, lambda dialog: [add(dialog, to("n", "text")),
                                     add(dialog, {"op": "sort_rows", "column": "n", "direction": "asc"})])
    assert steps_of(controller)[-1] == {"op": "sort_rows", "column": "n", "direction": "asc"}


def test_the_ux24_fixture_keeps_its_cells_after_a_new_step(studio, tmp_path) -> None:
    text = ("id,flag,at,n\n1,true,2026-01-05 08:30:00,5\n2,false,2026-01-06 08:30:00,\n"
            "3,,,7\n4,true,2026-01-08 00:00:00,8\n")
    controller = open_fixture(studio, tmp_path, FIXTURES / "ux24_b4_fix37_project.npa", text)
    assert controller.setColumnType("id", "text"), controller.statusMessage
    assert column(controller, "id") == ["1", "2", "3", "4"]
    assert {name: column(controller, name) for name in ("flag", "at", "n")} == {
        "flag": [None] * 4, "at": [None] * 4, "n": ["5", "", "7", "8"]}
