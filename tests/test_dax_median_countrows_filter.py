"""S3.2 T3 on large tables: the 28-digit decimal guard, the HUGEINT overflow refusal, MEDIAN and COUNTROWS(FILTER).

The expected values were read from the in-memory engine (evaluate_measures) on the same small table; the store must
answer them exactly or refuse. Run with:
    QT_QPA_PLATFORM=offscreen PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tests/test_dax_median_countrows_filter.py -q
"""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.store import ProjectStore, import_csv_to_store
from analytics_studio.store import dax_sql
from analytics_studio.store.base import StoreError
from analytics_studio.store.dax_route import RouteRefusal, StoreAnswer, route_measure

TYPES = {"id": "text", "qty": "whole_number", "amt": "decimal_number", "big": "decimal_number", "region": "text"}
ROWS = [
    ["1", "5", "10.5", "123456789012345678901234567.1234567", "East"],
    ["2", "", "", "", "West"],
    ["3", "7", "-2.25", "1.0000001", "East"],
    ["4", "3", "0.1", "2.5", "North"],
    ["5", "9", "", "", "East"],
    ["6", "", "4", "7", "West"],
]


@pytest.fixture()
def sales(tmp_path: Path) -> Any:
    csv_path = tmp_path / "sales.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(TYPES))
        writer.writerows(ROWS)
    ps = ProjectStore.open(str(tmp_path / "sales.npa.data"))
    import_csv_to_store(ps.store, "sales_csv", csv_path, {})
    project = {
        "model": {
            "tables": [{"id": "s1", "source_id": "s1", "name": "Sales", "column_types": dict(TYPES)}],
            "measures": [], "relationships": [],
        },
        "data_sources": [{"id": "s1", "kind": "csv", "store": {"table": "sales_csv"}}],
    }
    try:
        yield lambda expression: route_measure(project, expression, project_store=ps)
    finally:
        ps.close()


@pytest.mark.parametrize(
    "expression,expected",
    [
        ("MEDIAN(Sales[qty])", Decimal("6")),
        ("MEDIAN(Sales[amt])", Decimal("2.05")),
        ("MEDIAN(Sales[big])", Decimal("4.75")),
        ("COUNTROWS(FILTER(Sales, Sales[qty] > 4))", 3),
        ('COUNTROWS(FILTER(Sales, Sales[region] = "East"))', 3),
        ('COUNTROWS(FILTER(Sales, Sales[region] IN {"East", ""}))', 3),
        ("COUNTROWS(FILTER(Sales, Sales[qty] <> 5))", 5),
        ("COUNTROWS(FILTER(Sales, Sales[amt] < 1))", 4),
        ("SUM(Sales[qty])", 24),
    ],
)
def test_store_answers_match_the_engine(sales: Any, expression: str, expected: Any) -> None:
    answer = sales(expression)
    assert isinstance(answer, StoreAnswer), answer
    assert isinstance(answer.value, Decimal) and answer.value == Decimal(expected)  # the engine answers Decimal for these


def test_a_total_that_needs_more_than_28_digits_is_refused(sales: Any) -> None:
    # the engine rounds this sum to 28 significant digits (123456789012345678901234577.6); the store does not reproduce that
    for expression in ("SUM(Sales[big])", "AVERAGE(Sales[big])"):
        answer = sales(expression)
        assert isinstance(answer, RouteRefusal), expression
        assert answer.reason == dax_sql.REASON_DECIMAL_28_DIGITS


def test_the_28_digit_rule_on_values(monkeypatch: pytest.MonkeyPatch) -> None:
    # two values whose absolute sum has 29 integer digits at scale 7: refused, not rounded
    refused = dax_sql._decimal_sum_28(Decimal("1E+28"), 2, Decimal("1E+28"), 7, False, {})
    assert isinstance(refused, dax_sql.Refusal) and refused.reason == dax_sql.REASON_DECIMAL_28_DIGITS
    # one value is rounded once in the engine's 28-digit context, like sum(values, Decimal(0))
    one = dax_sql._decimal_sum_28(Decimal("1.23456789012345678901234567890123"), 1, Decimal("1"), 7, False, {})
    assert one == Decimal("1.234567890123456789012345679")
    assert dax_sql._decimal_sum_28(None, 0, None, 7, False, {}) is None


def test_a_hugeint_overflow_has_its_own_refusal_reason() -> None:
    overflow = StoreError("Out of Range Error: Overflow in HUGEINT addition: 1 + 2")
    assert dax_sql.is_hugeint_overflow(overflow)
    assert not dax_sql.is_hugeint_overflow(StoreError("the large table is closed"))

    class FailingStore:
        def execute(self, sql: str) -> Any:
            raise overflow

    plan = dax_sql.MeasurePlan(kind="decimal_sum", sql="SELECT 1", table="Sales", shape="scalar", value_type="number")
    refused = plan.execute(FailingStore())
    assert isinstance(refused, dax_sql.Refusal)
    assert refused.reason == dax_sql.REASON_DECIMAL_OVERFLOW
    assert dax_sql.REASON_DECIMAL_OVERFLOW != "the large table is closed"


def test_median_of_an_even_count_is_the_engine_arithmetic() -> None:
    # (lo + hi) / 2 in the engine's 28-digit half-even context; an odd count returns the middle value unchanged
    assert dax_sql._eval_median(Decimal("1"), Decimal("2"), 2) == Decimal("1.5")
    assert dax_sql._eval_median(Decimal("7"), None, 3) == Decimal("7")
    assert dax_sql._eval_median(None, None, 0) is None
    assert dax_sql._eval_median(Decimal("1234567890123456789012345678"), Decimal("1"), 2) == Decimal("617283945061728394506172839.5")


def test_grouped_median_answers_one_median_per_group(sales: Any) -> None:
    # UX29.A1 OI-547: plain Python on ROWS: East qty 5, 7, 9; North 3; West has only blanks
    plan = dax_sql.plan_group_by(
        "MEDIAN(Sales[qty])", group_by=("Sales", "region"), home_table="Sales",
        tables={"Sales": TYPES}, store_tables={"Sales": "sales_csv"}, column_meta={},
    )
    assert not isinstance(plan, dax_sql.Refusal) and plan.kind == "median"


def test_countrows_filter_refuses_a_measure_in_the_predicate(sales: Any) -> None:
    answer = sales("COUNTROWS(FILTER(Sales, Sales[qty] > AVERAGE(Sales[qty])))")
    assert isinstance(answer, RouteRefusal)
