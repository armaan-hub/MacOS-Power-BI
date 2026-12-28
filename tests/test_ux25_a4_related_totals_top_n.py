"""UX25.A4 OI-633: the Total row of a related-table Table under a visual Top N. Expected values are plain Python."""
from __future__ import annotations

from pathlib import Path

import pytest

from test_ux10_model import _app_controller, _load, _relate, _use

CUSTOMERS = [("C1", "Ann", 5), ("C2", "Bo", 50), ("C3", "Cy", 40)]
SALES = [("C1", 10), ("C2", 20), ("C3", 100), ("C1", 1), ("C2", 7), ("C3", 5)]
SPENT = {name: sum(a for c, a in SALES if c == key) for key, name, _s in CUSTOMERS}


@pytest.mark.xfail(strict=True, reason="OI-633: the rows of a related-table Table ignore the Top N; needs _cross_table_table_data")
@pytest.mark.parametrize("direction", ["top", "bottom"])
def test_the_total_row_follows_the_top_n(tmp_path: Path, direction: str) -> None:
    controller = _app_controller(tmp_path)
    ids = {"customers": _load(controller, tmp_path, "customers", "CustomerID,Name,Score", CUSTOMERS),
           "sales": _load(controller, tmp_path, "sales", "CustomerID,Amount", SALES)}
    _relate(controller, ids["customers"], "CustomerID", ids["sales"], "CustomerID")
    controller.setCurrentView("Report")
    controller.add_visual("table", "t", 20, 20, 600, 400)
    controller.selectVisual("t")
    for table, field in (("customers", "Name"), ("sales", "Amount")):
        _use(controller, ids[table])
        controller.add_field_to_well("Fields", field)
    controller.set_visual_property("table_totals", True)
    _use(controller, ids["customers"])
    controller.selectVisual("t")
    assert controller.addVisualTopNFilter("t", ids["customers"], "Name", direction, 2, "Score"), controller.statusMessage
    scores = sorted(CUSTOMERS, key=lambda c: c[2], reverse=direction == "top")
    kept = {name for _k, name, _s in scores[:2]}
    data = controller.visualTableData("t")
    at = data["columns"].index("Name")
    assert {row["values"][at] for row in data["rows"]} == kept, data
    cells = controller.visualTableTotals("t")["cells"]
    assert cells[0] == "Total" and float(cells[1].replace(",", "")) == sum(SPENT[name] for name in kept), cells
