"""UX26.B4: Replace Values — OI-621 (OK with nothing changed), OI-622 (time on a Date column), OI-623 (ISO spelling)."""

from copy import deepcopy

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from tests.test_ux24_b6_replace_dialog import app, cells, replace  # noqa: F401 - app is a fixture

CSV = ("n,x,flag,d,at\n5,1.50,TRUE,2024-01-05,2024-01-05 08:30:00\n8,2.25,FALSE,2024-02-06,2024-02-06 09:00:00\n"
       "9,3.00,FALSE,2024-03-07,2024-03-07 10:00:00\n")


def in_editor(tmp_path, monkeypatch, drive, options):
    path = tmp_path / "t.csv"
    path.write_text(CSV)
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert controller._commit_import(path, parse_file(path, dict(options)))
    failure = []

    def run(dialog):
        try:
            drive(dialog)
        except BaseException as exc:  # noqa: BLE001
            failure.append(exc)
        return 0

    monkeypatch.setattr(TransformDataDialog, "exec", run)
    controller.transform_data_dialog()
    if failure:
        raise failure[0]


def saved(dialog, step):
    """Put ``step`` into the applied steps as a saved project has it (no mark is added)."""
    dialog._steps = [*dialog._steps, deepcopy(step)]
    dialog._step_metadata = [*dialog._step_metadata[:len(dialog._steps) - 1], {}]
    dialog._preview_candidate = dialog._replay(dialog._steps)
    dialog._render_steps()
    dialog._refresh_preview()


def ok_unchanged(dialog):
    dialog._open_replace_values_dialog(len(dialog._steps) - 1)
    sub = dialog._operation_dialog
    QTest.mouseClick(sub.ok_button, Qt.MouseButton.LeftButton)
    assert not sub.error_label.text(), sub.error_label.text()


@pytest.mark.parametrize("options", [{}, {"power_bi_cells": True, "power_bi_dates": True}], ids=["old", "new"])
@pytest.mark.parametrize("column,value,new", [
    ("n", 5, 50), ("x", 1.5, 4), ("flag", True, False), ("d", "2024-01-05", "2024-05-05"),
    ("at", "2024-01-05 08:30:00", "2024-05-05 00:00:00"), ("n", "5", "50"), ("d", "20240105", "20240505"),
])
def test_ok_with_nothing_changed_keeps_the_saved_step(app, tmp_path, monkeypatch, options, column, value, new):
    step = {"op": "replace_value", "column": column, "value": value, "replacement": new, "replacer": "value"}

    def drive(dialog):
        saved(dialog, step)
        before = cells(dialog, column)
        ok_unchanged(dialog)
        assert dialog._steps[-1] == step
        assert cells(dialog, column) == before

    in_editor(tmp_path, monkeypatch, drive, options)


def test_a_changed_field_works_like_a_new_step(app, tmp_path, monkeypatch):
    def drive(dialog):
        saved(dialog, {"op": "replace_value", "column": "n", "value": 5, "replacement": 50, "replacer": "value"})
        assert replace(dialog, "n", "5", "51", edit=len(dialog._steps) - 1) == ""
        assert [str(cell) for cell in cells(dialog, "n")] == ["51", "8", "9"]

    in_editor(tmp_path, monkeypatch, drive, {})


@pytest.mark.parametrize("options", [{}, {"power_bi_cells": True, "power_bi_dates": True}], ids=["old", "new"])
@pytest.mark.parametrize("find,new", [("2024-01-05", "2024-03-01T10:30:00"), ("2024-03-01 10:30:00", "2024-01-05")])
def test_a_time_on_a_date_column_is_refused(app, tmp_path, monkeypatch, options, find, new):
    def drive(dialog):
        before = deepcopy(dialog._steps)
        assert replace(dialog, "d", find, new) == "Enter a date without a time."
        assert dialog._steps == before

    in_editor(tmp_path, monkeypatch, drive, options)


def test_a_date_time_column_takes_both_forms(app, tmp_path, monkeypatch):
    def drive(dialog):
        assert replace(dialog, "at", "2024-01-05T08:30:00", "2024-05-05") == ""

    in_editor(tmp_path, monkeypatch, drive, {})


@pytest.mark.parametrize("options", [{}, {"power_bi_cells": True, "power_bi_dates": True}], ids=["old", "new"])
def test_the_stored_value_is_the_iso_spelling(app, tmp_path, monkeypatch, options):
    def drive(dialog):
        assert replace(dialog, "d", "20240401", "20240501") == ""
        step = dialog._steps[-1]
        assert (step["value"], step["replacement"]) == ("2024-04-01", "2024-05-01")

    in_editor(tmp_path, monkeypatch, drive, options)


def test_a_stored_absent_date_matches_a_cell_spelled_another_way(app, tmp_path, monkeypatch):
    """The stored ISO value still finds its cell after a Refresh that writes the date as 20240401."""
    def drive(dialog):
        assert replace(dialog, "d", "20240401", "20240501") == ""
        source = dialog._source_candidate
        row = next(row for row in source.rows if row.get("d") == "2024-01-05" or "2024-01-05" in row.values())
        key = next(name for name, value in row.items() if value == "2024-01-05")
        row[key] = "20240401"
        assert str(dialog._replay(dialog._steps).rows[0]["d"]) == "2024-05-01"

    in_editor(tmp_path, monkeypatch, drive, {"power_bi_cells": True, "power_bi_dates": True})


@pytest.mark.parametrize("typed", ["2024-05-05 00:00:00", "2024-05-05T00:00:00", "2024-05-05"])
def test_a_date_time_replacement_takes_the_columns_spelling(app, tmp_path, monkeypatch, typed):
    def drive(dialog):
        assert replace(dialog, "at", "2024-01-05 08:30:00", typed) == ""
        assert dialog._steps[-1]["replacement"] == "2024-05-05 00:00:00"

    in_editor(tmp_path, monkeypatch, drive, {})
