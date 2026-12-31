"""UX35.A2: changing the type of a visual keeps what the user chose (OI-841 wells, OI-829 Min / Max / Distinct count on a
card). Expected values are written by hand from the synthetic rows below."""

from __future__ import annotations

import copy
import os
from pathlib import Path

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


# ---- OI-829: Min, Max and Distinct count on a card ---------------------------------------------------------------
# CSV n: a = 3, 4; b = two blanks; d = 8. So Min 3, Max 8, Distinct count 3 (blanks are not counted).
PICKED = {"min": ("Min", "3", {"a": "3", "b": "\u2014", "d": "8"}),
          "max": ("Max", "8", {"a": "4", "b": "\u2014", "d": "8"}),
          "distinctcount": ("Distinct count", "3", {"a": "2", "b": "\u2014", "d": "1"})}


def card(app, c, title="v"):
    return star.pump(app, c, lambda x: x.visualCardData(title))


def shown(app, c, title="v"):
    data = card(app, c, title)
    if "rows" in data:
        return {r["title"]: (r["cells"][0]["value"], r["cells"][0]["aggregation"]) for r in data["rows"]}
    return data["value"], data["aggregation"]


def one_value(c, field="n", title="v"):
    star.add(c, "card", title, [("Fields", "sales", field)])
    c.selectVisual(title)


def multi(c, field="n"):
    star.add(c, "multiRowCard", "v", [("Fields", "sales", "q"), ("Fields", "sales", field)])
    c.selectVisual("v")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKED)
def test_a_matrix_pick_shows_on_both_cards_and_in_the_export(fresh, tmp_path, size, pick):
    label, one, rows = PICKED[pick]
    app, c = fresh(size)
    add(c, "matrix")
    c.set_field_aggregation("Values", "n", label)
    switch(c, "card")
    assert shown(app, c) == (one, label)
    assert c.visualFieldAggregation("Fields", "n") == label
    star.pump(app, c, lambda x: x.export_visual_data_path("v", tmp_path / "one.csv"))
    assert (tmp_path / "one.csv").read_text(encoding="utf-8-sig").split() == ["n", one], c.statusMessage
    switch(c, "matrix", "multiRowCard")
    assert shown(app, c) == {key: (value, label) for key, value in rows.items()}
    assert c.export_visual_data_path("v", tmp_path / "many.csv"), c.statusMessage
    lines = (tmp_path / "many.csv").read_text(encoding="utf-8-sig").splitlines()
    assert lines[1:] == [f"{key},{'' if value == chr(8212) else value}" for key, value in rows.items()]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKED)
@pytest.mark.parametrize("make", [one_value, multi])
def test_the_pick_can_be_made_on_a_card(fresh, size, pick, make):
    label, one, rows = PICKED[pick]
    app, c = fresh(size)
    make(c)
    c.set_field_aggregation("Fields", "n", label)
    want = (one, label) if make is one_value else {key: (value, label) for key, value in rows.items()}
    assert shown(app, c) == want, c.statusMessage


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["Min", "Max", "Distinct count"])
@pytest.mark.parametrize("make", [one_value, multi])
def test_a_pick_on_a_date_column_is_refused_on_a_card(dated, size, pick, make):
    app, c = dated(size)
    make(c, "w")
    before = copy.deepcopy(c._project["report"])
    c.set_field_aggregation("Fields", "w", pick)
    assert c.statusMessage == "Choose Sum, Count, or Average for this field."
    assert c._project["report"] == before


@pytest.mark.parametrize("size", SIZES)
def test_a_saved_min_of_a_date_reads_as_before(dated, size):
    app, c = dated(size)
    multi(c, "w")
    visual(c)["field_aggregations"] = {"w": "min"}
    assert c.visualFieldAggregation("Fields", "w") == "Sum"


@pytest.fixture
def dated():
    def made(size):
        app, small, large = pair("q,n,t,w\na,3,10,2026-01-01\na,4,5,2026-01-02\nb,,,2026-01-03\nd,8,9,2026-01-03\n")
        c = small if size == "small" else large
        assert c._store_tables_loaded() == (size == "large")
        c._project["model"]["tables"][0]["column_types"]["t"] = "text"  # a code column: numbers kept as Text
        return app, c
    return made


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["min", "max"])
def test_min_of_a_text_column_of_numbers_is_refused_on_a_large_table_only(dated, size, pick):
    app, c = dated(size)
    one_value(c, "t")
    visual(c)["field_aggregations"] = {"t": pick}
    data = card(app, c)
    if size == "small":
        assert data["value"] == {"min": "5", "max": "10"}[pick], data
    else:
        assert data["kind"] == "message" and f"{pick} of t is not available" in data["message"], data


@pytest.mark.parametrize("size", SIZES)
def test_a_text_column_with_words(fresh, size):
    app, c = fresh(size)
    add(c, "matrix")
    switch(c, "card")
    c.remove_field_from_well("Fields", "n")
    c.add_field_to_well("Fields", "t")  # x, k, m, m, y
    for pick, want in (("min", ("5", "Count")), ("max", ("5", "Count")), ("distinctcount", ("4", "Distinct count"))):
        visual(c)["field_aggregations"] = {"t": pick}
        c._report_filter_context_cache.clear()
        c._refresh_report()
        assert shown(app, c) == want, pick


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("field, count", [("n", "3"), ("p", "1")], ids=["blanks", "no-blanks"])
def test_a_distinct_count_on_a_card_is_the_matrix_one(fresh, size, field, count):
    app, c = fresh(size)
    add(c, "matrix")
    c.remove_field_from_well("Values", "n")
    c.add_field_to_well("Values", field)
    c.set_field_aggregation("Values", field, "Distinct count")
    data = star.pump(app, c, lambda x: x.visualMatrixData("v"))
    groups = {r["values"][0]: r["values"][1] or chr(8212) for r in data["rows"]}
    switch(c, "multiRowCard")
    assert {key: value for key, (value, _) in shown(app, c).items()} == groups
    switch(c, "card")
    c.remove_field_from_well("Fields", "q")
    if len(c._active_page()["visuals"][0]["fields"]["Fields"]) == 1:
        assert shown(app, c) == (count, "Distinct count")


@pytest.mark.parametrize("size", SIZES)
def test_the_highlighted_part_follows_the_pick(fresh, size):
    app, c = fresh(size)
    star.add(c, "slicer", "s", [("Fields", "sales", "q")])
    one_value(c)
    c.set_field_aggregation("Fields", "n", "Max")
    c.set_visual_interaction("s", "v", "highlight")
    c.toggle_cross_filter("s", "a")
    for _ in range(3):
        data = card(app, c)
    assert (data["value"], data["highlight_value"], data["has_highlights"]) == ("8", "4", True), data


def test_the_report_page_tooltip_follows_the_pick(fresh):
    app, c = fresh("small")
    star.add(c, "column", "by q", [("X-axis", "sales", "q"), ("Y-axis", "sales", "n")])
    c.add_page()
    c.setPageTooltip(True)
    one_value(c, title="tip")
    c.set_field_aggregation("Fields", "n", "Max")
    c.setActivePage(0)
    c.selectVisual("by q")
    c.set_visual_property("tooltip_type", "Report page")
    c.set_visual_property("tooltip_page", c._project["report"]["pages"][1]["name"])
    content = c.tooltipPageContent("by q", "a")
    assert content["visuals"][0]["cardData"]["value"] == "4", content


@pytest.mark.parametrize("size", SIZES)
def test_a_card_with_a_pick_saves_and_reopens(fresh, boxes, tmp_path, size):
    app, c = fresh(size)
    one_value(c)
    c.set_field_aggregation("Fields", "n", "Max")
    path = tmp_path / "p.npa"
    assert c._save_to(path), (c.statusMessage, boxes)
    assert load_project(path)[0]["report"]["pages"][0]["visuals"][0]["field_aggregations"] == {"n": "max"}
    assert c.open_project_path(path), (c.statusMessage, boxes)
    assert shown(app, c) == ("8", "Max")


def test_the_app_changes_the_type_and_picks_max_on_the_card(fresh, tmp_path):
    from PySide6.QtCore import QObject, QPoint, QPointF, Qt, QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtQuick import QQuickWindow  # noqa: F401  (so the window has its contentItem)
    from PySide6.QtTest import QTest

    app, c = fresh("small")
    add(c, "matrix")
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml")))
    window = component.createWithInitialProperties({"studioController": c})
    assert window is not None, "\n".join(error.toString() for error in component.errors())
    shots = Path.home() / "pbi_scratch" / "ux35_shots"
    shots = shots if shots.is_dir() else tmp_path

    def items(item):
        yield item
        for child in item.childItems():
            yield from items(child)

    def named(name):
        return next(i for i in items(window.contentItem()) if i.objectName() == name and i.isVisible())

    def click(item):
        centre = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(centre.x()), int(centre.y())))
        QTest.qWait(200)

    try:
        window.setWidth(1600)
        window.setHeight(1000)
        window.show()
        c.setCurrentView("Report")
        c.selectVisual("v")
        QTest.qWait(300)
        click(named("visualTypeTile_card"))
        assert visual(c)["type"] == "card", c.statusMessage
        click(named("visualFieldAggregation"))
        menu = window.findChild(QObject, "visualAggregationMenu")
        assert menu.property("opened")
        assert window.grabWindow().save(str(shots / "A2_card_aggregation_menu.png"))
        item = window.findChild(QObject, "visualAggregationMax")
        click(item)
        assert visual(c)["field_aggregations"] == {"n": "max"}, c.statusMessage
        assert shown(app, c) == ("8", "Max")
        assert window.grabWindow().save(str(shots / "A2_card_max.png"))
    finally:
        c._dirty = False  # closing a changed project asks in a message box
        window.close()
        window.deleteLater()
        app.processEvents()


# The slicer holds the field with the pick; a card made after it still shows the pick.
def matrix_of_n(c):
    star.add(c, "matrix", "v", [("Rows", "sales", "n"), ("Values", "sales", "n")])
    c.selectVisual("v")


HOLDERS = {"card": (one_value, "Fields", "card"), "multi-row card": (multi, "Fields", "multiRowCard"),
           "matrix": (matrix_of_n, "Values", "card")}


def to_slicer(fresh, size, pick, holder):
    make, well, back = HOLDERS[holder]
    app, c = fresh(size)
    make(c)
    c.set_field_aggregation(well, "n", PICKED[pick][0])
    switch(c, "slicer")
    held = [i.get("column") if isinstance(i, dict) else i for i in wells(c).get("Fields", [])]
    assert "n" in held, wells(c)
    return app, c, back


def bars(app, c):
    return {p["label"]: p["value"] for p in star.pump(app, c, lambda x: x.visualSeries("v"))}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKED)
@pytest.mark.parametrize("holder", HOLDERS)
def test_after_a_slicer_a_card_shows_the_pick(fresh, size, pick, holder):
    label, one, rows = PICKED[pick]
    app, c, back = to_slicer(fresh, size, pick, holder)
    switch(c, back)
    want = {key: (value, label) for key, value in rows.items()} if back == "multiRowCard" else (one, label)
    assert shown(app, c) == want, c.statusMessage


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKED)
@pytest.mark.parametrize("through", [(), ("card",)], ids=["direct", "after-a-card"])
def test_other_types_read_as_before_and_the_status_line_says_nothing_new(fresh, size, pick, through):
    """OI-850: a chart, a gauge and a table show the pick too, and the field button of the chart names it."""
    app, c = fresh(size)
    add(c, "matrix")
    c.set_field_aggregation("Values", "n", PICKED[pick][0])
    switch(c, *through)
    c._set_status("-")
    switch(c, "column")
    assert c.statusMessage == "-"
    label, one, per_q = PICKED[pick]  # n: a has 3 and 4, d has 8; all of n is 3, 4, 8
    assert c.visualFieldAggregation("Y-axis", "n") == label
    bars = {p["label"]: p["value"] for p in star.pump(app, c, lambda x: x.visualSeries("v"))}
    assert (bars["a"], bars["d"]) == (int(per_q["a"]), int(per_q["d"]))
    c._set_status("-")
    switch(c, "gauge")
    assert c.statusMessage == "-"
    assert star.pump(app, c, lambda x: x.visualGaugeData("v", False))["value"] == int(one)
    c._set_status("-")
    switch(c, "table")
    assert c.statusMessage == "-"
    rows = {r["values"][0]: r["values"][1] for r in star.pump(app, c, lambda x: x.visualTableData("v"))["rows"]}
    assert (rows["a"], rows["d"]) == (per_q["a"], per_q["d"])  # Min 3, 8; Max 4, 8; Distinct count 2, 1


# A True/False column, and a Text column with words: Min and Max on a card read as before.
REFUSED = "Choose Sum, Count, or Average for this field."


def flagged(size):
    app, small, large = pair("q,f,t\na,TRUE,x\na,FALSE,k\nb,,\nb,,\nd,TRUE,y\n")
    c = small if size == "small" else large
    assert c._store_tables_loaded() == (size == "large")
    assert c._project["model"]["tables"][0]["column_types"]["f"] == "boolean"
    return app, c


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("field", ["f", "t"])
@pytest.mark.parametrize("pick", ["Min", "Max"])
@pytest.mark.parametrize("make", [one_value, multi])
def test_min_and_max_picked_on_a_card_are_refused_for_true_false_and_words(size, field, pick, make):
    app, c = flagged(size)
    make(c, field)
    before = copy.deepcopy(c._project["report"])
    c.set_field_aggregation("Fields", field, pick)
    assert c.statusMessage == REFUSED
    assert c._project["report"] == before
    want = ("3", "Count") if make is one_value else {"a": ("2", "Count"), "b": ("\u2014", "Count"), "d": ("1", "Count")}
    assert shown(app, c) == want


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["Sum", "Average"])
def test_sum_of_words_picked_on_a_card_keeps_the_text_column_sentence(size, pick):
    app, c = flagged(size)
    one_value(c, "t")
    c.set_field_aggregation("Fields", "t", pick)
    assert c.statusMessage.startswith("t is a text column, so it can only be counted."), c.statusMessage


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["Min", "Max"])
@pytest.mark.parametrize("kind", ["card", "multiRowCard"])
def test_a_matrix_min_or_max_of_a_true_false_column_reads_as_sum_on_a_card(size, pick, kind):
    app, c = flagged(size)
    star.add(c, "matrix", "v", [("Rows", "sales", "q"), ("Values", "sales", "f")])
    c.selectVisual("v")
    c.set_field_aggregation("Values", "f", pick)
    switch(c, kind)
    assert c.visualFieldAggregation("Fields", "f") == "Sum"
    data = card(app, c)
    if size == "small":
        want = ("\u2014", "Sum") if kind == "card" else {key: ("\u2014", "Sum") for key in ("a", "b", "d")}
        assert shown(app, c) == want, data
    else:
        want = ("SUM does not work on a boolean column." if kind == "card"
                else "sum of f is not available on a large table yet.")
        assert data["kind"] == "message" and data["message"].endswith(want), data
    switch(c, "matrix")
    assert visual(c)["field_aggregations"] == {"f": pick.lower()}  # the matrix keeps its pick


@pytest.mark.parametrize("size", SIZES)
def test_a_distinct_count_of_a_true_false_column_stays_on_a_card(size):
    app, c = flagged(size)
    one_value(c, "f")
    c.set_field_aggregation("Fields", "f", "Distinct count")
    assert shown(app, c) == ("2", "Distinct count"), c.statusMessage
