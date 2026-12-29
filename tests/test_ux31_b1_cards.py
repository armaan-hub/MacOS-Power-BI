"""UX31.B1: the multi-row card and its export. Expected values are plain Python over the rows."""
from __future__ import annotations

from decimal import Decimal

import pytest

import test_ux11_store_relationship as star
from test_ux11_store_relationship import app  # noqa: F401
from test_ux29_a3_two_tables import make, number

EMPTY = ["C9", "", "UK", "g", "7"]
SPACES = ["C10", "   ", "UK", "g", "11"]
MEASURES = {"Mixed": "SUM(customers[Credit]) + SUM(sales[Amount])", "Am": "SUM(sales[Amount])"}


def blank_group(measure: str) -> Decimal:
    """(Blank) = the sales without a known segment, and for Mixed also the credit of customers with a blank Segment."""
    segment = {row[0].casefold(): row[1] for row in star.CUSTOMERS[1:]}
    total = sum(Decimal(row[2]) for row in star.SALES if not segment.get(row[0].casefold(), "").strip())
    if measure == "Mixed":
        total += sum(Decimal(row[4]) for row in star.CUSTOMERS[1:] if not row[1].strip())
    return total


def model_with(app, folder, size: str, monkeypatch, extra):  # noqa: F811
    monkeypatch.setattr(star, "CUSTOMERS", [*star.CUSTOMERS, *extra])
    controller = make(app, folder, size, True)
    home = star.ids(controller)[0]
    controller.selectTable(star.table_source(controller, "sales"))
    for name, expression in MEASURES.items():
        assert controller.create_measure(name, expression, home_table_id=home), controller.statusMessage
    return controller


def cards(app, controller, title: str, fields) -> dict[str, list[str]]:  # noqa: F811
    star.add(controller, "multiRowCard", title, [("Fields", table, field) for table, field in fields])
    data = star.pump(app, controller, lambda c: c.visualCardData(title))
    assert data.get("kind") == "multiRow" and data["rows"], data
    return {row["title"]: [cell["value"] for cell in row["cells"]] for row in data["rows"]}


@pytest.mark.parametrize("extra", [[EMPTY], [EMPTY, SPACES], [SPACES]], ids=["empty", "empty-and-spaces", "spaces"])
@pytest.mark.parametrize("size,measure", [("memory", "Mixed"), ("memory", "Am"), ("large", "Am")])
def test_oi803_the_blank_card_counts_the_blank_segment_and_the_unmatched_rows(app, tmp_path, monkeypatch, size, measure, extra):  # noqa: F811
    controller = model_with(app, tmp_path, size, monkeypatch, extra)
    try:
        found = cards(app, controller, "cards", [("customers", "Segment"), ("sales", f"__dax_measure__:{measure}")])
        assert number(found["(Blank)"][0]) == blank_group(measure)
        retail = sum(Decimal(row[2]) for row in star.SALES if star.by_segment(row) == "Retail")
        assert number(found["Retail"][0]) == retail + (30 if measure == "Mixed" else 0)  # C1 10 + C2 20
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("size", ["memory", "large"])
@pytest.mark.parametrize("segment", ["", "   "], ids=["empty", "spaces"])
def test_oi803_a_blank_segment_with_sales_is_in_the_blank_card(app, tmp_path, monkeypatch, size, segment):  # noqa: F811
    controller = model_with(app, tmp_path, size, monkeypatch, [["C7", segment, "UK", "g", "7"]])
    try:
        found = cards(app, controller, "cards", [("customers", "Segment"), ("sales", "__dax_measure__:Am")])
        assert number(found["(Blank)"][0]) == blank_group("Am")
    finally:
        controller._close_project_store()
