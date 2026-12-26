"""UX21.A2 OI-470: a month or year bar of a large date/time column filters its rows, as in memory."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

MONTHS = ("2026-01-02 10:15:00", "2026-02-03 23:59:59", "2026-03-04 00:00:00")
YEARS = ("2025-01-02 10:15:00", "2026-02-03 23:59:59", "2027-03-04 00:00:00")


@pytest.mark.parametrize("cells,label,with_blank", [
    (MONTHS, "Jan", False), (MONTHS, "Feb", True), (YEARS, "2025", False), (YEARS, "2027", True),
    (("2026-01-02", "2026-02-03", "2026-03-04"), "Jan", False),
], ids=["month", "month_blank", "year", "year_blank", "date_month"])
def test_a_click_on_a_bar_of_a_date_time_column(tmp_path_factory, cells, label, with_blank):
    """plain Python: 900 rows of Amount 1 over three (or four, with blanks) cells: 300 (or 225) rows each."""
    days = (*cells, "") if with_blank else cells
    rows = [[f"R{i % 2}", days[i % len(days)], "1", "1"] for i in range(900)]
    expected = sum(1 for r in rows if r[1] and (r[1][:4] == label or label == {"01": "Jan", "02": "Feb"}.get(r[1][5:7])))
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], rows)
    app = both[0]
    for name, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Day"), ("Y-axis", "Amount")], title="d")
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        sweep.settle(app, controller, lambda c: c.visualSeries("d"))
        controller.toggle_cross_filter("d", label)
        series = sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        assert sum(p["value"] for p in series) == expected, (name, series, controller.statusMessage)


def test_a_slicer_pick_on_a_large_date_time_column_still_filters(tmp_path_factory):
    """plain Python: 300 rows hold each cell."""
    rows = [[f"R{i % 2}", MONTHS[i % 3], "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], rows)
    app = both[0]
    for name, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        sweep.add(controller, "slicer", [("Fields", "Day")], title="s")
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        listed = sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        assert sum(p["value"] for p in listed) == 900
        controller.toggle_cross_filter("s", MONTHS[0])
        series = sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        assert sum(p["value"] for p in series) == 300, (name, series, controller.statusMessage)
