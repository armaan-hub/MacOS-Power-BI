"""UX26.A2 OI-662: a combo chart with Small multiples and one of its value wells empty, on a large table.

Expected values are plain Python on the rows below."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [(f"C{i % 4}", i % 11 - 4, i % 5 + 1, "hi" if i % 3 == 0 else "lo") for i in range(2600)]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, ["City", "Amount", "Qty", "Seg"], [[c, str(a), str(q), s] for c, a, q, s in ROWS],
                convert=[("Amount", "whole_number"), ("Qty", "whole_number")])
    assert both[2]._store_tables_loaded()
    return both


def want(index: int) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for row in ROWS:
        cities = out.setdefault(row[3], {})
        cities[row[0]] = cities.get(row[0], 0.0) + row[index]
    return out


def labelled(series):
    return {str(s["label"]): float(s["value"]) for s in series}


def panels_of(built, size, vtype, wells):
    app, c = built[0], built[1 if size == "memory" else 2]
    sweep.reset(c)
    sweep.add(c, vtype, [("X-axis", "City"), *wells, ("Small multiples", "Seg")], title="v")
    return sweep.settle(app, c, lambda x: x.visualPanels("v"))["panels"], c.statusMessage


@pytest.mark.parametrize("vtype", ["lineClusteredColumn", "lineStackedColumn"])
@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_combo_without_a_line_value_draws_its_panels(built, size, vtype):
    panels, status = panels_of(built, size, vtype, [("Column Y-axis", "Amount")])
    assert {p["label"]: labelled(p["series"]) for p in panels} == want(1), status
    assert all(not p["lineSeries"] for p in panels), panels


@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_combo_with_both_values_still_draws_both(built, size):
    panels, status = panels_of(built, size, "lineClusteredColumn", [("Column Y-axis", "Amount"), ("Line Y-axis", "Qty")])
    assert {p["label"]: labelled(p["series"]) for p in panels} == want(1), status
    assert {p["label"]: labelled(p["lineSeries"]) for p in panels} == want(2), status


def test_a_combo_with_only_a_line_value_draws_the_same_on_both_sizes(built):
    memory, _ = panels_of(built, "memory", "lineClusteredColumn", [("Line Y-axis", "Qty")])
    large, status = panels_of(built, "large", "lineClusteredColumn", [("Line Y-axis", "Qty")])
    assert {p["label"]: labelled(p.get("lineSeries", [])) for p in memory} == want(2), memory
    assert not sweep.first_difference(memory, large), (memory, large, status)
