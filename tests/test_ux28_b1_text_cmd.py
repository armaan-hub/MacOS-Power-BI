"""UX28.B1 OI-730: a Text.Upper typed in the Advanced Editor over a mixed Custom Column makes the number an error cell,
like the ribbon Uppercase. Expected: the saved Power BI answer of OI-519 (2); "X", "Y" are plain Python str.upper."""
from unittest.mock import patch

from test_ux22_a2_mixed import (  # noqa: F401  (studio is a fixture)
    MIXED, AppendQueriesDialog, QDialog, TransformDataDialog, _edit, _import, _source, studio,
)
from test_ux27_b5_upper_mixed import PBI
from analytics_studio.local_table_dialogs import PowerQueryMEditorDialog


def upper_in_editor(dialog):
    """Types one Table.TransformColumns line with Text.Upper after the last step of the script."""
    head, tail = dialog.editor.toPlainText().rsplit("\nin", 1)
    last = tail.strip()
    dialog.editor.setPlainText(
        f'{head.rstrip()},\n    Upper = Table.TransformColumns({last}, {{{{"c", Text.Upper, type text}}}})\nin\n    Upper')
    dialog._accept_query()
    assert dialog.result() == QDialog.DialogCode.Accepted, dialog.status_label.text()
    return QDialog.DialogCode.Accepted


def _appended(tmp_path, c):
    source_id = _source(tmp_path, c)
    _edit(c, [MIXED])
    other = tmp_path / "other.csv"
    other.write_text("a,n,k,c\n20,1,k,y\n", encoding="utf-8")
    _import(c, other)
    c.selectTable(source_id)
    before = set(c._loaded_candidates)

    def accept(dialog):
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    with patch.object(AppendQueriesDialog, "exec", new=accept):
        assert c.append_queries_dialog(), c.statusMessage
    child = next(key for key in c._loaded_candidates if key not in before)
    c.selectTable(child)
    return child


def test_text_upper_typed_in_the_editor(tmp_path, studio):
    c = studio()
    table = _appended(tmp_path, c)
    expected = [None, "X", "X", "Y"]  # an error cell loads as empty
    shown = []

    def session(dialog):
        dialog._open_advanced_editor()
        shown.extend(getattr(row["c"], "message", row["c"]) for row in dialog._preview_candidate.rows)
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(PowerQueryMEditorDialog, "exec", new=upper_in_editor), \
            patch.object(TransformDataDialog, "exec", new=session):
        assert c.transform_data_dialog(), c.statusMessage
    loaded = [row["c"] for row in c._loaded_candidates[table].rows]
    print("RUN", "preview", shown, "loaded", loaded)
    assert shown == [PBI, *expected[1:]]
    assert loaded == expected
    c.refresh_all_sources()
    assert [row["c"] for row in c._loaded_candidates[table].rows] == expected, c.statusMessage
