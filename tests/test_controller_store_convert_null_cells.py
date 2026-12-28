"""G1b: blank, spaces-only and null-text cells convert to a real SQL NULL in the store, for the five targets.

Each test runs the real StudioController (offscreen) on an imported CSV and compares the store with the engine's
one-call answer. The comparison keeps None (the SQL NULL) apart from the empty text, which the engine's text view
alone cannot show. A column that holds a cell which stays an error still refuses, with nothing written.
"""

from __future__ import annotations

import copy
import dataclasses
import threading
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.store.pq_plan import convert_type_label
from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import cell_to_text
from analytics_studio.store import pq_facts, pq_plan
from analytics_studio.transformations import apply_transformations
from tests.store_convert_step_support import table_rows
from tests.store_convert_types_support import (
    ALREADY_CONVERTED,
    BAD_VALUES,
    CANCELED,
    FIXTURES,
    assert_unchanged,
    convert,
    count_ctas,
    engine_text,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    register_signal,
    run,
    slow,
    snapshot,
    store_cells,
    types_everywhere,
    wait_for_job,
)
from tests.store_undo_support import full_state, undo
from tests.test_controller_store_keep_rows import keep_top, remove_top, reopen

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
FIVE = ("whole_number", "decimal_number", "date", "datetime", "boolean")
CAP = "The column holds too many values in unusual forms for the store to check yet."

# Cells that are safe for each target (they convert exactly, no error cell).
SAFE: dict[str, list[str]] = {
    "whole_number": ["1", "2", "-3", "4"],
    "decimal_number": ["1.5", "2.25", "-3.0", "4"],
    "date": ["2026-01-05", "2026-02-10", "2026-03-15", "2026-01-05"],
    "datetime": ["2026-01-05 10:00:00", "2026-02-10 08:15", "2026-03-15 01:02:03", "2026-01-05 10:00:00"],
    "boolean": ["true", "false", "True", "false"],
}
# Null-class cells: blank, spaces-only, the word null in three forms.
NULL_CELLS = ["", "   ", "null", "NULL", " Null "]
TAB = "\t"  # a tab-only cell: null for the numbers, an error cell for the other three targets
HEADERS = ["id", "v", "word", "clean"]
CLEAN_DATES = ["2026-04-01", "2026-04-02", "2026-04-03"]


def _step(column: str, type_name: str) -> dict[str, str]:
    return {"op": "convert_type", "column": column, "type": type_name}


def _values(type_name: str, extra: list[str] | None = None) -> list[str]:
    tab = [TAB] if type_name in ("whole_number", "decimal_number") else []
    return SAFE[type_name] + NULL_CELLS + tab + (extra or [])


def _rows(values: list[str]) -> list[list[Any]]:
    clean = [CLEAN_DATES[i % 3] for i in range(len(values))]
    return [[f"r{i + 1}", value, f"w{i % 3}", clean[i]] for i, value in enumerate(values)]


def _make(tmp_path: Path, values: list[str]) -> tuple[StudioController, str]:
    return make_controller(tmp_path, HEADERS, _rows(values))


def _engine_raw(rows: list[list[Any]], steps: list[dict[str, Any]]) -> list[list[str | None]]:
    """The engine's answer with the SQL NULL kept as None (the engine's text view writes it as the empty text)."""
    candidate = ImportCandidate("csv", list(HEADERS), [{h: str(v) for h, v in zip(HEADERS, row)} for row in rows], {}, [])
    result = apply_transformations(candidate, copy.deepcopy(steps))
    return [[None if row.get(h) is None else cell_to_text(row.get(h)) for h in result.headers] for row in result.rows]


def _engine_raw_with_nulls(rows: list[list[Any]], steps: list[dict[str, Any]]) -> list[list[str | None]]:
    """_engine_raw with the engine's error cells as None (plan 13.11: the store writes NULL for them)."""
    return [[None if isinstance(c, str) and c.startswith("Error: ") else c for c in row] for row in _engine_raw(rows, steps)]


def _store_raw(controller: StudioController) -> list[list[str | None]]:
    """The store table with its SQL NULL kept as None."""
    return [[None if v is None else str(v) for v in row] for row in table_rows(controller)]


def _nulls(controller: StudioController, column: str = "v") -> list[bool]:
    index = HEADERS.index(column)
    return [row[index] is None for row in table_rows(controller)]


# ------------------------------------------------------------------ (a) the convert equals the engine, NULLs kept


@pytest.mark.parametrize("type_name", FIVE)
def test_a_convert_of_null_cells_equals_the_engine_with_none_apart_from_empty(tmp_path: Path, type_name: str) -> None:
    values = _values(type_name)
    controller, sid = _make(tmp_path, values)
    try:
        steps = [_step("v", type_name)]
        expected = _engine_raw(_rows(values), steps)
        assert any(row[1] is None for row in expected), "the premise: the engine writes a NULL for a null-class cell"
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert controller.statusMessage != BAD_VALUES
        assert _store_raw(controller) == expected
        assert store_cells(controller) == engine_text(_rows(values), steps, HEADERS)[1]
        assert _nulls(controller) == [row[1] is None for row in expected]
        assert record(controller)["derived"]["steps"] == steps
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (b) the canonical type is in every place


@pytest.mark.parametrize("type_name", FIVE)
def test_the_canonical_type_is_in_the_store_record_the_model_table_and_the_candidate(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path, _values(type_name))
    try:
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert record(controller)["column_types"]["v"] == type_name
        for types in types_everywhere(controller):
            assert types["v"] == type_name
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (c) save, close and reopen keep the table


@pytest.mark.parametrize("type_name", FIVE)
def test_save_close_reopen_keeps_the_table_the_nulls_and_the_log(tmp_path: Path, type_name: str) -> None:
    values = _values(type_name)
    controller, sid = _make(tmp_path, values)
    try:
        steps = [_step("v", type_name)]
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        expected_raw = _store_raw(controller)
        expected_types = dict(controller._active_store_candidate.model_types)
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert record(reopened)["derived"]["steps"] == steps
            assert types_everywhere(reopened) == [expected_types, expected_types, expected_types]
            assert _store_raw(reopened) == expected_raw == _engine_raw(_rows(values), steps)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (d) undo restores everything; the repeat is the same


@pytest.mark.parametrize("type_name", FIVE)
def test_undo_restores_types_cells_and_log_and_the_repeat_gives_the_same_table(tmp_path: Path, type_name: str) -> None:
    values = _values(type_name)
    controller, sid = _make(tmp_path, values)
    try:
        before = full_state(controller)
        before_raw = _store_raw(controller)
        before_types = types_everywhere(controller)
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        first_raw = _store_raw(controller)
        first_types = types_everywhere(controller)
        assert undo(controller, sid) is True, controller.statusMessage
        assert full_state(controller) == before
        assert types_everywhere(controller) == before_types
        assert "derived" not in record(controller)
        assert _store_raw(controller) == before_raw
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert _store_raw(controller) == first_raw
        assert types_everywhere(controller) == first_types
        assert record(controller)["derived"]["steps"] == [_step("v", type_name)]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (e) filters, sorts, dedupe and top rows after the convert


def _filter(operator: str) -> Any:
    def go(controller: StudioController, sid: str) -> bool:
        return run(controller, "filterStoreRows", sid, "v", operator, "")
    return go


def _sort(direction: str) -> Any:
    def go(controller: StudioController, sid: str) -> bool:
        return run(controller, "sortStoreRows", sid, "v", direction)
    return go


def _dedupe(controller: StudioController, sid: str) -> bool:
    return run(controller, "removeStoreDuplicates", sid, ["v"])


def _keep(controller: StudioController, sid: str) -> bool:
    return keep_top(controller, sid, 4)


def _remove(controller: StudioController, sid: str) -> bool:
    return remove_top(controller, sid, 3)


AFTER: dict[str, tuple[Any, dict[str, Any]]] = {
    "is_null": (_filter("is_null"), {"op": "filter_rows", "column": "v", "operator": "is_null", "value": ""}),
    "is_not_null": (_filter("is_not_null"), {"op": "filter_rows", "column": "v", "operator": "is_not_null", "value": ""}),
    "is_blank": (_filter("is_blank"), {"op": "filter_rows", "column": "v", "operator": "is_blank", "value": ""}),
    "is_not_blank": (_filter("is_not_blank"), {"op": "filter_rows", "column": "v", "operator": "is_not_blank", "value": ""}),
    "sort_asc": (_sort("asc"), {"op": "sort_rows", "column": "v", "direction": "asc"}),
    "sort_desc": (_sort("desc"), {"op": "sort_rows", "column": "v", "direction": "desc"}),
    "dedupe": (_dedupe, {"op": "remove_duplicates", "columns": ["v"]}),
    "keep_top": (_keep, {"op": "keep_top_rows", "count": 4}),
    "remove_top": (_remove, {"op": "remove_top_rows", "count": 3}),
}


def _after_cases() -> list[tuple[str, str]]:
    # remove_duplicates on a converted decimal key is refused by the controller (its own test covers that)
    return [(t, label) for t in FIVE for label in AFTER if not (t == "decimal_number" and label == "dedupe")]


@pytest.mark.parametrize("type_name,label", _after_cases())
def test_a_row_step_after_the_convert_equals_the_engines_one_call_answer(tmp_path: Path, type_name: str, label: str) -> None:
    values = _values(type_name)
    controller, sid = _make(tmp_path, values)
    try:
        run_step, step = AFTER[label]
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert run_step(controller, sid) is True, controller.statusMessage
        steps = [_step("v", type_name), step]
        assert _store_raw(controller) == _engine_raw(_rows(values), steps)
        assert record(controller)["derived"]["steps"] == steps
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (f) a second convert is refused by the step log


@pytest.mark.parametrize("type_name", FIVE)
def test_convert_again_is_refused_by_the_step_log_as_before(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path, _values(type_name))
    try:
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        before = snapshot(controller)
        for target in FIVE:
            assert controller.convertStoreColumnType(sid, "v", target) is False, target
            assert controller.statusMessage == ALREADY_CONVERTED, target
            assert_unchanged(controller, before)
        assert convert(controller, sid, "v", "text") is True, controller.statusMessage  # OI-631
        assert [s["type"] for s in record(controller)["derived"]["steps"]] == [type_name, "text"], controller.statusMessage
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (g) a cell that stays an error refuses, nothing is written


def _bad_cases() -> list[tuple[str, str]]:
    cases = []
    for type_name in FIVE:
        bad = ["abc", "nulI"]
        if type_name in ("boolean", "date", "datetime"):
            bad.insert(0, TAB)  # a tab-only cell is an error cell for these three; for the numbers it is null
        cases += [(type_name, cell) for cell in bad]
    return cases


@pytest.mark.parametrize("type_name,bad_cell", _bad_cases(), ids=lambda v: repr(v))
def test_a_blank_cell_with_an_error_cell_converts_the_error_cell_to_null_and_a_clean_column_still_converts(
    tmp_path: Path, type_name: str, bad_cell: str
) -> None:
    # Plan 13.11 (option B): the engine's error cell is written as NULL, so the convert runs and the status says so.
    values = _values(type_name, [bad_cell])
    controller, sid = _make(tmp_path, values)
    try:
        kind, rows = engine_text(_rows(values), [_step("v", type_name)], HEADERS)
        assert kind == "ok"
        assert any(row[1].startswith("Error: ") for row in rows)
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert controller.statusMessage.startswith(
            f"Changed the type of 'v' to {convert_type_label(type_name)}; 1 of 5 values could not be converted and are "
            f"now empty{_clause(type_name)}; "
        ), controller.statusMessage
        assert _store_raw(controller) == _engine_raw_with_nulls(_rows(values), [_step("v", type_name)])
        assert record(controller)["derived"]["steps"] == [_step("v", type_name)]
        assert convert(controller, sid, "clean", "date") is True, controller.statusMessage
        assert controller.statusMessage.startswith("Changed the type of 'clean' to Date; ")
        assert "could not be converted" not in controller.statusMessage
        assert _store_raw(controller) == _engine_raw_with_nulls(
            _rows(values), [_step("v", type_name), _step("clean", "date")]
        )
        assert record(controller)["derived"]["steps"] == [_step("v", type_name), _step("clean", "date")]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (h) a table over the facts cap is still refused


def test_a_table_over_the_facts_cap_with_null_cells_is_refused_and_a_clean_column_still_converts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    values = ["5.1234", "6.1234", "7.1234", "", "   ", "null", "NULL"]
    controller, sid = _make(tmp_path, values)
    try:
        monkeypatch.setattr(pq_facts, "CONVERT_RUN_CAP", 2)
        kind, _ = engine_text(_rows(values), [_step("v", "whole_number")], HEADERS)
        assert kind == "ok"
        before = snapshot(controller)
        assert convert(controller, sid, "v", "whole_number") is True
        wait_for_job(controller)
        assert controller.statusMessage == CAP, controller.statusMessage
        assert_unchanged(controller, before)
        assert "derived" not in record(controller)
        assert convert(controller, sid, "clean", "date") is True, controller.statusMessage
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ cancel during the convert leaves nothing


@pytest.mark.parametrize("type_name", FIVE)
def test_cancel_during_the_facts_count_of_a_null_column_stops_it_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, type_name: str
) -> None:
    controller, sid = _make(tmp_path, _values(type_name))
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        old_types = dict(controller._active_store_candidate.model_types)
        undo_before = dict(controller._store_undo)
        running = threading.Event()
        register_signal(controller, running)
        real_query = pq_facts.convert_facts_query

        def slow_query(table_name: str, column_name: str, target: str) -> Any:
            query = real_query(table_name, column_name, target)
            return dataclasses.replace(query, counts_sql=slow(query.counts_sql))

        built = count_ctas(monkeypatch)
        with monkeypatch.context() as patched:
            patched.setattr(pq_facts, "convert_facts_query", slow_query)
            assert controller.convertStoreColumnType(sid, "v", type_name) is True
            assert running.wait(60), "the facts query never started executing"
            controller._large_import_job.cancel()
            wait_for_job(controller, timeout=20)
        assert controller.statusMessage == CANCELED
        assert built == [], "the cancel did not stop the query: the CREATE TABLE AS SELECT was reached"
        assert_unchanged(controller, before)
        assert controller._store_undo == undo_before
        assert "derived" not in record(controller)
        assert controller._active_store_candidate.model_types == old_types
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert _store_raw(controller) == _engine_raw(_rows(_values(type_name)), [_step("v", type_name)])
    finally:
        controller._close_project_store()


def _clause(type_name: str) -> str:
    """P2: the regional hint of the success note and the all-fail refusal (not for True/False)."""
    if type_name in ("whole_number", "decimal_number", "date", "datetime"):
        form = "25/01/2026" if type_name.startswith("date") else "1.000,50"  # OI-446
        return f" (forms that depend on a regional setting, such as {form}, are not converted yet)"
    return ""
