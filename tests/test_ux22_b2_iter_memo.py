"""UX22.B2 OI-503: a row-by-row SUMX / AVERAGEX does its type walk once per loop, not once per row."""
from __future__ import annotations

from typing import Any

import pytest

from analytics_studio import measures

HEADERS = ["qty", "price", "amount"]
TYPES = {"qty": "Int64", "price": "Currency", "amount": "Double"}


def _walks(expression: str, count: int, monkeypatch: pytest.MonkeyPatch) -> int:
    rows = [{"qty": "2", "price": "3.50", "amount": "1.25"} for _ in range(count)]
    real = measures._static_numeric_type
    calls = [0]

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(measures, "_static_numeric_type", counting)
    measures.evaluate_measures([{"name": "m", "expression": expression}], rows, HEADERS, "sales", active_table_id="sales",
                               table_context=[{"id": "sales", "name": "sales", "headers": HEADERS, "rows": rows, "column_types": TYPES}])
    monkeypatch.setattr(measures, "_static_numeric_type", real)
    return calls[0]


@pytest.mark.parametrize("expression", [
    "SUMX(sales, sales[qty] * sales[price])", "AVERAGEX(sales, sales[qty] * sales[price])",
    "SUMX(sales, sales[qty] * sales[amount])", "SUMX(sales, sales[price] - sales[amount])",
])
def test_type_walk_does_not_grow_with_the_rows(expression: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _walks(expression, 200, monkeypatch) == _walks(expression, 400, monkeypatch)
