"""UX29.A1 OI-547: a large Table with a MEDIAN value, and one sorted by text that does not start with a letter.

Expected values: plain Python on the synthetic rows (Decimal; an even count is the mean of the two middle values)."""
from __future__ import annotations

import sys
from decimal import Decimal

import pytest

from analytics_studio.store import dax_route
from tests.test_dax_route import make_project
from test_ux24_a4_sorted_cut import TYPES, ask, open_store

# (group, value): blanks, a one-value group, an all-blank group, odd and even counts, ties, ten groups
ROWS = [("g0", "5.50"), ("g1", ""), ("g1", ""), ("g2", "1.10"), ("g2", ""), ("g2", "3.30"), ("g3", "2"), ("g3", "2"),
        ("g3", "2"), ("g3", "9.99"), ("g4", "-1.5"), ("g4", "0"), ("g4", "1.5"), ("g5", "7"), ("g5", "7"),
        ("g6", "0.01"), ("g6", "0.02"), ("g7", "100"), ("g8", "-3"), ("g8", "-4"), ("g9", "8"), ("g9", "6"), ("g9", "7")]


def median(values):
    ordered = sorted(Decimal(v) for v in values if v)
    n = len(ordered)
    return None if not n else (ordered[(n - 1) // 2] + ordered[n // 2]) / 2


@pytest.mark.parametrize("kind", ["decimal_number", "whole_number"])
def test_a_grouped_median_is_plain_pythons(tmp_path, kind):
    rows = ROWS if kind == "decimal_number" else [(g, str(int(Decimal(v) * 100)) if v else "") for g, v in ROWS]
    types = {**TYPES, "qty": kind}
    store = open_store(tmp_path, "t", [[g, v, "1"] for g, v in rows])
    name = make_project(types=types)["model"]["tables"][0]["name"]
    try:
        answer = ask(store, make_project(types=types), (("m", f"MEDIAN('{name}'[qty])"),
                                                        ("n", f"COUNTROWS('{name}')")), sys.maxsize)
        assert not isinstance(answer, dax_route.RouteRefusal), answer.message
        got = {labels[0]: cells["m"] for labels, cells in answer.rows}
        assert got == {g: median([v for h, v in rows if h == g]) for g, _ in rows}
    finally:
        store.close()


@pytest.mark.parametrize("values", ["decimal", "average"])
@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("shape", ["item-{:05d}", "{:05d}-item", "#a {}"])
def test_a_text_sorted_table_beside_a_decimal_value(tmp_path, shape, descending, values):
    rows = [[shape.format((i * 7919) % 500), f"{i % 7}.25", "1"] for i in range(500)]
    types = {**TYPES, "qty": "decimal_number"}
    store = open_store(tmp_path, "t", rows)
    name = make_project(types=types)["model"]["tables"][0]["name"]
    function = "SUM" if values == "decimal" else "AVERAGE"
    try:
        answer = ask(store, make_project(types=types), (("v", f"{function}('{name}'[qty])"),),
                     dax_route.SortedKeep(51, descending, 0))
        assert not isinstance(answer, dax_route.RouteRefusal), answer.message
        right = sorted((row[0], Decimal(row[1])) for row in rows)[::-1 if descending else 1][:51]
        assert sorted((labels[0], cells["v"]) for labels, cells in answer.rows) == sorted(right)
        assert answer.total == 500
    finally:
        store.close()
