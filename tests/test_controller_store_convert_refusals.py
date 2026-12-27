"""E2b-2b-2: what the convert to date, datetime, whole number, decimal number and true/false refuses by name.

Every refusal leaves no new table, no log entry and no type change. A refusal is allowed only where the engine itself
succeeds (its answer is then the reference) or where the engine raises and the exception is written down: the
engine's own answer is measured in every test, never assumed.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.store import pq_facts, pq_plan
from tests.store_convert_step_support import table_rows
from tests.store_convert_types_support import (
    DEDUPE_TEXT,
    FIXTURES,
    assert_unchanged,
    convert,
    count_ctas,
    engine_text,
    engine_text_rows,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    run,
    snapshot,
    store_cells,
    types_everywhere,
    wait_for_job,
)

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
FAILED = ""  # the job refuses with the sentence itself; the status line shows it as the other named refusals do
UNUSUAL = "The column holds values in a form the store cannot convert exactly yet."
CAP = "The column holds too many values in unusual forms for the store to check yet."


def _step(column: str, type_name: str) -> dict[str, str]:
    return {"op": "convert_type", "column": column, "type": type_name}


# ------------------------------------------------------------------ the clean-only gate

HEADERS_G = ["id", "blank", "junk", "aware", "frac", "many", "clean"]
ROWS_G: list[list[Any]] = [
    ["r1", "1", "5", "2026-01-05 10:00:00", "5", "a", "2026-01-05"],
    ["r2", "", "6", "2026-01-06T10:00:00+02:00", "6.1234", "b", "2026-01-06"],
    ["r3", "3", "x7", "2026-01-07 10:00:00", "7", "c", "2026-01-07"],
    ["r4", "4", "8", "2026-01-08 10:00:00", "8", "d", "2026-01-08"],
    ["r5", "5", "9", "2026-01-09 10:00:00", "9", "e", "2026-01-09"],
]


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    return make_controller(tmp_path, HEADERS_G, ROWS_G)


def _with_cell(rows: list[list[Any]], column: str, row: int, value: str) -> list[list[Any]]:
    """P1: a copy of ``rows`` with one cell changed, so a column that held only unconvertible cells holds one convertible
    cell too (a column where nothing converts is refused by the job since P1)."""
    changed = [list(r) for r in rows]
    changed[row][HEADERS_G.index(column)] = value
    return changed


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


@pytest.mark.parametrize("type_name", ["whole_number", "decimal_number"])
def test_a_column_with_a_blank_cell_converts_to_null_and_equals_the_engine(tmp_path: Path, type_name: str) -> None:
    # Slice G1b: the gate no longer refuses a blank cell; it becomes a real SQL NULL (checked against the engine).
    controller, sid = _make(tmp_path)
    try:
        kind, _rows = engine_text(ROWS_G, [_step("blank", type_name)], HEADERS_G)
        assert kind == "ok"
        assert controller.convertStoreColumnType(sid, "blank", type_name) is True
        wait_for_job(controller)
        assert store_cells(controller) == engine_text_rows(ROWS_G, [_step("blank", type_name)], HEADERS_G)
        assert [row[1] is None for row in table_rows(controller)] == [False, True, False, False, False]
        assert record(controller)["derived"]["steps"] == [_step("blank", type_name)]
    finally:
        controller._close_project_store()


HEADERS_N = ["id", "nul"]
ROWS_N: list[list[Any]] = [["r1", "null"], ["r2", " Null "], ["r3", ""], ["r4", "nUlL"]]


@pytest.mark.parametrize("type_name", ["whole_number", "decimal_number", "date", "datetime", "boolean"])
def test_a_column_of_null_text_cells_converts_to_nulls_and_equals_the_engine(
    tmp_path: Path, type_name: str
) -> None:
    # Slice G1b: every null-class text cell converts to a real SQL NULL (checked against the engine).
    controller, sid = make_controller(tmp_path, HEADERS_N, ROWS_N)
    try:
        kind, rows = engine_text(ROWS_N, [_step("nul", type_name)], HEADERS_N)
        assert kind == "ok"
        assert [row[1] for row in rows] == ["", "", "", ""]
        assert controller.convertStoreColumnType(sid, "nul", type_name) is True
        wait_for_job(controller)
        assert store_cells(controller) == engine_text_rows(ROWS_N, [_step("nul", type_name)], HEADERS_N)
        assert [row[1] is None for row in table_rows(controller)] == [True, True, True, True]
    finally:
        controller._close_project_store()


def _engine_column_with_nulls(type_name: str, column: str) -> list[str | None]:
    """The engine's converted column of ROWS_G, its error cells as None (plan 13.11: the store writes NULL)."""
    kind, rows = engine_text(ROWS_G, [_step(column, type_name)], HEADERS_G)
    assert kind == "ok"
    index = HEADERS_G.index(column)
    return [None if row[index].startswith("Error: ") else row[index] for row in rows]


def _store_column_with_nulls(controller: StudioController, column: str) -> list[str | None]:
    index = HEADERS_G.index(column)
    return [None if row[index] is None else str(row[index]) for row in table_rows(controller)]


@pytest.mark.parametrize("type_name", ["whole_number", "decimal_number", "date", "datetime", "boolean"])
def test_a_column_with_one_unconvertible_cell_converts_it_to_null_with_the_status_suffix(
    tmp_path: Path, type_name: str
) -> None:
    # P1: the junk column holds one convertible cell for date, datetime and boolean (it held none: a refusal now)
    safe_cell = {"date": "2026-01-05", "datetime": "2026-01-05 10:00:00", "boolean": "true"}.get(type_name)
    rows = _with_cell(ROWS_G, "junk", 0, safe_cell) if safe_cell else ROWS_G
    controller, sid = make_controller(tmp_path, HEADERS_G, rows)
    try:
        assert controller._active_store_candidate.model_types["junk"] == "text"
        assert convert(controller, sid, "junk", type_name) is True, controller.statusMessage
        lost = 1 if type_name in ("whole_number", "decimal_number") else 4
        assert controller.statusMessage == (
            f"Changed the type of 'junk' to {pq_plan.convert_type_label(type_name)}; "
            f"{lost} of 5 values could not be converted "
            f"and are now empty{_clause(type_name)}; 5 rows left."
        )
        kind, out = engine_text(rows, [_step("junk", type_name)], HEADERS_G)
        assert kind == "ok"
        engine_nulls = [None if row[HEADERS_G.index("junk")].startswith("Error: ") else row[HEADERS_G.index("junk")] for row in out]
        assert _store_column_with_nulls(controller, "junk") == engine_nulls
        assert _store_column_with_nulls(controller, "junk")[2] is None
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", ["date", "datetime"])
def test_an_aware_datetime_is_refused_by_the_plans_unusual_form_text_and_the_engine_succeeds(
    tmp_path: Path, type_name: str
) -> None:
    # P1: for date the last row holds a date (the column is not all-unconvertible any more); datetime is unchanged
    rows = _with_cell(ROWS_G, "aware", 4, "2026-01-06") if type_name == "date" else ROWS_G
    controller, sid = make_controller(tmp_path, HEADERS_G, rows)
    try:
        kind, out = engine_text(rows, [_step("aware", type_name)], HEADERS_G)
        assert kind == "ok", "the engine succeeds on this column, so a named refusal is allowed"
        if type_name == "date":
            # the engine fails every time-part cell; the store cannot read an aware cell as a date/time: refused in words
            assert all(row[3].startswith("Error: Cannot convert value") for row in out[:4])
            assert out[4][3] == "2026-01-06"
            _refused_in_the_job(controller, sid, "aware", type_name, FAILED + UNUSUAL)
            return
        assert not any(row[3].startswith("Error: ") for row in out)
        _refused_in_the_job(controller, sid, "aware", type_name, FAILED + UNUSUAL)
    finally:
        controller._close_project_store()


def test_a_fraction_of_four_digits_in_a_decimal_column_is_rounded_to_a_whole_number(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        kind, rows = engine_text(ROWS_G, [_step("frac", "whole_number")], HEADERS_G)
        assert kind == "ok" and rows[1][4] == "6", "the engine rounds 6.1234 to 6"
        # UX25.A2 OI-611: decimal number to Whole number rounds on a large table too
        assert convert(controller, sid, "frac", "whole_number") is True, controller.statusMessage
        assert store_cells(controller) == engine_text_rows(ROWS_G, [_step("frac", "whole_number")], HEADERS_G)
    finally:
        controller._close_project_store()


def test_a_table_over_the_facts_cap_is_refused_by_the_plans_cap_text_and_a_clean_column_still_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller, sid = _make(tmp_path)
    try:
        monkeypatch.setattr(pq_facts, "CONVERT_RUN_CAP", 2)
        kind, _ = engine_text(ROWS_G, [_step("many", "whole_number")], HEADERS_G)
        assert kind == "ok"
        _refused_in_the_job(controller, sid, "many", "whole_number", FAILED + CAP)
        assert convert(controller, sid, "clean", "date") is True, controller.statusMessage
        assert store_cells(controller) == engine_text_rows(ROWS_G, [_step("clean", "date")], HEADERS_G)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("refused_column,type_name", [
    ("aware", "datetime"),
])
def test_after_a_refusal_a_retry_of_a_clean_column_works_and_leaves_no_trace_of_the_refusal(
    tmp_path: Path, refused_column: str, type_name: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller.convertStoreColumnType(sid, refused_column, type_name) is True
        wait_for_job(controller)
        assert convert(controller, sid, "clean", "date") is True, controller.statusMessage
        assert record(controller)["derived"]["steps"] == [_step("clean", "date")]
        assert store_cells(controller) == engine_text_rows(ROWS_G, [_step("clean", "date")], HEADERS_G)
        for types in types_everywhere(controller):
            assert types["clean"] == "date" and types[refused_column] == controller._active_store_candidate.model_types[refused_column]
    finally:
        controller._close_project_store()


def test_a_refused_convert_builds_no_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        built = count_ctas(monkeypatch)
        for column, type_name in (("aware", "datetime"),):
            assert controller.convertStoreColumnType(sid, column, type_name) is True
            wait_for_job(controller)
        assert built == [], "a table was built for a refused convert"
        assert convert(controller, sid, "clean", "date") is True
        assert len(built) == 1
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the plan alone refuses the odd columns (no gate after it)


def _facts(**changes: Any) -> pq_facts.ConvertFacts:
    values: dict[str, Any] = dict(
        table="t", column="c", target="date", non_empty=5, empty=0, safe_ok=5, already_error=0, unusual=0, fails=0,
        inexact=0, capped=False,
    )
    values.update(changes)
    return pq_facts.ConvertFacts(**values)


CONVERT_STEP = {"op": "convert_type", "column": "c", "type": "date"}


@pytest.mark.parametrize("change", [{}, {"empty": 3}, {"non_empty": 6, "fails": 1}, {"non_empty": 7, "fails": 2}],
                         ids=["clean", "blanks", "failing_cell", "failing_cells_beside_clean_ones"])
def test_the_plan_lets_clean_blank_and_null_becoming_cells_through(change: dict[str, Any]) -> None:
    # Option B (plan 13.11): blank, null and unconvertible cells become NULL, so the plan writes SQL for them.
    plan = pq_plan.plan_step("t", ["id", "c"], CONVERT_STEP, facts=_facts(**change))
    assert isinstance(plan, pq_plan.PlanSql), plan


@pytest.mark.parametrize("change,text", [
    ({"already_error": 1}, pq_plan.CONVERT_AGAIN_TEXT),
    ({"capped": True}, pq_plan.CONVERT_RUN_CAP_TEXT),
    ({"non_empty": 6, "unusual": 1}, pq_plan.CONVERT_UNUSUAL_TEXT),
    ({"non_empty": 7, "unusual": 1, "fails": 1}, pq_plan.CONVERT_UNUSUAL_TEXT),
], ids=["already_error", "capped", "unusual", "unusual_cell_beside_a_failing_one"])
def test_the_plan_alone_refuses_every_odd_column_so_no_gate_is_needed(change: dict[str, Any], text: str) -> None:
    # The controller's gate after the plan was removed (dead: the plan refuses these three first). The plan alone
    # gives the refusal; the controller tests above prove that nothing is written.
    plan = pq_plan.plan_step("t", ["id", "c"], CONVERT_STEP, facts=_facts(**change))
    assert isinstance(plan, pq_plan.PlanRefusal) and plan.reason == text, plan


# ------------------------------------------------------------------ remove duplicates after a convert

HEADERS_D = ["k_date", "k_dt", "k_whole", "k_dec", "k_bool", "tag"]
ROWS_D: list[list[Any]] = [
    ["2026-01-05", "2026-01-05", "5", "1.5", "true", "a"],
    ["2026-01-05", "2026-01-05T00:00:00", " 5", "1.50", "TRUE", "a"],
    ["2026-01-05", "2026-01-05 00:00:00", "+5", "01.5", " True", "a"],
    ["2026-01-06", "2026-01-06", "6", "0", "false", "a"],
    ["2026-01-06", "2026-01-06 00:00:00", "-0", "-0", "False", "a"],
    ["2026-01-07", "2026-01-07", "0", "0.0", "FALSE", "a"],
]
COLUMN_D = {"date": "k_date", "datetime": "k_dt", "whole_number": "k_whole", "decimal_number": "k_dec",
            "boolean": "k_bool"}


def _make_d(tmp_path: Path) -> tuple[StudioController, str]:
    return make_controller(tmp_path, HEADERS_D, ROWS_D)


@pytest.mark.parametrize("type_name", ["date", "datetime", "whole_number", "boolean"])
def test_remove_duplicates_after_a_convert_equals_the_engine_for_the_four_exact_types(
    tmp_path: Path, type_name: str
) -> None:
    column = COLUMN_D[type_name]
    for label, columns in (("key", [column]), ("key_and_tag", [column, "tag"]), ("no_list", None)):
        folder = tmp_path / label
        folder.mkdir()
        controller, sid = _make_d(folder)
        try:
            assert convert(controller, sid, column, type_name) is True, controller.statusMessage
            later: dict[str, Any] = {"op": "remove_duplicates"}
            if columns is not None:
                later["columns"] = columns
            if columns is None:
                # the no-list form keys on every column: make the other columns equal so the converted one decides
                for other in HEADERS_D:
                    if other not in (column, "tag"):
                        assert run(controller, "removeStoreColumn", sid, other) is True, controller.statusMessage
                steps = [_step(column, type_name)] + [
                    {"op": "remove_column", "column": o} for o in HEADERS_D if o not in (column, "tag")
                ] + [later]
            else:
                steps = [_step(column, type_name), later]
            assert run(controller, "removeStoreDuplicates", sid, columns), controller.statusMessage
            kind, expected = engine_text(ROWS_D, steps, HEADERS_D)
            assert kind == "ok", expected
            assert store_cells(controller) == expected, f"{type_name} {label}"
            assert len(expected) < len(ROWS_D), "the convert must make duplicates for the test to mean anything"
        finally:
            controller._close_project_store()


@pytest.mark.parametrize("columns", [["k_dec"], ["k_dec", "tag"], ["tag", "k_dec"], ["  k_dec "], None, []],
                         ids=["key", "key_tag", "tag_key", "stripped_name", "no_list", "empty_list"])
def test_remove_duplicates_on_a_converted_decimal_key_is_refused_and_the_engine_succeeds(
    tmp_path: Path, columns: Any
) -> None:
    controller, sid = _make_d(tmp_path)
    try:
        assert convert(controller, sid, "k_dec", "decimal_number") is True, controller.statusMessage
        before = snapshot(controller)
        later: dict[str, Any] = {"op": "remove_duplicates"}
        if columns:
            later["columns"] = columns
        kind, expected = engine_text(ROWS_D, [_step("k_dec", "decimal_number"), later], HEADERS_D)
        assert kind == "ok", "the engine succeeds, so the named refusal is allowed"
        if columns:  # the engine's rows collapse 1.5, 1.50 and 01.5 (one value), so a text key would differ
            assert len(expected) < len({row[3] for row in store_cells(controller)})
        assert controller.removeStoreDuplicates(sid, columns) is False
        assert controller.statusMessage == DEDUPE_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_remove_duplicates_without_the_decimal_column_in_the_key_is_allowed_and_equals_the_engine(tmp_path: Path) -> None:
    controller, sid = _make_d(tmp_path)
    try:
        assert convert(controller, sid, "k_dec", "decimal_number") is True
        later = {"op": "remove_duplicates", "columns": ["k_bool", "tag"]}
        assert controller.removeStoreDuplicates(sid, ["k_bool", "tag"]) is True, controller.statusMessage
        wait_for_job(controller)
        # OI-608: the true/false key is the value ("TRUE" and " True " are one); plain Python, first row per key kept
        converted = engine_text_rows(ROWS_D, [_step("k_dec", "decimal_number")], HEADERS_D)
        key_bool, key_tag = HEADERS_D.index("k_bool"), HEADERS_D.index("tag")
        first: dict[tuple[str, str], list[str]] = {}
        for row in converted:
            first.setdefault((row[key_bool].strip().lower(), row[key_tag]), row)
        assert len(first) < len(converted)
        assert store_cells(controller) == list(first.values())
    finally:
        controller._close_project_store()


def test_a_renamed_or_duplicated_decimal_column_keeps_the_dedupe_refusal(tmp_path: Path) -> None:
    controller, sid = _make_d(tmp_path)
    try:
        assert convert(controller, sid, "k_dec", "decimal_number") is True
        assert run(controller, "duplicateStoreColumn", sid, "k_dec", "copy") is True
        assert run(controller, "renameStoreColumn", sid, "k_dec", "moved") is True
        before = snapshot(controller)
        for columns in (["moved"], ["copy"], ["tag", "copy"]):
            assert controller.removeStoreDuplicates(sid, columns) is False
            assert controller.statusMessage == DEDUPE_TEXT
        assert controller.removeStoreDuplicates(sid, None) is False
        assert controller.statusMessage == DEDUPE_TEXT
        assert_unchanged(controller, before)
        assert run(controller, "removeStoreColumn", sid, "moved") is True
        assert run(controller, "removeStoreColumn", sid, "copy") is True
        assert run(controller, "removeStoreDuplicates", sid, None) is True, controller.statusMessage
    finally:
        controller._close_project_store()


def test_a_decimal_column_that_was_never_converted_dedupes_by_value(tmp_path: Path) -> None:
    controller, sid = _make_d(tmp_path)
    try:
        assert run(controller, "removeStoreDuplicates", sid, ["k_dec"]) is True, controller.statusMessage
        assert len(store_cells(controller)) == len({Decimal(r[3].strip()) for r in ROWS_D}) == 2
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the type spellings that stay refused


@pytest.mark.parametrize("type_name", ["number", "time", "any"])
def test_the_types_the_store_still_cannot_convert_to_stay_refused_by_name(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        assert controller.convertStoreColumnType(sid, "clean", type_name) is False
        assert controller.statusMessage == pq_plan.convert_type_refusal_text(
            {"number": "decimal_number"}.get(type_name, type_name))
        assert_unchanged(controller, before)
        assert engine_text(ROWS_G, [_step("clean", type_name)], HEADERS_G)[0] == "ok"
    finally:
        controller._close_project_store()


def test_a_text_column_asked_to_become_text_is_refused_but_a_text_column_may_become_a_date(tmp_path: Path) -> None:
    # P1: the first id is a date, so the column is not all-unconvertible (four of the five ids are not dates)
    controller, sid = make_controller(tmp_path, HEADERS_G, _with_cell(ROWS_G, "id", 0, "2026-01-05"))
    try:
        assert controller._active_store_candidate.model_types["id"] == "text"
        before = snapshot(controller)
        assert controller.convertStoreColumnType(sid, "id", "text") is False
        assert controller.statusMessage == "Column 'id' is already text."
        assert_unchanged(controller, before)
        # for the five types the "already text" test must not fire: the column goes to the job, whose facts refuse it
        rows = len(table_rows(controller))
        assert controller.convertStoreColumnType(sid, "id", "date") is True
        wait_for_job(controller)
        assert controller.statusMessage == (
            f"Changed the type of 'id' to Date; {rows - 1} of {rows} values could not be converted and are now empty "
            f"(forms that depend on a regional setting, such as 25/01/2026, are not converted yet); {rows} rows left."
        ), controller.statusMessage
    finally:
        controller._close_project_store()


def _clause(type_name: str) -> str:
    """P2: the regional hint of the success note and the all-fail refusal (not for True/False)."""
    if type_name in ("whole_number", "decimal_number", "date", "datetime"):
        form = "25/01/2026" if type_name.startswith("date") else "1.000,50"  # OI-446
        return f" (forms that depend on a regional setting, such as {form}, are not converted yet)"
    return ""
