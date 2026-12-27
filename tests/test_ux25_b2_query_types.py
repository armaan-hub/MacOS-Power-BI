"""UX25.B2 OI-612: the query types saved after Transpose, type every column, Unpivot Other are those of the columns
read (all whole numbers: the value column is a whole number), in the query and in a duplicate, reference and append."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog

from analytics_studio import local_table_dialogs
from analytics_studio.file_import import parse_file

from tests.test_ux25_b2_writers import app, edit, studio  # noqa: F401


def test_duplicate_reference_and_append_keep_the_value_type(studio, tmp_path, monkeypatch) -> None:
    path = tmp_path / "t.csv"
    path.write_text("a,b,c\n1,2,3\n4,5,6\n7,8,9\n")
    controller = studio()
    assert controller._commit_import(path, parse_file(path)), controller.statusMessage
    steps = [{"op": "transpose_table"},
             *({"op": "convert_type", "column": f"Column{i}", "type": "whole_number"} for i in (1, 2, 3)),
             {"op": "unpivot_other_columns", "columns": ["Column1"], "attribute_name": "A", "value_name": "V"}]
    types = {}

    def accept(dialog):
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)

    def kept(dialog, name):
        dialog._save_active_query_state()
        types[name] = dialog._query_states[dialog._active_query_id]["column_types"]["V"]

    def then(dialog):
        first = dialog._active_query_id
        for step in steps:
            assert dialog._add_step(dict(step)), dialog.error_label.text()
        kept(dialog, "query")
        dialog._duplicate_selected_query()
        kept(dialog, "duplicate")
        dialog.query_list.setCurrentRow(dialog._query_order.index(first))
        dialog._create_reference_query()
        kept(dialog, "reference")
        dialog._append_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()
        kept(dialog, "append")

    edit(controller, then)
    assert types == dict.fromkeys(("query", "duplicate", "reference", "append"), "whole_number")
