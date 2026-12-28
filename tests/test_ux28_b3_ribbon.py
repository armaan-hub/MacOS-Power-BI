"""UX28.B3 OI-614: the ribbon's Data Type names the type of the selected preview column, after the OI-561 steps.
Plain Python: both unpivoted columns are set to Whole Number, so the value column c is a whole number."""

from unittest.mock import patch

from PySide6.QtWidgets import QAbstractButton, QDialog

from analytics_studio.local_table_dialogs import TransformDataDialog
from test_ux23_b1_unpivot_preview import _edit, _import, studio  # noqa: F401 (fixture)


def test_the_ribbon_names_the_type_of_the_selected_column(tmp_path, studio):  # noqa: F811
    controller = studio()
    _import(controller, tmp_path / "a.csv", "x,y\n1,2\n3,4\n")
    _edit(controller, [
        {"op": "transpose_table"},
        {"op": "transform_column_types", "columns": [["Column1", "whole_number"], ["Column2", "whole_number"]]},
        {"op": "unpivot_other_columns", "columns": ["Column1"], "attribute_name": "a", "value_name": "c"},
    ])
    seen = []

    def session(dialog):
        button = dialog.findChild(QAbstractButton, "powerQueryDataTypeButton")
        seen.append(button.text())
        headers = [p["name"] for p in dialog.preview_header._profiles]
        for name in ("c", "a"):
            dialog.preview.selectColumn(headers.index(name))
            seen.append(button.text())
        return QDialog.DialogCode.Rejected

    with patch.object(TransformDataDialog, "exec", new=session):
        controller.transform_data_dialog()
    assert [text.replace("\n", " ") for text in seen] == [
        "Data Type: Any", "Data Type: Whole Number", "Data Type: Text"]
