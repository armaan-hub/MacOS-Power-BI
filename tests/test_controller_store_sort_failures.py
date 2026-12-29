"""E2a-2 S4: refusals, the connection-setting guard, cancel and failure paths of the sort step through the controller.

A refusal found only in the job (it needs facts about the whole column, or the guard on the connection settings)
reaches the user through the status line, leaves no table behind, appends no step, releases the job and the store, and
leaves the undo record, the measure cards and the project exactly as they were.
"""

from __future__ import annotations

import dataclasses
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from analytics_studio import transformations
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate
from analytics_studio.store import pq_facts, pq_plan
from analytics_studio.store.base import StoreError
from analytics_studio.store.duck_store import DuckStore
from tests.store_sort_step_support import (
    FIXTURES,
    assert_unchanged,
    engine_cells,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    run,
    set_measure,
    snapshot,
    sort,
    store_cells,
    table_rows,
    wait_for_job,
)
from tests.test_controller_store_keep_rows import keep_top
from tests.test_controller_store_numeric_failures import _cancel_counts, _register_signal, _slow
from tests.test_controller_store_remove_column import BUSY_TEXT

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
HEADERS = ["id", "v", "w", "x"]
# v: plain numbers; w: text; x: numbers in unusual forms and nothing else (the store refuses to order them).
ROWS = [
    ["r1", "10", "b", "1"], ["r2", "9", "a", "2"], ["r3", "100", "c", "1e5"], ["r4", "2", "d", "4"],
    ["r5", "33", "e", "1_000"],
]
CANCELED = "Sort rows canceled."
EXOTIC = "The column holds numbers in a form the store cannot order exactly yet."
RUN_CAP = "The column holds too many numbers in unusual forms for the store to check yet."


def _guard_text(collation: str, order: str) -> str:
    return (f"Sort rows needs the store's default text order, but this store is set to collation {collation!r} and "
            f"order {order!r}. The table was not changed.")


def _make(tmp_path: Path, rows: list[list[Any]] | None = None, headers: list[str] | None = None) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, HEADERS if headers is None else headers, ROWS if rows is None else rows)
    set_measure(controller, "Rows", "COUNTROWS(sales) + 0")
    return controller, sid


def _failed(controller: StudioController, sid: str, column: str, direction: str, text: str) -> None:
    """The command starts, the job refuses, the status line shows ``text`` and nothing else changed."""
    before = snapshot(controller)
    undo_before = dict(controller._store_undo)
    cards = dict(controller._measure_values)
    steps_before = json.loads(json.dumps(record(controller)))
    assert controller.sortStoreRows(sid, column, direction) is True, controller.statusMessage
    wait_for_job(controller)
    assert controller.statusMessage == text
    assert_unchanged(controller, before)
    assert controller._store_undo == undo_before and all(controller._store_undo[k] is v for k, v in undo_before.items())
    assert controller._measure_values == cards
    assert record(controller) == steps_before, "the store record (and its steps) changed"
    assert controller._project_store.is_commit_pending is False
    assert controller._large_import_job is None and controller._large_import_dialog is None


def _connection(controller: StudioController) -> Any:
    return controller._project_store.store._check_open()


# ------------------------------------------------------------------ the connection-setting guard


@pytest.mark.parametrize("setting,value,collation,order", [
    ("default_collation", "nocase", "nocase", "ascending"),
    ("default_collation", "noaccent", "noaccent", "ascending"),
    ("default_order", "desc", "", "desc"),
])
def test_a_store_connection_with_another_text_order_refuses_the_sort_by_name_and_leaves_nothing(
    tmp_path: Path, setting: str, value: str, collation: str, order: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        _connection(controller).execute(f"SET {setting}='{value}'")
        for column in ("w", "v"):  # text and number path alike: the guard comes before any facts
            _failed(controller, sid, column, "asc", _guard_text(collation, order))
        _connection(controller).execute(f"RESET {setting}")
        assert run(controller, "sortStoreRows", sid, "w", "desc") is True, controller.statusMessage
        assert [r[2] for r in table_rows(controller)] == ["e", "d", "c", "b", "a"]
    finally:
        controller._close_project_store()


def test_the_guard_checks_both_settings_and_passes_on_the_defaults() -> None:
    class Fake:
        def __init__(self, rows):
            self.rows = rows
            self.sql: list[str] = []

        def execute(self, sql):
            self.sql.append(sql)
            return self.rows

    check = StudioController._require_default_text_order
    check(Fake([("", "ascending")]))
    check(Fake([("", "ASC")]))
    for rows in ([("nocase", "ASC")], [("", "DESC")], [("noaccent", "DESC")], [("NOCASE", "ascending")]):
        with pytest.raises(StoreError, match="default text order"):
            check(Fake(rows))
    probe = Fake([("", "ASC")])
    check(probe)
    assert probe.sql == ["SELECT current_setting('default_collation'), current_setting('default_order')"]


@pytest.mark.parametrize("setting,value", [("default_collation", "nocase"), ("default_collation", "noaccent")])
def test_with_the_guard_switched_off_the_hardened_sql_still_gives_the_engines_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str, value: str
) -> None:
    rows = [["r1", "b"], ["r2", "A"], ["r3", "a"], ["r4", "B"], ["r5", "é"], ["r6", "e"], ["r7", ""], ["r8", "a"],
            ["r9", "É"], ["r10", ""]]
    controller, sid = _make(tmp_path, rows, ["id", "word"])
    try:
        monkeypatch.setattr(StudioController, "_require_default_text_order", staticmethod(lambda store: None))
        _connection(controller).execute(f"SET {setting}='{value}'")
        for direction in ("asc", "desc"):
            assert run(controller, "sortStoreRows", sid, "word", direction) is True, controller.statusMessage
            # The store's own reader orders by "__rn" without a direction, so it is read with the settings back to the
            # defaults; what is checked is the order the hardened SELECT wrote.
            _connection(controller).execute(f"RESET {setting}")
            assert store_cells(controller) == engine_cells(rows, [sort("word", direction)], ["id", "word"])
            _connection(controller).execute(f"SET {setting}='{value}'")
            assert controller.undoLastStoreStep(sid) is True
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ pre-check refusals (nothing starts)


@pytest.mark.parametrize("direction", ["ascending", "ASC", "Desc", "", "up", " asc"])
def test_a_wrong_direction_is_refused_at_once_with_the_engines_text(tmp_path: Path, direction: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        with pytest.raises(transformations.TransformationError) as engine_error:
            transformations.apply_transformations(
                ImportCandidate("csv", list(HEADERS), [dict(zip(HEADERS, r)) for r in ROWS], {}, []),
                [{"op": "sort_rows", "column": "v", "direction": direction}],
            )
        before = snapshot(controller)
        assert controller.sortStoreRows(sid, "v", direction) is False
        assert controller.statusMessage == str(engine_error.value)
        assert controller._large_import_job is None
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_missing_column_is_refused_at_once(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        assert controller.sortStoreRows(sid, "nope", "asc") is False
        assert controller.statusMessage == "Column 'nope' does not exist."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_busy_store_refuses_a_sort(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        with controller._project_store.job():
            assert controller.sortStoreRows(sid, "v", "asc") is False
            assert controller.statusMessage == BUSY_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_column_with_an_internal_name_keeps_the_existing_header_refusal(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        # A real import never lets such a header into a store table; the recorded header is edited to reach the plan.
        record(controller)["headers"] = ["id", "__v", "w", "x"]
        before = snapshot(controller)
        assert controller.sortStoreRows(sid, "__v", "asc") is False
        refusal = pq_plan.plan_step("t", ["id", "__v"], {"op": "sort_rows", "column": "__v", "direction": "asc"})
        assert isinstance(refusal, pq_plan.PlanRefusal) and not isinstance(refusal, pq_plan.PlanNeedsFacts)
        assert controller.statusMessage == refusal.reason
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ refusals found in the job


def test_numbers_in_unusual_forms_are_refused_by_name_in_the_status_line(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        for direction in ("asc", "desc"):
            _failed(controller, sid, "x", direction, EXOTIC + " Column 'x', row 3 holds '1e5': remove or replace it first.")
    finally:
        controller._close_project_store()


def test_a_run_of_unusual_forms_over_the_cap_is_refused_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [["r1", "1e5"], ["r2", "1e6"], ["r3", "1e7"], ["r4", "5"]]
    controller, sid = _make(tmp_path, rows, ["id", "w"])
    try:
        real = pq_facts.NumericFactsQuery.read

        def low_cap(self, counts_rows, odd_rows, *, run_cap=pq_facts.RUN_CAP):
            return real(self, counts_rows, odd_rows, run_cap=1)

        monkeypatch.setattr(pq_facts.NumericFactsQuery, "read", low_cap)
        _failed(controller, sid, "w", "asc", RUN_CAP)
    finally:
        controller._close_project_store()


def test_a_word_among_unusual_forms_makes_the_column_text_and_sorts_it(tmp_path: Path) -> None:
    rows = [["r1", "1e5"], ["r2", "oops"], ["r3", "5"], ["r4", "1_000"]]
    controller, sid = _make(tmp_path, rows, ["id", "w"])
    try:
        assert run(controller, "sortStoreRows", sid, "w", "asc") is True, controller.statusMessage
        assert store_cells(controller) == engine_cells(rows, [sort("w", "asc")], ["id", "w"])
    finally:
        controller._close_project_store()


def test_the_facts_are_read_again_after_an_earlier_step_removed_the_only_word(tmp_path: Path) -> None:
    rows = [["r1", "10"], ["r2", "9"], ["r3", "oops"], ["r4", "100"], ["r5", "2"]]
    controller, sid = _make(tmp_path, rows, ["id", "w"])
    try:
        assert run(controller, "filterStoreRows", sid, "w", "not_equals", "oops") is True
        assert run(controller, "sortStoreRows", sid, "w", "asc") is True, controller.statusMessage
        steps = [{"op": "filter_rows", "column": "w", "operator": "not_equals", "value": "oops"}, sort("w", "asc")]
        assert [r[1] for r in store_cells(controller)] == ["10", "100", "2", "9"], "w is Text: text order"
        assert store_cells(controller) == engine_cells(rows, steps, ["id", "w"])
    finally:
        controller._close_project_store()


def test_the_facts_are_read_again_after_an_earlier_step_made_a_cell_a_word(tmp_path: Path) -> None:
    rows = [["r0", "oops"], ["r1", "10"], ["r2", "9"], ["r3", "100"], ["r4", "2"]]  # the word makes the column text-typed
    controller, sid = _make(tmp_path, rows, ["id", "w"])
    try:
        assert controller._active_store_candidate.model_types["w"] == "text"
        drop = {"op": "filter_rows", "column": "w", "operator": "not_equals", "value": "oops"}
        replace = {"op": "replace_value", "column": "w", "value": "9", "replacement": "nine"}
        assert run(controller, "filterStoreRows", sid, "w", "not_equals", "oops") is True
        assert run(controller, "sortStoreRows", sid, "w", "asc") is True
        assert [r[1] for r in table_rows(controller)] == ["10", "100", "2", "9"]
        assert run(controller, "replaceStoreValue", sid, "w", "9", "nine") is True, controller.statusMessage
        assert run(controller, "sortStoreRows", sid, "w", "asc") is True, controller.statusMessage
        steps = [drop, sort("w", "asc"), replace, sort("w", "asc")]
        assert store_cells(controller) == engine_cells(rows, steps, ["id", "w"])
        assert [r[1] for r in store_cells(controller)] == ["10", "100", "2", "nine"], "now a text order"
    finally:
        controller._close_project_store()


def test_a_text_column_changed_to_a_number_type_sorts_as_numbers(tmp_path: Path) -> None:
    rows = [["r0", "oops"], ["r1", "10"], ["r2", "9"], ["r3", "100"], ["r4", "2"]]
    controller, sid = _make(tmp_path, rows, ["id", "w"])
    try:
        assert controller._active_store_candidate.model_types["w"] == "text"
        assert run(controller, "filterStoreRows", sid, "w", "not_equals", "oops") is True
        assert run(controller, "convertStoreColumnType", sid, "w", "whole_number") is True, controller.statusMessage
        assert run(controller, "sortStoreRows", sid, "w", "asc") is True, controller.statusMessage
        assert [r[1] for r in table_rows(controller)] == ["2", "9", "10", "100"]
        steps = [{"op": "filter_rows", "column": "w", "operator": "not_equals", "value": "oops"},
                 {"op": "convert_type", "column": "w", "type": "whole_number"}, sort("w", "asc")]
        assert store_cells(controller) == engine_cells(rows, steps, ["id", "w"])
    finally:
        controller._close_project_store()


def test_after_a_job_refusal_a_sort_on_another_column_works(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _failed(controller, sid, "x", "asc", EXOTIC + " Column 'x', row 3 holds '1e5': remove or replace it first.")
        assert run(controller, "sortStoreRows", sid, "v", "desc") is True, controller.statusMessage
        assert [r[1] for r in table_rows(controller)] == ["100", "33", "10", "9", "2"]
    finally:
        controller._close_project_store()


def test_a_job_refusal_after_a_successful_step_keeps_that_steps_undo_record(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert keep_top(controller, sid, 4) is True
        record_object = controller._store_undo[sid]
        _failed(controller, sid, "x", "asc", EXOTIC + " Column 'x', row 3 holds '1e5': remove or replace it first.")
        assert controller._store_undo[sid] is record_object and controller.canUndoStoreStep is True
        assert controller.undoLastStoreStep(sid) is True
        assert controller._active_store_candidate.row_count == len(ROWS)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ failures and orphans


def test_an_error_while_reading_the_facts_leaves_no_table_and_no_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        created: list[str] = []
        real_ctas = DuckStore.create_table_as_select

        def boom(self, counts_rows, odd_rows, **kwargs):
            raise StoreError("The facts could not be read.")

        def watching(self, name, select_sql, **kwargs):
            created.append(name)
            return real_ctas(self, name, select_sql, **kwargs)

        monkeypatch.setattr(pq_facts.NumericFactsQuery, "read", boom)
        monkeypatch.setattr(DuckStore, "create_table_as_select", watching)
        _failed(controller, sid, "v", "asc", "The facts could not be read.")
        assert created == [], "the table is never created when the facts fail"
    finally:
        controller._close_project_store()


def test_an_unexpected_error_in_the_facts_is_reported_and_a_retry_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        with monkeypatch.context() as patched:
            patched.setattr(pq_facts.NumericFactsQuery, "read",
                            lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("disk on fire")))
            _failed(controller, sid, "v", "asc", "Unexpected error: RuntimeError: disk on fire")
        assert run(controller, "sortStoreRows", sid, "v", "asc") is True, controller.statusMessage
        assert [r[1] for r in table_rows(controller)] == ["2", "9", "10", "33", "100"]
    finally:
        controller._close_project_store()


def test_a_failure_in_the_statistics_after_the_ctas_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store import stats as store_stats

    controller, sid = _make(tmp_path)
    try:
        seen: dict[str, Any] = {}

        def boom(store, table, column_types, **kwargs):
            seen["existed"] = store.has_table(table)
            raise StoreError("The statistics could not be computed.")

        monkeypatch.setattr(store_stats, "compute_table_stats", boom)
        _failed(controller, sid, "v", "asc", "The statistics could not be computed.")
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
        assert controller.sortStoreRows(sid, "v", "asc") is True
        wait_for_job(controller)
        assert controller.statusMessage == "Could not sort the rows: The new table does not match."
        assert_unchanged(controller, before)
        assert controller._project_store.is_commit_pending is False
    finally:
        controller._close_project_store()


def test_commit_pending_is_cleared_after_every_kind_of_job_failure(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _failed(controller, sid, "x", "asc", EXOTIC + " Column 'x', row 3 holds '1e5': remove or replace it first.")
        _connection(controller).execute("SET default_collation='nocase'")
        _failed(controller, sid, "v", "desc", _guard_text("nocase", "ascending"))
        assert controller._project_store.is_commit_pending is False
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ cancel


def test_cancel_before_the_ctas_after_the_facts_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
        assert controller.sortStoreRows(sid, "v", "asc") is True
        wait_for_job(controller)
        assert controller.statusMessage == CANCELED
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("which,column", [("counts_sql", "v"), ("odd_sql", "x")])
def test_cancel_during_a_really_running_facts_scan_stops_it_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str, column: str
) -> None:
    # the counts scan on a clean column, and the scan of the unusual cells (it only runs for a column that holds some)
    controller, sid = _make(tmp_path)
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
            assert controller.sortStoreRows(sid, column, "asc") is True
            assert running.wait(60), "the facts scan never started executing"
            controller._large_import_job.cancel()
            wait_for_job(controller, timeout=20)
        assert controller.statusMessage == CANCELED
        assert built == [], "the cancel did not stop the scan: the CREATE TABLE AS SELECT was reached"
        assert_unchanged(controller, before)
        assert run(controller, "sortStoreRows", sid, "v", "asc") is True, controller.statusMessage
        assert [r[1] for r in table_rows(controller)] == ["2", "9", "10", "33", "100"]
    finally:
        controller._close_project_store()


def test_cancel_of_a_really_running_ctas_after_the_facts_leaves_nothing_and_a_retry_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.store_sort_step_support import slow_ctas

    controller, sid = _make(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        running = threading.Event()
        with monkeypatch.context() as patched:
            stats_started = slow_ctas(patched, running)
            assert controller.sortStoreRows(sid, "v", "asc") is True
            assert running.wait(60), "the CREATE TABLE AS SELECT never started executing"
            controller._large_import_job.cancel()
            wait_for_job(controller)
        assert stats_started == []
        assert controller.statusMessage == CANCELED
        assert_unchanged(controller, before)
        assert run(controller, "sortStoreRows", sid, "v", "asc") is True, controller.statusMessage
        assert [r[1] for r in table_rows(controller)] == ["2", "9", "10", "33", "100"]
    finally:
        controller._close_project_store()
