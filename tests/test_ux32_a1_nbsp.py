"""UX32.A1 OI-755: a number cell with a no-break space at an end is its number on a small and on a large table.

Expected values are plain Python: str.strip() takes the space off, then the thousands commas go.
"""
from __future__ import annotations

import os
import sys
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import pytest

import store_sweep as sweep  # noqa: E402
from test_ux31_a1_commas import _card, _shown  # noqa: E402
from ux28_b4_large_pair import pair, settle  # noqa: E402

from analytics_studio.controller import _VISUAL_MEASURE_PREFIX  # noqa: E402

CELLS = {
    "comma_nbsp": "1,000\u00a0", "nbsp": "1000\u00a0", "narrow": "1000\u202f", "nbsp_first": "\u00a01000",
    "comma_narrow": "1,000\u202f",
}


def _number(cell: str) -> Decimal:
    return Decimal(cell.strip().replace(",", ""))


def _labels(app, c) -> list[str]:
    return [str(i["label"]) for i in sweep.settle(app, c, lambda c: c.slicerItems("s", "")) if i["label"]]


@pytest.mark.parametrize("cell", CELLS.values(), ids=CELLS)
def test_sums_groups_picks_and_type_small_and_large(cell):
    rows = [("a", cell), ("b", "5"), ("a", "2")]
    numbers = [_number(c) for _q, c in rows]
    total = sum(numbers, Decimal(0))
    groups = {q: sum((_number(c) for g, c in rows if g == q), Decimal(0)) for q, _ in rows}
    app, small, large = pair("q,c\n" + "".join(f'{q},"{c}"\n' for q, c in rows))
    for c in (small, large):
        kind = "small" if c is small else "large"
        assert _card(app, c, "c", "sum") == _shown(total), kind
        assert _card(app, c, "c", "average") == _shown(total / len(numbers)), kind

        table = c._table_catalog[0]["name"]
        assert c.create_measure("Items", f"DISTINCTCOUNT('{table}'[c])"), c.statusMessage
        assert _card(app, c, _VISUAL_MEASURE_PREFIX + "Items") == str(len(set(numbers))), kind

        sweep.reset(c)
        sweep.add(c, "table", [("Fields", "q"), ("Fields", "c")])
        shown = sweep.settle(app, c, lambda c: c.visualTableData("v"))["rows"]
        got = {str(r["values"][0]): Decimal(str(r["values"][1]).replace(",", "")) for r in shown}
        assert got == groups, (kind, shown)

        sweep.reset(c)
        sweep.add(c, "slicer", [("Fields", "c")], title="s")
        sweep.add(c, "card", [("Fields", "c")], title="k", agg={("Fields", "c"): "sum"})
        assert sorted(_labels(app, c)) == sorted(str(n) for n in set(numbers)), kind
        c.selectVisual("")
        c.toggle_cross_filter("s", "1000")
        assert str(sweep.settle(app, c, lambda c: c.visualCardData("k")).get("value")) == _shown(Decimal(1000)), kind

    for c in (small, large):
        sweep.reset(c)
        assert c.setColumnType("c", "decimal_number"), c.statusMessage
        settle(app, c)
        assert _card(app, c, "c", "sum") == _shown(total), ("small" if c is small else "large", "converted")


@pytest.mark.parametrize("cell", ["1,000\u00a0", "1,000\u202f", "1000\u00a0", "1000\u202f"],
                         ids=["comma_nbsp", "comma_narrow", "nbsp", "narrow"])
def test_the_only_spelling_of_a_number_in_a_slicer_and_on_an_axis(cell):
    app, small, large = pair(f'q,c,n\na,"{cell}",10\nb,5,20\n')
    for c in (small, large):
        kind = "small" if c is small else "large"
        sweep.reset(c)
        sweep.add(c, "column", [("X-axis", "c"), ("Y-axis", "n")], agg={("Y-axis", "n"): "sum"})
        bars = sweep.settle(app, c, lambda c: c.visualSeries("v"))
        assert {str(b["label"]): Decimal(str(b["value"])) for b in bars} == {"1000": 10, "5": 20}, kind

        sweep.reset(c)
        sweep.add(c, "slicer", [("Fields", "c")], title="s")
        sweep.add(c, "card", [("Fields", "c")], title="k", agg={("Fields", "c"): "sum"})
        assert sorted(_labels(app, c)) == ["1000", "5"], kind
        c.selectVisual("")
        c.toggle_cross_filter("s", "1000")
        assert str(sweep.settle(app, c, lambda c: c.visualCardData("k")).get("value")) == _shown(Decimal(1000)), kind
        assert [str(i["label"]) for i in sweep.settle(app, c, lambda c: c.slicerItems("s", "")) if i["selected"]] \
            == ["1000"], kind
