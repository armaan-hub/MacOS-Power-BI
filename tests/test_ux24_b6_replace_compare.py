"""UX24.B6 OI-607 round 2: Replace Values finds the text cell of an imported decimal, date or date/time column.
Expected cells are plain Python on the synthetic CSV."""
from __future__ import annotations

from datetime import date, datetime

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from analytics_studio import transformations
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from tests.test_ux24_b6_replace_dialog import app, cells, replace  # noqa: F401 - app is a fixture

P = ["2.10", "3.30", "2.10", "4.00", "5.50", "2.10", "6.00", "7.25", "8.00", "9.90"]
Q = ["1.1", "1.10", "3.5", "3.5", "3.5", "3.5", "3.5", "3.5", "3.5", "3.5"]
AT = ["2024-01-05T10:00:00", "2024-01-06T11:30:00", "", "2024-01-08T00:00:00"]
DAY = ["2024-01-05", "2024-01-06", "", "2024-01-08"]
NUMBERS = "p,q\n" + "".join(f"{p},{q}\n" for p, q in zip(P, Q))
DATES = "id,at,day\n" + "".join(f"{i},{a},{d}\n" for i, (a, d) in enumerate(zip(AT, DAY), 1))


def imported(tmp_path, text):
    path = tmp_path / "t.csv"
    path.write_text(text)
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert controller._commit_import(path, parse_file(path, {"power_bi_cells": True, "power_bi_dates": True}))
    return controller


def in_editor(controller, monkeypatch, drive):
    failure = []

    def run(dialog):
        try:
            drive(dialog)
        except BaseException as exc:  # noqa: BLE001 - raised again outside the editor
            failure.append(exc)
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(TransformDataDialog, "exec", run)
    controller.transform_data_dialog()
    if failure:
        raise failure[0]


def column_of(controller, column):
    return [row[column] for row in controller._loaded_candidates[controller._active_source_id].rows]


def test_an_inexact_decimal_is_replaced_and_stays_after_reopen_and_refresh(app, tmp_path, monkeypatch) -> None:
    expected = ["9" if cell == "2.10" else cell for cell in P]
    first = imported(tmp_path, NUMBERS)

    def drive(dialog):
        assert replace(dialog, "p", "2.1", "9") == ""
        assert cells(dialog, "p") == expected

    in_editor(first, monkeypatch, drive)
    assert column_of(first, "p") == expected
    saved = tmp_path / "p.npa"
    assert first._save_to(saved), first.statusMessage
    second = StudioController()
    second._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert second.open_project_path(saved), second.statusMessage
    assert column_of(second, "p") == expected
    second.refresh_source()
    assert column_of(second, "p") == expected, second.statusMessage


def test_a_decimal_written_two_ways_is_refused(app, tmp_path, monkeypatch) -> None:
    def drive(dialog):
        steps = list(dialog._steps)
        assert replace(dialog, "q", "1.1", "9") == (
            "Column 'q' holds 1.1 written in more than one way (1.1, 1.10). Replacing it is not available yet; "
            "use Change Type on the column first, then replace.")
        assert dialog._steps == steps and cells(dialog, "q") == Q

    in_editor(imported(tmp_path, NUMBERS), monkeypatch, drive)


@pytest.mark.parametrize("column,find,new,expected", [
    pytest.param("at", AT[0], "2024-02-01T00:00:00", ["2024-02-01T00:00:00", *AT[1:]], id="own-text"),
    pytest.param("at", "2024-01-05 10:00", AT[1], [AT[1], *AT[1:]], id="other-spelling"),
    pytest.param("at", "2030-01-01T00:00:00", AT[1], AT, id="absent"),
    pytest.param("at", "null", AT[1], [AT[0], AT[1], AT[1], AT[3]], id="blank"),
    pytest.param("day", "20240105", "2024-03-01", ["2024-03-01", *DAY[1:]], id="date-other-spelling"),
    pytest.param("day", "null", DAY[0], [DAY[0], DAY[1], DAY[0], DAY[3]], id="date-blank"),
])
def test_replace_on_an_imported_date_column(app, tmp_path, monkeypatch, column, find, new, expected) -> None:
    def drive(dialog):
        assert replace(dialog, column, find, new) == ""
        assert cells(dialog, column) == expected
        step = dialog._steps[-1]
        dialog._open_replace_values_dialog(len(dialog._steps) - 1)  # Edit Settings, OK unchanged
        if dialog._operation_dialog is not None:
            QTest.mouseClick(dialog._operation_dialog.ok_button, Qt.MouseButton.LeftButton)
            assert dialog._operation_dialog is None or dialog._operation_dialog.error_label.text() == ""
        assert dialog._steps[-1] == step and cells(dialog, column) == expected

    in_editor(imported(tmp_path, DATES), monkeypatch, drive)


@pytest.mark.parametrize("column,type_name,find,value,expected", [
    pytest.param("day", "date", DAY[0], "2024-01-05", [date(2024, 3, 1), date(2024, 1, 6), None, date(2024, 1, 8)],
                 id="date"),
    pytest.param("at", "datetime", AT[0], "2024-01-05 10:00:00",
                 [datetime(2024, 3, 1), datetime(2024, 1, 6, 11, 30), None, datetime(2024, 1, 8)], id="datetime"),
])
def test_real_date_cells_keep_the_typed_step(app, tmp_path, monkeypatch, column, type_name, find, value,
                                             expected) -> None:
    def drive(dialog):
        assert dialog._add_step({"op": "convert_type", "column": column, "type": type_name})
        assert replace(dialog, column, find, "2024-03-01") == ""
        assert dialog._steps[-1]["value"] == value and cells(dialog, column) == expected

    in_editor(imported(tmp_path, DATES), monkeypatch, drive)


def test_a_date_step_saved_by_fix37_replays_the_same(app, tmp_path, monkeypatch) -> None:
    """fix37 wrote str(datetime) into the step, which matches no text cell: the replay still changes nothing."""
    controller = imported(tmp_path, DATES)
    source = controller._loaded_candidates[controller._active_source_id]
    old = {"op": "replace_value", "column": "at", "value": "2024-01-05 10:00:00",
           "replacement": "2024-02-01 00:00:00", "replacer": "value"}
    result = transformations.apply_transformations(source, [old])
    assert [row["at"] for row in result.rows] == AT
