"""UX24.B3 OI-478: selecting a step after a broken step shows the broken step's message and prints nothing."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog


def test_a_step_after_a_broken_step_can_be_selected(monkeypatch):
    QApplication.instance() or QApplication(["ux24 b3"])
    printed: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, trace: printed.append(value))
    source = ImportCandidate(kind="test", headers=["a", "n"], rows=[{"a": "x", "n": "1"}], options={}, notices=[])
    dialog = TransformDataDialog(source)
    for step in ({"op": "rename_column", "column": "a", "new_name": "b"}, {"op": "uppercase_text", "column": "b"},
                 {"op": "rename_column", "column": "n", "new_name": "m"}):
        assert dialog._add_step(dict(step)), dialog.error_label.text()
    dialog._select_step_row(0)
    dialog._remove_step()
    assert dialog._step_error and dialog._step_error[0] == 0, dialog._step_error
    steps = list(dialog._steps)

    dialog._select_step_row(1)
    base = dialog._editor_base_candidate()

    assert printed == []
    assert base.headers == ["Error"]
    assert dialog.error_label.text() == dialog._step_error_text()
    assert dialog._steps == steps
    dialog.deleteLater()
