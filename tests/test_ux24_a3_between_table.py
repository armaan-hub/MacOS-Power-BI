"""UX24.A3 (OI-581, 582, 580, 540): the Between slicer family table. A range is its two bounds (either may be empty), applied
as comparisons in memory and on a large table; the slicer's own filters are read when it is applied. Expected: plain Python."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from test_ux19_a3_large import pair, sweep
from test_ux23_a2_table import _card, _reset, _style

COUNT = 6000
CARDINALITY = {"under_1000": 700, "over_2500": 2600}


def _values(kind: str, different: int) -> list:
    if kind == "whole":
        return [i % different for i in range(COUNT)]
    if kind == "decimal":
        return [(i % different) + 0.25 for i in range(COUNT)]
    if kind == "date":
        return [date(2020, 1, 1) + timedelta(days=i % different) for i in range(COUNT)]
    return [f"t{i % different:05d}" for i in range(COUNT)]


KINDS = {"whole": "whole_number", "decimal": "decimal_number", "date": "date", "text": "text"}
COLUMNS = [f"{kind}_{card}" for kind in KINDS for card in CARDINALITY]


@pytest.fixture(scope="module")
def table(tmp_path_factory):
    data = [_values(*(name.split("_", 1)[0], CARDINALITY[name.split("_", 1)[1]])) for name in COLUMNS]
    rows = [[f"R{i % 6}", *(str(column[i]) for column in data), "1", "1"] for i in range(COUNT)]
    return pair(tmp_path_factory, ["Region", *COLUMNS, "Amount", "Qty"], rows,
                convert=[(name, KINDS[name.split("_")[0]]) for name in COLUMNS if not name.startswith("text")])


@pytest.mark.parametrize("own", ["none", "before", "after", "removed"])
@pytest.mark.parametrize("boxes", ["both", "lower", "upper"])
@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("cardinality", CARDINALITY)
@pytest.mark.parametrize("kind", KINDS)
def test_between(table, request, kind, cardinality, size, boxes, own):
    if kind == "text":
        request.applymarker(pytest.mark.xfail(strict=True, reason=(
            "needs _set_slicer_property, _report_filter_clause_matches and store/**: text is not compared by any filter")))
    app, c = table[0], table[size]
    _reset(c)
    column = f"{kind}_{cardinality}"
    values = _values(kind, CARDINALITY[cardinality])
    low, high = sorted(set(values))[100], sorted(set(values))[599]
    low_text, high_text = str(low) if boxes != "upper" else "", str(high) if boxes != "lower" else ""
    filtered = own in ("before", "after")

    def want(region: bool) -> int:
        return sum(1 for i, value in enumerate(values)
                   if (not low_text or value >= low) and (not high_text or value <= high) and (not region or i % 6 == 0))

    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", column)], title="b")
    _style(c, "b", "Between")
    sweep.settle(app, c, lambda x: x.visualSeries("b"))

    def add_own():
        assert c.addVisualFilterRule("b", c._active_model_table_id(), "Region", "equals", "R0", "", "", "and"), c.statusMessage

    if own in ("before", "removed"):
        add_own()
    assert c.set_slicer_range("b", low_text, high_text), c.statusMessage
    if own == "after":
        add_own()
    if own == "removed":
        c.selectVisual("b")
        assert c.removeVisualFilter(0), c.statusMessage
    assert _card(app, c, "k") == want(filtered), (c._cross_filters, c.statusMessage)
