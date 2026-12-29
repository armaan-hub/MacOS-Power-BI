"""E2a-2 S2: refusals, cancel and failure paths of the four numeric filters through the controller.

A refusal found only in the job (it needs facts about the whole column) reaches the user through the status line (the
Filter rows dialog has already closed when the job starts), leaves no table behind, appends no step, releases the job and
the store, and leaves the undo record, the measure cards and the project exactly as they were.
"""

from __future__ import annotations

import dataclasses
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.store import pq_facts, pq_plan
from analytics_studio.store.base import StoreError
from analytics_studio.store.duck_store import DuckStore
from tests.store_numeric_step_support import (
    FIXTURES,
    NUMERIC_OPERATORS,
    assert_unchanged,
    make_controller,
    no_blocking_dialogs,
    numeric,
    qapp,
    record,
    run,
    set_measure,
    snapshot,
    table_rows,
    wait_for_job,
)
from tests.test_controller_store_keep_rows import keep_top
from tests.test_controller_store_remove_column import BUSY_TEXT

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
HEADERS = ["id", "v", "w"]
# v: a bad cell in row 4; w: numbers in an unusual form ("1e5", "1_000"); both columns otherwise plain numbers.
ROWS = [
    ["r1", "1", "1"], ["r2", "2", "2"], ["r3", "3", "1e5"], ["r4", "oops", "4"], ["r5", "5", "1_000"], ["r6", "6", "6"],
]
CANCELED = "Filter rows canceled."


def _make(tmp_path: Path, rows: list[list[Any]] | None = None) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, HEADERS, ROWS if rows is None else rows)
    set_measure(controller, "Rows", "COUNTROWS(sales) + 0")
    return controller, sid


def _failed(controller: StudioController, sid: str, column: str, operator: str, value: str, text: str) -> None:
    """The command starts, the job refuses, the status line shows ``text`` and nothing else changed."""
    before = snapshot(controller)
    undo_before = dict(controller._store_undo)
    cards = dict(controller._measure_values)
    steps_before = json.loads(json.dumps(record(controller)))
    assert controller.filterStoreRows(sid, column, operator, value) is True, controller.statusMessage
    wait_for_job(controller)
    assert controller.statusMessage == text
    assert_unchanged(controller, before)
    assert controller._store_undo == undo_before and all(controller._store_undo[k] is v for k, v in undo_before.items())
    assert controller._measure_values == cards
    assert record(controller) == steps_before, "the store record (and its steps) changed"


# ------------------------------------------------------------------ pre-check refusals (nothing starts)


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
@pytest.mark.parametrize("value,text", [
    ("abc", "Expected a finite number."), ("", "Expected a finite number."), ("NaN", "Expected a finite number."),
    ("Infinity", "Expected a finite number."), ("1,5", "Expected a finite number."),
])
def test_a_value_that_is_no_number_is_refused_at_once_even_on_a_column_with_a_bad_cell(
    tmp_path: Path, operator: str, value: str, text: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "v", operator, value) is False
        assert controller.statusMessage == text
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
def test_a_missing_column_is_refused_at_once(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "nope", operator, "1") is False
        assert controller.statusMessage == "Column 'nope' does not exist."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
def test_a_busy_store_refuses_a_numeric_filter(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        with controller._project_store.job():
            assert controller.filterStoreRows(sid, "w", operator, "1") is False
            assert controller.statusMessage == BUSY_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


# column v is date-typed here (a text-typed column is refused for a date filter by the engine's type rule)
DATE_ROWS = [["r1", "2026-01-01", "1"], ["r2", "2026-01-02", "2"], ["r3", "2026-01-03", "3"]]


@pytest.mark.parametrize("operator", ["date_before", "date_after", "date_on_or_after", "date_on_or_before"])
def test_date_operators_are_accepted_by_the_pre_check_and_start_a_job_but_a_bad_value_is_refused_before_any_job(
    tmp_path: Path, operator: str
) -> None:
    # S5b: the six date operators are no longer refused by name; a valid value starts a job, an invalid one is refused
    # by the engine's own text before any job (the dialog keeps that text).
    controller, sid = _make(tmp_path, DATE_ROWS)
    try:
        before = snapshot(controller)
        for bad in ("abc", "", "2026-1-5"):
            assert controller.filterStoreRows(sid, "v", operator, bad) is False
            assert controller.statusMessage == "Transformation step 1 needs a valid date (yyyy-mm-dd) or datetime value."
            assert controller._large_import_job is None
        assert_unchanged(controller, before)
        assert controller.filterStoreRows(sid, "v", operator, "2026-01-01") is True, controller.statusMessage
        assert controller._large_import_job is not None, "a job started"
        wait_for_job(controller)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", ["is_earliest", "is_latest"])
def test_earliest_and_latest_start_a_job_without_a_value_and_refuse_a_value_before_any_job(
    tmp_path: Path, operator: str
) -> None:
    controller, sid = _make(tmp_path, DATE_ROWS)
    try:
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "v", operator, "2026-01-01") is False
        assert controller.statusMessage == "Transformation step 1 does not use a comparison value for this filter."
        assert controller._large_import_job is None
        assert_unchanged(controller, before)
        assert controller.filterStoreRows(sid, "v", operator, "") is True, controller.statusMessage
        assert controller._large_import_job is not None, "a job started"
        wait_for_job(controller)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ refusals found in the job


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
def test_a_bad_cell_reaches_the_status_line_with_its_row_number(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _failed(controller, sid, "v", operator, "2", "Value 'oops' in row 4 of column 'v' is not a valid number.")
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("dropped,expected_row", [(0, 4), (1, 3), (3, 1)])
def test_the_row_number_counts_in_the_table_after_earlier_row_dropping_steps(
    tmp_path: Path, dropped: int, expected_row: int
) -> None:
    controller, sid = _make(tmp_path)
    try:
        if dropped:
            assert run(controller, "removeTopStoreRows", sid, dropped) is True
        assert expected_row == [r[1] for r in ROWS[dropped:]].index("oops") + 1, "the expected row is counted in the test"
        _failed(controller, sid, "v", "greater_than", "2",
                f"Value 'oops' in row {expected_row} of column 'v' is not a valid number.")
    finally:
        controller._close_project_store()


def test_the_row_number_counts_after_a_filter_that_drops_rows_in_the_middle(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert run(controller, "filterStoreRows", sid, "id", "not_equals", "r2") is True
        remaining = [r[1] for r in ROWS if r[0] != "r2"]
        _failed(controller, sid, "v", "less_than", "9",
                f"Value 'oops' in row {remaining.index('oops') + 1} of column 'v' is not a valid number.")
    finally:
        controller._close_project_store()


def test_the_cell_is_shown_the_way_python_writes_it(tmp_path: Path) -> None:
    rows = [["r1", "1", "1"], ["r2", "it's", "2"]]
    controller, sid = _make(tmp_path, rows)
    try:
        _failed(controller, sid, "v", "greater_than", "0", "Value \"it's\" in row 2 of column 'v' is not a valid number.")
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
def test_a_number_in_an_unusual_form_is_refused_by_name(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _failed(controller, sid, "w", operator, "2", "The column holds numbers in a form the store cannot compare exactly yet." + " Column 'w', row 3 holds '1e5': remove or replace it first.")
    finally:
        controller._close_project_store()


def test_a_bad_cell_wins_over_an_unusual_form_that_comes_first(tmp_path: Path) -> None:
    rows = [["r1", "1", "1e5"], ["r2", "oops", "2"], ["r3", "3", "3"]]
    controller, sid = _make(tmp_path, rows)
    try:
        # column w holds "1e5" but no bad cell; column v holds a bad cell: the bad cell's engine text is the answer.
        _failed(controller, sid, "v", "greater_than", "0", "Value 'oops' in row 2 of column 'v' is not a valid number.")
        _failed(controller, sid, "w", "greater_than", "0", pq_plan.EXOTIC_NUMBER_TEXT + " Column 'w', row 1 holds '1e5': remove or replace it first.")
    finally:
        controller._close_project_store()


def test_a_run_of_unusual_forms_over_the_cap_is_refused_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [["r1", "1", "1e5"], ["r2", "2", "1e6"], ["r3", "3", "1e7"], ["r4", "4", "5"]]
    controller, sid = _make(tmp_path, rows)
    try:
        real = pq_facts.NumericFactsQuery.read

        def low_cap(self, counts_rows, odd_rows, *, run_cap=pq_facts.RUN_CAP):
            return real(self, counts_rows, odd_rows, run_cap=1)

        monkeypatch.setattr(pq_facts.NumericFactsQuery, "read", low_cap)
        _failed(controller, sid, "w", "greater_than", "2", "The column holds too many numbers in unusual forms for the store to check yet.")
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("value", ["0.1234567890123456789", "1e30", "-1e30", "1e-19", "123456789012345678901"])
def test_a_value_with_too_many_digits_is_refused_by_name_in_the_job(tmp_path: Path, value: str) -> None:
    rows = [["r1", "1", "1"], ["r2", "2", "2"]]
    controller, sid = _make(tmp_path, rows)
    try:
        _failed(controller, sid, "v", "greater_than", value, "The filter value has more digits than the store compares exactly yet.")
    finally:
        controller._close_project_store()


def test_the_bad_cell_text_comes_before_the_value_digits_refusal(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _failed(controller, sid, "v", "greater_than", "0.1234567890123456789",
                "Value 'oops' in row 4 of column 'v' is not a valid number.")
    finally:
        controller._close_project_store()


def test_after_a_job_refusal_a_numeric_filter_on_another_column_works(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _failed(controller, sid, "v", "greater_than", "2", "Value 'oops' in row 4 of column 'v' is not a valid number.")
        assert numeric(controller, sid, "id", "greater_than", "2") is False or controller.statusMessage
        assert controller.statusMessage == "Value 'r1' in row 1 of column 'id' is not a valid number."
        assert controller._large_import_job is None
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ facts come from the table before the step


def test_the_facts_are_read_again_after_an_earlier_step_removed_the_bad_cell(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _failed(controller, sid, "v", "greater_than", "2", "Value 'oops' in row 4 of column 'v' is not a valid number.")
        assert run(controller, "filterStoreRows", sid, "v", "not_equals", "oops") is True
        assert numeric(controller, sid, "v", "greater_than", "2") is True, controller.statusMessage
        assert table_rows(controller) == [["r3", "3", "1e5"], ["r5", "5", "1_000"], ["r6", "6", "6"]]
    finally:
        controller._close_project_store()


def test_the_facts_are_read_again_after_an_earlier_step_made_a_cell_bad(tmp_path: Path) -> None:
    from tests.store_numeric_step_support import HEADERS_M, ROWS_M, cells_of, py_numeric

    controller, sid = make_controller(tmp_path, HEADERS_M, ROWS_M)
    try:
        assert controller._active_store_candidate.model_types["code"] == "text"
        assert numeric(controller, sid, "code", "greater_than", "4") is True, controller.statusMessage
        kept = py_numeric(ROWS_M, "code", "greater_than", "4")
        assert table_rows(controller) == cells_of(kept)
        assert run(controller, "replaceStoreValue", sid, "code", " 5", "zzz") is True, controller.statusMessage
        assert kept[0][3] == " 5", "the first kept row holds the cell that was replaced"
        _failed(controller, sid, "code", "less_than", "100", "Value 'zzz' in row 1 of column 'code' is not a valid number.")
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ failures and orphans


def test_an_error_while_reading_the_facts_leaves_no_table_and_no_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        calls: list[str] = []
        created: list[str] = []
        real_ctas = DuckStore.create_table_as_select

        def boom(self, counts_rows, odd_rows, **kwargs):
            calls.append("read")
            raise StoreError("The facts could not be read.")

        def watching(self, name, select_sql, **kwargs):
            created.append(name)
            return real_ctas(self, name, select_sql, **kwargs)

        monkeypatch.setattr(pq_facts.NumericFactsQuery, "read", boom)
        monkeypatch.setattr(DuckStore, "create_table_as_select", watching)
        _failed(controller, sid, "w", "greater_than", "0", "The facts could not be read.")
        assert calls == ["read"] and created == [], "the table is never created when the facts fail"
    finally:
        controller._close_project_store()


def test_an_unexpected_error_in_the_facts_is_reported_and_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        def boom(self, counts_rows, odd_rows, **kwargs):
            raise RuntimeError("disk on fire")

        monkeypatch.setattr(pq_facts.NumericFactsQuery, "read", boom)
        _failed(controller, sid, "w", "greater_than", "0", "Unexpected error: RuntimeError: disk on fire")
    finally:
        controller._close_project_store()


def test_a_failed_facts_job_can_be_retried_and_then_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        with monkeypatch.context() as patched:
            patched.setattr(pq_facts.NumericFactsQuery, "read",
                            lambda self, *a, **k: (_ for _ in ()).throw(StoreError("The facts could not be read.")))
            _failed(controller, sid, "id", "greater_than", "0", "The facts could not be read.")
        assert run(controller, "filterStoreRows", sid, "v", "not_equals", "oops") is True
        assert numeric(controller, sid, "v", "greater_than", "2") is True, controller.statusMessage
        assert [r[0] for r in table_rows(controller)] == ["r3", "r5", "r6"]
    finally:
        controller._close_project_store()


def test_a_job_refusal_after_a_successful_step_keeps_that_steps_undo_record(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert keep_top(controller, sid, 5) is True
        record_object = controller._store_undo[sid]
        _failed(controller, sid, "v", "greater_than", "2", "Value 'oops' in row 4 of column 'v' is not a valid number.")
        assert controller._store_undo[sid] is record_object and controller.canUndoStoreStep is True
        assert controller.undoLastStoreStep(sid) is True
        assert controller._active_store_candidate.row_count == len(ROWS)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ cancel


def _cancel_counts(patched: pytest.MonkeyPatch) -> list[str]:
    """Count the tables the CREATE TABLE AS SELECT is asked to build."""
    built: list[str] = []
    real = DuckStore.create_table_as_select

    def counting(self, name, select_sql, **kwargs):
        built.append(name)
        return real(self, name, select_sql, **kwargs)

    patched.setattr(DuckStore, "create_table_as_select", counting)
    return built


def test_cancel_after_the_facts_and_before_the_ctas_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        real = pq_facts.NumericFactsQuery.read

        def cancelling(self, *args, **kwargs):
            facts = real(self, *args, **kwargs)
            controller._project_store.request_cancel()
            return facts

        monkeypatch.setattr(pq_facts.NumericFactsQuery, "read", cancelling)
        assert controller.filterStoreRows(sid, "w", "greater_than", "0") is True
        wait_for_job(controller)
        assert controller.statusMessage == CANCELED
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def _register_signal(controller: StudioController, running: threading.Event) -> None:
    """A user function that tells the test a statement is really executing (the technique of the CTAS tests)."""
    import pyarrow as pa

    def signal(values: "pa.Array") -> "pa.Array":
        running.set()
        return values

    controller._project_store.store._check_open().create_function(
        "pbi_signal", signal, ["BIGINT"], "BIGINT", type="arrow")


def _slow(sql: str, rows: int = 1_500_000_000) -> str:
    """The query with a sub-query that keeps it busy for far longer than any test waits, unless it is interrupted."""
    return (f"SELECT * FROM ({sql}) q WHERE (SELECT sum(hash(a)::HUGEINT) + sum(pbi_signal(a % 2)) "
            f"FROM range({int(rows)}) r(a)) IS NOT NULL")


CLEAN_ROWS = [["r1", "1", "1"], ["r2", "2", "2"], ["r3", "3", "3"]]


@pytest.mark.parametrize("which,column,rows", [
    # the counts scan on a clean column (without the cancel the filter would go on to build the table), and the scan
    # of the unusual cells (it only runs for a column that holds some)
    ("counts_sql", "v", CLEAN_ROWS),
    ("odd_sql", "w", ROWS),
])
def test_cancel_during_a_really_running_facts_scan_stops_it_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str, column: str, rows: list[list[Any]]
) -> None:
    controller, sid = _make(tmp_path, rows)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        running = threading.Event()
        _register_signal(controller, running)
        real_query = pq_facts.numeric_facts_query

        def slow_query(table_name: str, column_name: str):
            query = real_query(table_name, column_name)
            return dataclasses.replace(query, **{which: _slow(getattr(query, which))})

        built = _cancel_counts(monkeypatch)
        with monkeypatch.context() as patched:
            patched.setattr(pq_facts, "numeric_facts_query", slow_query)
            assert controller.filterStoreRows(sid, column, "greater_than", "0") is True
            assert running.wait(60), "the facts scan never started executing"
            controller._large_import_job.cancel()
            # An interrupted scan ends at once. A scan that is not interrupted keeps the job busy for minutes, so the
            # bounded wait fails ("the job did not finish") instead of the test passing by luck.
            wait_for_job(controller, timeout=20)
        assert controller.statusMessage == CANCELED
        assert built == [], "the cancel did not stop the scan: the CREATE TABLE AS SELECT was reached"
        assert_unchanged(controller, before)
        assert run(controller, "filterStoreRows", sid, "id", "not_equals", "r1") is True, controller.statusMessage
        assert len(table_rows(controller)) == len(rows) - 1
    finally:
        controller._close_project_store()


def test_cancel_of_a_really_running_ctas_after_the_facts_leaves_nothing_and_a_retry_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.store_numeric_step_support import slow_ctas

    rows = [["r1", "1", "1"], ["r2", "2", "2"], ["r3", "3", "3"], ["r4", "4", "4"]]
    controller, sid = _make(tmp_path, rows)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        running = threading.Event()
        with monkeypatch.context() as patched:
            stats_started = slow_ctas(patched, running)
            assert controller.filterStoreRows(sid, "v", "greater_than", "1") is True
            assert running.wait(60), "the CREATE TABLE AS SELECT never started executing"
            controller._large_import_job.cancel()
            wait_for_job(controller)
        assert stats_started == []
        assert controller.statusMessage == CANCELED
        assert_unchanged(controller, before)
        assert numeric(controller, sid, "v", "greater_than", "1") is True, controller.statusMessage
        assert table_rows(controller) == [["r2", "2", "2"], ["r3", "3", "3"], ["r4", "4", "4"]]
    finally:
        controller._close_project_store()


def test_commit_pending_is_cleared_after_every_kind_of_job_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        _failed(controller, sid, "v", "greater_than", "2", "Value 'oops' in row 4 of column 'v' is not a valid number.")
        assert controller._project_store.is_commit_pending is False
        _failed(controller, sid, "w", "greater_than", "2", pq_plan.EXOTIC_NUMBER_TEXT + " Column 'w', row 3 holds '1e5': remove or replace it first.")
        assert controller._project_store.is_commit_pending is False
        _failed(controller, sid, "v", "greater_than", "0.1234567890123456789",
                "Value 'oops' in row 4 of column 'v' is not a valid number.")
        assert controller._project_store.is_commit_pending is False
        assert controller._large_import_job is None and controller._large_import_dialog is None
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ a failure after the table was built drops it


def test_a_failure_in_the_statistics_after_the_ctas_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store import stats as store_stats

    controller, sid = _make(tmp_path, [["r1", "1", "1"], ["r2", "2", "2"], ["r3", "3", "3"]])
    try:
        seen: dict[str, Any] = {}

        def boom(store, table, column_types, **kwargs):
            seen["existed"] = store.has_table(table)
            raise StoreError("The statistics could not be computed.")

        monkeypatch.setattr(store_stats, "compute_table_stats", boom)
        _failed(controller, sid, "v", "greater_than", "1", "The statistics could not be computed.")
        assert seen["existed"] is True, "the table was built before the failure, and is gone afterwards"
    finally:
        controller._close_project_store()


def test_a_failure_in_the_store_validation_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store.session import ProjectStore

    controller, sid = _make(tmp_path, [["r1", "1", "1"], ["r2", "2", "2"], ["r3", "3", "3"]])
    try:
        before = snapshot(controller)

        def boom(self, table, headers, physical_types, row_count):
            raise StoreError("The new table does not match.")

        monkeypatch.setattr(ProjectStore, "validate_table", boom)
        assert controller.filterStoreRows(sid, "v", "greater_than", "1") is True
        wait_for_job(controller)
        assert controller.statusMessage == "Could not filter the rows: The new table does not match."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()
