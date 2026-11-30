"""Tests of the six date filters of analytics_studio/store/pq_plan.py (slice E2a-2, part S5a).

Every flow test compares the engine (apply_transformations, the reference) with the table the store really builds
(plan_step without facts, the date facts queries on the stored table, plan_step with the facts, then
create_table_as_select, then the stored table read back) and, for the plain cases, with a hand-written expected table.
"""

from __future__ import annotations

import copy
import dataclasses
from typing import Any

import pytest

from analytics_studio import transformations
from analytics_studio.file_import import ImportCandidate
from analytics_studio.store import DuckStore, pq_facts, pq_plan
from analytics_studio.store.pq_facts import DateFacts, NumericFacts, date_facts_query
from analytics_studio.store.pq_plan import PlanNeedsFacts, PlanRefusal, PlanSql, plan_step
from analytics_studio.transformations import apply_transformations

VALUE_OPERATORS = ["date_before", "date_after", "date_on_or_after", "date_on_or_before"]
OPERATORS = VALUE_OPERATORS + ["is_earliest", "is_latest"]
TYPE_ERROR = "can't compare offset-naive and offset-aware datetimes"
BAD_VALUE = "Transformation step 1 needs a valid date (yyyy-mm-dd) or datetime value."
NO_VALUE = "Transformation step 1 does not use a comparison value for this filter."
EXOTIC = "The column holds dates in a form the store cannot compare exactly yet."
EXTREME = "The column holds dates in a form the store cannot pick the earliest or latest of exactly yet."
CAP = "The column holds too many dates in unusual forms for the store to check yet."


def make_store(tmp_path, cells: list[Any] | None = None, table: str = "t"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    headers = ["id", "v"]
    store.create_table(table, [(h, "text") for h in headers])
    cells = [] if cells is None else cells
    if cells:
        store.append_rows(table, [[f"r{i}", c] for i, c in enumerate(cells)])
    return store, headers, [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]


def flt(operator: str, value: Any = None, column: str = "v") -> dict[str, Any]:
    if value is None:
        value = "" if operator.startswith("is_") else "2026-01-05"
    return {"op": "filter_rows", "column": column, "operator": operator, "value": value}


def read_facts(store: DuckStore, table: str, column: str, run_cap: int = pq_facts.DATE_RUN_CAP) -> DateFacts:
    query = date_facts_query(table, column)
    return query.read(
        store.execute(query.counts_sql), lambda: store.execute(f"{query.odd_sql} LIMIT {run_cap + 1}"), run_cap=run_cap
    )


def run_flow(store: DuckStore, headers: list[str], rows: list[dict[str, Any]], step: Any, *, table: str = "t",
             run_cap: int = pq_facts.DATE_RUN_CAP, target: str = "out") -> dict[str, Any]:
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
        out["needs"] = plan
        plan = plan_step(table, headers, copy.deepcopy(step), facts=read_facts(store, plan.table, plan.column, run_cap))
    out["plan"] = plan
    if isinstance(plan, PlanSql):
        store.create_table_as_select(target, plan.select_sql, expected_headers=plan.out_headers)
        raw = store.execute(f'SELECT "id", "v", "__rn" FROM "{target}" ORDER BY "__rn"')
        out["stored"] = [[("" if v is None else str(v)) for v in r[:-1]] for r in raw]
        out["rn"] = [r[-1] for r in raw]
        store.drop_table(target)
    return out


def want_rows(rows, ids: list[int]) -> list[list[str]]:
    return [[f"r{i}", "" if rows[i]["v"] is None else rows[i]["v"]] for i in ids]


def assert_same(store, headers, rows, step, ids: list[int], **kw) -> dict[str, Any]:
    r = run_flow(store, headers, rows, step, **kw)
    want = want_rows(rows, ids)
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


def assert_same_or_named_refusal(store, headers, rows, step, texts: tuple[str, ...], **kw) -> str:
    """The engine's answer or error is the reference: the store may refuse by name where the engine succeeds."""
    r = run_flow(store, headers, rows, step, **kw)
    plan = r["plan"]
    if r["engine"][0] == "err":
        assert isinstance(plan, PlanRefusal) and plan.expected_error == r["engine"][1], f"{plan!r} vs {r['engine']}"
        return "error"
    if isinstance(plan, PlanSql):
        assert r["stored"] == r["engine"][1], f"stored {r['stored']} != engine {r['engine'][1]} for {step!r}"
        return "same"
    assert isinstance(plan, PlanRefusal) and plan.expected_error is None and plan.reason in texts, f"{plan!r}"
    return "refused"


BASE = [
    "2026-01-04", "2026-01-05", "2026-01-05 10:00:00", "2026-01-06", "", "abc", "2026-02-30", "0000-01-01",
    "  2026-01-05 00:00:00.000  ",
]


# ---------------------------------------------------------------------------------------------
# the facts-pending result and the pre-checks
# ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("operator", OPERATORS)
def test_every_date_operator_without_facts_asks_for_the_date_facts_of_its_column(operator):
    res = plan_step("t", ["id", "v"], flt(operator))
    assert isinstance(res, PlanNeedsFacts) and isinstance(res, PlanRefusal)
    assert (res.table, res.column, res.kind) == ("t", "v", "date_column")
    assert res.expected_error is None
    assert res.reason == f"Filter operator {operator!r} {pq_plan.NEEDS_TYPED_COLUMN_TEXT}"


def test_the_date_operators_are_not_in_the_text_or_numeric_lists_and_the_numeric_kind_is_unchanged():
    assert set(pq_plan.DATE_FILTER_OPERATORS) == set(OPERATORS)
    assert not set(OPERATORS) & (set(pq_plan.TEXT_FILTER_OPERATORS) | set(pq_plan.NUMERIC_FILTER_OPERATORS))
    res = plan_step("t", ["id", "v"], flt("greater_than", "5"))
    assert isinstance(res, PlanNeedsFacts) and res.kind == "numeric_column"


def engine_text(step: Any) -> str:
    try:
        apply_transformations(ImportCandidate("csv", ["id", "v"], [], {}, []), [copy.deepcopy(step)])
    except Exception as exc:
        return str(exc)
    raise AssertionError(f"the engine accepted {step!r}")


@pytest.mark.parametrize("value", ["abc", "", " ", "2026-1-5", "2026-02-30", "0000-01-01", "2026-01-05 25:00", "5", None])
@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_a_value_that_is_no_date_gives_the_engines_text_with_or_without_facts(operator, value):
    step = flt(operator, "x")
    step["value"] = value
    want = engine_text(step)
    assert want == (BAD_VALUE if isinstance(value, str) else "Transformation step 1 values must be strings.")
    for facts in (None, DateFacts("t", "v", 1, 0, 0, False)):
        res = plan_step("t", ["id", "v"], copy.deepcopy(step), facts=facts)
        assert type(res) is PlanRefusal and res.expected_error == want and res.reason == want


def test_the_value_text_comes_before_the_missing_column_text_and_the_header_refusal():
    res = plan_step("t", ["id", "v"], flt("date_before", "abc", column="zz"))
    assert res.expected_error == BAD_VALUE
    res = plan_step("t", ["id", "__v"], flt("date_before", "abc", column="__v"))
    assert res.expected_error == BAD_VALUE


@pytest.mark.parametrize("operator", ["is_earliest", "is_latest"])
@pytest.mark.parametrize("value", ["2026-01-05", "x", "5", " "])
def test_earliest_and_latest_with_a_value_give_the_engines_text(operator, value):
    step = flt(operator, value)
    want = engine_text(step)
    assert want == NO_VALUE
    for facts in (None, DateFacts("t", "v", 1, 0, 0, False)):
        res = plan_step("t", ["id", "v"], copy.deepcopy(step), facts=facts)
        assert type(res) is PlanRefusal and res.expected_error == want


def test_a_parameter_gives_the_engines_text_for_every_date_operator():
    for operator in OPERATORS:
        step = {**flt(operator), "parameter": "p"}
        want = engine_text(step)
        res = plan_step("t", ["id", "v"], copy.deepcopy(step))
        assert type(res) is PlanRefusal and res.expected_error == want, operator


def test_the_other_pre_checks_keep_their_normal_answers():
    headers = ["id", "v"]
    for operator in OPERATORS:
        assert plan_step("t", headers, flt(operator, column="zz")).expected_error == "Column 'zz' does not exist."
        extra = {**flt(operator), "extra": 1}
        assert plan_step("t", headers, extra).expected_error is not None
        res = plan_step("t", ["id", "__v"], flt(operator, column="__v"))
        assert type(res) is PlanRefusal and res.expected_error is None and "starts with '__'" in res.reason
    for spelled in ("Date_Before", "date before", "DATE_BEFORE"):
        step = {**flt("date_before"), "operator": spelled}
        assert plan_step("t", headers, step).expected_error == engine_text(step)


def test_plan_step_is_pure_and_needs_no_store():
    facts = DateFacts("nowhere", "v", safe_ok=2, odd_naive=0, odd_aware=0, capped=False)
    step, headers = flt("date_before", "2026-01-05"), ["id", "v"]
    before = (copy.deepcopy(step), list(headers))
    first = plan_step("nowhere", headers, step, facts=facts)
    second = plan_step("nowhere", headers, step, facts=facts)
    assert isinstance(first, PlanSql) and first == second
    assert first.facts is facts  # the plan carries the facts it used
    assert (step, headers) == before
    assert plan_step("nowhere", headers, step) == plan_step("nowhere", headers, step)


# ---------------------------------------------------------------------------------------------
# the four value operators on safe cells
# ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("operator, ids", [
    ("date_before", [0]),
    ("date_after", [2, 3]),
    ("date_on_or_after", [1, 2, 3, 8]),
    ("date_on_or_before", [0, 1, 8]),
    ("is_earliest", [0]),
    ("is_latest", [3]),
])
def test_each_operator_keeps_the_hand_checked_rows_and_drops_empty_unparseable_and_impossible_cells(tmp_path, operator, ids):
    store, headers, rows = make_store(tmp_path, BASE)
    assert_same(store, headers, rows, flt(operator), ids)


def test_a_date_value_means_midnight_and_the_time_of_a_cell_counts(tmp_path):
    cells = ["2026-01-05 00:00:00", "2026-01-05 00:00:00.000001", "2026-01-04 23:59:59.999999", "2026-01-05"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("date_after", "2026-01-05"), [1])
    assert_same(store, headers, rows, flt("date_on_or_before", "2026-01-05"), [0, 2, 3])
    assert_same(store, headers, rows, flt("date_before", "2026-01-05 00:00:00.000001"), [0, 2, 3])
    assert_same(store, headers, rows, flt("date_on_or_after", "2026-01-05 00:00:00.000001"), [1])


@pytest.mark.parametrize("value", [
    "2026-01-05", "  2026-01-05  ", "2026-01-05\n", "\t2026-01-05\r\n", "2026-01-05 00:00", "2026-01-05T00:00:00.000000",
    "20260105", "2026-W02-1", "2026-01-05T10", "2026-01-05Z", "2026-01-06+04:00", "2026-01-05T24:00:00", "2026-01-05t10:00",
    "2026-01-05 10:00:00.1234567", "0001-01-01", "9999-12-31",
])
@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_the_value_literal_is_the_engines_parsed_value_never_the_text(tmp_path, operator, value):
    store, headers, rows = make_store(tmp_path, ["2026-01-04", "2026-01-05", "2026-01-05 10:00", "2026-01-06", "2026-01-06 04:00", "0001-01-01", "9999-12-31"])
    r = run_flow(store, headers, rows, flt(operator, value))
    if r["engine"][0] == "err":  # a value the engine rejects: its own text
        assert r["plan"].expected_error == r["engine"][1]
    else:
        assert isinstance(r["plan"], PlanSql) and r["stored"] == r["engine"][1], (value, r["plan"])
        assert f"'{value}'" not in r["plan"].select_sql and f"'{value.strip()}'" not in r["plan"].select_sql


def test_year_0001_and_9999_are_compared_and_year_0000_is_ignored(tmp_path):
    cells = ["0001-01-01", "9999-12-31 23:59:59.999999", "0000-01-01", "0000-12-31 10:00", "2026-01-05"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("date_before", "2026-01-05"), [0])
    assert_same(store, headers, rows, flt("date_after", "2026-01-05"), [1])
    assert_same(store, headers, rows, flt("is_earliest"), [0])
    assert_same(store, headers, rows, flt("is_latest"), [1])
    assert_same(store, headers, rows, flt("date_on_or_before", "0001-01-01"), [0])


def test_leap_days_are_dates_and_the_days_that_are_not_leap_days_are_dropped(tmp_path):
    cells = ["2024-02-29", "2023-02-29", "1900-02-29", "2000-02-29", "2026-02-29", "2026-04-31", "0004-02-29"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("date_on_or_after", "0001-01-01"), [0, 3, 6])
    assert_same(store, headers, rows, flt("is_latest"), [0])
    assert_same(store, headers, rows, flt("is_earliest"), [6])


def test_impossible_times_in_the_safe_form_are_dropped_not_refused(tmp_path):
    cells = ["2026-01-05 23:59:60", "2026-01-05 10:60", "2026-01-05 10:00:60", "2026-01-05 23:59:59", "2026-01-05 10:99"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("date_on_or_after", "2026-01-05"), [3])
    assert_same(store, headers, rows, flt("is_earliest"), [3])


def test_hour_24_is_a_form_the_store_refuses_by_name_where_the_engine_reads_it(tmp_path):
    store, headers, rows = make_store(tmp_path, ["2026-01-04", "2026-01-05T24:00:00"])
    if transformations._parse_row_date_or_datetime("2026-01-05T24:00:00") is None:
        pytest.skip("this Python does not read hour 24")
    for operator in VALUE_OPERATORS:
        assert_named_refusal(store, headers, rows, flt(operator, "2026-01-05"), EXOTIC)
    for operator in ("is_earliest", "is_latest"):
        assert_named_refusal(store, headers, rows, flt(operator), EXTREME)


@pytest.mark.parametrize("digits", ["1", "12", "123", "1234", "12345", "123456", "1234567", "12345678", "123456789"])
@pytest.mark.parametrize("operator", OPERATORS)
def test_fractions_of_one_to_nine_digits_are_the_engines_answer_or_a_named_refusal(tmp_path, operator, digits):
    cells = ["2026-01-04", f"2026-01-05 10:00:00.{digits}", f"2026-01-05T10:00:00.{digits}", "2026-01-06"]
    store, headers, rows = make_store(tmp_path, cells)
    outcome = assert_same_or_named_refusal(store, headers, rows, flt(operator, "2026-01-05 10:00:00"), (EXOTIC, EXTREME))
    if digits in ("3", "6"):
        assert outcome == "same"  # three and six digits are in the safe form: never refused


def test_a_safe_fraction_keeps_its_exact_microseconds(tmp_path):
    cells = ["2026-01-05 10:00:00.123", "2026-01-05 10:00:00.123456", "2026-01-05 10:00:00.123457", "2026-01-05 10:00:00.122999"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("date_after", "2026-01-05 10:00:00.123456"), [2])
    assert_same(store, headers, rows, flt("date_on_or_before", "2026-01-05 10:00:00.123"), [0, 3])


@pytest.mark.parametrize("cell", [
    "20260105", "2026-W01-1", "2026-01-05T10", "2026-01-05Z", "2026-01-06+04:00", "2026-01-05t10:00", "2026-01-05\n",
    " 2026-01-05 ", "2026-01-05\t", "2026-01-05x10:00",
])
def test_an_unusual_naive_form_is_refused_by_name_where_the_engine_reads_it(tmp_path, cell):
    if transformations._parse_row_date_or_datetime(cell) is None:
        pytest.skip("this Python does not read that form")
    store, headers, rows = make_store(tmp_path, ["2026-01-04", cell, "2026-01-06"])
    for operator in VALUE_OPERATORS:
        assert_named_refusal(store, headers, rows, flt(operator, "2026-01-05"), EXOTIC)
    assert_named_refusal(store, headers, rows, flt("is_earliest"), EXTREME)
    assert_named_refusal(store, headers, rows, flt("is_latest"), EXTREME)


def test_unusual_cells_the_engine_does_not_read_are_ignored_not_refused(tmp_path):
    cells = ["2026-01-04", "abc", "2026-1-5", "05/01/2026", "٢٠٢٦-٠١-٠٥", "x 2026-01-05", "2026", "   ", "2026-01-06"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("date_after", "2026-01-04"), [8])
    assert_same(store, headers, rows, flt("is_latest"), [8])
    assert_same(store, headers, rows, flt("is_earliest"), [0])


# ---------------------------------------------------------------------------------------------
# aware against naive: an ENGINE ERROR, carried with the engine's text
# ---------------------------------------------------------------------------------------------

AWARE_CELLS = ["2026-01-05T10:00:00Z", "2026-01-05 10:00:00+04:00", "2026-01-05T00:00:00-05:00"]


@pytest.mark.parametrize("position", [0, 1, 2])
@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_a_naive_value_meets_an_aware_cell_anywhere_in_the_column(tmp_path, operator, position):
    cells = ["2026-01-04", "2026-01-06", "abc"]
    cells.insert(position, "2026-01-05T10:00:00Z")
    store, headers, rows = make_store(tmp_path, cells)
    assert assert_engine_error(store, headers, rows, flt(operator, "2026-01-05")) == TYPE_ERROR


@pytest.mark.parametrize("cell", AWARE_CELLS)
@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_an_aware_value_meets_a_naive_cell(tmp_path, operator, cell):
    store, headers, rows = make_store(tmp_path, [cell, "2026-01-04"])
    assert assert_engine_error(store, headers, rows, flt(operator, "2026-01-06T00:00:00Z")) == TYPE_ERROR


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_an_aware_value_meets_an_unusual_naive_cell_too(tmp_path, operator):
    store, headers, rows = make_store(tmp_path, ["2026-01-05T10:00:00Z", "20260105"])
    if transformations._parse_row_date_or_datetime("20260105") is None:
        pytest.skip("this Python does not read that form")
    assert assert_engine_error(store, headers, rows, flt(operator, "2026-01-06T00:00:00Z")) == TYPE_ERROR


@pytest.mark.parametrize("operator", ["is_earliest", "is_latest"])
@pytest.mark.parametrize("naive", ["2026-01-04", "2026-01-04 10:00:00.5", "  2026-01-04  "])
def test_earliest_and_latest_on_a_mix_of_naive_and_aware_cells(tmp_path, operator, naive):
    store, headers, rows = make_store(tmp_path, [naive, "2026-01-05T10:00:00+04:00", "abc"])
    assert assert_engine_error(store, headers, rows, flt(operator)) == TYPE_ERROR


def test_the_type_error_text_is_the_plans_constant_and_a_refusal_that_claims_it(tmp_path):
    assert pq_plan.DATE_TYPE_ERROR_TEXT == TYPE_ERROR
    store, headers, rows = make_store(tmp_path, ["2026-01-05T10:00:00Z", "2026-01-04"])
    plan = run_flow(store, headers, rows, flt("date_before"))["plan"]
    assert type(plan) is PlanRefusal and plan.reason == TYPE_ERROR and plan.expected_error == TYPE_ERROR


def test_an_aware_value_with_only_aware_cells_is_refused_by_name(tmp_path):
    store, headers, rows = make_store(tmp_path, ["2026-01-05T10:00:00Z", "abc", "2026-01-06T10:00:00+04:00"])
    for operator in VALUE_OPERATORS:
        assert_named_refusal(store, headers, rows, flt(operator, "2026-01-06T00:00:00Z"), EXOTIC)


def test_an_aware_value_with_nothing_parseable_in_the_column_gives_an_empty_table(tmp_path):
    store, headers, rows = make_store(tmp_path, ["abc", "2026-02-30", "", "0000-01-01", "2026"])
    for operator in VALUE_OPERATORS:
        assert_same(store, headers, rows, flt(operator, "2026-01-06T00:00:00Z"), [])


def test_a_naive_value_ignores_cells_that_do_not_parse_even_next_to_aware_looking_text(tmp_path):
    store, headers, rows = make_store(tmp_path, ["2026-01-04", "Z", "+04:00", "2026-13-01T10:00:00Z", "2026-01-06"])
    assert_same(store, headers, rows, flt("date_after", "2026-01-05"), [4])


def test_earliest_and_latest_on_only_aware_cells_are_refused_by_name(tmp_path):
    store, headers, rows = make_store(tmp_path, ["2026-01-05T10:00:00Z", "2026-01-06T10:00:00Z"])
    assert_named_refusal(store, headers, rows, flt("is_earliest"), EXTREME)
    assert_named_refusal(store, headers, rows, flt("is_latest"), EXTREME)


AWARE_DISTINCT = ["2026-01-05T10:00:00Z", "2026-01-06T10:00:00Z", "2026-01-07T10:00:00Z", "2026-01-08T10:00:00Z"]


def test_the_type_error_is_given_even_when_the_scan_hit_the_cap_if_it_is_certain(tmp_path):
    # The scan has no order promise: every unusual cell here is aware, so any two of them prove the TypeError.
    store, headers, rows = make_store(tmp_path, AWARE_DISTINCT + ["2026-01-04"])
    r = run_flow(store, headers, rows, flt("date_before", "2026-01-05"), run_cap=2)
    assert r["engine"][0] == "err" and r["plan"].expected_error == r["engine"][1] == TYPE_ERROR
    # likewise an aware value against safe naive cells, and earliest or latest (safe cells are naive, any aware one proves it)
    r = run_flow(store, headers, rows, flt("date_before", "2026-01-05T00:00:00Z"), run_cap=2)
    assert r["engine"][0] == "err" and r["plan"].expected_error == r["engine"][1] == TYPE_ERROR
    r = run_flow(store, headers, rows, flt("is_earliest"), run_cap=2)
    assert r["engine"][0] == "err" and r["plan"].expected_error == r["engine"][1] == TYPE_ERROR


def test_the_cap_refusal_is_given_where_the_type_error_is_not_proved_by_the_scanned_cells(tmp_path):
    # The written exception (plan 12.2 point 1b): more distinct unusual cells than the cap, none of the scanned ones
    # decides. Facts of a capped scan that saw only unparseable cells: the plan cannot know what lies beyond.
    facts = DateFacts("t", "v", safe_ok=1, odd_naive=0, odd_aware=0, capped=True, non_empty=9, odd_ignored=2)
    for operator in ("date_before", "is_latest"):
        res = plan_step("t", ["id", "v"], flt(operator), facts=facts)
        assert type(res) is PlanRefusal and res.reason == CAP and res.expected_error is None


# ---------------------------------------------------------------------------------------------
# earliest and latest
# ---------------------------------------------------------------------------------------------

def test_ties_keep_every_row_in_the_original_order(tmp_path):
    cells = ["2026-01-09", "2026-01-05", "2026-01-05 00:00:00", "x", "2026-01-09T00:00", "2026-01-05T00:00:00.000000", "2026-01-07"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("is_earliest"), [1, 2, 5])
    assert_same(store, headers, rows, flt("is_latest"), [0, 4])


def test_earliest_and_latest_of_a_single_cell_and_of_no_cell(tmp_path):
    store, headers, rows = make_store(tmp_path / "one", ["2026-01-05"])
    assert_same(store, headers, rows, flt("is_earliest"), [0])
    assert_same(store, headers, rows, flt("is_latest"), [0])
    store, headers, rows = make_store(tmp_path / "none", ["abc", "", "2026-02-30", "0000-01-01"])
    assert_same(store, headers, rows, flt("is_earliest"), [])
    assert_same(store, headers, rows, flt("is_latest"), [])
    store, headers, rows = make_store(tmp_path / "empty", [])
    assert_same(store, headers, rows, flt("is_earliest"), [])
    assert_same(store, headers, rows, flt("date_before", "2026-01-05"), [])


def test_earliest_uses_every_safe_cell_even_one_the_value_operators_would_not_keep(tmp_path):
    cells = ["2026-06-01", "0001-01-01", "2026-06-02"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("is_earliest"), [1])
    assert_same(store, headers, rows, flt("date_before", "0001-01-02"), [1])


def test_a_calendar_failure_in_the_safe_form_never_becomes_the_earliest_or_latest(tmp_path):
    cells = ["2026-02-30", "2026-01-05", "2026-13-01", "2026-01-05 23:59:60"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("is_earliest"), [1])
    assert_same(store, headers, rows, flt("is_latest"), [1])


def test_earliest_with_an_unusual_naive_cell_is_refused_by_name_even_when_it_would_not_be_the_earliest(tmp_path):
    if transformations._parse_row_date_or_datetime("20260105") is None:
        pytest.skip("this Python does not read that form")
    store, headers, rows = make_store(tmp_path, ["2026-01-01", "20260105"])
    assert_named_refusal(store, headers, rows, flt("is_earliest"), EXTREME)
    assert_named_refusal(store, headers, rows, flt("is_latest"), EXTREME)


def test_earliest_ignores_an_unusual_cell_the_engine_does_not_read(tmp_path):
    store, headers, rows = make_store(tmp_path, ["2026-01-02", "2026-1-1", "abc", "2026-01-03"])
    assert_same(store, headers, rows, flt("is_earliest"), [0])
    assert_same(store, headers, rows, flt("is_latest"), [3])


# ---------------------------------------------------------------------------------------------
# empty cells, NULL, number columns, chains
# ---------------------------------------------------------------------------------------------

def test_empty_and_null_cells_never_match_any_operator(tmp_path):
    cells = [None, "", "2026-01-05", None, ""]
    store, headers, rows = make_store(tmp_path, cells)
    for operator, ids in [("date_before", []), ("date_after", []), ("date_on_or_after", [2]), ("date_on_or_before", [2]),
                          ("is_earliest", [2]), ("is_latest", [2])]:
        assert_same(store, headers, rows, flt(operator), ids)


def test_a_column_of_numbers_gives_the_engines_empty_table(tmp_path):
    store, headers, rows = make_store(tmp_path, ["5", "10", "2.5", "-3", "", "1e3"])
    for operator in OPERATORS:
        assert_same(store, headers, rows, flt(operator), [])


def test_a_column_of_eight_digit_numbers_is_refused_by_name_because_the_engine_reads_them_as_dates(tmp_path):
    if transformations._parse_row_date_or_datetime("20260105") is None:
        pytest.skip("this Python does not read that form")
    store, headers, rows = make_store(tmp_path, ["20260105", "20260106"])
    assert_named_refusal(store, headers, rows, flt("date_after", "2026-01-01"), EXOTIC)


def test_a_date_filter_after_a_step_that_dropped_rows_renumbers_from_the_derived_table(tmp_path):
    cells = ["2026-01-09", "2026-01-01", "2026-01-05", "2026-01-03", "2026-01-07", "2026-01-02"]
    store, headers, rows = make_store(tmp_path, cells)
    drop = plan_step("t", headers, {"op": "remove_top_rows", "count": 2})
    store.create_table_as_select("d1", drop.select_sql, expected_headers=drop.out_headers)
    kept = rows[2:]
    for operator, ids in [("date_before", ["r2", "r3", "r5"]), ("is_earliest", ["r5"]), ("is_latest", ["r4"])]:
        step = flt(operator, "2026-01-06" if operator == "date_before" else "")
        r = run_flow(store, headers, kept, step, table="d1")
        assert r["engine"][0] == "ok" and [row[0] for row in r["engine"][1]] == ids, (operator, r["engine"])
        assert r["stored"] == r["engine"][1] and r["rn"] == list(range(len(ids))), (operator, r["stored"], r["rn"])


def test_the_extreme_is_taken_over_the_table_the_plan_reads_not_over_an_older_one(tmp_path):
    store, headers, rows = make_store(tmp_path, ["2026-01-01", "2026-01-09", "2026-01-05"])
    keep = plan_step("t", headers, {"op": "keep_top_rows", "count": 1})
    store.create_table_as_select("d1", keep.select_sql, expected_headers=keep.out_headers)
    assert_same(store, headers, rows[:1], flt("is_latest"), [0], table="d1")


# ---------------------------------------------------------------------------------------------
# the facts the plan is given
# ---------------------------------------------------------------------------------------------

def good(**kw) -> DateFacts:
    base = dict(table="t", column="v", safe_ok=2, odd_naive=0, odd_aware=0, capped=False, non_empty=2)
    base.update(kw)
    return DateFacts(**base)


@pytest.mark.parametrize("operator", OPERATORS)
@pytest.mark.parametrize("facts", [
    good(table="other"), good(column="id"), good(safe_ok=-1), good(odd_naive=-1), good(odd_aware=-1),
    good(safe_ok=3, non_empty=2), good(odd_naive=1, odd_aware=1, non_empty=3), good(safe_ok=True),
    good(capped=1), good(capped=None),
    NumericFacts("t", "v", 2, 2, None, None, 0, False),
    object(),
])
def test_facts_for_another_table_or_column_or_with_numbers_that_do_not_fit_are_refused_as_a_mismatch(operator, facts):
    res = plan_step("t", ["id", "v"], flt(operator), facts=facts)
    assert type(res) is PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT and res.expected_error is None


def test_a_facts_object_with_no_non_empty_count_is_still_accepted():
    res = plan_step("t", ["id", "v"], flt("date_before"), facts=good(non_empty=None))
    assert isinstance(res, PlanSql)


@pytest.mark.parametrize("operator", OPERATORS)
def test_a_capped_scan_refuses_by_name_and_never_silently_passes(operator):
    res = plan_step("t", ["id", "v"], flt(operator), facts=good(capped=True))
    assert type(res) is PlanRefusal and res.reason == CAP and res.expected_error is None


def test_the_run_cap_through_the_whole_flow(tmp_path):
    store, headers, rows = make_store(tmp_path, ["20260101", "20260102", "20260103", "20260104"] * 3 + ["2026-01-04"])
    if transformations._parse_row_date_or_datetime("20260105") is None:
        pytest.skip("this Python does not read that form")
    assert_named_refusal(store, headers, rows, flt("date_before"), CAP, run_cap=3)
    assert_named_refusal(store, headers, rows, flt("is_latest"), CAP, run_cap=3)
    assert_named_refusal(store, headers, rows, flt("date_before"), EXOTIC, run_cap=4)  # exactly at the cap: not capped


def test_a_placeholder_written_many_times_is_one_cell_for_the_cap(tmp_path):
    store, headers, rows = make_store(tmp_path, ["-"] * 40 + ["N/A"] * 40 + ["2026-01-04"] * 3 + ["2026-01-06"])
    assert_same(store, headers, rows, flt("date_before", "2026-01-05"), [80, 81, 82], run_cap=2)
    assert_same(store, headers, rows, flt("is_latest"), [83], run_cap=2)
    assert_named_refusal(store, headers, rows, flt("date_before", "2026-01-05"), CAP, run_cap=1)


def test_110000_placeholders_and_110000_safe_dates_give_rows_at_the_real_cap(tmp_path):
    cells = ["-", "2026-01-04"] * 110_000
    store, headers, rows = make_store(tmp_path, cells)
    plan = plan_step("t", headers, flt("date_before", "2026-01-05"))
    facts = read_facts(store, plan.table, plan.column)
    assert facts.capped is False and facts.odd_ignored == 1 and facts.safe_ok == 110_000
    res = plan_step("t", headers, flt("date_before", "2026-01-05"), facts=facts)
    assert type(res) is PlanSql
    store.create_table_as_select("out", res.select_sql, expected_headers=res.out_headers)
    assert store.execute('SELECT count(*), min("__rn"), max("__rn") FROM "out"') == [(110_000, 0, 109_999)]
    store.drop_table("out")


def test_the_cap_refusal_names_a_case_where_the_engine_succeeds_with_unparseable_odd_cells(tmp_path):
    store, headers, rows = make_store(tmp_path, ["abc", "def", "ghi", "2026-01-04"])
    assert_named_refusal(store, headers, rows, flt("date_before", "2026-01-05"), CAP, run_cap=2)
    assert_same(store, headers, rows, flt("date_before", "2026-01-05"), [3], run_cap=3)


# ---------------------------------------------------------------------------------------------
# the SQL
# ---------------------------------------------------------------------------------------------

def test_the_comparison_is_a_case_on_the_safe_test_with_a_cast_and_the_literal_from_the_parsed_value():
    res = plan_step("t", ["id", "v"], flt("date_before", " 20260105 "), facts=good())
    assert isinstance(res, PlanSql)
    sql = res.select_sql
    assert "CAST('2026-01-05 00:00:00.000000' AS TIMESTAMP)" in sql
    assert "regexp_full_match" in sql and "CASE WHEN" in sql and "ELSE false END" in sql
    assert "20260105" not in sql


def test_earliest_and_latest_use_a_scalar_aggregate_over_the_safe_cells_of_the_same_table():
    low = plan_step("t", ["id", "v"], flt("is_earliest"), facts=good()).select_sql
    high = plan_step("t", ["id", "v"], flt("is_latest"), facts=good()).select_sql
    assert "min(" in low and "max(" not in low
    assert "max(" in high and "min(" not in high
    assert 'FROM "t")' in low


def test_the_new_rn_is_renumbered_dense_through_the_usual_row_select():
    sql = plan_step("t", ["id", "v"], flt("date_before"), facts=good()).select_sql
    assert 'row_number() OVER (ORDER BY "__rn") - 1 AS BIGINT) AS "__rn"' in sql and sql.endswith('ORDER BY "__rn"')


def test_the_headers_come_out_unchanged_and_a_column_with_odd_characters_is_quoted(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "q.db"))
    headers = ["id", 'd "x"', "Date value"]
    store.create_table("t", [(h, "text") for h in headers])
    store.append_rows("t", [["a", "q", "2026-01-04"], ["b", "q", "2026-01-06"]])
    facts = read_facts(store, "t", "Date value")
    res = plan_step("t", headers, flt("date_after", "2026-01-05", column="Date value"), facts=facts)
    assert isinstance(res, PlanSql) and res.out_headers == headers
    store.create_table_as_select("out", res.select_sql, expected_headers=res.out_headers)
    assert store.execute('SELECT "id", "Date value" FROM "out" ORDER BY "__rn"') == [("b", "2026-01-06")]


def test_a_stale_fact_cannot_make_the_store_drop_a_safe_row_or_keep_an_unsafe_one(tmp_path):
    # the facts were read before a row was added: the new row is a safe cell and is judged by the CASE, row by row
    store, headers, rows = make_store(tmp_path, ["2026-01-04"])
    stale = read_facts(store, "t", "v")
    store.append_rows("t", [["r1", "2026-01-06"], ["r2", "abc"], ["r3", "2026-02-30"]])
    res = plan_step("t", headers, flt("date_after", "2026-01-05"), facts=stale)
    store.create_table_as_select("out", res.select_sql, expected_headers=res.out_headers)
    assert store.execute('SELECT "id" FROM "out" ORDER BY "__rn"') == [("r1",)]


def test_every_try_cast_is_only_the_calendar_test_never_part_of_the_comparison():
    for operator in OPERATORS:
        sql = plan_step("t", ["id", "v"], flt(operator), facts=good()).select_sql
        stripped = sql.replace('TRY_CAST(trim("v") AS TIMESTAMP) IS NOT NULL', "")
        assert "TRY_CAST" not in stripped, operator


def test_the_facts_dataclass_is_frozen_and_the_plan_never_changes_it():
    facts = good()
    plan_step("t", ["id", "v"], flt("date_before"), facts=facts)
    with pytest.raises(dataclasses.FrozenInstanceError):
        facts.safe_ok = 5  # type: ignore[misc]
    assert facts == good()


def test_plain_spaces_around_a_cell_are_trimmed_before_the_cast(tmp_path):
    cells = ["  2026-01-06  ", " 2026-01-04 10:00:00 ", "2026-01-05   ", "   2026-01-07"]
    store, headers, rows = make_store(tmp_path, cells)
    assert_same(store, headers, rows, flt("date_after", "2026-01-05"), [0, 3])
    assert_same(store, headers, rows, flt("date_on_or_after", "2026-01-05"), [0, 2, 3])
    assert_same(store, headers, rows, flt("is_earliest"), [1])
    assert_same(store, headers, rows, flt("is_latest"), [3])
