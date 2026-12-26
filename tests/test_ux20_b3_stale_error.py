"""UX20.B3 OI-431: the red message of one command is gone when the next command starts."""
import pytest
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio import transformations
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import CustomColumnDialog, TransformDataDialog


@pytest.fixture
def editor(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(transformations, "MAX_DATA_ROWS", 3)  # unpivot of 2 rows x 2 columns gives 4
    source = ImportCandidate("inline", ["a", "b"], [{"a": "1", "b": "2"}, {"a": "3", "b": "4"}], {}, [])
    dialog = TransformDataDialog(source, query_name="q")
    dialog.show()
    app.processEvents()
    yield dialog
    dialog.deleteLater()
    app.processEvents()


def _custom_column_error_on_screen(dialog, monkeypatch):
    seen = {}

    def run(box):
        seen["error"] = dialog.error_label.text() if dialog.error_label.isVisible() else ""
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(CustomColumnDialog, "exec", run)
    dialog._select_ribbon_operation("add_custom_column")
    return seen["error"]


def _unpivot(dialog):
    dialog.preview.selectAll()
    dialog._run_unpivot("columns" if not dialog._selected_preview_columns() else "only_selected")


def test_unpivot_error_is_gone_when_custom_column_opens(editor, monkeypatch):
    _unpivot(editor)
    assert "Unpivoting exceeds" in editor.error_label.text()
    assert _custom_column_error_on_screen(editor, monkeypatch) == ""
    assert not editor.error_label.isVisible()


def test_the_other_order_still_shows_the_unpivot_error(editor, monkeypatch):
    assert _custom_column_error_on_screen(editor, monkeypatch) == ""
    _unpivot(editor)
    assert editor.error_label.isVisible() and "Unpivoting exceeds" in editor.error_label.text()


def test_the_error_of_an_errored_step_stays(editor, monkeypatch):
    editor._step_error = (0, "broken")
    monkeypatch.setattr(TransformDataDialog, "_step_error_text", lambda self: "Step has an error: broken")
    editor._show_error("an old command message")
    assert _custom_column_error_on_screen(editor, monkeypatch) == "Step has an error: broken"
