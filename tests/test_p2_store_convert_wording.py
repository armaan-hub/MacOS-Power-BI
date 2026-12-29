"""P2: the last wording of Change type on large tables (Team-Thinker TASK 79).

* the all-fail refusal says "The only value ..." for one value, and gets the regional hint for the types where culture
  forms matter (whole number, decimal number, date, date/time); True/False gets none;
* the success note's regional clause is shown only for those four types (True/False: no clause);
* The Replace refusal on a non-text column says "on a column that is not text is coming later" (the filter sentence); Trim says to change the type to Text (UX22.A4);
* the status line in the window keeps the full text on hover when it is elided (ToolTip of the status Text).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtQml import QQmlExpression

from analytics_studio.controller import StudioController
from tests.store_convert_types_support import (
    HEADERS_K,
    ROWS_K,
    convert,
    make_controller,
    no_blocking_dialogs,
    qapp,
    store_cells,
    wait_for_job,
)
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (qapp, no_blocking_dialogs)

# OI-446: each type names a form it still refuses
CLAUSE = " (forms that depend on a regional setting, such as {}, are not converted yet)"
REGIONAL = {t: CLAUSE.format("25/01/2026" if t.startswith("date") else "1.000,50")
            for t in ("whole_number", "decimal_number", "date", "datetime")}
REGIONAL_TYPES = {"whole_number": "Whole number", "decimal_number": "Decimal number", "date": "Date", "datetime": "Date/time"}


def _make(tmp_path: Path, column: str, values: list[str]) -> tuple[StudioController, str]:
    rows = [[f"r{i}", value] for i, value in enumerate(values)]
    return make_controller(tmp_path, ["id", column], rows)


@pytest.mark.parametrize("type_name", list(REGIONAL_TYPES))
def test_the_one_value_refusal_is_singular_and_keeps_the_regional_hint(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path, "w", ["apple", ""])
    try:
        assert convert(controller, sid, "w", type_name) is True
        wait_for_job(controller)
        label = REGIONAL_TYPES[type_name]
        assert controller.statusMessage == f"The only value in this column cannot be converted to {label}{REGIONAL[type_name]}. Column 'w' was not changed: replace its values first, or keep it as text."
        assert "derived" not in controller._project["data_sources"][0]["store"]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", list(REGIONAL_TYPES))
def test_the_plural_refusal_keeps_the_regional_hint_and_writes_nothing(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path, "w", ["apple", "pear", "fig"])
    try:
        before = store_cells(controller)
        assert convert(controller, sid, "w", type_name) is True
        wait_for_job(controller)
        assert controller.statusMessage == (
            f"None of the 3 values in this column can be converted to {REGIONAL_TYPES[type_name]}{REGIONAL[type_name]}."
            " Column 'w' was not changed: replace its values first, or keep it as text."
        )
        assert store_cells(controller) == before
    finally:
        controller._close_project_store()


def test_the_true_false_refusal_has_no_regional_hint(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path, "w", ["apple", "pear", "fig"])
    try:
        assert convert(controller, sid, "w", "boolean") is True
        wait_for_job(controller)
        assert controller.statusMessage == "None of the 3 values in this column can be converted to True/False. Column 'w' was not changed: replace its values first, or keep it as text."
    finally:
        controller._close_project_store()


def test_the_true_false_success_note_has_no_regional_clause(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path, "w", ["true", "apple", "pear"])
    try:
        assert convert(controller, sid, "w", "boolean") is True, controller.statusMessage
        assert controller.statusMessage == (
            "Changed the type of 'w' to True/False; 2 of 3 values could not be converted and are now empty; 3 rows left."
        )
    finally:
        controller._close_project_store()


def test_the_date_success_note_keeps_the_regional_clause(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path, "d", ["2026-01-05", "x", "y"])
    try:
        assert convert(controller, sid, "d", "date") is True, controller.statusMessage
        assert controller.statusMessage == (
            f"Changed the type of 'd' to Date; 2 of 3 values could not be converted and are now empty{REGIONAL['date']}; 3 rows left."
        )
    finally:
        controller._close_project_store()


def test_replace_and_trim_refusals_on_a_non_text_column_use_the_filter_sentence(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_K, ROWS_K)
    try:
        assert controller.trimStoreColumn(sid, "day") is False
        assert controller.statusMessage == (
            "Trim text works on text. Power BI gives an error for every value of column 'day', which is not a text "
            "column. Change its type to Text first.")
        assert controller.replaceStoreValue(sid, "day", "a", "b") is False  # OI-627: text that is no date
        assert controller.statusMessage == "Value To Find must be a valid date or datetime."
    finally:
        controller._close_project_store()


def _on(window: Window, name: str, source: str):
    item = window.child(name)
    assert item is not None, f"{name} must exist in the window"
    expression = QQmlExpression(window.engine.contextForObject(item), item, source)
    value, _failed = expression.evaluate()
    assert not expression.hasError(), f"{name}: {source!r}: {expression.error().toString()}"
    return value


def test_the_status_line_carries_the_full_text_as_a_tooltip_when_it_is_elided(tmp_path: Path) -> None:
    controller = StudioController()
    window = Window(controller)
    try:
        long_text = "Changed the type of 'x' to Whole number; " + "very long status text " * 150
        controller._set_status(long_text)
        window.process()
        assert _on(window, "statusLineText", "text") == long_text
        assert _on(window, "statusLineText", "truncated") is True
        assert _on(window, "statusLineText", "ToolTip.text") == long_text
        assert _on(window, "statusLineText", "ToolTip.visible") is False, "no hover, no tooltip"
        controller._set_status("Short.")
        window.process()
        assert _on(window, "statusLineText", "truncated") is False
        assert _on(window, "statusLineText", "ToolTip.text") == "Short."
    finally:
        window.close()
        controller._close_project_store()
