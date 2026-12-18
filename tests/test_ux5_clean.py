"""UX5.1: crashes found by tools/clean_sweep.py (a modal error box at Close & Apply that the editor never warned about).

Each test failed on fix37 (118fd0b7) before its fix. Expected values come from the Power BI rule named in the test, never from the code under test.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.transformations import TransformationError, column_types_after_steps


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux5 clean"])


def _dialog(app) -> TransformDataDialog:
    candidate = ImportCandidate("inline", ["Id", "When"], [{"Id": "1", "When": "2024-03-05"}, {"Id": "2", "When": "2024-03-06"}], {}, [])
    dialog = TransformDataDialog(candidate)
    dialog.resize(1200, 700)
    dialog.show()
    app.processEvents()
    return dialog


@pytest.mark.parametrize("step", [
    {"op": "extract_text_between_delimiters", "column": "When", "start_delimiter": "-", "end_delimiter": "-", "start_occurrence": 0, "end_occurrence": 0},
    {"op": "extract_text_by_delimiter", "column": "When", "side": "before", "delimiter": "-", "occurrence": 0},
    {"op": "lowercase_text", "column": "When"},
])
def test_text_command_on_import_typed_date_is_refused_when_added_not_at_close_and_apply(app, step) -> None:
    """Close & Apply raises 'requires a text-typed column' (column_types_after_steps) for these commands on a date column.
    The editor must refuse the same step the moment it is added, like it does for a column the user typed by hand: a step the editor
    shows but Close & Apply cannot apply ends in an error box (UX5.1 CRASH, e2e4). The refusal text is the engine's own sentence."""
    dialog = _dialog(app)
    # the import's own Changed Type step carries retag=True (the cells stay as read, the column is only typed): the editor's replay accepts a
    # text command on it, while Close & Apply (column_types_after_steps) does not
    assert dialog._add_step({"op": "transform_column_types", "columns": [["Id", "text"], ["When", "date"]], "retag": True})
    before = [dict(s) for s in dialog._steps]
    added = dialog._add_step(dict(step))
    app.processEvents()
    assert added is False
    assert dialog._steps == before
    assert "requires a text-typed column" in dialog.error_label.text()
    # the controller's apply-time check agrees: the refused step list is the one it can apply
    column_types_after_steps(["Id", "When"], dialog._steps, initial_types=dialog._active_source_types())
    with pytest.raises(TransformationError, match="requires a text-typed column"):
        column_types_after_steps(["Id", "When"], [*before, step], initial_types=dialog._active_source_types())
    dialog.reject()
