"""UX24.B3 OI-561: reopened after Transpose, types and Unpivot Other, the editor names the type the loaded table has.

Plain Python: every unpivoted column is set to one number type, so the value column has that type."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from test_ux23_b1_unpivot_preview import _edit, _import, studio  # noqa: F401 (fixture)

from PySide6.QtWidgets import QDialog

from analytics_studio.local_table_dialogs import TransformDataDialog


def _header_types(controller) -> dict[str, str]:
    seen: dict[str, str] = {}

    def session(dialog):
        seen.update({p["name"]: p["type"] for p in dialog.preview_header._profiles})
        return QDialog.DialogCode.Rejected

    with patch.object(TransformDataDialog, "exec", new=session):
        controller.transform_data_dialog()
    return seen


@pytest.mark.parametrize("kind,text", [("whole_number", "x,y\n1,2\n3,4\n"), ("decimal_number", "x,y\n1.5,2.5\n3.5,4.5\n")])
def test_the_reopened_editor_types_the_unpivoted_value(kind, text, tmp_path: Path, studio) -> None:  # noqa: F811
    controller = studio()
    source_id = _import(controller, tmp_path / "a.csv", text)

    _edit(controller, [
        {"op": "transpose_table"},
        {"op": "transform_column_types", "columns": [["Column1", kind], ["Column2", kind]]},
        {"op": "unpivot_other_columns", "columns": ["Column1"], "attribute_name": "a", "value_name": "c"},
    ])

    table = controller._model_table_for_source(controller._project, source_id)
    assert table["column_types"]["c"] == kind
    assert _header_types(controller)["c"] == kind
