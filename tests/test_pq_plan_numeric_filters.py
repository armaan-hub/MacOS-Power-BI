"""Tests for the four numeric filters of analytics_studio/store/pq_plan.py and the column facts of
analytics_studio/store/pq_facts.py (slice E2a-2, part S1).

Every test compares the engine (apply_transformations, the reference) with the table the store really builds
(plan_step without facts, the facts queries on the stored table, plan_step with the facts, then
create_table_as_select, then the stored table read back) and with a hand-written expected table.
A failing rule shows up as an AssertionError that names what differs.
"""

from __future__ import annotations

import copy
import tracemalloc
from decimal import Decimal
from typing import Any

import pytest

from analytics_studio import transformations
from analytics_studio.file_import import ImportCandidate
from analytics_studio.store import DuckStore, pq_facts, pq_plan
from analytics_studio.store.pq_facts import NumericFacts, numeric_facts_query
from analytics_studio.store.pq_plan import PlanNeedsFacts, PlanRefusal, PlanSql, plan_step
from analytics_studio.transformations import apply_transformations

TEXT_NUMBER = "Expected a finite number."
OPERATORS = ["greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal"]


def make_store(tmp_path, name: str = "t", cells: list[Any] | None = None, extra: bool = False):
    """A store with table ``name`` holding the id column and the column "v" (one cell per row)."""
    store = DuckStore(str(tmp_path / f"s{len(list(tmp_path.glob('s*.db')))}.db"))
    headers = ["id", "v"]
    store.create_table(name, [(h, "text") for h in headers])
    cells = [] if cells is None else cells
    if cells:
        store.append_rows(name, [[f"r{i}", c] for i, c in enumerate(cells)])
    rows = [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]
    return store, headers, rows


def num(operator: str, value: Any, column: str = "v") -> dict[str, Any]:
    return {"op": "filter_rows", "column": column, "operator": operator, "value": value}


def read_facts(store: DuckStore, table: str, column: str, run_cap: int = pq_facts.RUN_CAP) -> NumericFacts:
    query = numeric_facts_query(table, column)
    return query.read(store.execute(query.counts_sql), lambda: store.execute(query.odd_sql), run_cap=run_cap)


def run_flow(store: DuckStore, headers: list[str], rows: list[dict[str, Any]], step: Any, *, table: str = "t",
             run_cap: int = pq_facts.RUN_CAP, target: str = "out") -> dict[str, Any]:
    """The engine and the plan as the controller runs it: pre-check, facts, plan again, build the table."""
    out: dict[str, Any] = {}
    cand = ImportCandidate("csv", list(headers), [dict(r) for r in rows], {}, [])
    try:
        res = apply_transformations(cand, [copy.deepcopy(step)])
        out["engine"] = ("ok", [[("" if r.get(h) is None else str(r.get(h))) for h in res.headers] for r in res.rows])
    except Exception as exc:
        out["engine"] = ("err", str(exc))
    plan = plan_step(table, headers, copy.deepcopy(step))
    out["pre"] = plan
    if isinstance(plan, PlanNeedsFacts):
        plan = plan_step(table, headers, copy.deepcopy(step), facts=read_facts(store, plan.table, plan.column, run_cap))
    out["plan"] = plan
    if isinstance(plan, PlanSql):
        store.create_table_as_select(target, plan.select_sql, expected_headers=plan.out_headers)
        raw = store.execute(f'SELECT "id", "v", "__rn" FROM "{target}" ORDER BY "__rn"')
        out["stored"] = [[("" if v is None else str(v)) for v in r[:-1]] for r in raw]
        out["rn"] = [r[-1] for r in raw]
        store.drop_table(target)
    return out


def assert_same(store, headers, rows, step, want_ids: list[int], **kw) -> dict[str, Any]:
    r = run_flow(store, headers, rows, step, **kw)
    want = [[f"r{i}", "" if rows[i]["v"] is None else rows[i]["v"]] for i in want_ids]
    assert r["engine"] == ("ok", want), f"engine rows {r['engine']} != hand-checked {want} for {step!r}"
    assert isinstance(r["plan"], PlanSql), f"plan did not produce SQL for {step!r}: {r['plan']}"
    assert r["stored"] == want, f"stored rows {r['stored']} != hand-checked {want} for {step!r}"
    assert r["rn"] == list(range(len(want))), f"__rn is not dense from 0: {r['rn']}"
    return r


def assert_engine_error(store, headers, rows, step, **kw) -> str:
    r = run_flow(store, headers, rows, step, **kw)
    assert r["engine"][0] == "err", f"engine answered {r['engine']} for {step!r}"
    assert isinstance(r["plan"], PlanRefusal) and not isinstance(r["plan"], PlanNeedsFacts), (
        f"plan answered {r['plan']!r} but the engine raised {r['engine'][1]!r}"
    )
    assert r["plan"].expected_error == r["engine"][1], (
        f"plan carried {r['plan'].expected_error!r}, the engine's text is {r['engine'][1]!r}"
    )
    return r["engine"][1]


def assert_named_refusal(store, headers, rows, step, text: str, **kw) -> None:
    r = run_flow(store, headers, rows, step, **kw)
    assert r["engine"][0] == "ok", f"engine answered {r['engine']} for {step!r}: the refusal is for a case the engine can do"
    assert isinstance(r["plan"], PlanRefusal) and not isinstance(r["plan"], PlanNeedsFacts), f"{r['plan']!r}"
    assert r["plan"].expected_error is None, f"a named refusal must not claim an engine text: {r['plan']!r}"
    assert r["plan"].reason == text, f"refusal text {r['plan'].reason!r} != {text!r}"


# ---------------------------------------------------------------------------------------------
# the facts-pending result and its pre-checks
# ---------------------------------------------------------------------------------------------

def test_every_numeric_operator_without_facts_asks_for_the_facts_of_its_column():
    for operator in OPERATORS:
        res = plan_step("t", ["id", "v"], num(operator, "5"))
        assert isinstance(res, PlanNeedsFacts), f"{operator}: {res!r}"
        assert (res.table, res.column, res.kind) == ("t", "v", "numeric_column")
        assert res.expected_error is None
        assert isinstance(res, PlanRefusal)  # a caller that does not know facts keeps refusing the step


def test_the_pre_check_gives_the_normal_answers_before_it_asks_for_facts():
    headers = ["id", "v"]
    # missing column (engine text), bad value on an existing column (engine text), unsupported fields
    assert plan_step("t", headers, num("greater_than", "5", "zz")).expected_error == "Column 'zz' does not exist."
    for value in ["abc", "", "NaN", "Infinity", " "]:
        res = plan_step("t", headers, num("less_than", value))
        assert not isinstance(res, PlanNeedsFacts) and res.expected_error == TEXT_NUMBER, f"{value!r}: {res!r}"
    res = plan_step("t", headers, {**num("greater_than", "5"), "extra": 1})
    assert not isinstance(res, PlanNeedsFacts) and res.expected_error is not None
    # a store-only header refusal comes before the facts too (no engine text)
    res = plan_step("t", ["id", "__v"], num("greater_than", "5", "__v"))
    assert type(res) is PlanRefusal and res.expected_error is None and "starts with '__'" in res.reason
    # a parameter filter keeps its own named refusal
    res = plan_step("t", headers, {**num("greater_than", "5"), "parameter": "p"})
    assert type(res) is PlanRefusal


def test_a_value_that_is_no_number_is_the_engine_error_even_on_an_empty_table(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=[])
    for value in ["abc", "", "NaN", "-Infinity"]:
        assert assert_engine_error(store, headers, rows, num("greater_than", value)) == TEXT_NUMBER


def test_text_operators_ignore_the_facts_argument_and_stay_as_they_were(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["a", "b"])
    facts = read_facts(store, "t", "v")
    for operator in pq_plan.TEXT_FILTER_OPERATORS:
        value = "" if operator in ("is_blank", "is_not_blank", "is_null", "is_not_null") else "a"
        step = {"op": "filter_rows", "column": "v", "operator": operator, "value": value}
        assert plan_step("t", headers, step).select_sql == plan_step("t", headers, step, facts=facts).select_sql
    assert len(pq_plan.TEXT_FILTER_OPERATORS) == 12
    assert not set(pq_plan.NUMERIC_FILTER_OPERATORS) & set(pq_plan.TEXT_FILTER_OPERATORS)


def test_date_operators_need_date_facts_and_numeric_facts_given_to_them_are_refused_by_the_mismatch_sentence(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["2024-01-01", "2024-02-01"])
    facts = read_facts(store, "t", "v")
    mismatch = "The column facts given to the plan are for a different table or column, or do not fit the cells."
    for operator, value in [("date_before", "2024-01-31"), ("date_after", "2024-01-31"),
                            ("date_on_or_after", "2024-01-31"), ("date_on_or_before", "2024-01-31"),
                            ("is_earliest", ""), ("is_latest", "")]:
        res = plan_step("t", headers, num(operator, value))
        assert type(res) is PlanNeedsFacts and res.kind == "date_column", f"{operator}: {res!r}"
        assert res.reason == f"Filter operator {operator!r} needs a typed column; coming later"
        res = plan_step("t", headers, num(operator, value), facts=facts)
        assert type(res) is PlanRefusal, f"{operator}: {res!r}"
        assert res.reason == mismatch


def test_plan_step_is_pure_and_needs_no_store():
    facts = NumericFacts("nowhere", "v", non_empty=2, safe=2, first_bad_rn=None, first_bad_cell=None, exotic=0,
                         run_capped=False)
    first = plan_step("nowhere", ["id", "v"], num("greater_than", "5"), facts=facts)
    second = plan_step("nowhere", ["id", "v"], num("greater_than", "5"), facts=facts)
    assert isinstance(first, PlanSql) and first == second
    assert first.facts is facts  # the plan carries the facts it used
    assert plan_step("nowhere", ["id", "v"], num("greater_than", "5")) == plan_step("nowhere", ["id", "v"], num("greater_than", "5"))


# ---------------------------------------------------------------------------------------------
# the four operators on plain forms
# ---------------------------------------------------------------------------------------------

FORMS = [
    "5", "5.0", "05", "+5", "-0", "0", "0.0", ".5", "5.", "+.5", "", None,
    "4.999999999999999999", "5.000000000000000001", "  7  ", "-3",
]


@pytest.mark.parametrize("operator,want_five,want_zero", [
    ("greater_than", [13, 14], [0, 1, 2, 3, 7, 8, 9, 12, 13, 14]),
    ("greater_than_or_equal", [0, 1, 2, 3, 8, 13, 14], [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 12, 13, 14]),
    ("less_than", [4, 5, 6, 7, 9, 12, 15], [15]),
    ("less_than_or_equal", [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 12, 15], [4, 5, 6, 15]),
])
def test_each_operator_compares_equal_numbers_in_different_forms_exactly(tmp_path, operator, want_five, want_zero):
    store, headers, rows = make_store(tmp_path, cells=FORMS)
    assert_same(store, headers, rows, num(operator, "5"), want_five)
    assert_same(store, headers, rows, num(operator, "0"), want_zero)  # -0 equals 0; empty and NULL never match
    assert_same(store, headers, rows, num(operator, "-0.0"), want_zero)
    assert_same(store, headers, rows, num(operator, " +5.00 "), want_five)


def test_a_minus_zero_cell_equals_zero(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["-0", "-0.0", "+0"])
    assert_same(store, headers, rows, num("greater_than_or_equal", "0"), [0, 1, 2])
    assert_same(store, headers, rows, num("less_than_or_equal", "0"), [0, 1, 2])
    assert_same(store, headers, rows, num("greater_than", "0"), [])
    assert_same(store, headers, rows, num("less_than", "0"), [])


def test_empty_and_null_cells_never_match_any_operator(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["", None, "", None])
    for operator in OPERATORS:
        for value in ["0", "-5", "5"]:
            assert_same(store, headers, rows, num(operator, value), [])


def test_numbers_that_differ_only_at_digits_eleven_to_eighteen_compare_exactly(tmp_path):
    cells = ["1.0000000000123455", "1.0000000000123456", "1.0000000000123457", "1.0000000000", "1"]
    store, headers, rows = make_store(tmp_path, cells=cells)
    assert_same(store, headers, rows, num("greater_than", "1.0000000000123456"), [2])
    assert_same(store, headers, rows, num("greater_than_or_equal", "1.0000000000123456"), [1, 2])
    assert_same(store, headers, rows, num("less_than", "1.0000000000123456"), [0, 3, 4])
    assert_same(store, headers, rows, num("less_than_or_equal", "1.0000000000123456"), [0, 1, 3, 4])
    assert_same(store, headers, rows, num("greater_than", "1.000000000012345"), [0, 1, 2])


def test_numbers_with_eighteen_integer_digits_and_eighteen_fraction_digits_compare_exactly(tmp_path):
    cells = ["123456789012345677", "123456789012345678", "123456789012345679",
             "999999999999999999.999999999999999999", "-999999999999999999.999999999999999999",
             "0.000000000000000001", "-0.000000000000000001"]
    store, headers, rows = make_store(tmp_path, cells=cells)
    assert_same(store, headers, rows, num("greater_than", "123456789012345678"), [2, 3])
    assert_same(store, headers, rows, num("less_than_or_equal", "123456789012345678"), [0, 1, 4, 5, 6])
    assert_same(store, headers, rows, num("greater_than", "999999999999999999.999999999999999998"), [3])
    assert_same(store, headers, rows, num("greater_than", "0"), [0, 1, 2, 3, 5])
    assert_same(store, headers, rows, num("greater_than", "0.000000000000000001"), [0, 1, 2, 3])
    assert_same(store, headers, rows, num("greater_than_or_equal", "1e-18"), [0, 1, 2, 3, 5])


def test_a_numeric_filter_works_on_a_column_the_app_would_call_text(tmp_path):
    # the engine decides from the content: a "text" column of numbers filters like a number column
    store, headers, rows = make_store(tmp_path, cells=["10", "9", "100", "1"])
    assert_same(store, headers, rows, num("greater_than", "9"), [0, 2])  # compared as numbers, not as text


def test_the_filter_value_keeps_every_digit_it_may_and_refuses_the_rest_by_name(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["0", "1", "0.123456789012345678", "0.123456789012345679"])
    # trailing zeros are no digits: this is the number 1
    assert_same(store, headers, rows, num("greater_than_or_equal", "1.00000000000000000000"), [1])
    assert_same(store, headers, rows, num("less_than", "1E+0"), [0, 2, 3])
    assert_same(store, headers, rows, num("greater_than", "0.123456789012345678"), [1, 3])
    for value in ["0.1234567890123456789", "0.0000000000000000001", "1e-19", "-1e-19", "1e20", "1e30", "-1e30",
                  "123456789012345678901234567890", "1e999999999", "1e-999999999"]:
        for operator in OPERATORS:
            assert_named_refusal(store, headers, rows, num(operator, value), pq_plan.VALUE_DIGITS_TEXT)
    for value in ["1e19", "9999999999999999999", "99999999999999999999", "1e-18"]:
        for operator in OPERATORS:  # at the edge: allowed
            assert isinstance(run_flow(store, headers, rows, num(operator, value))["plan"], PlanSql), value


def test_the_filter_value_digit_rule_does_not_build_a_long_text_for_a_huge_exponent():
    facts = NumericFacts("t", "v", 0, 0, None, None, 0, False)
    tracemalloc.start()
    try:
        for value in ["1e999999999", "1e-999999999", "-1e999999999", "0E+999999999"]:
            res = plan_step("t", ["id", "v"], num("greater_than", value), facts=facts)
            assert isinstance(res, (PlanRefusal, PlanSql))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 5_000_000, f"planning a huge exponent allocated {peak:,} bytes"


def test_the_literal_helper_decides_from_digits_and_exponent():
    literal = pq_plan._decimal_literal
    assert literal(Decimal("-0")) == "0" and literal(Decimal("0E+999999999")) == "0"
    assert literal(Decimal("5.00")) == "5" and literal(Decimal("+5")) == "5"
    assert literal(Decimal("1E+19")) == "10000000000000000000" and literal(Decimal("1E+20")) is None
    assert literal(Decimal("1E-18")) == "0.000000000000000001" and literal(Decimal("1E-19")) is None
    assert literal(Decimal("1.50000000000000000000")) == "1.5"
    assert literal(Decimal("-123456789012345678.123456789012345678")) == "-123456789012345678.123456789012345678"
    assert literal(Decimal("0.1234567890123456789")) is None


# ---------------------------------------------------------------------------------------------
# the unparseable cell: the engine's own text and its row
# ---------------------------------------------------------------------------------------------

def test_the_first_unparseable_cell_is_named_with_its_one_based_row(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["1", "2", "abc", "x", "3"])
    text = assert_engine_error(store, headers, rows, num("greater_than", "1"))
    assert text == "Value 'abc' in row 3 of column 'v' is not a valid number."


def test_the_first_bad_cell_is_the_one_with_the_lowest_row_not_the_lowest_text(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["1", "zzz", "2", "abc", "Abc"])
    assert assert_engine_error(store, headers, rows, num("less_than", "9")) == (
        "Value 'zzz' in row 2 of column 'v' is not a valid number."
    )


def test_a_cell_of_spaces_is_not_empty_and_is_not_a_number(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["1", "   ", ""])
    assert assert_engine_error(store, headers, rows, num("greater_than", "0")) == (
        "Value '   ' in row 2 of column 'v' is not a valid number."
    )


@pytest.mark.parametrize("cells,bad,row", [
    (["1e5", "abc"], "abc", 2),
    (["abc", "1e5"], "abc", 1),
    (["1_000", "2", "NaN", "1e5"], "NaN", 3),
    (["\u00a05", "Infinity"], "Infinity", 2),
])
def test_a_bad_cell_comes_before_numbers_in_unusual_forms_whatever_their_place(tmp_path, cells, bad, row):
    store, headers, rows = make_store(tmp_path, cells=cells)
    assert assert_engine_error(store, headers, rows, num("greater_than", "0")) == (
        f"Value {bad!r} in row {row} of column 'v' is not a valid number."
    )


def test_non_finite_words_and_wrong_forms_are_bad_cells(tmp_path):
    for bad in ["NaN", "Infinity", "-Infinity", "0x10", "1,5", "5 5", "--5", "1e", ".", "+", "-", "5%", "$5"]:
        store, headers, rows = make_store(tmp_path, cells=["1", bad])
        assert assert_engine_error(store, headers, rows, num("greater_than", "0")) == (
            f"Value {bad!r} in row 2 of column 'v' is not a valid number."
        )


@pytest.mark.parametrize("bad", [
    "it's", 'say "hi"', "it's \"x\"", "tab\there", " x", "a\x01b", "back\\slash", "line\nbreak", "café",
    "日本", "\U0001f600", "x y", "\x7f", "a\\'b", "​z", "\r", "﻿z",
])
def test_the_cell_in_the_error_text_is_written_as_python_writes_it(tmp_path, bad):
    store, headers, rows = make_store(tmp_path, cells=["1", bad])
    text = assert_engine_error(store, headers, rows, num("greater_than", "0"))
    assert text == f"Value {bad!r} in row 2 of column 'v' is not a valid number."


def test_a_column_of_text_gives_the_error_at_its_first_cell(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["Total", "x", "y"])
    assert assert_engine_error(store, headers, rows, num("less_than", "5")) == (
        "Value 'Total' in row 1 of column 'v' is not a valid number."
    )


def test_the_row_in_the_error_is_the_position_in_the_table_the_step_reads_not_in_the_file(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["1", "2", "3", "bad", "5"])
    keep = plan_step("t", headers, {"op": "remove_top_rows", "count": 2})
    store.create_table_as_select("d1", keep.select_sql, expected_headers=keep.out_headers)
    derived_rows = rows[2:]
    text = assert_engine_error(store, headers, derived_rows, num("greater_than", "0"), table="d1", target="d2")
    assert text == "Value 'bad' in row 2 of column 'v' is not a valid number."  # row 4 in the file


# ---------------------------------------------------------------------------------------------
# unusual forms and the run cap: named refusals
# ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("odd", [
    "1e5", "1E+2", "1_000", "\t5", " 5\t", " 5", "5 ", "５", "٣", "5\n", "\n5",
    "12345678901234567890", "1234567890123456789", "0.0000000000000000001", "0.1234567890123456789", "1e-3",
])
def test_a_column_with_a_number_in_an_unusual_form_is_refused_by_name(tmp_path, odd):
    store, headers, rows = make_store(tmp_path, cells=["1", odd, "3"])
    for operator in OPERATORS:
        assert_named_refusal(store, headers, rows, num(operator, "2"), pq_plan.EXOTIC_NUMBER_TEXT)


def test_the_run_cap_refuses_by_name_and_a_run_within_the_cap_is_the_unusual_form_refusal(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["1e5", "1e6", "1e7", "2"])
    assert_named_refusal(store, headers, rows, num("greater_than", "1"), pq_plan.RUN_CAP_TEXT, run_cap=2)
    assert_named_refusal(store, headers, rows, num("greater_than", "1"), pq_plan.EXOTIC_NUMBER_TEXT, run_cap=3)
    assert_named_refusal(store, headers, rows, num("greater_than", "1"), pq_plan.EXOTIC_NUMBER_TEXT)
    facts = read_facts(store, "t", "v", run_cap=2)
    assert facts.run_capped and facts.first_bad_cell is None
    assert not read_facts(store, "t", "v", run_cap=3).run_capped


def test_the_cap_counts_repeated_cells_as_well(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["1e5"] * 5 + ["2"])
    assert read_facts(store, "t", "v", run_cap=4).run_capped
    assert not read_facts(store, "t", "v", run_cap=5).run_capped


# ---------------------------------------------------------------------------------------------
# the facts function
# ---------------------------------------------------------------------------------------------

def test_the_counts_treat_empty_as_null_or_the_empty_text_only(tmp_path):
    cells = ["5", " 5 ", "", None, "   ", "1e5", "abc", "-0", ".5", "5."]
    store, _, _ = make_store(tmp_path, cells=cells)
    facts = read_facts(store, "t", "v")
    assert facts.non_empty == 8  # the spaces-only cell counts; "" and NULL do not
    assert facts.safe == 5  # "5", " 5 ", "-0", ".5", "5."
    assert facts.first_bad_rn == 4 and facts.first_bad_cell == "   "
    assert facts.exotic == 0  # the first bad cell stops the scan before "1e5"


def test_the_safe_grammar_is_decided_on_the_whole_cell(tmp_path):
    safe = ["5", "+5", "-0", "5.", ".5", "+.5", "-.5", "  7  ", "007", "123456789012345678.123456789012345678",
            "999999999999999999", ".123456789012345678", "0.", "+0.000000000000000001"]
    not_safe = ["5\n", "\n5", " 5", "1e5", "1234567890123456789", "0.1234567890123456789", "٣", "５",
                " ", "+", "-", ".", "5 5", "5x", "x5", "5.5.5", "--5", "+-5", "1_0", "\t5"]
    store, _, _ = make_store(tmp_path, cells=safe + not_safe)
    facts = read_facts(store, "t", "v")
    assert (facts.non_empty, facts.safe) == (len(safe) + len(not_safe), len(safe))
    only_not_safe, _, _ = make_store(tmp_path, cells=not_safe)
    assert read_facts(only_not_safe, "t", "v").safe == 0


def test_a_cell_with_a_final_newline_is_not_safe_although_python_dollar_would_accept_it(tmp_path):
    import re

    assert re.match(pq_facts.SAFE_NUMBER_PATTERN, "5\n")  # Python's "$" also matches before a final newline
    store, headers, rows = make_store(tmp_path, cells=["5\n", "6"])
    facts = read_facts(store, "t", "v")
    assert (facts.non_empty, facts.safe, facts.exotic) == (2, 1, 1)
    assert_named_refusal(store, headers, rows, num("greater_than", "0"), pq_plan.EXOTIC_NUMBER_TEXT)


def test_every_safe_cell_casts_to_the_number_the_engine_reads(tmp_path):
    safe = ["5", "+5", "-0", "5.", ".5", "+.5", "-.5", "  7  ", "007", "123456789012345678.123456789012345678",
            "-999999999999999999.999999999999999999", ".123456789012345678", "0.", "+0.000000000000000001", "1.50"]
    store, _, _ = make_store(tmp_path, cells=safe)
    got = store.execute('SELECT "v", CAST(trim("v") AS DECIMAL(38,18)) FROM "t" ORDER BY "__rn"')
    for cell, cast in got:
        assert Decimal(cell.strip()) == cast, f"{cell!r}: the engine reads {Decimal(cell.strip())}, the store {cast}"


def test_the_scan_stops_at_the_first_unparseable_cell_and_closes_the_stream(tmp_path):
    store, _, _ = make_store(tmp_path, cells=["1e5", "abc", "1e6", "1e7"])
    query = numeric_facts_query("t", "v")
    seen: list[int] = []
    closed: list[bool] = []

    def stream():
        try:
            for rn, cell in store.execute(query.odd_sql):
                seen.append(rn)
                yield rn, cell
        finally:
            closed.append(True)

    facts = query.read(store.execute(query.counts_sql), stream)
    assert (facts.first_bad_rn, facts.first_bad_cell, facts.exotic) == (1, "abc", 1)
    assert seen == [0, 1] and closed == [True]


def test_the_odd_cells_come_in_row_order(tmp_path):
    store, _, _ = make_store(tmp_path, cells=["zzz", "1e5", "abc", "1e6"])
    assert [r[0] for r in store.execute(numeric_facts_query("t", "v").odd_sql)] == [0, 1, 2, 3]


def test_the_reader_parses_each_distinct_odd_cell_once(tmp_path, monkeypatch):
    store, _, _ = make_store(tmp_path, cells=["1e5"] * 4 + ["1e6"] * 3 + ["2"])
    calls: list[Any] = []
    real = transformations._parse_number
    monkeypatch.setattr(transformations, "_parse_number", lambda value: (calls.append(value), real(value))[1])
    facts = read_facts(store, "t", "v")
    assert facts.exotic == 7 and sorted(calls) == ["1e5", "1e6"]


def test_the_odd_cells_query_is_not_run_when_every_cell_is_safe(tmp_path):
    store, _, _ = make_store(tmp_path, cells=["1", "2", ""])
    query = numeric_facts_query("t", "v")

    def must_not_run():
        raise AssertionError("the odd-cells query ran although every non-empty cell is safe")

    facts = query.read(store.execute(query.counts_sql), must_not_run)
    assert (facts.non_empty, facts.safe, facts.first_bad_cell, facts.exotic) == (2, 2, None, 0)


def test_the_counts_query_must_return_one_row_of_two_numbers():
    with pytest.raises(ValueError):
        numeric_facts_query("t", "v").read([], lambda: [])


def test_facts_names_with_quotes_in_table_and_column_work(tmp_path):
    store = DuckStore(str(tmp_path / "q.db"))
    store.create_table('t"x', [('v"w', "text")])
    store.append_rows('t"x', [["5"], ["1e5"], ["abc"]])
    facts = read_facts(store, 't"x', 'v"w')
    assert (facts.non_empty, facts.safe, facts.first_bad_rn, facts.first_bad_cell) == (3, 1, 2, "abc")


# ---------------------------------------------------------------------------------------------
# facts that do not fit, and facts that went stale
# ---------------------------------------------------------------------------------------------

def test_facts_of_another_table_or_column_are_refused(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["1", "2"])
    store.create_table("other", [("id", "text"), ("v", "text")])
    store.append_rows("other", [["r0", "abc"]])
    wrong_table = read_facts(store, "other", "v")
    res = plan_step("t", headers, num("greater_than", "0"), facts=wrong_table)
    assert type(res) is PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT and res.expected_error is None
    wrong_column = NumericFacts("t", "id", 2, 2, None, None, 0, False)
    res = plan_step("t", headers, num("greater_than", "0"), facts=wrong_column)
    assert type(res) is PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT


def test_facts_that_call_a_good_cell_bad_are_refused_not_believed():
    facts = NumericFacts("t", "v", 1, 0, 0, "5", 0, False)
    res = plan_step("t", ["id", "v"], num("greater_than", "0"), facts=facts)
    assert type(res) is PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT


def test_stale_facts_make_the_build_fail_loudly_and_never_drop_a_row_quietly(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["1", "abc", "3"])
    stale = NumericFacts("t", "v", non_empty=3, safe=3, first_bad_rn=None, first_bad_cell=None, exotic=0,
                         run_capped=False)  # claims every cell is plain, which is no longer true
    plan = plan_step("t", headers, num("greater_than", "0"), facts=stale)
    assert isinstance(plan, PlanSql)
    with pytest.raises(Exception):
        store.create_table_as_select("out", plan.select_sql, expected_headers=plan.out_headers)
    assert not store.has_table("out")


# ---------------------------------------------------------------------------------------------
# the SQL shape: renumbering and order
# ---------------------------------------------------------------------------------------------

def test_the_result_keeps_the_row_order_and_a_dense_row_number(tmp_path):
    cells = ["9", "1", "8", "2", "7", "3"]
    store, headers, rows = make_store(tmp_path, cells=cells)
    r = assert_same(store, headers, rows, num("greater_than", "2"), [0, 2, 4, 5])
    assert r["rn"] == [0, 1, 2, 3]


def test_the_plan_reads_only_the_table_it_was_given(tmp_path):
    store, headers, rows = make_store(tmp_path, cells=["1", "2"])
    plan = plan_step("t", headers, num("greater_than", "1"), facts=read_facts(store, "t", "v"))
    assert isinstance(plan, PlanSql)
    assert '"t"' in plan.select_sql and plan.out_headers == headers
