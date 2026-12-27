"""E2b-2b-P fix pass 3: value-comparing filters on a converted non-text column hit the controller's generic refusal.

Real StudioController, offscreen Qt, a real imported CSV. The converted column is made through the real
``convertStoreColumnType`` path and the filter through ``filterStoreRows``; the engine reference is
``apply_transformations`` on the same source rows and steps. Setup style and helpers are imported from
tests.test_controller_store_convert_refusals.py and tests.store_convert_types_support.py; those files are not edited.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.store_convert_step_support import table_rows
from tests.store_convert_types_support import (
    FIXTURES,
    assert_unchanged,
    convert,
    engine_text_rows,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    snapshot,
    store_cells,
    tables,
    types_everywhere,
    wait_for_job,
)

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

HEADERS = ["v", "other"]
ROWS: list[list[Any]] = [["1.5", "a"], ["1.50", "b"]]

# Copied from StudioController._store_value_step_type_refusal on a plain decimal-typed column named "v".
EXPECTED_EQUALS_REFUSAL = (
    "Filter rows with the operator 'equals' on a column that is not text is coming later. Column 'v' is not a text column."
)
EXPECTED_NOT_EQUALS_REFUSAL = (
    "Filter rows with the operator 'not_equals' on a column that is not text is coming later. "
    "Column 'v' is not a text column."
)
EXPECTED_REFUSAL = {"equals": EXPECTED_EQUALS_REFUSAL, "not_equals": EXPECTED_NOT_EQUALS_REFUSAL}


def _make(tmp_path: Path, headers: list[str], rows: list[list[Any]], stem: str = "sales"):
    return make_controller(tmp_path, headers, rows, stem=stem)


def _force_text_column(controller: Any, column: str) -> None:
    """Make the app treat `column` as text before the real convert; no converted state is added by hand."""
    controller._active_store_candidate.model_types[column] = "text"
    record(controller)["column_types"][column] = "text"
    assert controller._store_converted_columns(record(controller)).get(column) is None


def _convert_clean(controller: Any, source_id: str, column: str, type_name: str) -> None:
    """Convert through the real controller path and require a clean success."""
    assert convert(controller, source_id, column, type_name) is True, controller.statusMessage
    assert controller._active_store_candidate.model_types[column] == type_name
    assert controller._store_converted_columns(record(controller)).get(column) == type_name


def _filter(controller: Any, source_id: str, operator: str, value: str, column: str = "v") -> bool:
    """Filter through the real controller path; wait for the job when one started."""
    started = controller.filterStoreRows(source_id, column, operator, value)
    if started:
        wait_for_job(controller)
    return started


def _derived_steps(controller: Any) -> list[dict[str, Any]]:
    derived = record(controller).get("derived") or {}
    return list(derived.get("steps", []))


def _assert_refusal_leaves_no_trace(
    controller: Any,
    expected_text: str,
    before_snapshot: dict[str, Any],
    before_tables: list[str],
    before_steps: list[dict[str, Any]],
    before_tracked: dict[str, str],
    before_types: list[dict[str, str]],
) -> None:
    """The refusal is exact; no table, no log entry, tracker and types are unchanged."""
    assert controller.statusMessage == expected_text, controller.statusMessage
    assert tables(controller) == before_tables
    assert _derived_steps(controller) == before_steps
    assert controller._store_converted_columns(record(controller)) == before_tracked
    assert types_everywhere(controller) == before_types
    assert_unchanged(controller, before_snapshot)


# ------------------------------------------------------------ (a) converted decimal + equals / not_equals refused

@pytest.mark.parametrize("operator", ["equals", "not_equals"])
def test_converted_decimal_equals_and_not_equals_hit_the_generic_refusal(tmp_path: Path, operator: str) -> None:
    controller, source_id = _make(tmp_path, HEADERS, ROWS)
    try:
        _force_text_column(controller, "v")
        assert controller._active_store_candidate.model_types["v"] == "text"
        _convert_clean(controller, source_id, "v", "decimal_number")

        before_snapshot = snapshot(controller)
        before_tables = tables(controller)
        before_steps = _derived_steps(controller)
        before_tracked = dict(controller._store_converted_columns(record(controller)))
        before_types = types_everywhere(controller)

        assert _filter(controller, source_id, operator, "1.5") is False
        _assert_refusal_leaves_no_trace(
            controller, EXPECTED_REFUSAL[operator], before_snapshot, before_tables, before_steps,
            before_tracked, before_types,
        )
    finally:
        controller._close_project_store()


def test_expected_refusal_constant_matches_plain_decimal_output(tmp_path: Path) -> None:
    """The expected constant is copied from the code path's own output on a plain decimal-typed column."""
    controller, _source_id = _make(tmp_path, HEADERS, ROWS)
    try:
        assert controller._active_store_candidate.model_types["v"] == "decimal_number"
        assert controller._store_converted_columns(record(controller)).get("v") is None
        assert (
            controller._store_value_step_type_refusal(
                "filter_rows", "v", controller._active_store_candidate, operator="equals", value="1.5"
            )
            == EXPECTED_EQUALS_REFUSAL
        )
    finally:
        controller._close_project_store()


# ------------------------------------------------------------ (b) the engine's one-call answer for [convert, equals]

def test_engine_one_call_convert_then_equals_succeeds_and_returns_both_rows(tmp_path: Path) -> None:
    rows = [["1.5", "a"], ["1.50", "b"]]
    out = engine_text_rows(
        rows,
        [{"op": "convert_type", "column": "v", "type": "decimal_number"},
         {"op": "filter_rows", "column": "v", "operator": "equals", "value": "1.5"}],
        HEADERS,
    )
    # numeric equality in the engine: both spellings of 1.5 survive; the store refusal above is reachability, not engine
    assert out == [["1.5", "a"], ["1.50", "b"]], out


# ------------------------------------------------------------ (c) same generic refusal on converted non-decimal types

@pytest.mark.parametrize(
    "operator,type_name,cell,value",
    [
        ("equals", "whole_number", "1", "1"),
        ("not_equals", "whole_number", "1", "1"),
        ("equals", "date", "2026-01-05", "2026-01-05"),
        ("not_equals", "date", "2026-01-05", "2026-01-05"),
        ("equals", "datetime", "2026-01-05 10:00:00", "2026-01-05 10:00:00"),
        ("not_equals", "datetime", "2026-01-05 10:00:00", "2026-01-05 10:00:00"),
        ("equals", "boolean", "true", "true"),
        ("not_equals", "boolean", "true", "true"),
    ],
)
def test_same_generic_refusal_after_clean_convert_for_non_text_types(
    tmp_path: Path, operator: str, type_name: str, cell: str, value: str
) -> None:
    controller, source_id = _make(tmp_path, HEADERS, [[cell, "a"]])
    try:
        _force_text_column(controller, "v")
        _convert_clean(controller, source_id, "v", type_name)

        before_snapshot = snapshot(controller)
        before_tables = tables(controller)
        before_steps = _derived_steps(controller)
        before_tracked = dict(controller._store_converted_columns(record(controller)))
        before_types = types_everywhere(controller)

        if (operator, type_name) == ("equals", "boolean"):
            # OI-611: a true/false column compares the value, so the one "true" row stays
            assert _filter(controller, source_id, operator, value) is True, controller.statusMessage
            assert [[str(v).lower(), w] for v, w in table_rows(controller)] == [["true", "a"]]
            assert _derived_steps(controller) == [
                *before_steps, {"op": "filter_rows", "column": "v", "operator": "equals", "value": "true"}]
            assert types_everywhere(controller) == before_types
            return
        assert _filter(controller, source_id, operator, value) is False
        _assert_refusal_leaves_no_trace(
            controller, EXPECTED_REFUSAL[operator], before_snapshot, before_tables, before_steps,
            before_tracked, before_types,
        )
    finally:
        controller._close_project_store()


# ------------------------------------------------------------ (d) greater_than is not refused; it matches the engine

@pytest.mark.parametrize(
    "type_name,rows,value",
    [
        ("decimal_number", [["1.5", "a"], ["1.50", "b"]], "1.4"),
        ("whole_number", [["1", "a"], ["2", "b"]], "1"),
    ],
)
def test_greater_than_on_converted_column_is_not_refused_and_matches_engine(
    tmp_path: Path, type_name: str, rows: list[list[str]], value: str
) -> None:
    controller, source_id = _make(tmp_path, HEADERS, rows)
    try:
        _force_text_column(controller, "v")
        _convert_clean(controller, source_id, "v", type_name)

        steps = [
            {"op": "convert_type", "column": "v", "type": type_name},
            {"op": "filter_rows", "column": "v", "operator": "greater_than", "value": value},
        ]
        expected = engine_text_rows(rows, steps, HEADERS)

        assert _filter(controller, source_id, "greater_than", value) is True, controller.statusMessage
        assert store_cells(controller) == expected, controller.statusMessage
    finally:
        controller._close_project_store()


# ------------------------------------------------------------ (e) blank filters are not value-comparing; they run

@pytest.mark.parametrize("operator", ["is_blank", "is_not_blank"])
def test_blank_filters_on_converted_column_are_not_refused_by_this_rule(tmp_path: Path, operator: str) -> None:
    controller, source_id = _make(tmp_path, HEADERS, ROWS)
    try:
        _force_text_column(controller, "v")
        _convert_clean(controller, source_id, "v", "decimal_number")
        # assert only that the filter runs; no value-comparing refusal is applied
        assert _filter(controller, source_id, operator, "") is True, controller.statusMessage
    finally:
        controller._close_project_store()
