"""Slice B1-1 (plan 13.11, option B): a convert turns every cell the engine cannot convert into a real SQL NULL.

Real StudioController, offscreen, real CSV files. Each of the five targets has safe cells, blank cells and cells the
engine cannot convert. The engine's error cell is the reference for "cannot convert": the store must hold NULL there
and the other cells must equal the engine. Later steps are checked against the engine's one call on the same cells
with each unconvertible cell replaced by a blank (a blank converts to NULL, so that is the same table as the store's).
"""
from __future__ import annotations

import copy
import dataclasses
import threading
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.power_query_values import cell_to_text
from analytics_studio.transformations import _convert_value
from analytics_studio.controller import StudioController
from analytics_studio.store.pq_plan import convert_type_label
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.power_query_values import PowerQueryCellError, cell_to_text
from analytics_studio.store import pq_facts, pq_plan
from analytics_studio.transformations import apply_transformations
from tests.store_convert_step_support import table_rows
from tests.store_convert_types_support import (
    CANCELED,
    FIXTURES,
    assert_unchanged,
    convert,
    count_ctas,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    register_signal,
    run,
    slow,
    snapshot,
    types_everywhere,
    wait_for_job,
    write_csv,
)
from tests.store_undo_support import full_state, undo
from tests.test_controller_store_keep_rows import keep_top, remove_top, reopen

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
FIVE = ("whole_number", "decimal_number", "date", "datetime", "boolean")
ODD_COLUMN = "it's é"  # a quote and a non-ASCII letter in the column name
CLEAN_DATES = ["2026-04-01", "2026-04-02", "2026-04-03"]

# Cells that convert exactly, for each target.
SAFE: dict[str, list[str]] = {
    "whole_number": ["1", "2", "-3", "4"],
    "decimal_number": ["1.5", "2.25", "-3.0", "4"],
    "date": ["2026-01-05", "2026-02-10", "2026-03-15", "2026-01-05"],
    "datetime": ["2026-01-05 10:00:00", "2026-02-10 08:15", "2026-03-15 01:02:03", "2026-01-05 10:00:00"],
    "boolean": ["true", "false", "True", "false"],
}
# Cells the engine cannot convert, for each target: text, a number with a comma, an impossible date, a time part for
# DATE, a tab-only cell (an error cell for the three non-numbers; null for the numbers).
TAB = "\t"
BAD: dict[str, list[str]] = {
    "whole_number": ["abc", "1.000,50", "2026-13-45"],
    "decimal_number": ["abc", "1.000,50", "2026-13-45"],
    "date": ["abc", "2026-13-45", "2026-01-05 10:00", TAB],
    "datetime": ["abc", "2026-13-45", TAB],
    "boolean": ["abc", "yes", TAB],
}
NULL_CELLS = ["", "   ", "null", "NULL", " Null "]


def _headers(column: str) -> list[str]:
    return ["id", column, "clean"]


def _values(type_name: str) -> list[str]:
    safe = SAFE[type_name]
    return [safe[0], *NULL_CELLS, *BAD[type_name], *safe[1:]]


def _rows(values: list[str]) -> list[list[Any]]:
    return [[f"r{i}", value, CLEAN_DATES[i % 3]] for i, value in enumerate(values)]


def _blanked(type_name: str, values: list[str]) -> list[str]:
    return ["" if value in BAD[type_name] else value for value in values]


def _step(column: str, type_name: str) -> dict[str, str]:
    return {"op": "convert_type", "column": column, "type": type_name}


def _engine(headers: list[str], rows: list[list[Any]], steps: list[dict[str, Any]]) -> list[list[Any]]:
    """The engine's one call: each cell as its text, None for a null, "ERR" for an error cell."""
    candidate = ImportCandidate("csv", list(headers), [dict(zip(headers, row)) for row in rows], {}, [])
    result = apply_transformations(candidate, copy.deepcopy(steps))
    out: list[list[Any]] = []
    for row in result.rows:
        line: list[Any] = []
        for header in result.headers:
            value = row.get(header)
            if isinstance(value, PowerQueryCellError):
                line.append("ERR")
            elif value is None:
                line.append(None)
            else:
                line.append(cell_to_text(value))
        out.append(line)
    return out


def _nulled(engine_rows: list[list[Any]]) -> list[list[Any]]:
    """The engine's answer with its error cells as None (plan 13.11: the store writes NULL for them)."""
    return [[None if cell == "ERR" else cell for cell in row] for row in engine_rows]


def _store(controller: StudioController) -> list[list[Any]]:
    """The store table with its SQL NULL kept as None."""
    return [[None if value is None else str(value) for value in row] for row in table_rows(controller)]


def _make(tmp_path: Path, column: str, values: list[str]) -> tuple[StudioController, str]:
    return make_controller(tmp_path, _headers(column), _rows(values))


def _refused_in_the_job(controller: StudioController, sid: str, column: str, type_name: str, text: str) -> None:
    """The command starts, the job reads the facts and refuses: nothing is written."""
    before = snapshot(controller)
    undo_before = dict(controller._store_undo)
    assert controller.convertStoreColumnType(sid, column, type_name) is True
    wait_for_job(controller)
    assert controller.statusMessage == text, controller.statusMessage
    assert_unchanged(controller, before)
    assert controller._store_undo == undo_before
    assert "derived" not in record(controller)


def _suffix(type_name: str, column: str, rows: int) -> str:
    return (
        f"Changed the type of {column!r} to {convert_type_label(type_name)}; "
        f"{len(BAD[type_name])} of {len(SAFE[type_name]) + len(BAD[type_name])} values could not be converted and are "
        f"now empty{_clause(type_name)}; {rows} rows left."
    )


# ------------------------------------------------------------------ (a) every unconvertible cell is NULL, the rest equal the engine


@pytest.mark.parametrize("column", ["v", ODD_COLUMN])
@pytest.mark.parametrize("type_name", FIVE)
def test_a_convert_writes_null_for_every_unconvertible_cell_and_the_rest_equal_the_engine(
    tmp_path: Path, type_name: str, column: str
) -> None:
    values = _values(type_name)
    controller, sid = _make(tmp_path, column, values)
    try:
        rows = _rows(values)
        engine = _engine(_headers(column), rows, [_step(column, type_name)])
        index = _headers(column).index(column)
        error_count = sum(1 for row in engine if row[index] == "ERR")
        null_count = sum(1 for row in engine if row[index] is None)
        assert error_count == len(BAD[type_name]), "the premise: the engine fails every bad cell"
        assert null_count == len(NULL_CELLS), "the premise: the blank cells are null for the engine"
        assert convert(controller, sid, column, type_name) is True, controller.statusMessage
        stored = _store(controller)
        assert stored == _nulled(engine)
        column_values = [row[index] for row in stored]
        assert sum(1 for v in column_values if v is None) == error_count + null_count
        assert sum(1 for v in column_values if v == "") == 0
        assert not any(v is not None and v.startswith("Error: ") for v in column_values)
        assert controller.statusMessage.startswith(
            f"Changed the type of {column!r} to {convert_type_label(type_name)}; "
            f"{len(BAD[type_name])} of {len(SAFE[type_name]) + len(BAD[type_name])} values could not be converted and are "
            f"now empty{_clause(type_name)}; "
        ), controller.statusMessage
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (b) the status suffix is there only when a cell was lost


@pytest.mark.parametrize("type_name", FIVE)
def test_a_column_without_unconvertible_cells_has_no_status_suffix(tmp_path: Path, type_name: str) -> None:
    values = [SAFE[type_name][0], *NULL_CELLS, *SAFE[type_name][1:]]
    controller, sid = _make(tmp_path, "v", values)
    try:
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert controller.statusMessage == f"Changed the type of 'v' to {convert_type_label(type_name)}; {len(values)} rows left."
        assert "could not be converted" not in controller.statusMessage
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", FIVE)
def test_a_column_with_unconvertible_cells_has_the_status_suffix(tmp_path: Path, type_name: str) -> None:
    values = _values(type_name)
    controller, sid = _make(tmp_path, "v", values)
    try:
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert controller.statusMessage == _suffix(type_name, "v", len(values))
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", FIVE)
def test_the_undo_status_has_the_plain_step_text_and_no_empty_cells_suffix(tmp_path: Path, type_name: str) -> None:
    """The suffix is a success-status note; the undo record keeps the plain step text, so Undo does not repeat it."""
    values = _values(type_name)
    controller, sid = _make(tmp_path, "v", values)
    try:
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert controller.statusMessage == _suffix(type_name, "v", len(values))
        assert undo(controller, sid) is True, controller.statusMessage
        assert controller.statusMessage == f"Undid the last step: Changed the type of 'v' to {convert_type_label(type_name)}.", (
            controller.statusMessage
        )
        assert "could not be converted" not in controller.statusMessage
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (c) the canonical type is in every place


@pytest.mark.parametrize("type_name", FIVE)
def test_the_canonical_type_is_in_the_store_record_the_model_table_and_the_candidate(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path, "v", _values(type_name))
    try:
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        for types in types_everywhere(controller):
            assert types["v"] == type_name
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (d) save, close and reopen keep the NULLs and the log


@pytest.mark.parametrize("type_name", FIVE)
def test_save_close_reopen_keeps_the_nulls_and_the_log(tmp_path: Path, type_name: str) -> None:
    values = _values(type_name)
    controller, sid = _make(tmp_path, "v", values)
    try:
        steps = [_step("v", type_name)]
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert "derived" in record(controller), controller.statusMessage
        expected = _store(controller)
        expected_types = dict(controller._active_store_candidate.model_types)
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert record(reopened)["derived"]["steps"] == steps
            assert types_everywhere(reopened) == [expected_types, expected_types, expected_types]
            assert _store(reopened) == expected == _nulled(_engine(_headers("v"), _rows(values), steps))
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (e) undo restores everything; the repeat is the same


@pytest.mark.parametrize("type_name", FIVE)
def test_undo_restores_types_cells_and_log_and_the_repeat_gives_the_same_table(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path, "v", _values(type_name))
    try:
        before = full_state(controller)
        before_cells = _store(controller)
        before_types = types_everywhere(controller)
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        first_cells = _store(controller)
        first_types = types_everywhere(controller)
        assert undo(controller, sid) is True, controller.statusMessage
        assert full_state(controller) == before
        assert types_everywhere(controller) == before_types
        assert "derived" not in record(controller)
        assert _store(controller) == before_cells
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        assert _store(controller) == first_cells
        assert types_everywhere(controller) == first_types
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (f) later steps over the converted column equal the engine


def _filter(column: str, operator: str, value: str) -> Any:
    def go(controller: StudioController, sid: str) -> bool:
        return run(controller, "filterStoreRows", sid, column, operator, value)
    return go


def _later_cases(type_name: str, column: str) -> dict[str, tuple[Any, dict[str, Any]]]:
    cases: dict[str, tuple[Any, dict[str, Any]]] = {
        "is_null": (_filter(column, "is_null", ""), {"op": "filter_rows", "column": column, "operator": "is_null", "value": ""}),
        "is_not_null": (_filter(column, "is_not_null", ""), {"op": "filter_rows", "column": column, "operator": "is_not_null", "value": ""}),
        "is_blank": (_filter(column, "is_blank", ""), {"op": "filter_rows", "column": column, "operator": "is_blank", "value": ""}),
        "is_not_blank": (_filter(column, "is_not_blank", ""), {"op": "filter_rows", "column": column, "operator": "is_not_blank", "value": ""}),
        "sort_asc": (lambda c, s: run(c, "sortStoreRows", s, column, "asc"), {"op": "sort_rows", "column": column, "direction": "asc"}),
        "sort_desc": (lambda c, s: run(c, "sortStoreRows", s, column, "desc"), {"op": "sort_rows", "column": column, "direction": "desc"}),
        "keep_top": (lambda c, s: keep_top(c, s, 4), {"op": "keep_top_rows", "count": 4}),
        "remove_top": (lambda c, s: remove_top(c, s, 3), {"op": "remove_top_rows", "count": 3}),
        "remove_blank_rows": (lambda c, s: run(c, "removeStoreBlankRows", s), {"op": "remove_blank_rows"}),
    }
    if type_name != "decimal_number":  # a dedupe on a converted decimal key is refused by the controller
        cases["dedupe"] = (
            lambda c, s: run(c, "removeStoreDuplicates", s, [column]),
            {"op": "remove_duplicates", "columns": [column]},
        )
    if type_name in ("whole_number", "decimal_number"):
        cases["number_filter"] = (_filter(column, "greater_than", "2"), {"op": "filter_rows", "column": column, "operator": "greater_than", "value": "2"})
    if type_name == "date":
        cases["date_filter"] = (
            _filter(column, "date_on_or_after", "2026-02-01"),
            {"op": "filter_rows", "column": column, "operator": "date_on_or_after", "value": "2026-02-01"},
        )
    return cases


def _later_params() -> list[tuple[str, str]]:
    return [(type_name, label) for type_name in FIVE for label in _later_cases(type_name, "v")]


@pytest.mark.parametrize("type_name,label", _later_params())
def test_a_later_step_over_the_converted_column_equals_the_engine_with_the_unconvertible_cells_as_null(
    tmp_path: Path, type_name: str, label: str
) -> None:
    values = _values(type_name)
    controller, sid = _make(tmp_path, "v", values)
    try:
        run_step, step = _later_cases(type_name, "v")[label]
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        steps = [_step("v", type_name), step]
        if label in ("is_null", "is_not_null", "is_blank", "is_not_blank", "number_filter"):
            # UX22.A3 OI-474: the engine reports an error for these filters on error cells, so the store refuses
            with pytest.raises(Exception, match="Cannot evaluate row"):
                _engine(_headers("v"), _rows(values), steps)
            before = copy.deepcopy(record(controller))
            run_step(controller, sid)
            assert "could not be converted" in controller.statusMessage, controller.statusMessage
            assert record(controller) == before
            return
        if label.startswith("sort_") or label == "dedupe":
            # UX25.A2 OI-616: Power BI gives errors here, so the store refuses in words (plan 36.4)
            before = copy.deepcopy(record(controller))
            run_step(controller, sid)
            assert "it holds cells that could not be converted" in controller.statusMessage, controller.statusMessage
            assert record(controller) == before
            return
        assert run_step(controller, sid) is True, controller.statusMessage
        cells = _blanked(type_name, values)
        expected = _nulled(_engine(_headers("v"), _rows(cells), steps))
        assert _store(controller) == expected
        assert record(controller)["derived"]["steps"] == steps
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (g) what is still refused is refused by name, nothing written


def test_a_source_cell_that_already_holds_the_error_text_is_refused_as_converted_already(tmp_path: Path) -> None:
    text = "Error: Cannot convert value 'x' in row 2 of column 'v' to whole_number."
    controller, sid = _make(tmp_path, "v", ["5", text, "abc", ""])
    try:
        _refused_in_the_job(controller, sid, "v", "whole_number", pq_plan.CONVERT_AGAIN_TEXT)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("cell", [
    "2026-01-05T10:00:00+02:00",  # an aware datetime
    "2026-01-05 10:00:00.1234567",  # a 7-digit fraction (up to 6 convert since UX29.B3 OI-764)
])
def test_an_unusual_datetime_form_takes_the_engines_cell_beside_an_unconvertible_cell(tmp_path: Path, cell: str) -> None:
    cells = ["2026-01-05 10:00:00", cell, "abc", ""]  # UX31 OI-755 / OI-784: a refusal before
    controller, sid = _make(tmp_path, "v", cells)
    try:
        assert convert(controller, sid, "v", "datetime") is True, controller.statusMessage
        expected = [cell_to_text(_convert_value(c, "datetime", 1, "v")) for c in cells[:2]] + [None, None]
        assert [row[1] for row in _store(controller)] == expected
    finally:
        controller._close_project_store()


def test_a_table_over_the_run_cap_is_refused_by_name_even_with_unconvertible_cells(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller, sid = _make(tmp_path, "v", ["abc", "1.000,50", "2026-13-45", "x1", "x2", "3"])
    try:
        monkeypatch.setattr(pq_facts, "CONVERT_RUN_CAP", 2)
        _refused_in_the_job(controller, sid, "v", "whole_number", pq_plan.CONVERT_RUN_CAP_TEXT)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (h) cancel during the convert leaves nothing


@pytest.mark.parametrize("type_name", FIVE)
def test_cancel_during_the_facts_count_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, type_name: str) -> None:
    controller, sid = _make(tmp_path, "v", _values(type_name))
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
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
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ (i) measures over the converted column equal the small table


def _measures_for(type_name: str) -> list[tuple[str, str]]:
    # COUNT on a boolean column is refused by name on a large table (checked in the next test), so it is not listed.
    measures = [("Counta", "COUNTA(sales[v])"), ("Blanks", "COUNTBLANK(sales[v])")]
    if type_name != "boolean":
        measures.insert(0, ("Count", "COUNT(sales[v])"))
    if type_name == "whole_number":
        measures.append(("Total", "SUM(sales[v])"))
    return measures


def test_count_on_a_converted_boolean_store_column_is_refused_by_name(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path, "v", _values("boolean"))
    try:
        assert convert(controller, sid, "v", "boolean") is True, controller.statusMessage
        assert controller.create_measure("Count", "COUNT(sales[v])") is False
        assert controller.statusMessage == (
            "Could not create measure: Count cannot be computed on a large table yet: "
            "COUNT does not work on a boolean column."
        ), controller.statusMessage
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", ["whole_number", "decimal_number", "boolean"])
def test_measures_over_the_converted_store_column_equal_the_small_table_twin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, type_name: str
) -> None:
    headers = _headers("v")
    rows = _rows(_values(type_name))
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    store_dir = tmp_path / "store"
    store_dir.mkdir()
    controller, sid = make_controller(store_dir, headers, rows)
    try:
        assert convert(controller, sid, "v", type_name) is True, controller.statusMessage
        for name, expression in _measures_for(type_name):
            assert controller.create_measure(name, expression) is True, controller.statusMessage
        store_values = dict(controller._measure_values)
    finally:
        controller._close_project_store()

    small_dir = tmp_path / "small"
    small_dir.mkdir()
    path = write_csv(small_dir / "sales.csv", headers, rows)
    small = StudioController()
    monkeypatch.setattr(small, "_effective_app_data_dir", lambda: str(appdata))
    try:
        assert small._commit_import(path, parse_file(path)) is True, small.statusMessage
        assert small.setColumnType("v", type_name) is True, small.statusMessage
        for name, expression in _measures_for(type_name):
            assert small.create_measure(name, expression) is True, small.statusMessage
        small_values = dict(small._measure_values)
    finally:
        small._close_project_store()
    assert set(store_values) == {name for name, _ in _measures_for(type_name)}
    assert store_values == small_values


def _clause(type_name: str) -> str:
    """P2: the regional hint of the success note and the all-fail refusal (not for True/False)."""
    if type_name in ("whole_number", "decimal_number", "date", "datetime"):
        form = "25/01/2026" if type_name.startswith("date") else "1.000,50"  # OI-446
        return f" (forms that depend on a regional setting, such as {form}, are not converted yet)"
    return ""
