"""Tests for the value ops of analytics_studio/store/pq_plan.py (slice E2a-1 part A).

Ops: filter_rows (text operators), remove_duplicates, remove_blank_rows, trim_text, clean_text, replace_value.
Every test compares the engine (apply_transformations, the reference) with the table the store really builds
(plan_step, then create_table_as_select, then the stored table read back) and with a hand-written expected table.
A failing rule shows up as an AssertionError that names what differs.
"""

from __future__ import annotations

import copy
from typing import Any

import duckdb
import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.store import DuckStore
from analytics_studio.store import pq_plan
from analytics_studio.store.pq_plan import PlanRefusal, PlanSql, plan_step
from analytics_studio.transformations import apply_transformations

TEXT_FIELDS = "Transformation step 1 has missing or unsupported fields."
TEXT_COL_NAME = "Transformation step 1 needs a column name."
TEXT_STRINGS = "Transformation step 1 values must be strings."
TEXT_512 = "The table exceeds the 512-column import limit."
TEXT_OPERATOR = "Transformation step 1 has an unsupported filter operator."
TEXT_NO_VALUE = "Transformation step 1 does not use a comparison value for this filter."
TEXT_NUMBER = "Expected a finite number."


class Table:
    """A store table plus the engine candidate for the same data (cells may be None: a NULL cell)."""

    def __init__(self, store: DuckStore, name: str, headers: list[str], rows: list[dict[str, Any]]):
        self.store = store
        self.name = name
        self.headers = headers
        self.rows = rows
        self._n = 0

    def target(self) -> str:
        self._n += 1
        return f"derived_{self._n}"


def make_table(tmp_path, headers: list[str], rows: list[list[Any]], name: str = "t") -> Table:
    store = DuckStore(str(tmp_path / f"s{len(list(tmp_path.glob('s*.db')))}.db"))
    store.create_table(name, [(h, "text") for h in headers])
    if rows:
        store.append_rows(name, rows)
    return Table(store, name, list(headers), [dict(zip(headers, r)) for r in rows])


def _text_rows(headers: list[str], rows: list[dict[str, Any]]) -> list[list[str]]:
    return [[("" if r.get(h) is None else str(r.get(h))) for h in headers] for r in rows]


def run_step(table: Table, step: Any) -> dict[str, Any]:
    """Run the engine and the plan (and, for SQL, the real create_table_as_select) for one step."""
    out: dict[str, Any] = {}
    cand = ImportCandidate("csv", list(table.headers), [dict(r) for r in table.rows], {}, [])
    try:
        res = apply_transformations(cand, [copy.deepcopy(step)])
        out["engine"] = ("ok", list(res.headers), _text_rows(list(res.headers), res.rows))
    except Exception as exc:
        out["engine"] = ("err", str(exc))
    headers_now = [c for c, _ in table.store.columns(table.name)]
    try:
        plan = plan_step(table.name, headers_now, copy.deepcopy(step))
    except Exception as exc:
        out["plan"] = ("crash", repr(exc))
        return out
    if isinstance(plan, PlanRefusal):
        out["plan"] = ("refusal", plan.reason, plan.expected_error)
        return out
    out["plan"] = ("sql", plan.select_sql, plan.out_headers)
    target = table.target()
    try:
        table.store.create_table_as_select(target, plan.select_sql, expected_headers=plan.out_headers)
    except Exception as exc:
        out["stored"] = ("ctas-error", repr(exc))
        return out
    cols = [c for c, _ in table.store.columns(target)]
    q = ", ".join('"' + c.replace('"', '""') + '"' for c in cols)
    raw = table.store.execute(f'SELECT {q}, "__rn" FROM "{target}" ORDER BY "__rn"')
    out["stored"] = (
        "ok",
        cols,
        [[("" if v is None else str(v)) for v in r[:-1]] for r in raw],
        [r[-1] for r in raw],
        [[v for v in r[:-1]] for r in raw],
    )
    return out


def assert_same(table: Table, step: Any, want_rows: list[list[str]], want_headers: list[str] | None = None) -> dict[str, Any]:
    """Engine, stored table and the hand-written expected rows agree; __rn is dense."""
    want_headers = want_headers if want_headers is not None else list(table.headers)
    r = run_step(table, step)
    assert r["engine"][0] == "ok", f"engine raised for {step!r}: {r['engine']}"
    assert r["engine"][1] == want_headers, f"engine headers {r['engine'][1]} != hand-checked {want_headers}"
    assert r["engine"][2] == want_rows, f"engine rows {r['engine'][2]} != hand-checked {want_rows}"
    assert r["plan"][0] == "sql", f"plan did not produce SQL for {step!r}: {r['plan']}"
    st = r["stored"]
    assert st[0] == "ok", f"the store could not build the table for {step!r}: {st}"
    assert st[1] == r["engine"][1], f"stored headers {st[1]} != engine headers {r['engine'][1]}"
    assert st[2] == r["engine"][2], f"stored rows {st[2]} != engine rows {r['engine'][2]}"
    assert st[3] == list(range(len(st[2]))), f"__rn is not dense from 0: {st[3]}"
    return r


def assert_engine_error(table: Table, step: Any, want_text: str) -> None:
    r = run_step(table, step)
    assert r["engine"] == ("err", want_text), f"engine answered {r['engine']} for {step!r}"
    assert r["plan"][0] == "refusal", f"plan answered {r['plan'][0]} but the engine raised {want_text!r}"
    assert r["plan"][2] == want_text, f"plan carried {r['plan'][2]!r}, the engine's text is {want_text!r}"


def assert_named_refusal(table: Table, step: Any, *, engine_ok: bool | None = None) -> PlanRefusal:
    """The plan refuses by name (no engine text). engine_ok True: the engine succeeds on this step."""
    r = run_step(table, step)
    if engine_ok is not None:
        assert (r["engine"][0] == "ok") == engine_ok, f"engine answered {r['engine']} for {step!r}"
    assert r["plan"][0] == "refusal", f"plan answered {r['plan'][0]} for {step!r}: must refuse by name"
    assert r["plan"][2] is None, f"named refusal must not carry an engine text, got {r['plan'][2]!r}"
    return PlanRefusal(r["plan"][1], r["plan"][2])


def plan_checked(table_name: str, headers: list[str], step: Any) -> PlanSql | PlanRefusal:
    """plan_step, but a crash is reported as an AssertionError that names the step."""
    try:
        return plan_step(table_name, headers, copy.deepcopy(step))
    except Exception as exc:
        raise AssertionError(f"plan_step crashed with {exc!r} for {step!r}") from exc


def flt(column: str, operator: str, value: str = "") -> dict[str, str]:
    return {"op": "filter_rows", "column": column, "operator": operator, "value": value}


# A hand-checked table. Row index in the comment.
CELLS = ["Apple", "apple", " apple", "", "  ", "APPLE pie", "100%", "a_b", "back\\slash", None]
HEADERS = ["name", "tag"]
ROWS = [[c, f"t{i}"] for i, c in enumerate(CELLS)]


def table(tmp_path) -> Table:
    return make_table(tmp_path, HEADERS, ROWS)


def pick(*indices: int) -> list[list[str]]:
    return [[("" if CELLS[i] is None else CELLS[i]), f"t{i}"] for i in indices]


# ---------------------------------------------------------------------------------------------
# filter_rows: every text operator
# ---------------------------------------------------------------------------------------------

def test_filter_equals_is_exact_case_and_space_sensitive(tmp_path):
    assert_same(table(tmp_path), flt("name", "equals", "apple"), pick(1))
    assert_same(table(tmp_path), flt("name", "equals", "Apple"), pick(0))
    assert_same(table(tmp_path), flt("name", "equals", " apple"), pick(2))
    assert_same(table(tmp_path), flt("name", "equals", "  "), pick(4))


def test_filter_equals_empty_matches_the_empty_text_but_not_null(tmp_path):
    assert_same(table(tmp_path), flt("name", "equals", ""), pick(3))


def test_filter_not_equals_keeps_null_and_every_other_text(tmp_path):
    assert_same(table(tmp_path), flt("name", "not_equals", "apple"), pick(0, 2, 3, 4, 5, 6, 7, 8, 9))
    assert_same(table(tmp_path), flt("name", "not_equals", ""), pick(0, 1, 2, 4, 5, 6, 7, 8, 9))


def test_filter_contains_is_case_sensitive(tmp_path):
    assert_same(table(tmp_path), flt("name", "contains", "app"), pick(1, 2))
    assert_same(table(tmp_path), flt("name", "contains", "APP"), pick(5))
    assert_same(table(tmp_path), flt("name", "does_not_contain", "app"), pick(0, 3, 4, 5, 6, 7, 8, 9))


def test_filter_like_metacharacters_are_plain_text(tmp_path):
    assert_same(table(tmp_path), flt("name", "contains", "%"), pick(6))
    assert_same(table(tmp_path), flt("name", "contains", "_"), pick(7))
    assert_same(table(tmp_path), flt("name", "contains", "\\"), pick(8))
    assert_same(table(tmp_path), flt("name", "begins_with", "a_"), pick(7))
    assert_same(table(tmp_path), flt("name", "ends_with", "%"), pick(6))
    assert_same(table(tmp_path), flt("name", "contains", ".*"), [])
    assert_same(table(tmp_path), flt("name", "contains", "[a-z]"), [])


def test_filter_empty_value_for_contains_begins_ends_matches_every_row_even_null(tmp_path):
    every = pick(*range(10))
    assert_same(table(tmp_path), flt("name", "contains", ""), every)
    assert_same(table(tmp_path), flt("name", "begins_with", ""), every)
    assert_same(table(tmp_path), flt("name", "ends_with", ""), every)
    assert_same(table(tmp_path), flt("name", "does_not_contain", ""), [])
    assert_same(table(tmp_path), flt("name", "does_not_begin_with", ""), [])
    assert_same(table(tmp_path), flt("name", "does_not_end_with", ""), [])


def test_filter_begins_and_ends_with(tmp_path):
    assert_same(table(tmp_path), flt("name", "begins_with", "App"), pick(0))
    assert_same(table(tmp_path), flt("name", "begins_with", "app"), pick(1))
    assert_same(table(tmp_path), flt("name", "does_not_begin_with", "a"), pick(0, 2, 3, 4, 5, 6, 8, 9))
    assert_same(table(tmp_path), flt("name", "ends_with", "pie"), pick(5))
    assert_same(table(tmp_path), flt("name", "ends_with", "le"), pick(0, 1, 2))
    assert_same(table(tmp_path), flt("name", "does_not_end_with", "le"), pick(3, 4, 5, 6, 7, 8, 9))


def test_filter_blank_and_null_operators_tell_empty_text_from_null(tmp_path):
    assert_same(table(tmp_path), flt("name", "is_blank"), pick(3, 9))
    assert_same(table(tmp_path), flt("name", "is_not_blank"), pick(0, 1, 2, 4, 5, 6, 7, 8))
    assert_same(table(tmp_path), flt("name", "is_null"), pick(9))
    assert_same(table(tmp_path), flt("name", "is_not_null"), pick(0, 1, 2, 3, 4, 5, 6, 7, 8))


def test_filter_value_with_quote_and_unicode(tmp_path):
    t = make_table(tmp_path, ["v"], [["it's"], ["it''s"], ["é"], ["é"], ["É"]])
    assert_same(t, flt("v", "equals", "it's"), [["it's"]])
    assert_same(t, flt("v", "contains", "''"), [["it''s"]])
    assert_same(t, flt("v", "equals", "é"), [["é"]])
    assert_same(t, flt("v", "equals", "é"), [["é"]])
    assert_same(t, flt("v", "equals", "É"), [["É"]])


def test_filter_keeps_other_columns_and_renumbers_rn_dense(tmp_path):
    r = assert_same(table(tmp_path), flt("name", "equals", "apple"), pick(1))
    assert r["stored"][3] == [0]
    r = assert_same(table(tmp_path), flt("name", "is_blank"), pick(3, 9))
    assert r["stored"][3] == [0, 1]


def test_filter_on_the_second_column_and_chain_on_a_derived_table(tmp_path):
    t = table(tmp_path)
    first = plan_step(t.name, HEADERS, flt("name", "contains", "app"))
    assert isinstance(first, PlanSql)
    t.store.create_table_as_select("d1", first.select_sql, expected_headers=first.out_headers)
    second = plan_step("d1", HEADERS, flt("tag", "equals", "t2"))
    assert isinstance(second, PlanSql)
    t.store.create_table_as_select("d2", second.select_sql, expected_headers=second.out_headers)
    got = t.store.execute('SELECT "name", "tag", "__rn" FROM "d2" ORDER BY "__rn"')
    assert [list(r) for r in got] == [[" apple", "t2", 0]]


# ---------------------------------------------------------------------------------------------
# filter_rows: refusals and engine texts
# ---------------------------------------------------------------------------------------------

def test_numeric_operators_ask_for_facts_and_are_not_refused(tmp_path):
    t = table(tmp_path)
    for operator, value in [
        ("greater_than", "1"), ("greater_than_or_equal", "1"), ("less_than", "1.5"), ("less_than_or_equal", "-3"),
    ]:
        asked = plan_step(t.name, HEADERS, flt("name", operator, value))
        assert isinstance(asked, pq_plan.PlanNeedsFacts) and asked.table == t.name and asked.column == "name"


def test_date_operators_are_refused_by_name(tmp_path):
    t = table(tmp_path)
    for operator, value in [
        ("date_before", "2024-01-31"), ("date_after", "2024-01-31"), ("date_on_or_after", "2024-01-31 10:00:00"),
        ("date_on_or_before", "2024-01-31"), ("is_earliest", ""), ("is_latest", ""),
    ]:
        refusal = assert_named_refusal(t, flt("name", operator, value))
        assert refusal.reason == f"Filter operator {operator!r} needs a typed column; coming later"


def test_numeric_operator_with_a_value_that_is_no_number_carries_the_engine_text(tmp_path):
    assert_engine_error(table(tmp_path), flt("name", "greater_than", "abc"), TEXT_NUMBER)
    assert_engine_error(table(tmp_path), flt("name", "less_than", ""), TEXT_NUMBER)


def test_date_operator_with_a_value_that_is_no_date_carries_the_engine_text(tmp_path):
    r = run_step(table(tmp_path), flt("name", "date_before", "not a date"))
    assert r["engine"][0] == "err", r["engine"]
    assert r["plan"][0] == "refusal" and r["plan"][2] == r["engine"][1], (r["plan"], r["engine"])


def test_missing_column_is_carried_before_a_typed_refusal(tmp_path):
    assert_engine_error(table(tmp_path), flt("zz", "greater_than", "1"), "Column 'zz' does not exist.")
    assert_engine_error(table(tmp_path), flt("zz", "equals", "x"), "Column 'zz' does not exist.")
    assert_engine_error(table(tmp_path), flt(" name", "equals", "x"), "Column ' name' does not exist.")


def test_filter_shape_errors_carry_the_engine_text(tmp_path):
    t = table(tmp_path)
    assert_engine_error(t, flt("name", "bogus", "x"), TEXT_OPERATOR)
    assert_engine_error(t, flt("name", "is_blank", "x"), TEXT_NO_VALUE)
    assert_engine_error(t, flt("  ", "equals", "x"), TEXT_COL_NAME)
    assert_engine_error(t, {"op": "filter_rows", "column": "name", "operator": "equals"}, TEXT_FIELDS)
    assert_engine_error(t, {"op": "filter_rows", "column": "name", "operator": "equals", "value": "x", "z": "1"}, TEXT_FIELDS)
    assert_engine_error(t, flt("name", "equals", None), TEXT_STRINGS)  # type: ignore[arg-type]
    assert_engine_error(t, {"op": "filter_rows", "column": 5, "operator": "equals", "value": "x"}, TEXT_STRINGS)


def test_filter_with_a_query_parameter_is_refused_by_name(tmp_path):
    t = table(tmp_path)
    res = plan_checked(t.name, HEADERS, {"op": "filter_rows", "column": "name", "operator": "equals", "parameter": "P"})
    assert isinstance(res, PlanRefusal) and res.expected_error is None
    assert res.reason == pq_plan.PARAMETER_FILTER_TEXT


def test_filter_value_with_nul_is_refused_by_name_without_engine_text(tmp_path):
    t = table(tmp_path)
    res = plan_checked(t.name, HEADERS, flt("name", "contains", "a\x00b"))
    assert isinstance(res, PlanRefusal) and res.expected_error is None
    assert res.reason == pq_plan.UNSAFE_TEXT_VALUE_TEXT


# ---------------------------------------------------------------------------------------------
# remove_duplicates
# ---------------------------------------------------------------------------------------------

DUP_HEADERS = ["k", "v"]
DUP_ROWS = [
    ["a", "1"],      # 0
    ["A", "1"],      # 1  differs only in case
    ["a", "1"],      # 2  exact repeat of 0
    ["a ", "1"],     # 3  differs only by a trailing space
    ["a ", "1"],  # 4  differs only by a no-break space
    ["", "1"],       # 5
    [None, "1"],     # 6  NULL differs from the empty text
    ["", "1"],       # 7  repeat of 5
    [None, "1"],     # 8  repeat of 6
    ["a", "2"],      # 9
]


def dups(tmp_path) -> Table:
    return make_table(tmp_path, DUP_HEADERS, DUP_ROWS)


def dup_rows(*indices: int) -> list[list[str]]:
    return [["" if DUP_ROWS[i][0] is None else DUP_ROWS[i][0], DUP_ROWS[i][1]] for i in indices]


def test_remove_duplicates_keeps_the_first_row_case_space_and_null_sensitive(tmp_path):
    assert_same(dups(tmp_path), {"op": "remove_duplicates"}, dup_rows(0, 1, 3, 4, 5, 6, 9))


def test_remove_duplicates_on_one_column(tmp_path):
    assert_same(dups(tmp_path), {"op": "remove_duplicates", "columns": ["v"]}, dup_rows(0, 9))
    assert_same(dups(tmp_path), {"op": "remove_duplicates", "columns": ["k"]}, dup_rows(0, 1, 3, 4, 5, 6))


def test_remove_duplicates_columns_list_is_stripped_and_order_free(tmp_path):
    assert_same(dups(tmp_path), {"op": "remove_duplicates", "columns": [" k ", "v"]}, dup_rows(0, 1, 3, 4, 5, 6, 9))
    assert_same(dups(tmp_path), {"op": "remove_duplicates", "columns": ["v", "k"]}, dup_rows(0, 1, 3, 4, 5, 6, 9))


def test_remove_duplicates_keeps_first_by_row_order_not_by_value(tmp_path):
    t = make_table(tmp_path, ["k", "v"], [["z", "1"], ["y", "1"], ["z", "2"], ["y", "2"]])
    assert_same(t, {"op": "remove_duplicates", "columns": ["k"]}, [["z", "1"], ["y", "1"]])


def test_remove_duplicates_rn_is_dense_after_rows_are_dropped(tmp_path):
    r = assert_same(dups(tmp_path), {"op": "remove_duplicates"}, dup_rows(0, 1, 3, 4, 5, 6, 9))
    assert r["stored"][3] == list(range(7))


def test_remove_duplicates_errors_carry_the_engine_text(tmp_path):
    t = dups(tmp_path)
    assert_engine_error(t, {"op": "remove_duplicates", "columns": ["zz"]}, "Column 'zz' does not exist.")
    assert_engine_error(t, {"op": "remove_duplicates", "columns": []},
                        "Transformation step 1 needs one or more duplicate-key columns.")
    assert_engine_error(t, {"op": "remove_duplicates", "columns": ["k", " k"]},
                        "Transformation step 1 selects a duplicate key column more than once.")
    assert_engine_error(t, {"op": "remove_duplicates", "columns": ["k", 5]},
                        "Transformation step 1 needs one or more duplicate-key columns.")
    assert_engine_error(t, {"op": "remove_duplicates", "extra": 1}, TEXT_FIELDS)


# ---------------------------------------------------------------------------------------------
# remove_blank_rows
# ---------------------------------------------------------------------------------------------

def test_remove_blank_rows_drops_only_all_empty_or_null_rows(tmp_path):
    rows = [["", ""], ["x", ""], [None, None], ["", None], ["  ", ""], [" ", ""], ["", "y"], [None, ""]]
    t = make_table(tmp_path, ["a", "b"], rows)
    r = assert_same(t, {"op": "remove_blank_rows"}, [["x", ""], ["  ", ""], [" ", ""], ["", "y"]])
    assert r["stored"][3] == [0, 1, 2, 3]


def test_remove_blank_rows_after_keep_columns_on_a_derived_table(tmp_path):
    t = make_table(tmp_path, ["a", "b", "c"], [["x", "", "1"], ["", "q", ""], ["y", "", "2"], ["", "", "3"]])
    keep = plan_step(t.name, ["a", "b", "c"], {"op": "keep_columns", "columns": ["a", "b"]})
    assert isinstance(keep, PlanSql)
    t.store.create_table_as_select("d1", keep.select_sql, expected_headers=keep.out_headers)
    plan = plan_step("d1", ["a", "b"], {"op": "remove_blank_rows"})
    assert isinstance(plan, PlanSql)
    t.store.create_table_as_select("d2", plan.select_sql, expected_headers=plan.out_headers)
    got = [list(r) for r in t.store.execute('SELECT "a", "b", "__rn" FROM "d2" ORDER BY "__rn"')]
    assert got == [["x", "", 0], ["", "q", 1], ["y", "", 2]]
    engine = apply_transformations(
        ImportCandidate("csv", ["a", "b", "c"], [dict(r) for r in t.rows], {}, []),
        [{"op": "keep_columns", "columns": ["a", "b"]}, {"op": "remove_blank_rows"}],
    )
    assert _text_rows(engine.headers, engine.rows) == [["x", ""], ["", "q"], ["y", ""]]


def test_remove_blank_rows_shape_error_carries_the_engine_text(tmp_path):
    assert_engine_error(dups(tmp_path), {"op": "remove_blank_rows", "columns": ["k"]}, TEXT_FIELDS)


# ---------------------------------------------------------------------------------------------
# trim_text and clean_text
# ---------------------------------------------------------------------------------------------

def test_trim_text_removes_every_python_whitespace_character_at_both_ends_only(tmp_path):
    cells = [
        "  x  ", "\tx\n", " x ", " x ", "　x", "x ", "\x85x\x85", "\x1fx\x1c",
        "a b", " a  b ", "​x​", "﻿x", "", "   ", " ", None,
    ]
    want = [
        "x", "x", "x", "x", "x", "x", "x", "x", "a b", "a  b", "​x​", "﻿x", "", "", "", None,
    ]
    t = make_table(tmp_path, ["v", "w"], [[c, f"r{i}"] for i, c in enumerate(cells)])
    assert_same(t, {"op": "trim_text", "column": "v"},
                [["" if w is None else w, f"r{i}"] for i, w in enumerate(want)])


def test_trim_text_whitespace_set_equals_python_for_every_code_point(tmp_path):
    sample = [c for c in range(1, 0x3100) if not 0xD800 <= c <= 0xDFFF] + [0xFEFF, 0xE000, 0x10000, 0x1F600, 0x10FFFF]
    cells = [chr(c) + "x" + chr(c) for c in sample]
    t = make_table(tmp_path, ["v"], [[c] for c in cells])
    r = run_step(t, {"op": "trim_text", "column": "v"})
    assert r["engine"][0] == "ok" and r["plan"][0] == "sql", r
    bad = [hex(c) for c, e, s in zip(sample, r["engine"][2], r["stored"][2]) if e != s]
    assert not bad, f"trim differs from the engine for code points {bad[:20]}"
    assert r["stored"][2] == r["engine"][2]


def test_trim_text_set_constant_is_exactly_str_isspace():
    expected = "".join(chr(c) for c in range(0x110000) if chr(c).isspace())
    assert sorted(pq_plan.PY_WHITESPACE) == sorted(expected), (
        f"missing {[hex(ord(c)) for c in set(expected) - set(pq_plan.PY_WHITESPACE)]} "
        f"extra {[hex(ord(c)) for c in set(pq_plan.PY_WHITESPACE) - set(expected)]}"
    )


def test_clean_text_removes_every_control_character_only(tmp_path):
    cells = ["a\tb", "a\nb", "a\x01b", "a\x1fb", "a\x7fb", "a\x80b", "a\x85b", "a\x9fb", "a\xa0b", "a​b",
             "a b", "\x0bx\x0c", "plain", "", None, "  keep  "]
    want = ["ab", "ab", "ab", "ab", "ab", "ab", "ab", "ab", "a\xa0b", "a​b", "a b", "x", "plain", "", None,
            "  keep  "]
    t = make_table(tmp_path, ["v"], [[c] for c in cells])
    assert_same(t, {"op": "clean_text", "column": "v"}, [["" if w is None else w] for w in want])


def test_clean_text_set_equals_the_engine_for_every_code_point_below_0x200(tmp_path):
    sample = [c for c in range(1, 0x200)]
    t = make_table(tmp_path, ["v"], [["<" + chr(c) + ">"] for c in sample])
    r = run_step(t, {"op": "clean_text", "column": "v"})
    assert r["engine"][0] == "ok" and r["plan"][0] == "sql", r
    bad = [hex(c) for c, e, s in zip(sample, r["engine"][2], r["stored"][2]) if e != s]
    assert not bad, f"clean differs from the engine for code points {bad[:20]}"


def test_trim_and_clean_errors_carry_the_engine_text(tmp_path):
    t = dups(tmp_path)
    for op in ("trim_text", "clean_text"):
        assert_engine_error(t, {"op": op, "column": "zz"}, "Column 'zz' does not exist.")
        assert_engine_error(t, {"op": op, "column": " "}, TEXT_COL_NAME)
        assert_engine_error(t, {"op": op}, TEXT_FIELDS)
        assert_engine_error(t, {"op": op, "column": "k", "columns": ["k"]}, TEXT_FIELDS)
        assert_engine_error(t, {"op": op, "column": 7}, TEXT_STRINGS)
        assert_engine_error(t, {"op": op, "column": " k"}, "Column ' k' does not exist.")


# ---------------------------------------------------------------------------------------------
# replace_value
# ---------------------------------------------------------------------------------------------

def rep(column: str, value: Any, replacement: Any, **extra: Any) -> dict[str, Any]:
    return {"op": "replace_value", "column": column, "value": value, "replacement": replacement, **extra}


RV_ROWS = [["apple"], ["Apple"], ["apple pie"], [" apple"], [""], [None], ["a%b"], ["a'b"]]


def rv(tmp_path) -> Table:
    return make_table(tmp_path, ["v"], RV_ROWS)


def test_replace_value_whole_cell_only_and_case_sensitive(tmp_path):
    assert_same(rv(tmp_path), rep("v", "apple", "X"),
                [["X"], ["Apple"], ["apple pie"], [" apple"], [""], [""], ["a%b"], ["a'b"]])


def test_replace_value_empty_target_matches_the_empty_text_not_null(tmp_path):
    r = assert_same(rv(tmp_path), rep("v", "", "E"),
                    [["apple"], ["Apple"], ["apple pie"], [" apple"], ["E"], [""], ["a%b"], ["a'b"]])
    assert r["stored"][4][5] == [None], "the NULL cell must stay NULL"


def test_replace_value_replacement_with_quote_percent_and_backslash(tmp_path):
    assert_same(rv(tmp_path), rep("v", "apple", "it's 100% \\ ok"),
                [["it's 100% \\ ok"], ["Apple"], ["apple pie"], [" apple"], [""], [""], ["a%b"], ["a'b"]])
    assert_same(rv(tmp_path), rep("v", "a'b", "q"),
                [["apple"], ["Apple"], ["apple pie"], [" apple"], [""], [""], ["a%b"], ["q"]])
    assert_same(rv(tmp_path), rep("v", "a%b", "q"),
                [["apple"], ["Apple"], ["apple pie"], [" apple"], [""], [""], ["q"], ["a'b"]])


def test_replace_value_text_form_replaces_every_substring_case_sensitively(tmp_path):
    t = make_table(tmp_path, ["v"], [["aaa"], ["Aa"], ["baab"], [None], [""], ["a.a"]])
    assert_same(t, rep("v", "aa", "X", replacer="text"), [["Xa"], ["Aa"], ["bXb"], [""], [""], ["a.a"]])
    assert_same(t, rep("v", ".", "-", replacer="text"), [["aaa"], ["Aa"], ["baab"], [""], [""], ["a-a"]])
    assert_same(t, rep("v", "a", "", replacer="text"), [[""], ["A"], ["b" + "b"], [""], [""], ["."]])


def test_replace_value_replacer_value_is_the_whole_cell_form(tmp_path):
    t = rv(tmp_path)
    assert_same(t, rep("v", "apple", "X", replacer="value"),
                [["X"], ["Apple"], ["apple pie"], [" apple"], [""], [""], ["a%b"], ["a'b"]])


def test_replace_value_a_number_or_boolean_target_changes_nothing(tmp_path):
    same_rows = [["apple"], ["Apple"], ["apple pie"], [" apple"], [""], [""], ["a%b"], ["a'b"]]
    assert_same(rv(tmp_path), rep("v", 5, "X"), same_rows)
    assert_same(rv(tmp_path), rep("v", True, "X"), same_rows)
    assert_same(rv(tmp_path), rep("v", 1.5, "X"), same_rows)


def test_replace_value_null_replacement_or_null_target_is_refused_by_name(tmp_path):
    t = rv(tmp_path)
    for step in (rep("v", "apple", None), rep("v", None, "X"), rep("v", None, None), rep("v", 5, None)):
        refusal = assert_named_refusal(t, step, engine_ok=True)
        assert refusal.reason == pq_plan.NULL_REPLACEMENT_TEXT


def test_replace_value_a_typed_replacement_is_refused_by_name_when_it_could_match(tmp_path):
    t = rv(tmp_path)
    for replacement in (7, True, 2.5):
        refusal = assert_named_refusal(t, rep("v", "apple", replacement), engine_ok=True)
        assert refusal.reason == pq_plan.TYPED_REPLACEMENT_TEXT


def test_replace_value_errors_carry_the_engine_text(tmp_path):
    t = rv(tmp_path)
    assert_engine_error(t, rep("zz", "a", "b"), "Column 'zz' does not exist.")
    assert_engine_error(t, rep("v", "", "b", replacer="text"),
                        "Transformation step 1 ReplaceText needs a non-empty text value to find.")
    assert_engine_error(t, rep("v", "a", 5, replacer="text"),
                        "Transformation step 1 ReplaceText needs a text replacement.")
    assert_engine_error(t, rep("v", "a", "b", replacer="bogus"),
                        "Transformation step 1 replacer must be 'value' or 'text'.")
    assert_engine_error(t, rep("v", ["a"], "b"),
                        "Transformation step 1 value must be text, a number, true/false or null.")
    assert_engine_error(t, {"op": "replace_value", "column": "v", "value": "a"}, TEXT_FIELDS)
    assert_engine_error(t, rep(" ", "a", "b"), TEXT_COL_NAME)


# ---------------------------------------------------------------------------------------------
# Header pre-checks, no facts, purity
# ---------------------------------------------------------------------------------------------

VALUE_STEPS: list[dict[str, Any]] = [
    flt("a", "equals", "x"),
    {"op": "remove_duplicates"},
    {"op": "remove_blank_rows"},
    {"op": "trim_text", "column": "a"},
    {"op": "clean_text", "column": "a"},
    rep("a", "x", "y"),
]


@pytest.mark.parametrize("step", VALUE_STEPS, ids=[s["op"] for s in VALUE_STEPS])
def test_header_checks_run_for_every_value_op(step):
    for headers, fragment in [
        (["a", "A"], "ASCII case folding"),
        (["a", "__x"], "starts with '__'"),
        (["a", "b\nc"], "control character"),
        (["a", "b\x7f"], "control character"),
        (["a", " "], "empty or space-only"),
    ]:
        res = plan_step("t", headers, copy.deepcopy(step))
        assert isinstance(res, PlanRefusal), f"{headers!r} gave {res!r}"
        assert res.expected_error is None and fragment in res.reason, (headers, res)


@pytest.mark.parametrize("step", VALUE_STEPS, ids=[s["op"] for s in VALUE_STEPS])
def test_513_headers_carry_the_engine_text_for_every_value_op(step):
    headers = ["a"] + [f"c{i}" for i in range(512)]
    res = plan_step("t", headers, copy.deepcopy(step))
    assert isinstance(res, PlanRefusal) and res.expected_error == TEXT_512, res


@pytest.mark.parametrize("step", VALUE_STEPS, ids=[s["op"] for s in VALUE_STEPS])
def test_plan_needs_no_store_and_reads_no_facts(monkeypatch, step):
    def forbidden(*args, **kwargs):
        raise AssertionError("plan_step used the store or a database connection")

    monkeypatch.setattr(DuckStore, "execute", forbidden)
    monkeypatch.setattr(DuckStore, "columns", forbidden)
    monkeypatch.setattr(DuckStore, "__init__", forbidden)
    monkeypatch.setattr(duckdb, "connect", forbidden)
    res = plan_step("t", ["a", "b"], copy.deepcopy(step))
    assert isinstance(res, PlanSql)


@pytest.mark.parametrize("step", VALUE_STEPS, ids=[s["op"] for s in VALUE_STEPS])
def test_plan_is_pure_and_does_not_change_its_input(step):
    original = copy.deepcopy(step)
    headers = ["a", "b"]
    first = plan_step("t", headers, step)
    second = plan_step("t", headers, step)
    assert first == second
    assert step == original and headers == ["a", "b"]


@pytest.mark.parametrize("step", VALUE_STEPS, ids=[s["op"] for s in VALUE_STEPS])
def test_every_order_by_carries_rn_and_the_dropping_ops_renumber(step):
    res = plan_step("t", ["a", "b"], copy.deepcopy(step))
    assert isinstance(res, PlanSql)
    sql = res.select_sql
    for part in sql.split("ORDER BY")[1:]:
        assert '"__rn"' in part.split(")")[0].split(" FROM")[0], sql
    if step["op"] in ("filter_rows", "remove_duplicates", "remove_blank_rows"):
        assert "row_number() OVER" in sql, sql


def test_every_value_step_with_a_missing_table_column_list_is_unchanged_in_headers():
    for step in VALUE_STEPS:
        res = plan_step("t", ["a", "b"], copy.deepcopy(step))
        assert isinstance(res, PlanSql) and res.out_headers == ["a", "b"]


def test_headers_with_a_double_quote_are_quoted_and_run(tmp_path):
    t = make_table(tmp_path, ['q"q', "b"], [["x", "1"], ["y", "2"], ["x", "3"]])
    assert_same(t, flt('q"q', "equals", "x"), [["x", "1"], ["x", "3"]])
    assert_same(t, {"op": "remove_duplicates", "columns": ['q"q']}, [["x", "1"], ["y", "2"]])
    assert_same(t, rep('q"q', "x", "Z"), [["Z", "1"], ["y", "2"], ["Z", "3"]])
