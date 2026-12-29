"""P1: the Change type polish on large tables (Team-Thinker TASK 78).

* the success status counts the values a convert could not convert ("12,020 of 250,000 values"), and names the
  regional-setting forms that are not converted yet (the culture clause); no note when nothing is lost;
* a column with only blank cells still converts (to all NULL, no refusal);
* the Reload prompt names the types with their words ("Text -> Whole number"), not the ids;
* after Apply in the window the status ends with the step's text, not the busy text of the profile refresh.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from analytics_studio.store.pq_plan import convert_type_label
from tests.store_convert_types_support import (
    HEADERS_K,
    ROWS_K,
    convert,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    store_cells,
    wait_for_job,
)
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (qapp, no_blocking_dialogs)

def _rows_with(column_values: dict[str, list[str]], count: int) -> tuple[list[str], list[list[str]]]:
    headers = ["id"] + list(column_values)
    rows = [[f"r{i:04d}"] + [column_values[name][i] for name in column_values] for i in range(count)]
    return headers, rows


TYPES = ["whole_number", "decimal_number", "boolean", "date", "datetime"]
# every non-blank value is text that no type reads (an id column to Date, text to True/False, ...)
JUNK = ["apple", "pear", "plum", "fig", "lime", "kiwi", "nut", "date", "x", "y"]


@pytest.mark.parametrize("type_name", TYPES)
def test_a_column_where_nothing_converts_is_refused_before_anything_is_written(tmp_path: Path, type_name: str) -> None:
    headers, rows = _rows_with({"w": JUNK}, len(JUNK))
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        cells_before = store_cells(controller)
        types_before = dict(controller._active_store_candidate.model_types)
        assert convert(controller, sid, "w", type_name) is True  # the job starts; the facts refuse it inside the job
        wait_for_job(controller)
        assert controller.statusMessage == (
            f"None of the 10 values in this column can be converted to {convert_type_label(type_name)}{_clause(type_name)}."
            " Column 'w' was not changed: replace its values first, or keep it as text."
        )
        assert record(controller).get("derived") is None, "no step was written"
        assert store_cells(controller) == cells_before
        assert dict(controller._active_store_candidate.model_types) == types_before
    finally:
        controller._close_project_store()


def test_the_retry_on_another_column_works_after_the_refusal(tmp_path: Path) -> None:
    headers, rows = _rows_with({"w": JUNK, "n": ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"]}, len(JUNK))
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        assert convert(controller, sid, "w", "whole_number") is True
        wait_for_job(controller)
        assert controller.statusMessage == (
            "None of the 10 values in this column can be converted to Whole number" + _clause("whole_number") + "."
            " Column 'w' was not changed: replace its values first, or keep it as text."
        )
        assert convert(controller, sid, "n", "whole_number") is True, controller.statusMessage
        assert controller.statusMessage == "Changed the type of 'n' to Whole number; 10 rows left."
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", ["whole_number", "decimal_number"])
def test_a_mixed_column_converts_and_the_status_counts_the_values_that_became_empty(tmp_path: Path, type_name: str) -> None:
    values = ["1", "2", "x", "4", "5", "6", "7", "8", "", "9"]
    headers, rows = _rows_with({"n": values}, len(values))
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        assert convert(controller, sid, "n", type_name) is True, controller.statusMessage
        label = convert_type_label(type_name)
        assert controller.statusMessage == (
            f"Changed the type of 'n' to {label}; 1 of 9 values could not be converted and are now empty "
            f"{_clause(type_name)[1:]}; 10 rows left."
        )
    finally:
        controller._close_project_store()


def test_the_count_has_thousands_separators_and_the_undo_label_stays_plain(tmp_path: Path) -> None:
    values = ["x"] * 1000 + [str(i) for i in range(200)]
    headers, rows = _rows_with({"n": values}, len(values))
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        assert convert(controller, sid, "n", "whole_number") is True, controller.statusMessage
        assert controller.statusMessage == (
            f"Changed the type of 'n' to Whole number; 1,000 of 1,200 values could not be converted and are now empty "
            f"{_clause('whole_number')[1:]}; 1,200 rows left."
        )
        assert controller.undoStoreStepLabel == "Undo last step: Changed the type of 'n' to Whole number"
    finally:
        controller._close_project_store()


def test_a_clean_convert_has_no_note(tmp_path: Path) -> None:
    values = ["1", "2", "3", "4"]
    headers, rows = _rows_with({"n": values}, len(values))
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        assert convert(controller, sid, "n", "whole_number") is True, controller.statusMessage
        assert controller.statusMessage == "Changed the type of 'n' to Whole number; 4 rows left."
    finally:
        controller._close_project_store()


def test_a_column_with_only_blank_cells_converts_to_all_null_without_a_refusal(tmp_path: Path) -> None:
    headers, rows = _rows_with({"b": [""] * 10}, 10)
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        assert convert(controller, sid, "b", "whole_number") is True, controller.statusMessage
        assert controller.statusMessage == "Changed the type of 'b' to Whole number; 10 rows left."
        assert [row[1] for row in store_cells(controller)] == [""] * 10
    finally:
        controller._close_project_store()


def test_the_reload_prompt_names_the_types_with_their_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_K, ROWS_K)
    try:
        assert convert(controller, sid, "whole", "decimal_number") is True, controller.statusMessage
        asked: list[str] = []

        def question(parent, title, text, *args, **kwargs):
            asked.append(text)
            return QMessageBox.StandardButton.Yes

        monkeypatch.setattr(QMessageBox, "question", question)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert len(asked) == 2
        assert "Changed column types: whole (Decimal number -> Text)" in asked[1]
        assert "decimal_number" not in asked[1]
    finally:
        controller._close_project_store()


def test_after_apply_in_the_window_the_status_ends_with_the_step_text_not_the_busy_text(tmp_path: Path) -> None:
    headers, rows = _rows_with({"n": ["1", "2", "3"]}, 3)
    controller, sid = make_controller(tmp_path, headers, rows)
    window = Window(controller)
    try:
        index = headers.index("n")
        _on(window, "typeColumnCombo", f"currentIndex = {index}")
        window.process()
        _on(window, "typeValueCombo", "currentIndex = 3")  # decimal_number in the combo's order
        _click(window, "typeApplyButton")
        wait_for_job(controller)
        window.process()
        assert controller.statusMessage == "Changed the type of 'n' to Decimal number; 3 rows left."
        assert "busy" not in controller.statusMessage
    finally:
        window.close()
        controller._close_project_store()


def test_a_profile_refresh_while_a_store_job_runs_keeps_the_job_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The column profile refresh finds the store busy while a job runs; the job owns the status line then. Without a
    job the same busy answer still says so (the refresh is not the only caller that must tell the user)."""
    headers, rows = _rows_with({"n": ["1", "2", "3"]}, 3)
    controller, _sid = make_controller(tmp_path, headers, rows)
    session = controller._active_store_candidate.session
    monkeypatch.setattr(type(session), "busy", property(lambda self: True))
    busy = "The large-data store is busy. Try again in a moment."
    try:
        controller._set_status("Changed the type of 'n' to Decimal number; 3 rows left.")
        controller._large_import_job = object()  # a store job is running
        assert controller.profileColumn("n") == {}
        assert controller.statusMessage == "Changed the type of 'n' to Decimal number; 3 rows left."
        controller._large_import_job = None
        assert controller.profileColumn("n") == {}
        assert controller.statusMessage == busy
    finally:
        controller._large_import_job = None
        controller._close_project_store()


def _on(window: Window, name: str, source: str):
    item = window.child(name)
    assert item is not None, f"{name} must exist in the window"
    expression = QQmlExpression(window.engine.contextForObject(item), item, source)
    value, _failed = expression.evaluate()
    assert not expression.hasError(), f"{name}: {source!r}: {expression.error().toString()}"
    return value


def _click(window: Window, name: str) -> None:
    item = window.child(name)
    assert item is not None, f"{name} must exist in the window"
    center = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    QTest.mouseClick(window.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    window.process()


def _clause(type_name: str) -> str:
    """P2: the regional hint of the success note and the all-fail refusal (not for True/False)."""
    if type_name in ("whole_number", "decimal_number", "date", "datetime"):
        form = "25/01/2026" if type_name.startswith("date") else "1.000,50"  # OI-446
        return f" (forms that depend on a regional setting, such as {form}, are not converted yet)"
    return ""
