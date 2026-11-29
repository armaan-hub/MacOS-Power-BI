"""Hardening of the numeric filter plan (slice E2a-2 part S2, Part 0): facts that do not add up are refused by name."""

from __future__ import annotations

import dataclasses

import pytest

from analytics_studio.store import pq_plan
from analytics_studio.store.pq_facts import NumericFacts
from analytics_studio.store.pq_plan import PlanRefusal, PlanSql, plan_step

HEADERS = ["id", "v"]


def facts(**changes) -> NumericFacts:
    base = NumericFacts(
        table="t", column="v", non_empty=3, safe=3, first_bad_rn=None, first_bad_cell=None, exotic=0, run_capped=False
    )
    return dataclasses.replace(base, **changes)


def step(operator: str = "greater_than") -> dict:
    return {"op": "filter_rows", "column": "v", "operator": operator, "value": "1"}


@pytest.mark.parametrize("operator", pq_plan.NUMERIC_FILTER_OPERATORS)
def test_honest_facts_still_plan_sql_or_name_the_unusual_form(operator):
    assert isinstance(plan_step("t", HEADERS, step(operator), facts=facts()), PlanSql)
    res = plan_step("t", HEADERS, step(operator), facts=facts(safe=2, exotic=1))
    assert type(res) is PlanRefusal and res.reason == pq_plan.EXOTIC_NUMBER_TEXT  # counts that add up: the named refusal


def test_a_cell_that_is_neither_safe_nor_counted_as_unusual_is_refused_not_dropped():
    # Facts as the reader would give them for ["1e-19", "1", "2"] if the odd cell were lost: 3 non-empty, 2 safe, 0 unusual.
    res = plan_step("t", HEADERS, step(), facts=facts(non_empty=3, safe=2, exotic=0))
    assert type(res) is PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT and res.expected_error is None


def test_more_unusual_cells_than_the_counts_allow_is_refused():
    res = plan_step("t", HEADERS, step(), facts=facts(non_empty=3, safe=3, exotic=1))
    assert type(res) is PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT


def test_a_bad_cell_without_its_row_is_a_refusal_not_a_type_error():
    res = plan_step("t", HEADERS, step(), facts=facts(first_bad_cell="abc", first_bad_rn=None))
    assert type(res) is PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT and res.expected_error is None


def test_a_bad_cell_with_its_row_keeps_the_engine_text():
    res = plan_step("t", HEADERS, step(), facts=facts(non_empty=3, safe=1, exotic=1, first_bad_cell="abc", first_bad_rn=2))
    assert type(res) is PlanRefusal and res.expected_error == "Value 'abc' in row 3 of column 'v' is not a valid number."
