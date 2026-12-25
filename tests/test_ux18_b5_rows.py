"""UX18.B5: open rows fixed by track B (synthetic data; expected values from saved Power BI answers or plain Python)."""
from __future__ import annotations

import pytest

from test_ux16_dax import sweep

# ---- OI-390: COUNTA skips empty cells (briefs/UX18_pbi_answers.md UX18.B5: 5 rows, 2 blanks -> 3) -------------------
HEADERS = ["Sales", "Qty", "Note", "Amount"]  # Power BI's Facts(Sales, Quantity, Note); Amount only feeds the sweep's measure
# Qty holds Quantity + 0.5: a large table refuses IN on a whole number column (older, not this row)
FACTS = [["1", "1.5", "Paid", "1"], ["", "2.5", "", "1"], ["2", "3.5", "Paid", "1"], ["", "4.5", "", "1"], ["3", "5.5", "Late", "1"]]
COUNTS = [
    ("COUNTA(sales[Sales])", 3), ("COUNT(sales[Sales])", 3), ("COUNTBLANK(sales[Sales])", 2), ("COUNTA(sales[Note])", 3),
    ("CALCULATE(COUNTA(sales[Sales]),sales[Qty] IN {1.5,2.5,3.5})", 2), ("CALCULATE(COUNTA(sales[Sales]),sales[Qty] IN {2.5,4.5})", None),
    ("CALCULATE(COUNTA(sales[Sales]),sales[Qty] < 4)", 2),  # plain Python: of rows 1 to 3 two have a Sales value
]


def controllers(tmp_path_factory, headers, rows):
    saved = sweep.HEADERS
    sweep.HEADERS = headers
    try:
        return sweep.build_controllers(tmp_path_factory.mktemp("ux18_b5"), rows)
    finally:
        sweep.HEADERS = saved


@pytest.fixture(scope="module")
def facts(tmp_path_factory):
    app, memory, store = controllers(tmp_path_factory, HEADERS, FACTS)
    yield app, memory, store
    store._close_project_store()


def card(app, controller, expression):
    sweep.reset(controller)
    name = f"P{len(controller._project['model'].get('measures', []))}"
    controller.create_measure(name, expression)
    assert name in {m["name"] for m in controller._project["model"].get("measures", [])}, controller.statusMessage
    sweep.add(controller, "card", [("Fields", f"__dax_measure__:{name}")])
    return sweep.settle(app, controller, sweep.getter("card"))


@pytest.mark.parametrize("expression,want", COUNTS)
def test_counta_skips_empty_cells_in_memory_and_on_a_large_table(facts, expression, want):
    app, memory, store = facts
    # IN on a number column is refused in words on a large table (dax_route.py, older than this row): memory only
    shown = [card(app, controller, expression) for controller in ((memory,) if " IN " in expression else (memory, store))]
    print(shown)
    for found in shown:
        assert found.get("value") == ("—" if want is None else str(want)), shown
