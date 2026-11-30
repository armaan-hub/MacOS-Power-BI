"""TASK 67 W1 (plan 13.12, item 3): value-comparing filters are refused by the converted-column tracker too.

A saved file whose column type says text for a column that the step log converted to a non-text type (edited by hand,
or written by another build) must not let equals / not_equals / contains and the other value-comparing operators run
on the stored cells. The refusal is the same sentence the model-type check gives, and nothing is written. A consistent
saved file, and a text column that was never converted, behave as before.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.store_convert_step_support import (
    FIXTURES,
    HEADERS_C,
    ROWS_C,
    assert_unchanged,
    convert,
    make_controller,
    model_table,
    no_blocking_dialogs,
    qapp,
    record,
    run,
    snapshot,
    step,
)
from tests.test_controller_store_keep_rows import reopen

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
COLUMN = "word"
TARGET = "whole_number"
# P1: the fixture's word column holds no whole number, so a convert to whole_number of it would refuse (nothing converts);
# one whole-number cell makes the column mixed, which keeps these tests about the tracker
ROWS_MIXED = [list(row) for row in ROWS_C]
ROWS_MIXED[0][HEADERS_C.index("word")] = "7"
# The value-comparing text operators (controller._VALUE_COMPARING_FILTER_OPERATORS).
VALUE_COMPARING = (
    "equals", "not_equals", "contains", "does_not_contain", "begins_with", "does_not_begin_with",
    "ends_with", "does_not_end_with",
)


def _sentence(operator: str) -> str:
    # The sentence the model-type check gives for a value-comparing filter on a column that is not text.
    return (
        f"Filter rows with the operator {operator!r} on a column that is not text is coming later. "
        f"Column {COLUMN!r} is not a text column."
    )


def _save_with_text_model_type(controller, tmp_path: Path) -> Path:
    """Save the project, then set the column type to text in both places the file keeps it (the edit)."""
    project_path = tmp_path / "edited.npa"
    assert controller._save_to(project_path) is True
    saved = json.loads(project_path.read_text(encoding="utf-8"))
    saved["data_sources"][0]["store"]["column_types"][COLUMN] = "text"
    model_table(saved)["column_types"][COLUMN] = "text"
    project_path.write_text(json.dumps(saved), encoding="utf-8")
    return project_path


@pytest.mark.parametrize("operator", VALUE_COMPARING)
def test_an_edited_text_model_type_does_not_let_a_value_filter_run_on_a_converted_column(
    tmp_path: Path, operator: str
) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_C, ROWS_MIXED)
    try:
        assert convert(controller, sid, COLUMN, TARGET) is True, controller.statusMessage
        project_path = _save_with_text_model_type(controller, tmp_path)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.model_types[COLUMN] == "text", "the premise: the edited file says text"
            assert record(reopened)["derived"]["steps"] == [step(COLUMN, TARGET)], "the premise: the step log converted it"
            before = snapshot(reopened)
            assert run(reopened, "filterStoreRows", sid, COLUMN, operator, "x") is False
            assert reopened.statusMessage == _sentence(operator), reopened.statusMessage
            assert_unchanged(reopened, before)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", VALUE_COMPARING)
def test_a_consistent_saved_file_refuses_the_same_filter_with_the_same_sentence(tmp_path: Path, operator: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_C, ROWS_MIXED)
    try:
        assert convert(controller, sid, COLUMN, TARGET) is True, controller.statusMessage
        assert controller._active_store_candidate.model_types[COLUMN] == TARGET, "the premise: the app types it so"
        before = snapshot(controller)
        assert run(controller, "filterStoreRows", sid, COLUMN, operator, "x") is False
        assert controller.statusMessage == _sentence(operator), controller.statusMessage
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_text_column_that_was_never_converted_still_runs_a_value_filter(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_C, ROWS_MIXED)
    try:
        assert run(controller, "filterStoreRows", sid, "id", "equals", "r01") is True, controller.statusMessage
        assert record(controller)["derived"]["steps"] == [
            {"op": "filter_rows", "column": "id", "operator": "equals", "value": "r01"}
        ]
    finally:
        controller._close_project_store()
