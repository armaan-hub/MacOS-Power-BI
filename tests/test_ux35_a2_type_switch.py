"""UX35.A2: changing the type of a visual keeps what the user chose (OI-841 wells, OI-829 Min / Max / Distinct count on a
card). Expected values are written by hand from the synthetic rows below."""

from __future__ import annotations

import copy
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import test_ux11_store_relationship as star  # noqa: E402
from analytics_studio.project import load_project  # noqa: E402
from test_ux29_a3_two_tables import make as two_tables  # noqa: E402
from ux28_b4_large_pair import pair, settle  # noqa: E402

CSV = """q,t,n,p,lat,lon
a,x,3,2,1,1
a,k,4,2,1,1
b,m,,2,2,2
b,m,,2,2,2
d,y,8,2,3,3
"""
SIZES = ("small", "large")
WELLS = {
    "matrix": {"Rows": "q", "Values": "n"},
    "matrix_columns": {"Rows": "q", "Columns": "t", "Values": "n"},
    "column": {"X-axis": "q", "Y-axis": "n"},
    "pie": {"Legend": "q", "Y-axis": "n"},
    "kpi": {"Trend axis": "q", "Indicator": "n"},
    "lineClusteredColumn": {"X-axis": "q", "Column Y-axis": "n", "Line Y-axis": "p"},
    "map": {"Location": "q", "Size": "n"},
    "scatter": {"Details": "q", "X-axis": "p", "Y-axis": "n"},
}
THROUGH = ("card", "multiRowCard", "gauge", "slicer", "table")


@pytest.fixture(scope="module")
def pairs():
    app, small, large = pair(CSV)
    assert large._store_tables_loaded() and not small._store_tables_loaded()  # the large side reads the store
    return app, {"small": small, "large": large}


@pytest.fixture
def boxes(monkeypatch):
    said = []
    for name in ("critical", "warning", "information", "question"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(
            lambda *a, **k: (said.append(a[1:3]), QMessageBox.StandardButton.Yes)[1]))
    return said


@pytest.fixture
def fresh():
    def made(size):
        app, small, large = pair(CSV)
        c = small if size == "small" else large
        assert c._store_tables_loaded() == (size == "large")
        return app, c
    return made


def add(c, kind, title="v"):
    star.add(c, kind.split("_")[0], title, [(well, "sales", field) for well, field in WELLS[kind].items()])
    c.selectVisual(title)


def visual(c, title="v"):
    return next(v for v in c._active_page()["visuals"] if v["title"] == title)


def wells(c, title="v"):
    return {well: list(items) for well, items in visual(c, title)["fields"].items() if items}


def switch(c, *types, title="v"):
    for kind in types:
        c.set_visual_type(title, kind)
        assert visual(c, title)["type"] == kind, c.statusMessage


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("through", THROUGH)
@pytest.mark.parametrize("kind", WELLS)
def test_there_and_back_keeps_the_wells(pairs, size, kind, through):
    app, both = pairs
    c = both[size]
    title = f"{kind}-{through}"
    add(c, kind, title)
    before = (visual(c, title)["type"], wells(c, title), visual(c, title).get("table_id"))
    switch(c, through, kind.split("_")[0], title=title)
    assert (visual(c, title)["type"], wells(c, title), visual(c, title).get("table_id")) == before
    c.remove_visual(visual(c, title)["id"])


@pytest.mark.parametrize("size", SIZES)
def test_the_matrix_back_shows_its_numbers_and_a_chain_keeps_the_category(fresh, size):
    app, c = fresh(size)
    add(c, "matrix")
    switch(c, "card", "column")
    assert wells(c) == {"X-axis": ["q"], "Y-axis": ["n"]}
    switch(c, "card", "matrix")
    data = star.pump(app, c, lambda x: x.visualMatrixData("v"))
    # a = 3 + 4; b has only blanks; d = 8
    assert {r["values"][0]: r["values"][1] for r in data["rows"]} == {"a": "7", "b": "", "d": "8"}, data


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("change", ["added", "removed"])
def test_a_field_the_user_changed_on_the_card_wins(fresh, size, change):
    app, c = fresh(size)
    add(c, "matrix")
    switch(c, "card")
    if change == "added":
        c.add_field_to_well("Fields", "p")
        switch(c, "matrix")
        assert wells(c) == {"Values": ["n", "p"]}
    else:
        c.remove_field_from_well("Fields", "n")
        switch(c, "matrix")
        assert wells(c) == {}


@pytest.mark.parametrize("size", SIZES)
def test_a_default_title_that_follows_the_type_keeps_the_memory(fresh, size):
    app, c = fresh(size)
    add(c, "matrix", "Matrix")
    identity = c._active_page()["visuals"][0]["id"]
    shown = lambda: next(v for v in c._active_page()["visuals"] if v["id"] == identity)
    c.set_visual_type("Matrix", "card")
    assert shown()["title"] != "Matrix", c.statusMessage
    c.set_visual_type(shown()["title"], "matrix")
    assert shown()["title"] == "Matrix" and wells(c, "Matrix") == {"Rows": ["q"], "Values": ["n"]}


@pytest.mark.parametrize("size", SIZES)
def test_no_other_visual_takes_the_memory(fresh, size):
    app, c = fresh(size)
    add(c, "matrix")
    switch(c, "card")
    c.selectVisual("v")
    c.copy_selected_visual()
    c.paste_visual()
    pasted = next(v for v in c._active_page()["visuals"] if v["id"] != visual(c)["id"])
    pasted["title"] = "w"
    switch(c, "matrix", title="w")
    assert wells(c, "w") == {"Values": ["n"]}
    c.duplicate_page(c._active_page()["id"])
    switch(c, "matrix")
    assert wells(c) == {"Values": ["n"]}


@pytest.mark.parametrize("size", SIZES)
def test_a_visual_deleted_and_made_again_under_the_same_name(fresh, size):
    app, c = fresh(size)
    add(c, "matrix")
    switch(c, "card")
    c.remove_visual(visual(c)["id"])
    star.add(c, "card", "v", [("Fields", "sales", "n")])
    switch(c, "matrix")
    assert wells(c) == {"Values": ["n"]}


@pytest.mark.parametrize("size", SIZES)
def test_a_renamed_field_does_not_come_back_under_its_old_name(fresh, size):
    app, c = fresh(size)
    add(c, "matrix")
    switch(c, "card")
    if size == "large":  # a large table renames in the Data view
        assert c.renameStoreColumn(star.table_source(c, "sales"), "q", "q2"), c.statusMessage
        settle(app, c)
        while any(x.headers[0] == "q" for x in c._loaded_candidates.values()):
            app.processEvents()
    else:
        assert c.renameField(visual(c)["table_id"], "q", "q2"), c.statusMessage
    switch(c, "matrix")
    assert wells(c) == {"Values": ["n"]}


@pytest.mark.parametrize("size", SIZES)
def test_a_deleted_measure_does_not_come_back(fresh, boxes, size):
    app, c = fresh(size)
    c.create_measure("Total", "SUM(sales[n])")
    assert any(m["name"] == "Total" for m in c._project["model"]["measures"]), c.statusMessage
    star.add(c, "column", "v", [("X-axis", "sales", "q"), ("Y-axis", "sales", "[measure]:Total")])
    switch(c, "slicer")
    assert c.remove_measure("Total"), c.statusMessage
    switch(c, "column")
    assert wells(c) == {"X-axis": ["q"]}


@pytest.mark.parametrize("size", SIZES)
def test_the_memory_is_not_saved_and_ends_with_the_project(fresh, boxes, tmp_path, size):
    app, c = fresh(size)
    add(c, "matrix")
    switch(c, "card")
    path = tmp_path / "p.npa"
    assert c._save_to(path), (c.statusMessage, boxes)
    assert "Rows" not in str(load_project(path)[0]["report"])
    assert c.open_project_path(path), (c.statusMessage, boxes)
    switch(c, "matrix")
    assert wells(c) == {"Values": ["n"]}
    switch(c, "card")
    assert c._type_switches
    assert c._save_to(path), (c.statusMessage, boxes)
    c.new_project_dialog()
    assert c._type_switches == {}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(params=["memory", "large"])
def size(request):
    return request.param


def test_the_multi_row_card_is_asked_about_the_remembered_fields(app, tmp_path):
    c = two_tables(app, tmp_path, "memory", True)
    c.selectTable(star.table_source(c, "sales"))
    star.add(c, "matrix", "v", [("Rows", "customers", "Segment"), ("Values", "sales", "Amount")])
    switch(c, "card")
    before = copy.deepcopy(c._project["report"])
    c.set_visual_type("v", "multiRowCard")
    assert "takes fields of one table" in c.statusMessage
    assert c._project["report"] == before
    switch(c, "matrix")
    assert len(wells(c)["Rows"]) == 1
    c._close_project_store()


@pytest.mark.parametrize("size_name", ["memory", "large"])
def test_the_way_back_from_a_multi_row_card_brings_the_old_table(app, tmp_path, size_name):
    c = two_tables(app, tmp_path, size_name, True)
    c.selectTable(star.table_source(c, "sales"))
    star.add(c, "table", "v", [("Fields", "customers", "Segment"), ("Fields", "sales", "Amount")])
    segment = next(i for i in visual(c)["fields"]["Fields"]
                   if (i.get("column") if isinstance(i, dict) else i) == "Segment")
    c.selectVisual("v")
    c.remove_field_from_well("Fields", segment)
    before = (visual(c)["table_id"], wells(c))
    switch(c, "multiRowCard", "table")
    assert (visual(c)["table_id"], wells(c)) == before
    c._close_project_store()
