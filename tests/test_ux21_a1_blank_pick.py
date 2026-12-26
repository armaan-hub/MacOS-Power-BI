"""UX21.A1 OI-443: a pick of (Blank) of a typed column filters to its blank cells, in memory and on a large table."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

VALUES = {"date": "2026-03-01", "datetime": "2026-03-01 10:30:00", "decimal_number": "1.5",
          "whole_number": "7", "boolean": "true"}


@pytest.mark.parametrize("kind", list(VALUES))
@pytest.mark.parametrize("valued", [False, True], ids=["all_blank", "every_5th"])
def test_a_blank_pick_keeps_the_blank_rows(tmp_path_factory, kind, valued):
    rows = [[f"R{i % 3}", VALUES[kind] if valued and i % 5 == 0 else "", "1", "1"] for i in range(900)]
    expected = sum(1 for row in rows if row[1] == "")  # plain Python: 900, or 720
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows, [("E", kind)])
    app = both[0]
    got = []
    for controller in both[1:]:
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "E"), ("Y-axis", "Amount")], title="e")
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        labels = [p["label"] for p in sweep.settle(app, controller, lambda c: c.visualSeries("e"))]
        blank = next((label for label in labels if label in ("(Blank)", "(null)", "")), "(Blank)")
        controller.toggle_cross_filter("e", blank)
        series = sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        got.append((sum(p["value"] for p in series), labels, controller.statusMessage))
    assert [g[0] for g in got] == [expected, expected], got
