"""UX21.A1 OI-452: the small multiples panel of the blank dates is titled (Blank) on a large table too."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import drawn, pair, sweep

DAYS = ("2026-01-02", "", "2026-02-03")


@pytest.mark.parametrize("days", [DAYS, ("", "", "")], ids=["some_blank", "all_blank"])
def test_the_blank_panel_is_titled_blank(tmp_path_factory, days):
    rows = [[f"R{i % 3}", days[i % 3], "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], rows, [("Day", "date")])
    memory, store = drawn(both, lambda c: sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount"), ("Small multiples", "Day")]),
                          lambda c: c.visualPanels("v"))
    want = sorted({day or "(Blank)" for day in days})  # plain Python: one panel per different day
    assert sorted(p["label"] for p in store["panels"]) == want, store
    assert sorted(p["label"] for p in memory["panels"]) == want, memory
