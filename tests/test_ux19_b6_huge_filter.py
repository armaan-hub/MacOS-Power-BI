"""UX19.B6 OI-426: a whole-number filter with a huge or very small value on a large table never writes the number out.

Expected values are plain Python over the same rows."""

from __future__ import annotations

import os
import sys
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import store_sweep as sweep  # noqa: E402

from analytics_studio.store import dax_route  # noqa: E402

DATA = sweep.rows()
COL = {name: i for i, name in enumerate(sweep.HEADERS)}
OPS = {"equals": lambda a, b: a == b, "greater_than": lambda a, b: a > b, "greater_than_or_equal": lambda a, b: a >= b,
       "less_than": lambda a, b: a < b, "less_than_or_equal": lambda a, b: a <= b}
VALUES = ["1e1000000", "-1e1000000", "1e-1000000", "-1e-1000000", "1e18", "9223372036854775807", "9223372036854775808",
          "-9223372036854775809", "1e999999999", "1.5"]


@pytest.mark.parametrize("value", VALUES)
@pytest.mark.parametrize("operator", [*OPS, "is_any_of"])
def test_no_long_number_is_written(operator, value):
    clause = {"operator": operator, "value": value}
    if operator == "is_any_of":
        clause = {"operator": operator, "values": ["2", value, "1e1000000"]}
    started = time.monotonic()
    built = dax_route._clause_predicates("t", "Qty", "whole_number", clause)
    assert time.monotonic() - started < 1
    if not isinstance(built, dax_route.RouteRefusal):
        assert max(map(len, built)) < 200


@pytest.mark.parametrize("text", ["NaN", "Infinity", "-Infinity", "sNaN"])
def test_text_that_is_no_finite_number_is_refused(text):
    built = dax_route._clause_predicates("t", "Qty", "whole_number", {"operator": "equals", "value": text})
    assert isinstance(built, dax_route.RouteRefusal)
    assert dax_route._row_clause("Qty", "whole_number", {"operator": "equals", "value": text}) is None


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    app, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("b6_huge"), DATA)
    yield app, memory, store
    store._close_project_store()


def series(c):
    return {point["label"]: point["value"] for point in c.visualSeries("v")}


@pytest.mark.parametrize("operator,values", [(op, [v]) for op in OPS for v in VALUES if v != "1e999999999"]
                         + [("is_any_of", ["1e1000000", "2", "1e-1000000", "9223372036854775808"])])
def test_a_huge_page_filter_keeps_what_python_keeps(pair, operator, values):
    app, memory, store = pair
    numbers = [Decimal(v) for v in values]
    want: dict = defaultdict(float)
    for row in DATA:
        cell = row[COL["Qty"]]
        if cell not in (None, "") and any(OPS.get(operator, OPS["equals"])(Decimal(cell), n) for n in numbers):
            want[row[COL["Region"]]] += float(row[COL["Amount"]] or 0)
    clause = {"operator": operator, "value": values[0]}
    if operator == "is_any_of":
        clause = {"operator": operator, "values": values}
    # the in-memory table shows no row at all for a fraction on a whole-number column (on 0c0aa0ae too, not this row):
    # it is compared only where every value is a whole number
    whole = all(n == 0 or n.adjusted() >= 0 and n == n.to_integral_value() for n in numbers)
    for controller in (memory, store) if whole else (store,):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])
        controller._active_page()["filters"] = [{
            "table_id": controller._active_model_table_id(), "column": "Qty", "logic": "and", "clauses": [clause],
        }]
        controller._report_filter_context_cache.clear()
        controller._refresh_report()
        assert sweep.settle(app, controller, series) == pytest.approx(dict(want)), controller.statusMessage
