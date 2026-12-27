"""UX21.B1 OI-009: the editor shows an Any custom column as numbers and text, and the dialog shows Any as chosen."""

from __future__ import annotations

import os
from decimal import Decimal
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import CustomColumnDialog, TransformDataDialog

MIXED = 'if [a] > 1 then "x" else 2'


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux21 b1"])


def _dialog(app) -> TransformDataDialog:
    dialog = TransformDataDialog(ImportCandidate("inline", ["a"], [{"a": "1"}, {"a": "5"}], {}, []))
    dialog.resize(1300, 760)
    dialog.show()
    app.processEvents()
    assert dialog._add_step({"op": "convert_type", "column": "a", "type": "whole_number"})
    return dialog


def _add_column(dialog) -> None:
    def accept(custom):
        custom.column = ("c", MIXED)
        return QDialog.DialogCode.Accepted

    with patch.object(CustomColumnDialog, "exec", new=accept), patch.object(CustomColumnDialog, "column", None):
        assert dialog._launch_custom_column_dialog()


def test_new_mixed_column_is_any_with_the_number_kept(app) -> None:
    dialog = _dialog(app)
    _add_column(dialog)
    assert dialog._steps[-1]["output_type"] == "any", dialog.error_label.text()
    assert [row["c"] for row in dialog._preview_candidate.rows] == [Decimal(2), "x"]
    dialog._select_step_row(len(dialog._steps) - 1)
    assert dialog.custom_output_type_combo.currentText() == "Any"
    profile = dialog.preview_header._profiles[1]
    assert profile["type"] == "any"
    dialog.reject()


def test_the_user_can_still_pick_text(app) -> None:
    dialog = _dialog(app)
    _add_column(dialog)
    dialog._select_step_row(len(dialog._steps) - 1)
    dialog._set_combo_data(dialog.custom_output_type_combo, "text")
    dialog._update_selected_step()
    assert dialog._steps[-1].get("output_type", "text") == "text", dialog.error_label.text()
    assert [row["c"] for row in dialog._preview_candidate.rows] == ["2", "x"]
    dialog.reject()
