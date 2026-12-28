"""UX25.A4 OI-635: a Top N on the Small multiples column itself. Expected values are plain Python on the rows below."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [(f"R{i % 4}", f"c{i % 5}", (i % 5 + 1) * [1, 4, 2, 3][i % 4]) for i in range(3000)]
SIZES = (pytest.param("memory", marks=pytest.mark.xfail(strict=True, reason="OI-639: in memory the Top N on the Small multiples column is ignored")),
         "large")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], [[r, c, str(a), "1"] for r, c, a in ROWS],
                convert=[("Amount", "whole_number")])
    assert both[2]._store_tables_loaded()
    return both


@pytest.mark.parametrize("direction", ["top", "bottom"])
@pytest.mark.parametrize("size", SIZES)
def test_a_top_n_on_the_panel_column_keeps_the_ranked_panels(built, size, direction):
    totals: dict[str, int] = {}
    for region, _c, amount in ROWS:
        totals[region] = totals.get(region, 0) + amount
    sign = -1 if direction == "top" else 1
    kept = sorted(totals, key=lambda r: sign * totals[r])[:2]
    want = {r: {} for r in kept}
    for region, city, amount in ROWS:
        if region in want:
            want[region][city] = want[region].get(city, 0) + amount
    app, c = built[0], built[1 if size == "memory" else 2]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "City"), ("Y-axis", "Amount"), ("Small multiples", "Region")], title="v")
    c.selectVisual("v")
    assert c.addVisualTopNFilter("v", c._active_model_table_id(), "Region", direction, 2, "Amount"), c.statusMessage
    panels = sweep.settle(app, c, lambda x: x.visualPanels("v"))["panels"]
    got = {p["label"]: {str(s["label"]): float(s["value"]) for s in p["series"]} for p in panels}
    assert got == want, (got, want, c.statusMessage)
