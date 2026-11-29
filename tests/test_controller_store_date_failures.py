"""E2a-2 S5b: refusals, cancel and failure paths of the six date filters through the controller.

A refusal found only in the job (it needs facts about the whole column) reaches the user through the status line (the
Filter rows dialog has already closed when the job starts), leaves no table behind, appends no step, releases the job and
the store, and leaves the undo record, the measure cards and the project exactly as they were. The engine's own error
(aware against naive) shows with the engine's own words.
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
from tests.store_date_step_support import (
    DATE_OPERATORS,
    FIXTURES,
    HEADERS_D,
    NAMED_REFUSALS,
    ROWS_D,
    VALUE_OPERATORS,
    as_date,
    assert_unchanged,
    date_filter,
    derived_name,
    engine_outcome,
    filter_step,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    run,
    set_measure,
    slow_ctas,
    snapshot,
    store_cells,
    wait_for_job,
)
from tests.test_controller_store_keep_rows import keep_top
from tests.test_controller_store_remove_column import BUSY_TEXT

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
CANCELED = "Filter rows canceled."
TYPE_ERROR = "can't compare offset-naive and offset-aware datetimes"
EXOTIC, EXTREME, RUN_CAP = NAMED_REFUSALS
AWARE_VALUE = "2026-01-06T00:00:00Z"


def _make(tmp_path: Path, rows: list[list[Any]] | None = None, headers: list[str] | None = None) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, HEADERS_D if headers is None else headers, ROWS_D if rows is None else rows)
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


@pytest.mark.parametrize("operator", DATE_OPERATORS)
def test_a_missing_column_is_refused_at_once(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "nope", operator, "2026-01-05" if operator in VALUE_OPERATORS else "") is False
        assert controller.statusMessage == "Column 'nope' does not exist."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", DATE_OPERATORS)
def test_a_busy_store_refuses_a_date_filter(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        with controller._project_store.job():
            assert controller.filterStoreRows(sid, "day", operator, "2026-01-05" if operator in VALUE_OPERATORS else "") is False
            assert controller.statusMessage == BUSY_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator,value,text", [
    ("date_before", "tomorrow", "Transformation step 1 needs a valid date (yyyy-mm-dd) or datetime value."),
    ("date_after", "2026-02-30", "Transformation step 1 needs a valid date (yyyy-mm-dd) or datetime value."),
    ("date_on_or_after", "", "Transformation step 1 needs a valid date (yyyy-mm-dd) or datetime value."),
    ("date_on_or_before", "5", "Transformation step 1 needs a valid date (yyyy-mm-dd) or datetime value."),
    ("is_earliest", "2026-01-05", "Transformation step 1 does not use a comparison value for this filter."),
    ("is_latest", "x", "Transformation step 1 does not use a comparison value for this filter."),
])
def test_a_bad_value_is_refused_at_once_with_the_engines_own_text_even_on_a_column_the_job_would_refuse(
    tmp_path: Path, operator: str, value: str, text: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        for column in ("day", "mixed"):
            assert controller.filterStoreRows(sid, column, operator, value) is False
            assert controller.statusMessage == text
            assert controller._large_import_job is None
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_column_with_an_internal_name_keeps_the_existing_header_refusal(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        # A real import never lets such a header into a store table; the recorded header is edited to reach the plan.
        record(controller)["headers"] = ["id", "__v", "w", "x"]
        before = snapshot(controller)
        for operator in DATE_OPERATORS:
            value = "2026-01-05" if operator in VALUE_OPERATORS else ""
            assert controller.filterStoreRows(sid, "__v", operator, value) is False
            refusal = pq_plan.plan_step("t", ["id", "__v"], filter_step("__v", operator, value))
            assert isinstance(refusal, pq_plan.PlanRefusal) and not isinstance(refusal, pq_plan.PlanNeedsFacts)
            assert controller.statusMessage == refusal.reason
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ refusals found in the job


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_the_engines_type_error_for_a_naive_value_against_an_aware_cell_reaches_the_status_line(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        kind, error = engine_outcome(ROWS_D, [filter_step("mixed", operator, "2026-01-05")])
        assert kind == "error" and isinstance(error, TypeError) and str(error) == TYPE_ERROR
        _failed(controller, sid, "mixed", operator, "2026-01-05", TYPE_ERROR)
        _failed(controller, sid, "aware", operator, "2026-01-05 10:00", TYPE_ERROR)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_the_engines_type_error_for_an_aware_value_against_a_naive_cell_reaches_the_status_line(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        for column in ("day", "stamp", "mixed"):
            kind, error = engine_outcome(ROWS_D, [filter_step(column, operator, AWARE_VALUE)])
            assert kind == "error" and str(error) == TYPE_ERROR, column
            _failed(controller, sid, column, operator, AWARE_VALUE, TYPE_ERROR)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", ["is_earliest", "is_latest"])
def test_the_engines_type_error_for_earliest_and_latest_on_naive_and_aware_cells_reaches_the_status_line(
    tmp_path: Path, operator: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert engine_outcome(ROWS_D, [filter_step("mixed", operator)])[0] == "error"
        _failed(controller, sid, "mixed", operator, "", TYPE_ERROR)
    finally:
        controller._close_project_store()


def test_an_aware_value_on_a_column_with_nothing_to_compare_is_the_engines_empty_answer(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert engine_outcome(ROWS_D, [filter_step("bad", "date_before", AWARE_VALUE)]) == ("ok", [])
        as_date(controller, "bad")  # the app types it as text; see the type rule tests
        assert date_filter(controller, sid, "bad", "date_before", AWARE_VALUE) is True, controller.statusMessage
        assert store_cells(controller) == []
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_a_date_in_an_unusual_form_is_refused_by_name_where_the_engine_reads_it(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert engine_outcome(ROWS_D, [filter_step("odd", operator, "2026-01-05")])[0] == "ok"
        _failed(controller, sid, "odd", operator, "2026-01-05", EXOTIC)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", ["is_earliest", "is_latest"])
def test_earliest_and_latest_refuse_an_unusual_form_with_their_own_text(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert engine_outcome(ROWS_D, [filter_step("odd", operator)])[0] == "ok"
        _failed(controller, sid, "odd", operator, "", EXTREME)
        assert EXTREME != EXOTIC
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("cell", ["2026-01-05Z", "20260105", "2026-W01-1", "2026-01-05T10", "2026-01-05T24:00:00"])
def test_each_unusual_form_the_engine_reads_is_refused_by_name_not_dropped(tmp_path: Path, cell: str) -> None:
    rows = [["r1", "2026-01-01"], ["r2", cell], ["r3", "2026-03-01"]]
    controller, sid = _make(tmp_path, rows, ["id", "d"])
    try:
        as_date(controller, "d")
        assert engine_outcome(rows, [filter_step("d", "date_after", "2026-02-01")], ["id", "d"])[0] == "ok"
        _failed(controller, sid, "d", "date_after", "2026-02-01", EXOTIC)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("cell", ["2026-1-5", "2026-02-30", "2026-13-01", "0000-01-01", "not a date", "٢٠٢٦-٠١-٠٥"])
def test_a_cell_the_engine_does_not_read_is_dropped_like_the_engine_does(tmp_path: Path, cell: str) -> None:
    rows = [["r1", "2026-01-01"], ["r2", cell], ["r3", "2026-03-01"]]
    controller, sid = _make(tmp_path, rows, ["id", "d"])
    try:
        as_date(controller, "d")  # the app types a column with an unreadable cell as text
        for operator, value in (("date_after", "2026-02-01"), ("date_before", "2026-02-01"), ("is_earliest", ""), ("is_latest", "")):
            expected = engine_outcome(rows, [filter_step("d", operator, value)], ["id", "d"])[1]
            assert all(r[0] != "r2" for r in expected), "the engine never keeps a cell it cannot read"
            assert date_filter(controller, sid, "d", operator, value) is True, (cell, operator, controller.statusMessage)
            assert store_cells(controller) == expected
            assert controller.undoLastStoreStep(sid) is True
    finally:
        controller._close_project_store()


def test_a_run_of_unusual_cells_over_the_cap_is_refused_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        monkeypatch.setattr(pq_facts, "DATE_RUN_CAP", 3)
        # column "odd" holds 6 distinct unusual cells: the cap (3) is passed to the reader and to the query
        for operator, value in (("date_before", "2026-01-05"), ("is_earliest", "")):
            _failed(controller, sid, "odd", operator, value, RUN_CAP)
    finally:
        controller._close_project_store()


def test_the_cap_reaches_the_odd_cell_query_as_a_limit_of_cap_plus_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        monkeypatch.setattr(pq_facts, "DATE_RUN_CAP", 3)
        seen: list[str] = []
        real = DuckStore.execute

        def spying(self, sql, *args, **kwargs):
            seen.append(sql)
            return real(self, sql, *args, **kwargs)

        monkeypatch.setattr(DuckStore, "execute", spying)
        _failed(controller, sid, "odd", "date_before", "2026-01-05", RUN_CAP)
        limits = [s for s in seen if s.rstrip().endswith("LIMIT 4")]
        assert len(limits) == 1 and '"odd"' in limits[0], limits
    finally:
        controller._close_project_store()


def test_a_few_unreadable_cells_pass_under_the_default_cap(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        as_date(controller, "bad")  # the app types it as text; see the type rule tests
        assert date_filter(controller, sid, "bad", "date_before", "2026-01-05") is True, controller.statusMessage
        assert store_cells(controller) == []
    finally:
        controller._close_project_store()


def test_after_a_job_refusal_a_date_filter_on_another_column_works(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _failed(controller, sid, "mixed", "date_before", "2026-01-05", TYPE_ERROR)
        assert date_filter(controller, sid, "day", "date_before", "2026-01-05") is True, controller.statusMessage
        assert store_cells(controller) == engine_outcome(ROWS_D, [filter_step("day", "date_before", "2026-01-05")])[1]
        assert controller._large_import_job is None
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ facts come from the table before the step, kind dispatch


def test_the_facts_are_asked_of_the_table_before_the_step_and_never_of_the_new_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert keep_top(controller, sid, 9) is True
        previous = derived_name(controller, sid, 1)
        asked: list[tuple[str, str]] = []
        real = pq_facts.date_facts_query

        def spying(table_name: str, column: str):
            asked.append((table_name, column))
            return real(table_name, column)

        monkeypatch.setattr(pq_facts, "date_facts_query", spying)
        assert date_filter(controller, sid, "day", "date_after", "2026-01-02") is True, controller.statusMessage
        assert asked == [(previous, "day")], asked
        assert derived_name(controller, sid, 2) != previous
    finally:
        controller._close_project_store()


def test_a_date_operator_reads_date_facts_and_never_numeric_facts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        numeric_calls: list[str] = []
        monkeypatch.setattr(pq_facts, "numeric_facts_query",
                            lambda *a, **k: numeric_calls.append("numeric") or (_ for _ in ()).throw(AssertionError("numeric facts")))
        for operator in DATE_OPERATORS:
            value = "2026-01-05" if operator in VALUE_OPERATORS else ""
            assert date_filter(controller, sid, "day", operator, value) is True, controller.statusMessage
            assert controller.undoLastStoreStep(sid) is True
        assert numeric_calls == []
    finally:
        controller._close_project_store()


def test_a_numeric_operator_still_reads_numeric_facts_and_never_date_facts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        monkeypatch.setattr(pq_facts, "date_facts_query",
                            lambda *a, **k: (_ for _ in ()).throw(AssertionError("date facts for a numeric filter")))
        assert run(controller, "filterStoreRows", sid, "num", "greater_than", "5") is True, controller.statusMessage
        assert [r[5] for r in store_cells(controller)] == ["10", "7", "20", "30", "6", "8"]
    finally:
        controller._close_project_store()


def test_an_unknown_kind_of_facts_is_refused_with_a_plain_sentence_and_never_runs_the_numeric_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller, sid = _make(tmp_path)
    try:
        real_plan = pq_plan.plan_step

        def odd_kind(table_name: str, headers: Any, step: dict[str, Any], **kwargs: Any) -> Any:
            plan = real_plan(table_name, headers, step, **kwargs)
            if isinstance(plan, pq_plan.PlanNeedsFacts):
                return dataclasses.replace(plan, kind="mystery_column")
            return plan

        calls: list[str] = []
        real_numeric = pq_facts.numeric_facts_query
        monkeypatch.setattr(pq_facts, "numeric_facts_query", lambda *a, **k: calls.append("numeric") or real_numeric(*a, **k))
        monkeypatch.setattr(pq_facts, "date_facts_query", lambda *a, **k: calls.append("date") or (_ for _ in ()).throw(AssertionError))
        monkeypatch.setattr(pq_plan, "plan_step", odd_kind)
        built: list[str] = []
        real_ctas = DuckStore.create_table_as_select
        monkeypatch.setattr(DuckStore, "create_table_as_select",
                            lambda self, name, sql, **kw: built.append(name) or real_ctas(self, name, sql, **kw))
        _failed(controller, sid, "day", "date_before", "2026-01-05",
                "The store does not know the column facts 'mystery_column'. The table was not changed.")
        assert calls == [] and built == [], "neither facts function nor the CTAS ran"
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

        monkeypatch.setattr(pq_facts.DateFactsQuery, "read", boom)
        monkeypatch.setattr(DuckStore, "create_table_as_select", watching)
        _failed(controller, sid, "day", "date_before", "2026-01-05", "The facts could not be read.")
        assert calls == ["read"] and created == [], "the table is never created when the facts fail"
    finally:
        controller._close_project_store()


def test_an_unexpected_error_in_the_facts_is_reported_and_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        def boom(self, counts_rows, odd_rows, **kwargs):
            raise RuntimeError("disk on fire")

        monkeypatch.setattr(pq_facts.DateFactsQuery, "read", boom)
        _failed(controller, sid, "day", "is_latest", "", "Unexpected error: RuntimeError: disk on fire")
    finally:
        controller._close_project_store()


def test_a_failed_facts_job_can_be_retried_and_then_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        with monkeypatch.context() as patched:
            patched.setattr(pq_facts.DateFactsQuery, "read",
                            lambda self, *a, **k: (_ for _ in ()).throw(StoreError("The facts could not be read.")))
            _failed(controller, sid, "day", "date_after", "2026-01-02", "The facts could not be read.")
        assert date_filter(controller, sid, "day", "date_after", "2026-01-02") is True, controller.statusMessage
        assert store_cells(controller) == engine_outcome(ROWS_D, [filter_step("day", "date_after", "2026-01-02")])[1]
    finally:
        controller._close_project_store()


def test_a_job_refusal_after_a_successful_step_keeps_that_steps_undo_record(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert keep_top(controller, sid, 9) is True
        record_object = controller._store_undo[sid]
        _failed(controller, sid, "mixed", "date_before", "2026-01-05", TYPE_ERROR)
        assert controller._store_undo[sid] is record_object and controller.canUndoStoreStep is True
        assert controller.undoLastStoreStep(sid) is True
        assert controller._active_store_candidate.row_count == len(ROWS_D)
    finally:
        controller._close_project_store()


def test_commit_pending_is_cleared_after_every_kind_of_job_failure(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        for column, operator, value, text in (
            ("mixed", "date_before", "2026-01-05", TYPE_ERROR),
            ("odd", "date_before", "2026-01-05", EXOTIC),
            ("odd", "is_latest", "", EXTREME),
        ):
            _failed(controller, sid, column, operator, value, text)
            assert controller._project_store.is_commit_pending is False
        assert controller._large_import_job is None and controller._large_import_dialog is None
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ cancel


def _count_ctas(patched: pytest.MonkeyPatch) -> list[str]:
    """Count the tables the CREATE TABLE AS SELECT is asked to build."""
    built: list[str] = []
    real = DuckStore.create_table_as_select

    def counting(self, name, select_sql, **kwargs):
        built.append(name)
        return real(self, name, select_sql, **kwargs)

    patched.setattr(DuckStore, "create_table_as_select", counting)
    return built


def test_cancel_before_the_facts_query_leaves_nothing_and_runs_no_query(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        asked: list[str] = []
        real_query = pq_facts.date_facts_query
        monkeypatch.setattr(pq_facts, "date_facts_query", lambda *a, **k: asked.append("date") or real_query(*a, **k))
        built = _count_ctas(monkeypatch)
        real_columns = DuckStore.columns
        fired: list[int] = []

        def cancelling(self, table_name):
            if not fired:
                fired.append(1)
                controller._project_store.request_cancel()  # the job reads the headers first, then asks for the facts
            return real_columns(self, table_name)

        monkeypatch.setattr(DuckStore, "columns", cancelling)
        assert controller.filterStoreRows(sid, "day", "date_before", "2026-01-05") is True
        wait_for_job(controller)
        assert controller.statusMessage == CANCELED
        assert fired == [1] and asked == [] and built == [], "no facts query and no table after an early cancel"
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_cancel_after_the_facts_and_before_the_ctas_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        real = pq_facts.DateFactsQuery.read

        def cancelling(self, *args, **kwargs):
            facts = real(self, *args, **kwargs)
            controller._project_store.request_cancel()
            return facts

        monkeypatch.setattr(pq_facts.DateFactsQuery, "read", cancelling)
        assert controller.filterStoreRows(sid, "day", "date_before", "2026-01-05") is True
        wait_for_job(controller)
        assert controller.statusMessage == CANCELED
        assert_unchanged(controller, before)  # no step and no orphan table, whether or not the CTAS was entered
    finally:
        controller._close_project_store()


MANY = 400  # unusual cells the engine cannot read: the Python loop has plenty to go through


def test_cancel_during_the_python_loop_over_the_unusual_cells_stops_it_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [[f"r{i}", f"word {i}"] for i in range(MANY)] + [["rz", "2026-01-05"]]
    controller, sid = _make(tmp_path, rows, ["id", "d"])
    try:
        as_date(controller, "d")  # the app types a column of words as text
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        real = pq_facts.DateFactsQuery.read
        consumed: list[int] = []

        def hooked(self, counts_rows, odd_rows, **kwargs):
            def watching_rows():
                for position, row in enumerate(odd_rows()):
                    consumed.append(position)
                    if position == 10:
                        controller._project_store.request_cancel()  # set from inside the loop, no sleeping
                    yield row

            return real(self, counts_rows, watching_rows, **kwargs)

        monkeypatch.setattr(pq_facts.DateFactsQuery, "read", hooked)
        built = _count_ctas(monkeypatch)
        assert controller.filterStoreRows(sid, "d", "date_before", "2026-02-01") is True
        wait_for_job(controller)
        assert controller.statusMessage == CANCELED
        assert built == [], "the CREATE TABLE AS SELECT was reached after a cancel inside the loop"
        assert consumed and max(consumed) <= 12, f"the loop went on after the cancel: {max(consumed)} of {MANY}"
        assert_unchanged(controller, before)
        monkeypatch.undo()
        assert date_filter(controller, sid, "d", "date_before", "2026-02-01") is True, controller.statusMessage
        assert [r[0] for r in store_cells(controller)] == ["rz"]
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


@pytest.mark.parametrize("which,column", [
    ("counts_sql", "day"),  # the counts scan on a clean column (without the cancel the filter would build the table)
    ("odd_sql", "odd"),     # the scan of the unusual cells (it runs only for a column that holds some)
])
def test_cancel_during_a_really_running_facts_scan_stops_it_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str, column: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        running = threading.Event()
        _register_signal(controller, running)
        real_query = pq_facts.date_facts_query

        def slow_query(table_name: str, column_name: str):
            query = real_query(table_name, column_name)
            return dataclasses.replace(query, **{which: _slow(getattr(query, which))})

        built = _count_ctas(monkeypatch)
        with monkeypatch.context() as patched:
            patched.setattr(pq_facts, "date_facts_query", slow_query)
            assert controller.filterStoreRows(sid, column, "date_before", "2026-01-05") is True
            assert running.wait(60), "the facts scan never started executing"
            controller._large_import_job.cancel()
            # An interrupted scan ends at once. A scan that is not interrupted keeps the job busy for minutes, so the
            # bounded wait fails ("the job did not finish") instead of the test passing by luck.
            wait_for_job(controller, timeout=20)
        assert controller.statusMessage == CANCELED
        assert built == [], "the cancel did not stop the scan: the CREATE TABLE AS SELECT was reached"
        assert_unchanged(controller, before)
        assert run(controller, "filterStoreRows", sid, "id", "not_equals", "r01") is True, controller.statusMessage
        assert len(store_cells(controller)) == len(ROWS_D) - 1
    finally:
        controller._close_project_store()


def test_cancel_of_a_really_running_ctas_after_the_facts_leaves_nothing_and_a_retry_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        running = threading.Event()
        with monkeypatch.context() as patched:
            stats_started = slow_ctas(patched, running)
            assert controller.filterStoreRows(sid, "day", "date_after", "2026-01-02") is True
            assert running.wait(60), "the CREATE TABLE AS SELECT never started executing"
            controller._large_import_job.cancel()
            wait_for_job(controller)
        assert stats_started == []
        assert controller.statusMessage == CANCELED
        assert_unchanged(controller, before)
        assert date_filter(controller, sid, "day", "date_after", "2026-01-02") is True, controller.statusMessage
        assert store_cells(controller) == engine_outcome(ROWS_D, [filter_step("day", "date_after", "2026-01-02")])[1]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ a failure after the table was built drops it


def test_a_failure_in_the_statistics_after_the_ctas_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store import stats as store_stats

    controller, sid = _make(tmp_path)
    try:
        seen: dict[str, Any] = {}

        def boom(store, table, column_types, **kwargs):
            seen["existed"] = store.has_table(table)
            raise StoreError("The statistics could not be computed.")

        monkeypatch.setattr(store_stats, "compute_table_stats", boom)
        _failed(controller, sid, "day", "date_after", "2026-01-02", "The statistics could not be computed.")
        assert seen["existed"] is True, "the table was built before the failure, and is gone afterwards"
    finally:
        controller._close_project_store()


def test_a_failure_in_the_store_validation_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store.session import ProjectStore

    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)

        def boom(self, table, headers, physical_types, row_count):
            raise StoreError("The new table does not match.")

        monkeypatch.setattr(ProjectStore, "validate_table", boom)
        assert controller.filterStoreRows(sid, "day", "date_after", "2026-01-02") is True
        wait_for_job(controller)
        assert controller.statusMessage == "Could not filter the rows: The new table does not match."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()
