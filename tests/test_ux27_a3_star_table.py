"""UX27.A3 OI-675: a large Table with a related table's column and a measure draws its rows and total."""
from decimal import Decimal

import pytest

import test_ux11_store_relationship as star
from test_ux11_store_relationship import app, made  # noqa: F401


@pytest.mark.parametrize("sales_column", [False, True])
def test_related_column_with_a_measure(made, sales_column):  # noqa: F811
    application, controller, _work = made
    wells = [("Fields", "customers", "Segment"), *([("Fields", "sales", "Channel")] if sales_column else []),
             ("Fields", "sales", star.TOTAL)]
    star.add(controller, "table", "t", wells)
    data = star.pump(application, controller, lambda c: c.visualTableData("t"))
    totals = star.pump(application, controller, lambda c: c.visualTableTotals("t"))
    group = (lambda row: (star.by_segment(row), row[1])) if sales_column else (lambda row: (star.by_segment(row),))
    got = {tuple(r["values"][:-1]): Decimal(r["values"][-1].replace(",", "")) for r in data["rows"]}
    assert got == star.total_by(group), data.get("error") or controller.statusMessage
    assert totals, controller.statusMessage
    assert f"{sum(Decimal(r[2]) for r in star.SALES):,}" in str(totals)
