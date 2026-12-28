"""UX25.A4 OI-633: the Total row of a related-table Table under a visual Top N. Expected values are plain Python."""
from __future__ import annotations

from pathlib import Path

import pytest

from test_ux10_model import _app_controller, _load, _relate, _use

CUSTOMERS = [("C1", "Ann", 5), ("C2", "Bo", 50), ("C3", "Cy", 40)]
SALES = [("C1", 10), ("C2", 20), ("C3", 100), ("C1", 1), ("C2", 7), ("C3", 5)]
SPENT = {name: sum(a for c, a in SALES if c == key) for key, name, _s in CUSTOMERS}


@pytest.mark.parametrize("measure", [False, True], ids=["column", "measure"])
@pytest.mark.parametrize("case", ["top", "bottom", "filtered", "ties-top", "ties-bottom"])
def test_the_rows_and_the_total_row_follow_the_top_n(tmp_path: Path, case: str, measure: bool) -> None:
    customers = [("C1", "Ann", 40), ("C2", "Bo", 50), ("C3", "Cy", 40)] if case.startswith("ties") else CUSTOMERS
    controller = _app_controller(tmp_path)
    ids = {"customers": _load(controller, tmp_path, "customers", "CustomerID,Name,Score", customers),
           "sales": _load(controller, tmp_path, "sales", "CustomerID,Amount", SALES)}
    _relate(controller, ids["customers"], "CustomerID", ids["sales"], "CustomerID")
    value = "Amount"
    if measure:
        _use(controller, ids["sales"])
        assert controller.create_measure("Spent", "SUM(sales[Amount])", home_table_id=ids["sales"]), controller.statusMessage
        value = "__dax_measure__:Spent"
    controller.setCurrentView("Report")
    controller.add_visual("table", "t", 20, 20, 600, 400)
    controller.selectVisual("t")
    for table, field in (("customers", "Name"), ("sales", value)):
        _use(controller, ids[table])
        controller.add_field_to_well("Fields", field)
    assert len(controller._active_page()["visuals"][0]["fields"]["Fields"]) == 2, controller.statusMessage
    controller.set_visual_property("table_totals", True)
    _use(controller, ids["customers"])
    controller.selectVisual("t")
    if case == "filtered":  # the filter comes first: Bo is gone before the Top 2 is ranked
        assert controller.addVisualFilterRule("t", ids["customers"], "Score", "less_than", "50", "", "", "and"), controller.statusMessage
    count = 1 if case == "filtered" else 2  # filtered: Cy stays only when the filter ran first
    direction = "bottom" if case.endswith("bottom") else "top"
    assert controller.addVisualTopNFilter("t", ids["customers"], "Name", direction, count, "Score"), controller.statusMessage
    pool = [c for c in customers if case != "filtered" or c[2] < 50]
    ranked = sorted(pool, key=lambda c: (c[2] if direction == "bottom" else -c[2], c[1].casefold()))
    kept = {name for _k, name, _s in ranked[:count]}
    data = controller.visualTableData("t")
    at = data["columns"].index("Name")
    assert {row["values"][at] for row in data["rows"]} == kept, data
    assert data["total_rows"] == len(kept), data
    cells = controller.visualTableTotals("t")["cells"]
    assert cells[0] == "Total" and float(cells[1].replace(",", "")) == sum(SPENT[name] for name in kept), cells
