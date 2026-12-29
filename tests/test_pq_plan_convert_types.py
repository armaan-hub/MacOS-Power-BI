"""Tests of convert_type to date, datetime, whole_number, decimal_number and boolean in the store plan (slice E2b-2a).

Every plan is built the way the controller will: the pre-check without facts, the facts queries on the stored table,
the plan again with the facts, then CREATE TABLE AS SELECT. The rows are compared with the engine's own answer.
"""

from __future__ import annotations

import copy
import dataclasses
from typing import Any

import pytest

from analytics_studio import transformations
from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import PowerQueryCellError, cell_to_text
from analytics_studio.store import DuckStore, pq_facts, pq_plan
from analytics_studio.transformations import apply_transformations
from tools.pq_plan_diff import CONVERT_DIFF_EXCLUDED_TYPES, read_convert_facts, read_date_facts, read_numeric_facts

TYPES = [t for t in pq_plan.CONVERT_PLANNED_TYPES if t not in CONVERT_DIFF_EXCLUDED_TYPES]


def convert(column: Any = "v", type_name: Any = "date") -> dict[str, Any]:
    return {"op": "convert_type", "column": column, "type": type_name}


def make_store(tmp_path, cells: list[Any], column: str = "v", other: list[Any] | None = None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), (column, "text")])
    if cells:
        store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    return store, ["id", column]


def plan(store: DuckStore, table: str, headers: list[str], step: dict[str, Any], run_cap: int | None = None):
    first = pq_plan.plan_step(table, headers, copy.deepcopy(step))
    if isinstance(first, pq_plan.PlanNeedsFacts):
        reader = {"convert_column": read_convert_facts, "date_column": read_date_facts}.get(first.kind, read_numeric_facts)
        facts = reader(store, first, run_cap)
        return pq_plan.plan_step(table, headers, copy.deepcopy(step), facts=facts)
    return first


def run(store: DuckStore, headers: list[str], step: dict[str, Any], cells_table: str = "t", out: str = "o"):
    """The cells of the converted column (a list of text) after the plan, or the refusal."""
    res = plan(store, cells_table, headers, step)
    if isinstance(res, pq_plan.PlanRefusal):
        return res
    store.create_table_as_select(out, res.select_sql, expected_headers=res.out_headers)
    column = step["column"]
    q = pq_plan.quote_identifier
    rows = store.execute(f'SELECT {q(column)} FROM {q(out)} ORDER BY "__rn"')
    store.drop_table(out)
    return [r[0] for r in rows]


def engine_cells(headers: list[str], cells: list[Any], step: dict[str, Any], other: str = "id") -> list[str | None]:
    """The engine's cells as text; a null cell of the engine (slice F2-2) is None, the store's real NULL. An engine
    error cell is None too (plan 13.11, option B: the store writes NULL for it)."""
    rows = [{"id": f"r{i}", headers[1]: c if c is not None else ""} for i, c in enumerate(cells)]
    res = apply_transformations(ImportCandidate("csv", list(headers), rows, {}, []), [copy.deepcopy(step)])
    return [
        None if r[step["column"]] is None or isinstance(r[step["column"]], PowerQueryCellError)
        else cell_to_text(r[step["column"]]) for r in res.rows
    ]


# --- the pre-check and the order of the rules ------------------------------------------------------------------------

@pytest.mark.parametrize("type_name", TYPES)
def test_without_facts_the_plan_asks_for_convert_facts_of_the_column_and_the_target(type_name):
    res = pq_plan.plan_step("t", ["id", "v"], convert("v", type_name))
    assert isinstance(res, pq_plan.PlanNeedsFacts) and isinstance(res, pq_plan.PlanRefusal)
    assert (res.kind, res.table, res.column, res.target) == ("convert_column", "t", "v", type_name)
    assert res.expected_error is None


@pytest.mark.parametrize("type_name", ["number", "time", "any"])
def test_time_any_and_number_stay_named_refusals_without_asking_for_facts(type_name):
    res = pq_plan.plan_step("t", ["id", "v"], convert("v", type_name))
    target = transformations.canonical_column_type(type_name)
    assert type(res) is pq_plan.PlanRefusal and res.expected_error is None
    assert res.reason == pq_plan.convert_type_refusal_text(target)
    assert res.reason == f"Convert to {pq_plan.convert_type_label(target)} is not available for large tables yet."


def test_text_is_still_a_plain_row_select_and_needs_no_facts():
    res = pq_plan.plan_step("t", ["id", "v"], convert("v", "text"))
    assert isinstance(res, pq_plan.PlanSql)
    assert res.select_sql == 'SELECT "id", "v", "__rn" FROM "t" ORDER BY "__rn"'


@pytest.mark.parametrize("step", [
    convert("v", "Date"), convert("v", "DATE"), convert("v", " date"), convert("v", "integer"), convert("v", ""),
    convert("v", None), convert(5, "date"), {"op": "convert_type", "column": "v"},
    {"op": "convert_type", "type": "date"}, {"op": "convert_type", "column": "v", "type": "date", "extra": 1},
])
def test_a_step_the_engine_refuses_gives_the_engines_own_text(step):
    with pytest.raises(transformations.TransformationError) as exc:
        transformations.validate_steps([copy.deepcopy(step)])
    res = pq_plan.plan_step("t", ["id", "v"], step)
    assert type(res) is pq_plan.PlanRefusal and res.expected_error == str(exc.value) == res.reason


def test_the_engines_step_validation_comes_before_the_column_and_the_header_checks():
    res = pq_plan.plan_step("t", ["id", "__bad"], convert("nope", "Date"))
    assert res.expected_error == "Transformation step 1 has an unsupported column type."


def test_the_column_limit_comes_before_the_column_check():
    headers = [f"c{i}" for i in range(513)]
    res = pq_plan.plan_step("t", headers, convert("missing", "date"))
    assert res.expected_error == f"The table exceeds the {pq_plan.MAX_COLUMNS}-column import limit."


@pytest.mark.parametrize("type_name", TYPES)
def test_a_missing_column_is_the_engines_text_before_any_facts_are_asked_for(type_name):
    res = pq_plan.plan_step("t", ["id", "v"], convert("w", type_name))
    assert type(res) is pq_plan.PlanRefusal
    assert res.reason == res.expected_error == "Column 'w' does not exist."


@pytest.mark.parametrize("header", ["__x", "a\x01b", "   "])
def test_a_header_the_store_cannot_hold_is_refused_by_name_before_the_type_decision(header):
    for type_name in TYPES + ["time"]:
        res = pq_plan.plan_step("t", ["id", header], convert("id", type_name))
        assert type(res) is pq_plan.PlanRefusal and res.expected_error is None


def test_the_plan_is_pure_and_changes_neither_the_step_nor_the_facts():
    step = convert("v", "date")
    facts = pq_facts.ConvertFacts("t", "v", "date", 3, 1, 2, 0, 0, 1, 0, False)
    before_step, before_facts = copy.deepcopy(step), dataclasses.replace(facts)
    a = pq_plan.plan_step("t", ["id", "v"], step, facts=facts)
    b = pq_plan.plan_step("t", ["id", "v"], step, facts=facts)
    assert a == b and step == before_step and facts == before_facts
    assert isinstance(a, pq_plan.PlanSql) and a.facts is facts


def test_facts_are_ignored_for_text_and_for_the_types_that_stay_refused():
    facts = pq_facts.ConvertFacts("t", "v", "date", 1, 0, 1, 0, 0, 0, 0, False)
    assert isinstance(pq_plan.plan_step("t", ["id", "v"], convert("v", "text"), facts=facts), pq_plan.PlanSql)
    assert type(pq_plan.plan_step("t", ["id", "v"], convert("v", "time"), facts=facts)) is pq_plan.PlanRefusal


# --- exact cell text for every safe form ------------------------------------------------------------------------------

SAFE_TEXT = {
    "date": [
        ("2026-01-05", "2026-01-05"),
        (" 2026-01-05 ", "2026-01-05"), ("0001-01-01", "0001-01-01"), ("9999-12-31", "9999-12-31"),
        ("2024-02-29", "2024-02-29"), ("0099-12-31", "0099-12-31"),
    ],
    "datetime": [
        ("2026-01-05", "2026-01-05T00:00:00"), ("2026-01-05 10:00", "2026-01-05T10:00:00"),
        ("2026-01-05T10:00:00", "2026-01-05T10:00:00"), ("2026-01-05 10:00:00.500", "2026-01-05T10:00:00.500000"),
        ("2026-01-05T10:00:00.000", "2026-01-05T10:00:00"), ("2026-01-05 10:00:00.000000", "2026-01-05T10:00:00"),
        ("2026-01-05 10:00:00.000001", "2026-01-05T10:00:00.000001"),
        ("0001-01-01 00:00:00.123456", "0001-01-01T00:00:00.123456"), ("0099-12-31", "0099-12-31T00:00:00"),
        ("9999-12-31T23:59:59.999999", "9999-12-31T23:59:59.999999"), (" 2026-01-05 10:00 ", "2026-01-05T10:00:00"),
    ],
    "whole_number": [
        ("5", "5"), ("-3", "-3"), ("+4", "4"), ("007", "7"), ("0", "0"), ("-0", "0"), ("+0", "0"), (" 12 ", "12"),
        ("999999999999999999", "999999999999999999"), ("-999999999999999999", "-999999999999999999"),
        ("000000000000000001", "1"), ("0000", "0"),
    ],
    "decimal_number": [
        ("1.5", "1.5"), ("1.50", "1.50"), ("2", "2"), ("2.0", "2.0"), ("0.10", "0.10"), ("0.1", "0.1"),
        ("-0", "-0"), ("0", "0"), ("0.00", "0"), ("-0.0", "-0"), ("000", "0"), ("-000", "-0"), ("007", "7"),
        ("+5", "5"), ("-007.50", "-7.50"), ("0.000001", "0.000001"), ("00.5", "0.5"), ("1.0000001", "1.0000001"),
        ("+0.000", "0"), (" 3.14 ", "3.14"), ("100", "100"), ("-100.00", "-100.00"),
        ("123456789012345678901234567890", "123456789012345678901234567890"),
        ("0.123456789012345678901234567890", "0.123456789012345678901234567890"),
        ("0.0000000000000000000000000000", "0"),
    ],
    "boolean": [
        ("true", "TRUE"), ("TRUE", "TRUE"), ("True", "TRUE"), ("false", "FALSE"), ("FALSE", "FALSE"),
        ("fAlSe", "FALSE"), (" true ", "TRUE"), ("tRuE", "TRUE"),
    ],
}


@pytest.mark.parametrize("type_name", TYPES)
def test_every_safe_form_converts_to_the_exact_text_of_the_engine(tmp_path, type_name):
    pairs = SAFE_TEXT[type_name]
    cells = [c for c, _ in pairs]
    store, headers = make_store(tmp_path, cells)
    got = run(store, headers, convert("v", type_name))
    assert got == [expected for _, expected in pairs]
    assert got == engine_cells(headers, cells, convert("v", type_name))


@pytest.mark.parametrize("type_name,cell", [
    ("date", "2026-01-05T23:00:00-05:00"), ("date", "2026-01-05T10:00:00Z"),
    ("datetime", "2026-01-05T10:00:00+04:00"),
])
def test_an_aware_datetime_is_an_unusual_form_so_no_zone_shift_can_happen(tmp_path, type_name, cell):
    store, headers = make_store(tmp_path, ["2026-01-05", cell])
    res = run(store, headers, convert("v", type_name))
    if type_name == "date":
        # Slice F2-2: the engine fails a DATE convert of text with a time part, so the cell is the engine's error cell.
        assert res == engine_cells(headers, ["2026-01-05", cell], convert("v", "date"))
        assert res[1] is None
        return
    assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.CONVERT_UNUSUAL_TEXT
    assert res.expected_error is None


def test_decimal_zero_forms_keep_the_sign_and_all_zero_values_collapse(tmp_path):
    cells = ["0.00", "-0.0", "000", "-000", "+0", "0", "-0", "0.0000000000000000000000000000", "-0.000000"]
    store, headers = make_store(tmp_path, cells)
    got = run(store, headers, convert("v", "decimal_number"))
    assert got == ["0", "-0", "0", "-0", "0", "0", "-0", "0", "-0"]
    assert got == engine_cells(headers, cells, convert("v", "decimal_number"))


def test_decimal_values_the_engine_writes_in_scientific_form_take_the_engines_text(tmp_path):
    for cell in ("0.0000001", "-0.00000012", "00.0000001", "0.000000999999"):  # UX29.B1 OI-714
        assert "E" in engine_cells(["id", "v"], [cell], convert("v", "decimal_number"))[0]
        store, headers = make_store(tmp_path / cell, ["1", cell])
        res = run(store, headers, convert("v", "decimal_number"))
        assert res == engine_cells(headers, ["1", cell], convert("v", "decimal_number"))
    # just above the limit the engine's text is plain: converted exactly
    store, headers = make_store(tmp_path / "ok", ["0.000001", "0.0000010", "0.00001"])
    assert run(store, headers, convert("v", "decimal_number")) == ["0.000001", "0.0000010", "0.00001"]


@pytest.mark.parametrize("type_name,cell", [
    ("whole_number", "9223372036854775807"),
    ("whole_number", "1234567890123456789"), ("whole_number", "00000000000000000001"), ("whole_number", "\t5"),
    ("whole_number", "٣"),
    ("decimal_number", "1_000"), ("boolean", "\ttrue"),
    ("boolean", "falſe"), ("datetime", "2026-01-05 10:00:00.1234567"),
])
def test_a_cell_outside_the_safe_form_that_the_engine_converts_is_an_unusual_form_refusal(tmp_path, type_name, cell):
    assert engine_cells(["id", "v"], [cell], convert("v", type_name))[0].startswith("Error") is False
    store, headers = make_store(tmp_path, ["x", cell, ""])
    res = run(store, headers, convert("v", type_name))
    assert type(res) is pq_plan.PlanRefusal and res.expected_error is None
    assert res.reason == pq_plan.CONVERT_UNUSUAL_TEXT == "The column holds values in a form the store cannot convert exactly yet."


def test_a_fraction_date_time_takes_the_engines_text(tmp_path):  # UX29.B3 OI-764
    store, headers = make_store(tmp_path, ["x", "2026-01-05 10:00:00.5", ""])
    step = convert("v", "datetime")
    assert run(store, headers, step) == engine_cells(headers, ["x", "2026-01-05 10:00:00.5", ""], step)


@pytest.mark.parametrize("cell", [".5", "5.", "5\n", "1e3", "1234567890123456789012345678901"])
def test_a_decimal_form_the_store_cannot_cast_takes_the_engines_text(tmp_path, cell):  # UX29.B1 OI-714
    store, headers = make_store(tmp_path, ["x", cell, ""])
    step = convert("v", "decimal_number")
    assert run(store, headers, step) == engine_cells(headers, ["x", cell, ""], step)


# UX27.A4 OI-703: a decimal or exponent cell takes the engine's whole number ("2.5" and "1e3": pq_convert_answers.json)
@pytest.mark.parametrize("cell,expected", [("5.0", "5"), ("1e3", "1000"), ("2.5", "2")])
def test_a_decimal_or_exponent_cell_converts_to_the_whole_number_of_the_engine(tmp_path, cell, expected):
    store, headers = make_store(tmp_path, ["x", cell, ""])
    assert run(store, headers, convert("v", "whole_number")) == [None, expected, None]


# --- error cells ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("type_name,bad", [
    ("date", ["x", "2026-02-30", "0000-01-01", "2026-13-01", "31/12/2026", "2026-01-05 25:00", "N/A", "5",
              "2026-01-05t10:00:00"]),
    ("datetime", ["x", "2026-02-30 10:00", "2026-01-05 10:60", "sept 5 2026", "TRUE", "-"]),
    ("whole_number", ["9223372036854775808", "-9223372036854775809", "1 2", "1.000,50", "NaN", "Infinity", "--5", "+"]),
    ("decimal_number", ["1.000,50", "1.2.3", "NaN", "Infinity", "12abc", "--1", "1e", "$5", ".", "+"]),
    ("boolean", ["yes", "1", "0", "T", "tru", "truee", "no", "TRUE1", "N/A"]),
])
def test_every_engine_error_cell_is_null_in_the_store_and_the_rest_equal_the_engine(tmp_path, type_name, bad):
    # Slice F2-2: blank and space-only cells are null cells for all five types, so they are not error cells here.
    cells = []
    for b in bad:
        cells += [b, SAFE_TEXT[type_name][0][0]]
    cells += [""]
    store, headers = make_store(tmp_path, cells)
    got = run(store, headers, convert("v", type_name))
    assert got == engine_cells(headers, cells, convert("v", type_name))
    assert got[0] is None  # plan 13.11: the engine's error cell is a NULL in the store
    assert got[-1] is None
    assert sum(g is None for g in got) == len(bad) + 1  # the bad cells and the one blank cell


@pytest.mark.parametrize("type_name", TYPES)
def test_an_all_error_column_and_an_all_empty_column_and_an_empty_table_convert(tmp_path, type_name):
    for name, cells in (("err", ["x", "zz", "", " ", "N/A"]), ("empty", ["", "", ""]), ("none", [])):
        store, headers = make_store(tmp_path / name, cells)
        got = run(store, headers, convert("v", type_name))
        assert got == engine_cells(headers, cells, convert("v", type_name)), name
        assert len(got) == len(cells)
        # blank and space-only cells are null cells (slice F2-2); the others are the engine's error cells (NULL here)
        assert all(g is None for g in got)
        assert all(g is None for g, c in zip(got, cells) if c in ("", " "))


def test_an_unconvertible_cell_is_null_whatever_the_column_name(tmp_path):
    for column in ("a b", 'q"q', "Zebra", "x" * 120, "9"):
        store, headers = make_store(tmp_path / column[:5], ["oops", "true"], column=column)
        got = run(store, headers, convert(column, "boolean"))
        assert got == engine_cells(headers, ["oops", "true"], convert(column, "boolean")), column
        assert got == [None, "TRUE"], column


@pytest.mark.parametrize("column", ["it's", "é", "back\\slash", "x" * 121, "日本"])
def test_a_column_name_the_error_text_cannot_copy_converts_with_null_for_the_bad_cell(tmp_path, column):
    store, headers = make_store(tmp_path / "bad", ["true", "oops"], column=column)
    assert run(store, headers, convert(column, "boolean")) == ["TRUE", None]
    store2, headers2 = make_store(tmp_path / "clean", ["true", "false"], column=column)
    assert run(store2, headers2, convert(column, "boolean")) == ["TRUE", "FALSE"]
    # Slice F2-2: a blank cell is a real NULL, not an error cell, so this column converts with no refusal.
    store3, headers3 = make_store(tmp_path / "empty", ["true", ""], column=column)
    assert run(store3, headers3, convert(column, "boolean")) == ["TRUE", None]


@pytest.mark.parametrize("cell", ["naïve", "it's", "a\\b", "x" * 121, "日本", "tab\there", "line\nbreak"])
def test_an_error_cell_the_store_cannot_write_exactly_is_null(tmp_path, cell):
    assert not transformations._convert_value("true", "boolean", 1, "v") is None
    store, headers = make_store(tmp_path, ["true", cell])
    assert run(store, headers, convert("v", "boolean")) == ["TRUE", None]


def test_a_bad_cell_of_120_or_121_characters_is_null_and_the_rest_equal_the_engine(tmp_path):
    store, headers = make_store(tmp_path / "a", ["x" * 120, "true"])
    got = run(store, headers, convert("v", "boolean"))
    assert got == engine_cells(headers, ["x" * 120, "true"], convert("v", "boolean"))
    store2, headers2 = make_store(tmp_path / "b", ["x" * 121, "true"])
    assert run(store2, headers2, convert("v", "boolean")) == [None, "TRUE"]


def test_a_double_quote_and_other_punctuation_in_a_cell_are_written_exactly(tmp_path):
    cells = ['say "hi"', "a%b_c", "$5", "100%", "a--b", "x;y", "{}", "[]", "~`", "(x)", "a b  c", "<>&"]
    store, headers = make_store(tmp_path, cells + ["true"])
    got = run(store, headers, convert("v", "boolean"))
    assert got == engine_cells(headers, cells + ["true"], convert("v", "boolean"))


def test_convert_after_sorts_and_dropped_rows_equals_the_engine_with_nulls(tmp_path):
    cells = ["x", "5", "", "y", "7", "z", "9", "w"]
    store, headers = make_store(tmp_path, cells)
    steps = [
        {"op": "sort_rows", "column": "id", "direction": "desc"},
        {"op": "sort_rows", "column": "v", "direction": "asc"},
        {"op": "remove_top_rows", "count": 3},
        {"op": "keep_top_rows", "count": 5},
        {"op": "remove_duplicates", "columns": ["v"]},
        {"op": "filter_rows", "column": "id", "operator": "does_not_end_with", "value": "1"},
    ]
    source_rows = [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]
    for k, pre in enumerate(steps):
        res = plan(store, "t", headers, pre)
        assert isinstance(res, pq_plan.PlanSql), pre
        d1 = f"d{k}"
        store.create_table_as_select(d1, res.select_sql, expected_headers=res.out_headers)
        for type_name in ("whole_number", "boolean"):
            got = run(store, headers, convert("v", type_name), cells_table=d1, out=f"o{k}")
            one_call = apply_transformations(
                ImportCandidate("csv", list(headers), [dict(r) for r in source_rows], {}, []),
                [copy.deepcopy(pre), convert("v", type_name)],
            )
            assert got == [
                None if r["v"] is None or isinstance(r["v"], PowerQueryCellError) else cell_to_text(r["v"])
                for r in one_call.rows
            ], (pre, type_name)
        store.drop_table(d1)


def test_the_ids_and_every_other_column_pass_through_unchanged_in_the_same_order(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("a", "text"), ("v", "text"), ("z", "text")])
    store.append_rows("t", [["1", "true", "p"], ["2", "x", "q"], ["3", "", "r"]])
    res = plan(store, "t", ["a", "v", "z"], convert("v", "boolean"))
    assert res.out_headers == ["a", "v", "z"]
    store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)
    rows = store.execute('SELECT "a", "v", "z", "__rn" FROM "o" ORDER BY "__rn"')
    assert rows == [
        ("1", "TRUE", "p", 0),
        ("2", None, "q", 1),
        ("3", None, "r", 2),  # Slice F2-2: a blank cell is a real NULL
    ]


def test_a_null_cell_stays_null(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    store.append_rows("t", [["r0", None], ["r1", "true"], ["r2", "x"]])
    res = plan(store, "t", ["id", "v"], convert("v", "boolean"))
    store.create_table_as_select("o", res.select_sql, expected_headers=res.out_headers)
    got = [r[0] for r in store.execute('SELECT "v" FROM "o" ORDER BY "__rn"')]
    assert got[0] is None and got[1] == "TRUE"
    assert got[2] is None  # plan 13.11: the error cell of 'x' is a NULL


# --- the SQL itself --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("type_name", TYPES)
def test_the_sql_decides_inside_one_case_with_the_safe_test_and_never_uses_try_cast_for_the_value(tmp_path, type_name):
    facts = pq_facts.ConvertFacts("t", "v", type_name, 2, 1, 1, 0, 0, 1, 0, False)
    res = pq_plan.plan_step("t", ["id", "v"], convert("v", type_name), facts=facts)
    sql = res.select_sql
    safe = pq_plan.convert_safe_sql(type_name, '"v"')
    value = pq_plan._convert_value_sql(type_name, '"v"')
    assert f"WHEN {safe} THEN {value} ELSE " in sql
    # Slice F2-2: a SQL NULL cell and a null text cell both give a real NULL, inside the same CASE.
    null_cell = pq_plan.convert_null_sql(type_name, '"v"')
    assert sql.count(f'CASE WHEN "v" IS NULL OR {null_cell} THEN NULL WHEN {safe} THEN ') == 1
    assert "TRY_CAST" not in value
    assert "regexp_full_match" in safe
    assert "trim(" in value
    assert sql.endswith('ORDER BY "__rn"')


def test_the_safe_patterns_are_the_plans_and_are_matched_as_a_whole_cell():
    # UX3.2 (DT-004): en-US thousands groups in the whole part ("1,000" is a number in Power BI: tests/pq_convert_answers.json)
    assert pq_plan._CONVERT_WHOLE_PATTERN == r"^[ ]*[+-]?([0-9]{1,18}|[0-9]{1,3}(,[0-9]{3}){1,5})[ ]*$"
    assert pq_plan._CONVERT_DECIMAL_PATTERN == r"^[ ]*[+-]?([0-9]{1,30}|[0-9]{1,3}(,[0-9]{3}){1,9})(\.[0-9]{1,30})?[ ]*$"
    assert pq_plan._CONVERT_BOOLEAN_PATTERN == r"^[ ]*([Tt][Rr][Uu][Ee]|[Ff][Aa][Ll][Ss][Ee])[ ]*$"
    assert "regexp_full_match" in pq_plan.convert_safe_sql("whole_number", '"c"')
    assert "regexp_full_match" in pq_plan.convert_safe_sql("decimal_number", '"c"')
    assert "regexp_full_match" in pq_plan.convert_safe_sql("boolean", '"c"')


@pytest.mark.parametrize("type_name,cell", [
    ("whole_number", "5\n"), ("boolean", "true\n"), ("date", "2026-01-05\n"),
    ("datetime", "2026-01-05 10:00\n"),
])
def test_a_final_newline_is_not_safe_although_a_dollar_pattern_would_accept_it(tmp_path, type_name, cell):
    store, headers = make_store(tmp_path, [cell])
    res = run(store, headers, convert("v", type_name))
    assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.CONVERT_UNUSUAL_TEXT


@pytest.mark.parametrize("type_name,cell,expected", [
    ("whole_number", " 5", None), ("boolean", "true ", None), ("whole_number", "5\t", None),
])
def test_tabs_and_nbsp_around_a_cell_are_not_trimmed_by_the_store_so_they_are_unusual_forms(tmp_path, type_name, cell, expected):
    store, headers = make_store(tmp_path, [cell])
    res = run(store, headers, convert("v", type_name))
    assert res.reason == pq_plan.CONVERT_UNUSUAL_TEXT


def test_the_value_is_trimmed_before_it_is_cast(tmp_path):
    store, headers = make_store(tmp_path, ["  42  ", "   -7"])
    assert run(store, headers, convert("v", "whole_number")) == ["42", "-7"]


# --- facts consistency and the order of the refusals -----------------------------------------------------------------

def _facts(**kw):
    base = dict(table="t", column="v", target="date", non_empty=4, empty=1, safe_ok=2, already_error=0,
                unusual=0, fails=1, inexact=0, capped=False)
    base.update(kw)
    return pq_facts.ConvertFacts(**base)


def test_good_facts_give_sql():
    assert isinstance(pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=_facts()), pq_plan.PlanSql)


@pytest.mark.parametrize("bad", [
    dict(table="other"), dict(column="w"), dict(target="datetime"), dict(target="text"),
    dict(non_empty=-1), dict(safe_ok=5), dict(already_error=5), dict(inexact=2), dict(unusual=5), dict(fails=-1),
    dict(empty=-1), dict(capped=1), dict(capped=None), dict(unusual=True), dict(fails=1.0),
])
def test_facts_for_another_table_column_or_target_or_with_numbers_that_do_not_fit_are_refused(bad):
    res = pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=_facts(**bad))
    assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT
    assert res.expected_error is None


def test_facts_of_the_wrong_kind_are_a_mismatch():
    numeric = pq_facts.NumericFacts("t", "v", 1, 1, None, None, 0, False)
    res = pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=numeric)
    assert res.reason == pq_plan.FACTS_MISMATCH_TEXT
    assert pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=object()).reason == pq_plan.FACTS_MISMATCH_TEXT


def test_a_capped_scan_is_a_named_run_cap_refusal_and_never_sql():
    res = pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=_facts(capped=True))
    assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.CONVERT_RUN_CAP_TEXT
    assert res.reason == "The column holds too many values in unusual forms for the store to check yet."
    assert res.expected_error is None


def test_a_column_that_holds_error_cell_text_is_refused_as_converted_already():
    res = pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=_facts(already_error=1))
    assert res.reason == pq_plan.CONVERT_AGAIN_TEXT
    assert res.reason == "The column already holds conversion error cells; the store cannot convert it again exactly yet."


def test_the_order_of_the_refusals_is_already_converted_then_cap_then_unusual():
    everything = dict(already_error=1, capped=True, unusual=1, fails=1, inexact=1, non_empty=5, safe_ok=1)
    assert pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=_facts(**everything)).reason == pq_plan.CONVERT_AGAIN_TEXT
    everything["already_error"] = 0
    assert pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=_facts(**everything)).reason == pq_plan.CONVERT_RUN_CAP_TEXT
    everything["capped"] = False
    assert pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=_facts(**everything)).reason == pq_plan.CONVERT_UNUSUAL_TEXT
    everything["unusual"] = 0
    assert isinstance(pq_plan.plan_step("t", ["id", "v"], convert("v", "date"), facts=_facts(**everything)), pq_plan.PlanSql)


def test_a_real_table_with_an_error_text_cell_is_refused_even_beside_clean_cells(tmp_path):
    text = "Error: Cannot convert value 'x' in row 2 of column 'v' to date."
    store, headers = make_store(tmp_path, ["2026-01-05", text])
    res = run(store, headers, convert("v", "date"))
    assert res.reason == pq_plan.CONVERT_AGAIN_TEXT


def test_the_real_cap_refusal_comes_from_the_scan(tmp_path):
    store, headers = make_store(tmp_path, [f"j{i}" for i in range(12)])
    res = plan(store, "t", headers, convert("v", "date"), run_cap=5)
    assert res.reason == pq_plan.CONVERT_RUN_CAP_TEXT
    assert isinstance(plan(store, "t", headers, convert("v", "date")), pq_plan.PlanSql)


def test_convert_type_refusal_text_keeps_working_for_every_type():
    assert pq_plan.convert_type_refusal_text("time") == "Convert to Time is not available for large tables yet."
    assert pq_plan.convert_type_refusal_text("any") == "Convert to Any is not available for large tables yet."
    assert pq_plan.convert_type_refusal_text("decimal_number") == (
        "Convert to Decimal number is not available for large tables yet."
    )


def test_every_planned_type_is_a_type_the_engine_converts_to_and_not_text_or_time():
    assert set(pq_plan.CONVERT_PLANNED_TYPES) == {"date", "datetime", "whole_number", "decimal_number", "boolean", "duration"}  # UX12.3 added duration
    assert "convert_type" in pq_plan._SUPPORTED_OPS


def test_the_error_prefix_is_what_the_engine_writes():
    assert transformations.PowerQueryCellError is not None
    engine = apply_transformations(
        ImportCandidate("csv", ["id", "v"], [{"id": "r0", "v": "x"}], {}, []), [copy.deepcopy(convert("v", "date"))]
    )
    text = str(engine.rows[0]["v"])
    assert text.startswith(pq_plan.CONVERT_ERROR_PREFIX)
    assert transformations.MAX_CONVERSION_DIAGNOSTIC_VALUE_CHARS == 120

