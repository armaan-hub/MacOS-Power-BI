"""UX31.B2 OI-811 / OI-812: small-table matrices keep the unmatched keys' amount once. Expected values are plain Python."""
from __future__ import annotations

from decimal import Decimal

import pytest

import test_ux11_store_relationship as star
from test_ux11_store_relationship import app  # noqa: F401
from test_ux29_a3_two_tables import make, number

EMPTY_COUNTRY = [["C9", "Retail", "", "g", "7"]]
BLANK_NO_SALES = [["C9", "", "UK", "g", "7"]]
BLANK_SALES = [["C7", "", "UK", "g", "7"]]
EXTRAS = pytest.mark.parametrize(
    "extra", [[], EMPTY_COUNTRY, BLANK_NO_SALES, BLANK_SALES],
    ids=["plain", "empty-column-cell", "blank-segment-no-sales", "blank-segment-sales"])


def model(app, folder, monkeypatch, extra):  # noqa: F811
    monkeypatch.setattr(star, "CUSTOMERS", [*star.CUSTOMERS, *extra])
    controller = make(app, folder, "memory", True)
    home = star.ids(controller)[0]
    controller.selectTable(star.table_source(controller, "sales"))
    assert controller.create_measure("Am", "SUM(sales[Amount])", home_table_id=home), controller.statusMessage
    return controller


def matrix_rows(app, controller, title: str, wells) -> list[list[str]]:  # noqa: F811
    star.add(controller, "matrix", title, wells)
    return [row["values"] for row in star.pump(app, controller, lambda c: c.visualMatrixData(title))["rows"]]


@EXTRAS
@pytest.mark.parametrize("column", [("customers", "Country"), ("sales", "Channel")], ids=["country", "channel"])
@pytest.mark.parametrize("value", ["__dax_measure__:Am", "Amount"], ids=["measure", "column-sum"])
def test_oi811_a_matrix_with_columns_holds_every_sale_once(app, tmp_path, monkeypatch, extra, column, value):  # noqa: F811
    controller = model(app, tmp_path, monkeypatch, extra)
    rows = matrix_rows(app, controller, "m", [("Rows", "customers", "Segment"), ("Columns", *column), ("Values", "sales", value)])
    assert sum(number(cell) for row in rows for cell in row[1:] if cell) == sum(Decimal(row[2]) for row in star.SALES)
    assert sum(row[0] in {"", "(null)"} for row in rows) == 1


@pytest.mark.parametrize("extra", [[], BLANK_SALES], ids=["plain", "blank-segment-sales"])
@pytest.mark.parametrize("pick", ["", "Retail"], ids=["no-filter", "retail"])
def test_oi812_a_column_sum_matrix_follows_the_filter_and_has_one_blank_row(app, tmp_path, monkeypatch, extra, pick):  # noqa: F811
    controller = model(app, tmp_path, monkeypatch, extra)
    customers = star.ids(controller)[1]
    wells = [("Rows", "customers", "Segment"), ("Values", "sales", "Amount")]
    star.add(controller, "matrix", "m", wells)
    if pick:
        assert controller.addPageFilter(customers, "Segment", pick), controller.statusMessage
    found = [row["values"] for row in star.pump(app, controller, lambda c: c.visualMatrixData("m"))["rows"]]
    want = star.total_by(star.by_segment, lambda row: not pick or star.by_segment(row) == pick)
    assert sorted(("" if name == "(null)" else name, number(value)) for name, value in found) == sorted(want.items())


def test_oi812_a_column_sum_card_and_matrix_drop_the_unmatched_rows_under_a_dimension_filter(app, tmp_path, monkeypatch):  # noqa: F811
    controller = model(app, tmp_path, monkeypatch, [])
    customers = star.ids(controller)[1]
    star.add(controller, "card", "k", [("Fields", "sales", "Amount")])
    star.add(controller, "matrix", "m", [("Rows", "sales", "Channel"), ("Values", "sales", "Amount")])
    assert controller.addPageFilter(customers, "Segment", "Retail"), controller.statusMessage
    want = star.total_by(lambda row: row[1], lambda row: star.by_segment(row) == "Retail")
    assert number(star.pump(app, controller, lambda c: c.visualCardData("k"))["value"]) == sum(want.values())
    rows = star.pump(app, controller, lambda c: c.visualMatrixData("m"))["rows"]
    assert {row["values"][0]: number(row["values"][1]) for row in rows} == want
