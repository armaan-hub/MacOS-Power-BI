"""UX21.A1 OI-092 (date-axis part): a related date axis of a large table names its days, as in memory."""
from __future__ import annotations

from decimal import Decimal

import pytest

import test_ux11_store_relationship as rel

DAY = {"C1": "2024-01-02", "C2": "2024-01-03", "C3": "2024-02-05", "C4": "2024-02-06", "C5": "2024-03-07", "C6": "2024-03-08"}
CUSTOMERS = [["CustomerID", "Since"], *([key, day] for key, day in DAY.items())]


def by_day(row) -> str:
    return DAY.get(row[0].upper(), "")  # plain Python: keys match without case


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(["ux21.a1"])


@pytest.fixture(params=["with_unmatched", "all_matched"])
def linked(app, tmp_path, monkeypatch, request):
    monkeypatch.setattr(rel, "CUSTOMERS", CUSTOMERS)
    if request.param == "all_matched":  # no sales row without a customer: the related column has no blank
        monkeypatch.setattr(rel, "SALES", [row for row in rel.SALES if row[0].upper() in DAY])
    controller = rel.build(app, tmp_path)
    rel.relate(controller)
    yield controller


def test_a_related_date_axis_names_its_days(app, linked):
    rel.add(linked, "column", "c", [("X-axis", "customers", "Since"), ("Y-axis", "sales", "Amount")])
    assert rel.series(app, linked, "c") == rel.total_by(by_day), linked.statusMessage


def test_a_related_date_in_a_matrix_names_its_days(app, linked):
    rel.add(linked, "matrix", "m", [("Rows", "customers", "Since"), ("Values", "sales", "Amount")])
    found = rel.pump(app, linked, lambda c: c.visualMatrixData("m"))
    got = {row["values"][0]: Decimal(row["values"][1].replace(",", "")) for row in found["rows"]}
    want = rel.total_by(by_day)
    assert {("" if k in ("(Blank)", "(null)") else k): v for k, v in got.items() if k != "Total"} == want, got


def test_a_click_on_a_related_day_filters(app, linked):
    rel.add(linked, "column", "c", [("X-axis", "customers", "Since"), ("Y-axis", "sales", "Amount")])
    rel.add(linked, "column", "k", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", "Amount")])
    rel.series(app, linked, "c")
    linked.toggle_cross_filter("c", "2024-02-05")
    want = {}
    for row in rel.SALES:
        if by_day(row) == "2024-02-05":
            want[row[1]] = want.get(row[1], 0) + Decimal(row[2])
    assert rel.series(app, linked, "k") == want, linked.statusMessage
