"""UX24.B2 OI-604: Change Type on a typed column of an imported CSV, whose cells are still the text of the file.
Expected values: true is 1 (saved Power BI answers tests/pq_change_type_answers.json c0603, c0621), false is 0, the day
of a date and time is its date, a blank is null (plain Python)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["b2 import"])


OI_604 = pytest.mark.xfail(strict=True, reason=(
    "OI-604: an imported typed column's text cells are not read before Change Type; reading them also turns a CALC2 "
    "calculated-table result that must stay empty into 1/0"))


@pytest.mark.parametrize("column,target,expected", [
    pytest.param("flag", "whole_number", [1, 0, None, 1],
                 marks=OI_604),
    pytest.param("flag", "decimal_number", [Decimal(1), Decimal(0), None, Decimal(1)],
                 marks=OI_604),
    pytest.param("at", "date", [date(2026, 1, 5), date(2026, 1, 6), None, date(2026, 1, 8)],
                 marks=pytest.mark.xfail(strict=True, reason=(
                     "OI-609: date/time to date on imported text cells gives an error in every cell"))),
])
def test_change_type_of_an_imported_typed_column_in_the_editor(app, tmp_path, monkeypatch, column, target, expected) -> None:
    path = tmp_path / "t.csv"
    path.write_text("id,flag,at\n1,true,2026-01-05 08:30:00\n2,false,2026-01-06 08:30:00\n3,,\n"
                    "4,true,2026-01-08 00:00:00\n")
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert controller._commit_import(path, parse_file(path)), controller.statusMessage

    def drive(dialog):
        assert [s["op"] for s in dialog._steps][-1] == "transform_column_types"  # the import's own retag step
        assert dialog._add_step({"op": "convert_type", "column": column, "type": target}), dialog.error_label.text()
        dialog.apply_button.click()  # Close & Apply
        return dialog.result()

    monkeypatch.setattr(TransformDataDialog, "exec", drive)
    assert controller.transform_data_dialog(), controller.statusMessage
    assert [row[column] for row in controller._loaded_candidates[controller._active_source_id].rows] == expected
