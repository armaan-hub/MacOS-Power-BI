"""UX13.2: large tables after a click, and the last refusals.

One table of 5,000 rows, loaded in memory and as a large table (tools/store_sweep.py). Expected values are plain Python over
the same rows. PNGs go to UX13_2_PNG_DIR."""

from __future__ import annotations

import os
import sys
from collections import defaultdict
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import store_sweep as sweep  # noqa: E402

PNG_DIR = Path(os.environ.get("UX13_2_PNG_DIR") or ROOT.parent / "ux13_shots" / "ux13_2_png")
DATA = sweep.rows()
COL = {name: i for i, name in enumerate(sweep.HEADERS)}


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    app, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("ux13_2"), DATA)
    yield app, memory, store
    store._close_project_store()


def totals(key, value="Amount", keep=lambda row: True):
    out: dict = defaultdict(float)
    for row in DATA:
        if keep(row):
            out[key(row)] += float(row[COL[value]] or 0)
    return dict(out)


def series(c):
    return {point["label"]: point["value"] for point in c.visualSeries("v")}


# OI-219: a measure drilled into a member is filtered to that member
@pytest.mark.parametrize("vtype", ["column", "line", "stackedColumn"])
@pytest.mark.parametrize("value", [sweep.MEASURE, "Amount"])
def test_a_drilled_chart_is_filtered_to_the_drilled_member(pair, vtype, value):
    app, memory, store = pair
    want = totals(lambda r: r[COL["Product"]], keep=lambda r: r[COL["Region"]] == "East")
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, vtype, [("X-axis", "Region"), ("X-axis", "Product"), ("Y-axis", value)])
        sweep.settle(app, controller, series)
        controller.setDrillMode(True)
        sweep.settle(app, controller, lambda c: c.toggle_cross_filter("v", "East") if not drilled(c) else None)
        assert sweep.settle(app, controller, series) == pytest.approx(want), controller.statusMessage


def drilled(c):
    return c.visualDrillState("v")["level"] == 1


# OI-218: Undo and Redo leave the slicer list of a large table filled
def items(c):
    return [str(item.get("label", item.get("value"))) if isinstance(item, dict) else str(item) for item in c.slicerItems("s", "")]


def change_pick(c):
    c.toggle_cross_filter("s", "East")


def change_visual(c):
    c.add_visual("column", "added", 20, 300, 300, 200)


def change_filter(c):
    assert c.addPageFilter(c._active_model_table_id(), "Region", "East"), c.statusMessage


@pytest.mark.parametrize("change", [change_pick, change_visual, change_filter])
def test_the_slicer_list_survives_undo_and_redo(pair, change):
    app, memory, store = pair
    seen = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "slicer", [("Fields", "Region")], title="s")
        first = sweep.settle(app, controller, items)
        assert first
        controller._reset_report_history()  # adding the slicer is not the step that is undone
        change(controller)
        sweep.settle(app, controller, items)
        controller._record_report_step()
        if change is change_pick:  # a pick is not a step: a rename is one
            controller.add_visual("card", "k", 500, 20, 200, 100)
            controller._record_report_step()
        lists = []
        for step in (controller.undo, controller.redo, controller.undo):
            assert step()
            lists.append(sweep.settle(app, controller, items))
        assert lists[0] and lists[1] and lists[2] == first
        if change is not change_filter:  # the filter step alone may shorten the list
            assert lists == [first] * 3
        seen.append(lists)
    assert seen[0] == seen[1]


# OI-218: the table's "Undo last step" cancels the running requests after its refresh; they are asked again
def test_the_slicer_list_comes_back_after_undoing_a_table_step(pair, tmp_path):
    from tests.test_controller_store_remove_column import make_controller, remove

    app = pair[0]
    controller, source_id = make_controller(tmp_path)
    try:
        controller._store_async = True
        sweep.add(controller, "slicer", [("Fields", "region")], title="s")
        want = sweep.settle(app, controller, items)
        assert want == ["R0", "R1", "R2"]
        controller.stateChanged.connect(lambda: items(controller))  # the window reads the list at every change
        assert remove(controller, source_id, "qty"), controller.statusMessage
        assert sweep.settle(app, controller, items) == want
        controller._store_answers.clear()  # an answer not remembered: the list has to be asked again
        assert controller.undoLastStoreStep(source_id), controller.statusMessage
        assert sweep.settle(app, controller, items) == want
    finally:
        controller._close_project_store()


# OI-218: what the old window run most likely saw: its Undo took back the slicer's field, on a small table too
def test_undoing_the_slicer_field_empties_it_and_redo_fills_it_again(pair):
    app, memory, store = pair
    for controller in (memory, store):
        sweep.reset(controller)
        controller.add_visual("slicer", "s", 20, 20, 200, 300)
        controller._reset_report_history()
        controller.selectVisual("s")
        controller.add_field_to_well("Fields", "Region")
        first = sweep.settle(app, controller, items)
        assert first
        controller._record_report_step()
        assert controller.undo()
        assert sweep.settle(app, controller, items) == []
        assert not next(v for v in controller._active_page()["visuals"] if v["title"] == "s").get("fields", {}).get("Fields")
        assert controller.redo()
        assert sweep.settle(app, controller, items) == first


# OI-189, OI-233: a refused card or KPI of a large table says why inside the visual
REASON = "it counts distinct values of a number column"


def refused(pair, vtype, fields):
    """A visual as a saved project holds it (the wells refuse these setups when a field is dropped)."""
    app, _memory, store = pair
    sweep.reset(store)
    store.add_visual(vtype, "v", 20, 20, 600, 400)
    table_id = store._active_model_table_id()
    visual = store._active_page()["visuals"][0]
    visual["table_id"] = table_id
    visual["fields"] = {well: [[table_id, name] for name in names] for well, names in fields.items()}
    store._refresh_report()
    getter = (lambda c: c.visualKpiData("v")) if vtype == "kpi" else (lambda c: c.visualCardData("v"))
    data = sweep.settle(app, store, getter)
    return data, store.visualErrorMessage("v")


@pytest.mark.parametrize("vtype,fields", [
    ("card", {"Fields": [sweep.MEASURE.replace("Total", "Quantities")]}),
    ("card", {"Fields": [sweep.MEASURE.replace("Total", "Quantities"), "Amount"]}),
    ("multiRowCard", {"Fields": [sweep.MEASURE.replace("Total", "Quantities"), "Region"]}),
])
def test_a_refused_card_says_the_reason_inside_the_card(pair, vtype, fields):
    measures = pair[2]._project["model"]["measures"]
    extra = {"name": "Quantities", "expression": "DISTINCTCOUNT(sales[Qty])", "home_table_id": measures[0]["home_table_id"]}
    measures.append(extra)
    try:
        data, _message = refused(pair, vtype, fields)
        assert data.get("kind") == "message" and REASON in data["message"], data
    finally:
        measures.remove(extra)


def test_a_kpi_with_two_trend_fields_says_why(pair):
    data, message = refused(pair, "kpi", {"Indicator": ["Amount"], "Trend axis": ["Date", "Region"]})
    assert data["has_value"] or message, data


# OI-207: a number cell too large for the store's decimal is compared, never dropped
HUGE = ["1e20", "-1e20", "5e30", "2", "0.5", "-3", "", "100000000000000000000.5"]


@pytest.mark.parametrize("operator,value", [
    ("greater_than", "1"), ("less_than", "1"), ("greater_than_or_equal", "2"), ("equals", "2"), ("not_equals", "2"),
])
def test_a_huge_cell_is_not_dropped_by_a_number_filter(operator, value):
    import duckdb
    from decimal import Decimal

    from analytics_studio.store import dax_route

    keep = {
        "greater_than": lambda a, b: a > b, "less_than": lambda a, b: a < b, "greater_than_or_equal": lambda a, b: a >= b,
        "equals": lambda a, b: a == b, "not_equals": lambda a, b: a != b,
    }[operator]
    clause = dax_route._row_clause("a", "decimal_number", {"operator": operator, "value": value})
    assert clause is not None
    con = duckdb.connect()
    con.execute("CREATE TABLE t (a VARCHAR)")
    con.executemany("INSERT INTO t VALUES (?)", [[cell] for cell in HUGE])
    got = [row[0] for row in con.execute(f"SELECT a FROM t WHERE {clause}").fetchall()]
    want = [cell for cell in HUGE if cell and keep(Decimal(cell), Decimal(value))]
    assert sorted(got) == sorted(want)


# OI-229: Small multiples on a number column
@pytest.mark.parametrize("value", ["Amount", sweep.MEASURE])
def test_small_multiples_on_a_number_column(pair, value):
    app, memory, store = pair
    by_panel = totals(lambda r: (r[COL["Lat"]], r[COL["Region"]]))
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", value), ("Small multiples", "Lat")])
        got = sweep.settle(app, controller, lambda c: c.visualPanels("v"))
        assert got["panels"], controller.statusMessage
        seen = {(panel["label"], row["label"]): row["value"] for panel in got["panels"] for row in panel["series"]}
        shown = {panel["label"] for panel in got["panels"]}
        assert len(shown) == min(9, len({r[COL["Lat"]] for r in DATA}))
        assert {(float(p), r): v for (p, r), v in seen.items()} == pytest.approx(
            {(float(p), r): v for (p, r), v in by_panel.items() if float(p) in {float(s) for s in shown}})


# a filter VALUE of 1e19 or more (or with more digits than the store's decimal) is compared exactly, not refused
BIG_CELLS = HUGE + ["1e19", "10000000000000000000", "9999999999999999999.999999999999999999999", "-5e30", "+5E+30",
                    "0005e30", "5.000e30", "0.0", "-0", "1e400", "-1e400", ".5e31", None]
BIG_VALUES = ["1e19", "1e20", "-1e20", "5e30", "-5e30", "100000000000000000000.5", "1e400", "2.0000000000000000000001"]


@pytest.mark.parametrize("operator", [
    "greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal", "equals", "not_equals",
    "is_any_of", "is_none_of",
])
def test_a_huge_filter_value_keeps_the_rows_the_memory_filter_keeps(operator):
    import duckdb

    from analytics_studio import controller as memory_rules
    from analytics_studio.store import dax_route

    con = duckdb.connect()
    con.execute("CREATE TABLE t (a VARCHAR, i INT)")
    con.executemany("INSERT INTO t VALUES (?, ?)", [[cell, i] for i, cell in enumerate(BIG_CELLS)])
    for value in BIG_VALUES:
        clause = {"operator": operator, "value": value}
        if operator in ("is_any_of", "is_none_of"):
            clause = {"operator": operator, "values": [value, "2"]}
        sql = dax_route._row_clause("a", "decimal_number", clause)
        assert sql is not None, value
        compiled = memory_rules._compile_report_filter({"clauses": [clause], "logic": "and"}, "decimal_number", None, None)
        want = [i for i, cell in enumerate(BIG_CELLS)
                if memory_rules._report_filter_matches(cell, compiled, "decimal_number")]
        got = [i for i, in con.execute(f"SELECT i FROM t WHERE {sql} ORDER BY i").fetchall()]
        assert got == want, (value, sql)


@pytest.mark.parametrize("column", ["Amount", "Qty"])
@pytest.mark.parametrize("operator,value", [("less_than", "1e19"), ("greater_than", "-1e20"), ("greater_than", "1e19"),
                                            ("less_than", "1e1000000"), ("greater_than", "1e1000000")])
def test_a_page_filter_with_a_huge_value_on_both_tables(pair, column, operator, value):
    app, memory, store = pair
    keep = (lambda r: r[COL[column]] not in (None, "")) if operator == "less_than" or value.startswith("-") else (
        lambda r: False)
    want = totals(lambda r: r[COL["Region"]], keep=keep)
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])
        controller._active_page()["filters"] = [{
            "table_id": controller._active_model_table_id(), "column": column, "logic": "and",
            "clauses": [{"operator": operator, "value": value}],
        }]
        controller._report_filter_context_cache.clear()
        controller._refresh_report()
        assert sweep.settle(app, controller, series) == pytest.approx(want), controller.statusMessage


# a card with a measure the large table cannot compute (as a saved project carries it) says that reason, in the card;
# a card whose filter keeps no row is empty, not refused
def test_a_refused_measure_card_and_an_empty_card(pair, monkeypatch):
    app, memory, store = pair
    model = store._project["model"]
    saved = next(m for m in memory._project["model"]["measures"] if m["name"] == "Quantities")
    monkeypatch.setitem(model, "measures",
                        [*model["measures"], {**saved, "home_table_id": store._active_model_table_id()}])
    sweep.reset(store)
    sweep.add(store, "card", [("Fields", "__dax_measure__:Quantities")])
    data = sweep.settle(app, store, sweep.getter("card"))
    assert "it counts distinct values of a number column" in data.get("message", ""), data

    sweep.reset(store)
    sweep.add(store, "card", [("Fields", "__dax_measure__:Total")])
    store._active_page()["filters"] = [{
        "table_id": store._active_model_table_id(), "column": "Qty", "logic": "and",
        "clauses": [{"operator": "greater_than", "value": "1e19"}],
    }]
    store._report_filter_context_cache.clear()
    store._refresh_report()
    data = sweep.settle(app, store, sweep.getter("card"))
    said = f"{store.statusMessage} {store.visualErrorMessage('v')} {data.get('message', '')}"
    assert data["value"] in ("", "—") and "Report visual data" not in said, (data, said)


# an empty card is not a refusal: no "not available for large-data tables" words for it
@pytest.mark.parametrize("vtype", ["card", "multiRowCard", "kpi"])
def test_an_empty_card_says_nothing_about_large_tables(pair, vtype):
    app, _memory, store = pair
    sweep.reset(store)
    store.add_visual(vtype, "v", 20, 20, 300, 200)
    store._silent_refusal_notice_shown = False
    getter = (lambda c: c.visualKpiData("v")) if vtype == "kpi" else (lambda c: c.visualCardData("v"))
    data = sweep.settle(app, store, getter)
    said = f"{store.statusMessage} {store.visualErrorMessage('v')} {data.get('message', '')}"
    assert "not available" not in said, said


# OI-218 in the real window: clicks on the slicer and Ctrl+Z / Ctrl+Y, on a large table; PNGs of the visuals of this group
def test_the_real_window_keeps_the_slicer_list_after_undo_and_redo(tmp_path):
    import test_ux8_tooltip_pages as ux85
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    app, _memory, store = sweep.build_controllers(tmp_path, DATA)
    win = ux85._Win(store)
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    regions = {r[COL["Region"]] for r in DATA}
    ctrl = Qt.KeyboardModifier.ControlModifier

    def wait():
        win.settle(0.6)  # also past the history timer
        sweep.settle(app, store, lambda c: c.slicerItems("s", ""))
        win.settle(0.4)

    def listed():
        return {i.objectName()[len("slicerItem_"):] for i in ux85._items(win.window.contentItem())
                if i.objectName().startswith("slicerItem_") and i.isVisible()}

    def shot(name):
        assert win.window.grabWindow().save(str(PNG_DIR / f"{name}.png"))

    def key(which):
        win.window.requestActivate()
        before = store.canRedo if which == Qt.Key.Key_Z else store.canUndo
        QTest.keyClick(win.window, which, ctrl)
        wait()
        return before

    def shown(title):
        return any(v["title"] == title for v in store._active_page()["visuals"])

    def fresh(slicer_last=False):
        sweep.reset(store)
        def slicer():
            store.add_visual("slicer", "s", 660, 20, 200, 400)
            store.selectVisual("s")
            store.add_field_to_well("Fields", "Region")

        if not slicer_last:
            slicer()
        sweep.add(store, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])
        store._reset_report_history()
        if slicer_last:
            slicer()
        wait()
        assert listed() >= regions - {""}, listed()
        return listed()

    try:
        first = fresh()
        shot("slicer_start")
        win.click("slicerItem_East")
        wait()
        assert store.selectedCrossFiltersForVisual("s") == ["East"] and listed() == first
        for which in (Qt.Key.Key_Z, Qt.Key.Key_Y):
            key(which)
            assert listed() == first, store.statusMessage
        shot("slicer_pick_undo_redo")

        first = fresh()
        assert store.addPageFilter(store._active_model_table_id(), "Region", "East")
        wait()
        key(Qt.Key.Key_Z)
        assert not store._active_page().get("filters") and listed() == first, store.statusMessage
        shot("slicer_filter_undo")

        first = fresh()
        store.add_visual("card", "added", 20, 450, 200, 100)
        wait()
        key(Qt.Key.Key_Z)
        assert not shown("added") and listed() == first, store.statusMessage
        shot("slicer_add_visual_undo")

        first = fresh(slicer_last=True)
        key(Qt.Key.Key_Z)
        key(Qt.Key.Key_Y)
        assert shown("s") and listed() == first, (store.statusMessage, listed())
        shot("slicer_added_last_undo_redo")

        for name, vtype, wells in (
            ("small_multiples_number", "column", [("X-axis", "Region"), ("Y-axis", "Amount"), ("Small multiples", "Lat")]),
            ("empty_card", "card", []),
        ):
            sweep.reset(store)
            sweep.add(store, vtype, wells)
            wait()
            shot(name)
        sweep.reset(store)
        sweep.add(store, "column", [("X-axis", "Region"), ("X-axis", "Product"), ("Y-axis", "Amount")])
        wait()
        store.setDrillMode(True)
        store.toggle_cross_filter("v", "East")
        wait()
        shot("drilled_east")
    finally:
        win.close()
        store._close_project_store()
