"""UX24.B6 OI-607, OI-605: the Replace Values dialog on the text cells of an imported typed column, and on a column that
holds numbers and text. Expected cells are plain Python on the synthetic CSV."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from analytics_studio import transformations
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import PowerQueryMEditorDialog, TransformDataDialog

SHOTS = Path(os.environ.get("UX24_SHOTS", Path(tempfile.gettempdir()) / "ux24_shots"))
CSV = ("id,n,x,flag,hole,two,t\n1,5,1.50,TRUE,5,1.5,a\n2,8,2.25,FALSE,,1.50,b\n3,5,1.50,TRUE,7,2.5,c\n"
       "4,9,3.00,FALSE,,3.5,d\n")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["b6"])


def in_editor(tmp_path, monkeypatch, drive):
    """Import CSV as a new import does and run ``drive(dialog)`` in the real editor."""
    path = tmp_path / "t.csv"
    path.write_text(CSV)
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert controller._commit_import(path, parse_file(path, {"power_bi_cells": True, "power_bi_dates": True}))
    failure = []

    def run(dialog):
        try:
            drive(dialog)
        except BaseException as exc:  # noqa: BLE001 - raised again outside the editor
            failure.append(exc)
        return 0

    monkeypatch.setattr(TransformDataDialog, "exec", run)
    controller.transform_data_dialog()
    if failure:
        raise failure[0]


def shoot(widget, name):
    app = QApplication.instance()
    SHOTS.mkdir(parents=True, exist_ok=True)
    saved = app.palette()
    for palette, window in (("light", "#ffffff"), ("dark", "#1b1b1b")):
        colours = QPalette(saved)
        colours.setColor(QPalette.ColorRole.Window, QColor(window))
        app.setPalette(colours)
        app.processEvents()
        widget.grab().save(str(SHOTS / f"b6_{name}_{palette}.png"))
    app.setPalette(saved)


def replace(dialog, column, find, new, *, edit=None):
    """Type into the real Replace Values dialog and click OK: (the dialog's sentence or "")."""
    dialog._open_replace_values_dialog(edit, column=column)
    sub = dialog._operation_dialog
    for box, text in ((sub.find_edit, find), (sub.replace_edit, new)):
        box.clear()
        QTest.keyClicks(box, text)
    QTest.mouseClick(sub.ok_button, Qt.MouseButton.LeftButton)
    said = sub.error_label.text()
    if said:
        label = sub.error_label
        QApplication.processEvents()
        assert label.height() >= label.heightForWidth(label.width()), "the sentence is cut off"
        shoot(sub, f"refused_{column}")
        sub.reject()
    return said


def cells(dialog, column):
    return [row[column] for row in dialog._preview_candidate.rows]


@pytest.mark.parametrize("column,find,new,expected", [
    pytest.param("n", "5", "50", ["50", "8", "50", "9"], id="whole"),
    pytest.param("x", "1.5", "4.75", ["4.75", "2.25", "4.75", "3.00"], id="decimal-written-1.50"),
    pytest.param("x", "1.50", "3", ["3.00", "2.25", "3.00", "3.00"], id="decimal-takes-the-columns-text"),
    pytest.param("flag", "true", "false", ["FALSE", "FALSE", "FALSE", "FALSE"], id="boolean"),
    pytest.param("hole", "null", "6", ["5", "6", "7", "6"], id="nulls"),
    pytest.param("hole", "5", "null", ["", "", "7", ""], id="to-null"),
    pytest.param("n", "77", "1", ["5", "8", "5", "9"], id="value-absent"),
])
def test_replace_on_an_imported_typed_column(app, tmp_path, monkeypatch, column, find, new, expected) -> None:
    def drive(dialog):
        before = dialog._preview_candidate.rows
        assert replace(dialog, column, find, new) == ""
        assert cells(dialog, column) == expected
        assert len(dialog._preview_candidate.rows) == len(before)
        step = dialog._steps[-1]
        # Edit Settings: OK on the unchanged step gives the same step and cells
        dialog._open_replace_values_dialog(len(dialog._steps) - 1)
        QTest.mouseClick(dialog._operation_dialog.ok_button, Qt.MouseButton.LeftButton) \
            if dialog._operation_dialog else None
        assert dialog._steps[-1] == step and cells(dialog, column) == expected
        # Advanced Editor round trip: edit the text (a comment) and press Done in the real editor
        seen = []

        def done(editor_dialog):
            editor_dialog.editor.setPlainText("// note\n" + editor_dialog.editor.toPlainText())
            QApplication.processEvents()
            editor_dialog.done_button.click()
            seen.append(editor_dialog.error_label.text() if hasattr(editor_dialog, "error_label") else "")
            return editor_dialog.result()

        monkeypatch.setattr(PowerQueryMEditorDialog, "exec", done)
        dialog._open_advanced_editor()
        assert seen and dialog._steps[-1]["op"] == "replace_value", seen
        assert cells(dialog, column) == expected, dialog._steps

    in_editor(tmp_path, monkeypatch, drive)


def test_one_number_written_two_ways_is_refused_in_words(app, tmp_path, monkeypatch) -> None:
    def drive(dialog):
        steps = list(dialog._steps)
        assert replace(dialog, "two", "1.5", "9") == (
            "Column 'two' holds 1.5 written in more than one way (1.5, 1.50). Replacing it is not available yet; "
            "use Change Type on the column first, then replace.")
        assert dialog._steps == steps
        # the way out the sentence names works
        assert dialog._add_step({"op": "convert_type", "column": "two", "type": "decimal_number"})
        assert replace(dialog, "two", "1.5", "9") == ""
        assert cells(dialog, "two") == [9, 9, 2.5, 3.5]

    in_editor(tmp_path, monkeypatch, drive)


@pytest.mark.parametrize("find,sentence", [
    ("5", "Column 'Value' holds numbers and text. Replacing the number 5 in it is not available yet; use Change Type "
          "to Text first."),
])
def test_replace_after_unpivot_is_refused_in_the_dialog(app, tmp_path, monkeypatch, find, sentence) -> None:
    def drive(dialog):
        assert dialog._add_step({"op": "convert_type", "column": "n", "type": "whole_number"})
        assert dialog._add_step({"op": "unpivot_columns", "columns": ["n", "t"], "attribute_name": "Attribute",
                                 "value_name": "Value"})
        steps, before = list(dialog._steps), cells(dialog, "Value")
        assert replace(dialog, "Value", find, "50") == sentence
        assert dialog._steps == steps and cells(dialog, "Value") == before
        assert replace(dialog, "Value", "a", "z") == ""  # a text cell is still replaced
        assert cells(dialog, "Value") == ["z" if cell == "a" else cell for cell in before]

    in_editor(tmp_path, monkeypatch, drive)
