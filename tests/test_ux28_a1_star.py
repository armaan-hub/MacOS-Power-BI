"""UX28.A1 OI-092 / OI-192. Expected words are the in-memory path's; expected numbers are plain Python over the same rows."""

from __future__ import annotations

import pytest

import test_ux11_store_relationship as star
from analytics_studio import file_import
from test_ux11_store_relationship import app  # noqa: F401

REFUSED = "This visual is bound to another table. Select a related-table field only for a Table visual with one measure."
TABLES = {"Segment": "customers", "Country": "customers", "Channel": "sales", "Name": "other"}


@pytest.fixture(params=["memory", "large"])
def model(request, app, tmp_path):  # noqa: F811
    if request.param == "large":
        controller = star.build(app, tmp_path)
    else:
        controller = star.StudioController()
        controller._effective_app_data_dir = lambda: str(tmp_path)
        for name, rows in (("customers", star.CUSTOMERS), ("sales", [["CustomerID", "Channel", "Amount"], *star.SALES])):
            path = star._write(tmp_path / f"{name}.csv", rows)
            assert controller._commit_import(path, file_import.parse_file(path))
    other = star._write(tmp_path / "other.csv", [["Name", "V"], ["x", "1"], ["y", "2"]])
    assert controller._commit_import(other, file_import.parse_file(other))
    star.relate(controller)
    yield request.param, controller
    controller._close_project_store()


def add_axis(controller, column: str) -> list:
    controller.selectVisual("c")
    controller.selectTable(star.table_source(controller, TABLES[column]))
    controller.add_field_to_well("X-axis", column)
    visual = next(v for v in controller._active_page()["visuals"] if v["title"] == "c")
    return [item["column"] if isinstance(item, dict) else item for item in visual["fields"]["X-axis"]]


def test_oi092_a_second_axis_field_of_an_unrelated_table_is_refused(app, model):  # noqa: F811
    _size, controller = model
    star.add(controller, "column", "c", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", "Amount")])
    assert add_axis(controller, "Name") == ["Segment"], controller.statusMessage
    assert controller.statusMessage == REFUSED
    assert star.series(app, controller, "c") == star.total_by(star.by_segment), controller.visualErrorMessage("c")


def test_oi092_a_second_axis_field_beside_an_unrelated_one_is_refused(app, model):  # noqa: F811
    _size, controller = model
    star.add(controller, "column", "c", [("X-axis", "other", "Name")])
    assert add_axis(controller, "Segment") == ["Name"], controller.statusMessage
    assert controller.statusMessage == REFUSED


@pytest.mark.parametrize("first,second", [("Segment", "Country"), ("Channel", "Segment")])
def test_oi092_related_second_axis_fields_are_still_accepted(app, model, first, second):  # noqa: F811
    _size, controller = model
    star.add(controller, "column", "c", [("X-axis", TABLES[first], first), ("Y-axis", "sales", "Amount")])
    assert add_axis(controller, second) == [first, second], controller.statusMessage


def test_oi192_countrows_of_a_table_beside_the_large_one_says_so(app, tmp_path):  # noqa: F811
    controller = star.build(app, tmp_path)
    try:
        other = star._write(tmp_path / "other.csv", [["Name", "V"], ["x", "1"], ["y", "2"]])
        assert controller._commit_import(other, file_import.parse_file(other))
        # UX29.A3 OI-192: plain aggregates of both tables are answered now (plain Python: the amounts over the 2 rows of other)
        assert controller.create_measure("Both", "DIVIDE(SUM(sales[Amount]), COUNTROWS(other))"), controller.statusMessage
        want = sum(int(row[2]) for row in star.SALES) / 2
        controller.add_visual("card", "b", 20, 20, 300, 200)
        controller.selectVisual("b")
        controller.add_field_to_well("Fields", "__dax_measure__:Both")
        shown = star.pump(app, controller, lambda c: c.visualCardData("b"))["value"]
        assert float(shown.replace(",", "")) == want, shown
        assert not controller.create_measure("Mixed", "DIVIDE(SUMX(sales, sales[Amount]), COUNTROWS(other))")
        assert "it uses table other, which sits beside the large table sales" in controller.statusMessage, controller.statusMessage
        assert controller.create_measure("Small", "COUNTROWS(other)"), controller.statusMessage
        controller.add_visual("card", "k", 20, 20, 300, 200)
        controller.selectVisual("k")
        controller.add_field_to_well("Fields", "__dax_measure__:Small")
        assert star.pump(app, controller, lambda c: c.visualCardData("k"))["value"] == "2", controller.statusMessage
    finally:
        controller._close_project_store()
