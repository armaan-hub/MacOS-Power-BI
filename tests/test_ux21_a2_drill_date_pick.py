"""UX21.A2 OI-138: a clicked month or year on a date axis goes through a drill through (Keep all filters) as its days."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

MONTHS = ("2026-01-02", "2026-02-03", "2026-03-04")
YEARS = ("2025-01-02", "2026-02-03", "2027-03-04")


@pytest.mark.parametrize("cells,label", [
    (MONTHS, "Jan"), (YEARS, "2025"),
    (tuple(f"{d} 10:15:00" for d in MONTHS), "Jan"), (tuple(f"{d} 10:15:00" for d in YEARS), "2025"),
], ids=["month", "year", "month_time", "year_time"])
def test_a_clicked_date_label_is_carried(tmp_path_factory, cells, label):
    """plain Python: 900 rows of Amount 1; region R0 in the clicked month or year."""
    rows = [[f"R{i % 3}", cells[(i // 3) % 3], "AB"[i % 2], "1", "1"] for i in range(900)]
    expected: dict[str, int] = {}
    for region, day, kind, amount, _ in rows:
        if region == "R0" and (day[:4] == label or (label == "Jan" and day[5:7] == "01")):
            expected[kind] = expected.get(kind, 0) + int(amount)
    both = pair(tmp_path_factory, ["Region", "Day", "Kind", "Amount", "Qty"], rows)
    app = both[0]
    for name, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Day"), ("Y-axis", "Amount")], title="d")
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        controller.add_page()
        detail_id = controller._active_page_id
        sweep.add(controller, "column", [("X-axis", "Kind"), ("Y-axis", "Amount")], title="k")
        controller.setActivePage(0)
        controller.setActivePage(1)
        assert controller.addDrillThroughField("Region"), controller.statusMessage
        controller.setActivePage(0)
        sweep.settle(app, controller, lambda c: c.visualSeries("d"))
        controller.toggle_cross_filter("d", label)
        sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        assert controller.drillThrough("r", "R0", detail_id), controller.statusMessage
        series = sweep.settle(app, controller, lambda c: c.visualSeries("k"))
        assert {p["label"]: p["value"] for p in series} == expected, (name, series, controller.statusMessage)
