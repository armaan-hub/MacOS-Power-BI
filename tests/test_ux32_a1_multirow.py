"""UX32.A1 OI-814: a visual changed to a Multi-row card keeps its fields; fields of two tables that a card cannot take
are refused before anything changes. Expected numbers are plain Python on the synthetic rows.
"""
from __future__ import annotations

import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

import pytest
from PySide6.QtWidgets import QApplication

import test_ux11_store_relationship as star
from test_ux29_a3_two_tables import make

REFUSAL = ("A multi-row card takes fields of one table. This visual uses {}. "
           "Keep it as it is, or remove the fields of one table first.")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(params=["memory", "large"])
def model(request, app, tmp_path):
    controller = make(app, tmp_path, request.param, True)
    controller.selectTable(star.table_source(controller, "sales"))
    yield request.param, controller
    controller._close_project_store()


def _visual(c, title):
    return next(v for v in c._active_page()["visuals"] if v["title"] == title)


def _rows(app, c, title):
    data = star.pump(app, c, lambda c: c.visualCardData(title))
    return {r["title"]: [Decimal(x["value"].replace(",", "")) for x in r["cells"]] for r in data["rows"]}


def _by_channel(column: int = 2) -> dict:
    out: dict = {}
    for row in star.SALES:
        out.setdefault(row[1], Decimal(0))
        out[row[1]] += Decimal(row[column])
    return {key: [value] for key, value in out.items()}


ONE_TABLE = {
    "table": [("Fields", "sales", "Channel"), ("Fields", "sales", "Amount")],
    "column": [("X-axis", "sales", "Channel"), ("Y-axis", "sales", "Amount")],
    "matrix": [("Rows", "sales", "Channel"), ("Values", "sales", "Amount")],
    "lineClusteredColumn": [("X-axis", "sales", "Channel"), ("Line Y-axis", "sales", "Amount")],  # a line value only
}


@pytest.mark.parametrize("kind", ONE_TABLE)
def test_fields_of_one_table_are_kept_and_undo_brings_them_back(app, model, kind):
    _size, c = model
    star.add(c, kind, "v", ONE_TABLE[kind])
    app.processEvents()
    before = copy.deepcopy(_visual(c, "v"))
    c.set_visual_type("v", "multiRowCard")
    assert _visual(c, "v")["type"] == "multiRowCard", c.statusMessage
    assert _visual(c, "v")["fields"]["Fields"] == ["Channel", "Amount"]
    assert _rows(app, c, "v") == _by_channel()
    app.processEvents()
    assert c.undo()
    assert (_visual(c, "v")["type"], _visual(c, "v")["fields"]) == (before["type"], before["fields"])


def test_a_field_removed_leaves_a_card_of_the_other_table(app, model):
    _size, c = model
    star.add(c, "table", "v", [("Fields", "customers", "Segment"), ("Fields", "sales", "Amount")])
    segment = next(i for i in _visual(c, "v")["fields"]["Fields"]
                   if (i.get("column") if isinstance(i, dict) else i) == "Segment")
    c.selectVisual("v")
    c.remove_field_from_well("Fields", segment)
    c.set_visual_type("v", "multiRowCard")
    assert _rows(app, c, "v") == {"": [sum(Decimal(r[2]) for r in star.SALES)]}, c.statusMessage


@pytest.mark.parametrize("kind, wells", [
    ("table", [("Fields", "customers", "Segment"), ("Fields", "sales", "Amount")]),
    ("column", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", "Amount")]),
    ("matrix", [("Rows", "customers", "Segment"), ("Values", "sales", "Amount")]),
])
def test_fields_of_two_tables(app, model, kind, wells):
    size, c = model
    star.add(c, kind, "v", wells)
    c.selectVisual("v")
    c.set_visual_property("sortOrder", "asc")
    c.selectTable(star.table_source(c, "sales"))
    star.add(c, "slicer", "s", [("Fields", "sales", "Channel")])
    c.toggle_cross_filter("s", "Web")
    c.selectVisual("v")
    app.processEvents()
    c._record_report_step()
    before = copy.deepcopy(c._project["report"])
    crossed = dict(c._cross_filters)
    steps = len(c._history.undo_steps)
    c.set_visual_type("v", "multiRowCard")
    app.processEvents()
    c._record_report_step()
    if size == "large":  # adding these two fields to a card works here, so the change of type keeps them
        web = star.total_by(star.by_segment, lambda row: row[1] == "Web")
        want = {k or "(Blank)": [v] for k, v in web.items()}
        assert _rows(app, c, "v") == want, c.statusMessage
        return
    assert c.statusMessage in (REFUSAL.format("customers and sales"), REFUSAL.format("sales and customers"))
    assert c._project["report"] == before
    assert c._cross_filters == crossed
    assert len(c._history.undo_steps) == steps
