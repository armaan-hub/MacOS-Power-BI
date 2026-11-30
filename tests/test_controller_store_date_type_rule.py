"""E2a-2 S5b: the engine's model-type rule for the six date filters on a store table.

The engine refuses a date filter on a column whose known type is "text" ("Date filter on column ... requires a date or
datetime column. Place it after a type conversion."), through ``column_types_after_steps``. The store path asks the same
engine function with the store table's model types, before any job, so the text is the engine's and the refusal stays
inside the Filter rows dialog. Number, date and datetime typed columns pass.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from analytics_studio import transformations as engine
from tests.store_date_step_support import (
    DATE_OPERATORS,
    FIXTURES,
    HEADERS_D,
    ROWS_D,
    VALUE_OPERATORS,
    assert_unchanged,
    date_filter,
    engine_outcome,
    filter_step,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    run,
    snapshot,
    store_cells,
)

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
TEXT_COLUMNS = ["id", "word", "bad"]
PASSING_COLUMNS = {"num": "whole_number", "day": "date", "stamp": "datetime"}


def _value(operator: str) -> str:
    return "2026-01-05" if operator in VALUE_OPERATORS else ""


def _engine_text(controller, column: str, operator: str, value: str) -> str:
    """What the small-table path says: the same engine function over the table's headers and column types."""
    candidate = controller._active_store_candidate
    with pytest.raises(engine.TransformationError) as caught:
        engine.column_types_after_steps(
            list(candidate.headers), [filter_step(column, operator, value)], initial_types=dict(candidate.model_types)
        )
    return str(caught.value)


def test_the_columns_have_the_types_the_rule_tests_rely_on(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_D, ROWS_D)
    try:
        types = controller._active_store_candidate.model_types
        assert all(types[c] == "text" for c in TEXT_COLUMNS), types
        assert {c: types[c] for c in PASSING_COLUMNS} == PASSING_COLUMNS, types
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", DATE_OPERATORS)
@pytest.mark.parametrize("column", TEXT_COLUMNS)
def test_a_text_typed_column_is_refused_before_any_job_with_the_engines_own_text(tmp_path: Path, column: str, operator: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_D, ROWS_D)
    try:
        before = snapshot(controller)
        value = _value(operator)
        assert controller.filterStoreRows(sid, column, operator, value) is False
        expected = f"Date filter on column {column!r} requires a date or datetime column. Place it after a type conversion."
        assert controller.statusMessage == expected == _engine_text(controller, column, operator, value)
        assert controller._large_import_job is None, "no job started"
        assert_unchanged(controller, before)
        assert controller.filterActiveStoreRows(column, operator, value) is False
        assert controller.statusMessage == expected
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", DATE_OPERATORS)
@pytest.mark.parametrize("column", sorted(PASSING_COLUMNS))
def test_a_number_a_date_and_a_datetime_typed_column_pass_the_rule_and_the_engine_answers(tmp_path: Path, column: str, operator: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_D, ROWS_D)
    try:
        value = _value(operator)
        kind, expected = engine_outcome(ROWS_D, [filter_step(column, operator, value)])
        assert kind == "ok"
        assert date_filter(controller, sid, column, operator, value) is True, controller.statusMessage
        assert store_cells(controller) == expected
        assert record(controller)["derived"]["steps"] == [filter_step(column, operator, value)]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator,value,text", [
    ("date_before", "tomorrow", "Transformation step 1 needs a valid date (yyyy-mm-dd) or datetime value."),
    ("date_after", "", "Transformation step 1 needs a valid date (yyyy-mm-dd) or datetime value."),
    ("is_earliest", "2026-01-05", "Transformation step 1 does not use a comparison value for this filter."),
])
def test_the_engines_value_text_comes_before_its_type_text_on_a_text_column(tmp_path: Path, operator: str, value: str, text: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_D, ROWS_D)
    try:
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "word", operator, value) is False
        assert controller.statusMessage == text
        with pytest.raises(engine.TransformationError) as caught:
            engine.column_types_after_steps(
                list(HEADERS_D), [filter_step("word", operator, value)],
                initial_types=dict(controller._active_store_candidate.model_types),
            )
        assert str(caught.value) == text, "the engine's own order"
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_the_other_operators_keep_their_rules_on_a_text_typed_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_D, ROWS_D)
    try:
        assert run(controller, "filterStoreRows", sid, "word", "contains", "a") is True, controller.statusMessage
        assert controller.undoLastStoreStep(sid) is True
        assert run(controller, "filterStoreRows", sid, "word", "is_not_blank", "") is True, controller.statusMessage
        assert controller.undoLastStoreStep(sid) is True
        # a numeric operator on a text column is allowed (the content decides) and gives the engine's bad-cell text
        assert controller.filterStoreRows(sid, "word", "greater_than", "1") is True
        from tests.store_date_step_support import wait_for_job

        wait_for_job(controller)
        assert controller.statusMessage == "Value 'alpha' in row 1 of column 'word' is not a valid number."
    finally:
        controller._close_project_store()
