"""UX25.B2 review round, OI-616: a refused Advanced Editor text changes no state and the editor opens again with it."""
from __future__ import annotations

import re

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from analytics_studio import local_table_dialogs, power_query_m
from analytics_studio.local_table_dialogs import PowerQueryMEditorDialog

from tests.test_ux25_b2_error_keys import SORT
from tests.test_ux25_b2_writers import app, edit, open_fixture, studio  # noqa: F401


@pytest.mark.parametrize("live_rows", [5000, 0])  # 0: a large source, previewed after a pause
def test_a_refused_editor_text_changes_nothing_and_opens_again(studio, tmp_path, monkeypatch, live_rows) -> None:
    monkeypatch.setattr(power_query_m, "_LIVE_EVALUATION_ROWS", live_rows)
    controller = open_fixture(studio, tmp_path)
    opened = []

    def append(dialog):
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    def editor_exec(editor):
        opened.append(editor.editor.toPlainText())
        if len(opened) == 2:
            assert editor.parent().error_label.text() == SORT  # before the shown editor clears it (OI-431)
            QTest.qWait(900)  # past the delayed preview, which must not replace the sentence
            assert editor.status_label.text() == SORT
            return QDialog.DialogCode.Rejected
        head, last = re.split(r"\nin\n\s*", opened[0])
        editor.editor.setPlainText(
            f'{head},\n    #"Typed by hand" = Table.Sort({last}, {{{{"V", Order.Descending}}}})'
            '\nin\n    #"Typed by hand"')
        opened.append(editor.editor.toPlainText())
        opened.pop(0)
        editor._accept_query()
        assert editor.result() == QDialog.DialogCode.Accepted, editor.status_label.text()
        return editor.result()

    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", append)
    monkeypatch.setattr(PowerQueryMEditorDialog, "exec", editor_exec)

    def then(dialog):
        dialog._append_queries()
        state = dialog._query_states[dialog._active_query_id]
        source, steps = dialog._source_candidate, list(dialog._steps)
        kept = state["source_candidate"]
        dialog._open_advanced_editor()
        assert dialog._source_candidate is source and state["source_candidate"] is kept
        assert dialog._steps == steps and "Typed by hand" not in (state.get("m_script") or "")
        assert len(opened) == 2 and opened[1] == opened[0] and "Typed by hand" in opened[1]

    edit(controller, then)
