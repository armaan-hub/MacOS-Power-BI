"""UX22.B2 OI-503: the per-loop type memo of SUMX / AVERAGEX changes no answer.

The saved answers (test_ux22_b2_iter_equal.json) were written by the fix37 code e707f7ef (value, Python type and error text).
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from analytics_studio import measures

ANSWERS = Path(__file__).with_suffix(".json")
HEADERS = ["id", "region", "product_id", "amount", "qty", "price", "order_date", "is_paid", "note", "bad"]
TYPES = {"id": "Int64", "region": "Text", "product_id": "Int64", "amount": "Double", "qty": "Int64", "price": "Currency",
         "order_date": "Date", "is_paid": "Boolean", "note": "Text", "bad": "Text"}
PRODUCT_HEADERS = ["product_id", "name", "cost", "weight"]
PRODUCT_TYPES = {"product_id": "Int64", "name": "Text", "cost": "Currency", "weight": "Double"}


def _rows() -> tuple[list[dict], list[dict]]:
    r = random.Random(22)
    products = [{"product_id": str(i), "name": f"P{i:02d}", "cost": f"{r.randrange(1, 9000) / 100:.2f}",
                 "weight": f"{r.randrange(1, 900) / 7:.6f}"} for i in range(1, 8)]
    rows = [{"id": str(i), "region": r.choice(["North", "South", "East", ""]), "product_id": str(r.randrange(1, 8)),
             "amount": "" if i % 37 == 0 else f"{r.randrange(100, 50000) / 100:.2f}", "qty": str(r.randrange(0, 9)),
             "price": "" if i % 41 == 0 else f"{r.randrange(100, 9000) / 100:.4f}",
             "order_date": f"2024-{r.randrange(1, 13):02d}-{r.randrange(1, 29):02d}", "is_paid": r.choice(["true", "false"]),
             "note": r.choice(["a", "b", "7", ""]), "bad": "oops" if i == 317 else str(i % 5)} for i in range(1, 501)]
    return rows, products


BODIES = [
    "Sales[qty] * Sales[price]", "Sales[qty] * Sales[amount]", "Sales[price] * Sales[price]", "Sales[price] / Sales[qty]",
    "Sales[amount] / Sales[price]", "Sales[price] * Sales[amount]", "Sales[amount] - Sales[price]", "Sales[qty] + Sales[id]",
    "Sales[qty] * Sales[id] - 3", "Sales[price]", "MOD(Sales[amount], 0.7)", "MOD(Sales[price], 3)",
    "ROUND(Sales[price] * 1.05, 2)", "IF(Sales[is_paid], Sales[price], Sales[amount])", "IF(Sales[qty] > 4, Sales[price])",
    "DIVIDE(Sales[amount], Sales[qty])", "LEN(Sales[region] & Sales[note])", "Sales[note]", "Sales[bad] * 2",
    "VALUE(Sales[bad]) * Sales[price]", "1 / (Sales[id] - 200)", "VAR a = Sales[price] * 2 RETURN a * Sales[qty]",
    "VAR a = Sales[amount] VAR b = Sales[price] RETURN a * b", "RELATED(Product[cost]) * Sales[qty]",
    "RELATED(Product[weight]) * Sales[price]", "CALCULATE(SUM(Sales[price])) * 2", "CALCULATE(COUNTROWS(Sales)) + Sales[qty]",
    "SUMX(FILTER(Product, Product[product_id] = Sales[product_id]), Product[cost] * Sales[qty])",
    "SUMX(Product, Product[weight] * Sales[price])", "CURRENCY(Sales[amount]) * Sales[price]",
    "YEAR(Sales[order_date]) * Sales[price]", "Sales[order_date] + Sales[qty]",
]
EXPRESSIONS = [f"SUMX(Sales, {body})" for body in BODIES] + [f"AVERAGEX(Sales, {body})" for body in (
    "Sales[qty] * Sales[price]", "Sales[qty] * Sales[amount]", "RELATED(Product[cost]) * Sales[amount]", "Sales[bad] * Sales[price]")] + [
    'SUMX(Sales, Sales[price]) & " " & AVERAGEX(Sales, Sales[price] * Sales[qty])',
    "VAR k = 2 RETURN SUMX(Sales, Sales[price] * k)",
    "SUMX(Product, SUMX(Sales, Sales[price] * Product[cost]))",
    "MAXX(Sales, Sales[qty] * Sales[price]) - MINX(Sales, Sales[qty] * Sales[amount])",
]


def answer(expression: str) -> list[str]:
    rows, products = _rows()
    tables = [{"id": "sales", "name": "Sales", "headers": HEADERS, "rows": rows, "column_types": TYPES},
              {"id": "product", "name": "Product", "headers": PRODUCT_HEADERS, "rows": products, "column_types": PRODUCT_TYPES}]
    link = {"relationship_version": 1, "id": "l", "from": "Product[product_id]", "to": "Sales[product_id]",
            "from_table_id": "product", "from_column": "product_id", "to_table_id": "sales", "to_column": "product_id",
            "cardinality": "one_to_many", "cross_filter_direction": "single", "is_active": True}
    try:
        value = measures.evaluate_measures([{"name": "m", "expression": expression}], rows, HEADERS, "Sales", table_context=tables,
                                           relationships=[link], active_table_id="sales")["m"]
    except Exception as error:  # the type and the text of an error are part of the answer
        return ["error", type(error).__name__, str(error)]
    return ["value", type(value).__name__, str(value)]


@pytest.mark.parametrize("expression", EXPRESSIONS)
def test_answer_equals_the_fix37_answer(expression: str) -> None:
    assert answer(expression) == json.loads(ANSWERS.read_text())[expression]


def _per_row() -> dict[str, float]:
    """UX28.A3 OI-515: a table built per row, and a VAR name bound again inside a loop. Plain Python; a blank price is 0 in arithmetic."""
    rows, products = _rows()
    cost = {p["product_id"]: float(p["cost"]) for p in products}
    qty = [int(r["qty"]) for r in rows]
    price = [float(r["price"] or 0) for r in rows]
    both = sum(q * p for q, p in zip(qty, price))
    return {
        'SUMX(Sales, SUMX(ROW("a", Sales[qty] * 2), [a]))': 2.0 * sum(qty),
        'SUMX(Sales, SUMX(ADDCOLUMNS(ROW("q", Sales[qty]), "d", [q] * Sales[price]), [d]))': both,
        'SUMX(Sales, SUMX(SELECTCOLUMNS(FILTER(Product, Product[product_id] = Sales[product_id]), "c", Product[cost] * Sales[qty]), [c]))':
            sum(cost[r["product_id"]] * q for r, q in zip(rows, qty)),
        "VAR k = 100 RETURN SUMX(Sales, VAR k = Sales[qty] RETURN k * Sales[price]) + k": both + 100,
        "SUMX(Sales, VAR k = Sales[qty] RETURN k) + SUMX(Sales, VAR k = Sales[price] RETURN k)": sum(qty) + sum(price),
        "VAR k = 100 RETURN AVERAGEX(Sales, VAR k = Sales[qty] * 2 RETURN k) + k": 2.0 * sum(qty) / len(qty) + 100,
    }


PER_ROW = _per_row()


@pytest.mark.parametrize("expression", PER_ROW)
def test_a_table_built_per_row_and_a_rebound_var(expression: str) -> None:
    got = answer(expression)
    assert got[0] == "value", got
    assert float(got[2]) == pytest.approx(PER_ROW[expression], rel=1e-9)
