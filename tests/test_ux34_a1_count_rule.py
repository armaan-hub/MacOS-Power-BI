"""UX34.A1: one count rule for every visual. A column saved as Text with a filled cell that is not a number is counted,
never added. Expected values are written by hand from the rows below; blank cells and cells of spaces do not count."""

from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_ux11_store_relationship as star  # noqa: E402
from ux28_b4_large_pair import pair  # noqa: E402

# c (Text, holds "x"): a = 3 filled, b = 1 (a cell of spaces is not counted), d = 0. n: a = 3, b = 4, d = 8.
ROWS = """q,c,n,Account Balance,when,lat,lon
a,5,1,5,2026-01-01,1,1
a,7,1,7,2026-01-02,1,1
a,x,1,8,2026-01-03,1,1
b,"   ",2,1,2026-01-04,2,2
b,900,2,1,2026-01-05,2,2
d,,4,1,2026-01-06,3,3
d,"   ",4,1,2026-01-07,3,3
"""
SIZES = ("small", "large")


@pytest.fixture
def tables():  # one pair per test: a saved matrix Min stops later project checks (project.py)
    app, small, large = pair(ROWS)
    assert large._store_tables_loaded() and not small._store_tables_loaded()
    return app, {"small": small, "large": large}


def make(tables, size, vtype, wells, title=None):
    app, both = tables
    controller = both[size]
    title = title or f"v{len(controller._active_page()['visuals'])}"
    star.add(controller, vtype, title, [(well, "sales", field) for well, field in wells])
    return app, controller, title


def read(tables, controller, getter, title, *more):
    return star.pump(tables[0], controller, lambda c: getattr(c, getter)(title, *more))


def visual_of(controller, title):
    return next(v for v in controller._active_page()["visuals"] if v["title"] == title)


# ---- OI-827: Min, Max and Distinct count picked in a matrix, then another visual -------------------------------

def switched(tables, size, column, pick, to):
    app, controller, title = make(tables, size, "matrix", [("Rows", "q"), ("Values", column)])
    controller.selectVisual(title)
    if column == "c" and pick in ("min", "max"):  # OI-842: refused now; an older saved file still holds the choice
        visual_of(controller, title)["field_aggregations"] = {column: pick}
    else:
        controller.set_field_aggregation("Values", column, pick)
    assert visual_of(controller, title)["field_aggregations"][column] == pick
    controller.set_visual_type(title, to)
    return controller, title


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["min", "max", "distinctcount"])
def test_matrix_pick_then_card_counts_a_text_column(tables, size, pick):
    controller, title = switched(tables, size, "c", pick, "card")
    card = read(tables, controller, "visualCardData", title)
    # OI-829: a card keeps a Distinct count (5, 7, x, 900 = 4); Min and Max of a Text column are still a count
    label = "Distinct count" if pick == "distinctcount" else "Count"
    assert (card["value"], card["aggregation"]) == ("4", label), card
    assert visual_of(controller, title)["field_aggregations"]["c"] == pick  # the saved choice is not rewritten
    controller.set_visual_type(title, "matrix")
    read_as = controller._field_aggregation(visual_of(controller, title), "c")
    assert read_as == ("distinctcount" if pick == "distinctcount" else "count")  # OI-842: Min and Max count


def shown(tables, controller, title, to):
    """The numbers the visual draws. By hand: a holds 3 filled cells of c, b holds 1, d none; 4 in all."""
    if to == "multiRowCard":
        data = read(tables, controller, "visualCardData", title)
        return {row["title"]: row["cells"][0]["value"] for row in data["rows"] if row["title"] != "d"}  # d: only blanks
    if to in ("column", "line"):
        return labels(read(tables, controller, "visualSeries", title))
    if to == "gauge":
        return read(tables, controller, "visualGaugeData", title)["value"]
    if to == "kpi":
        return labels(read(tables, controller, "visualKpiData", title)["trend"])
    return sorted((p["label"], p["x"], p["y"]) for p in read(tables, controller, "visualScatterData", title))


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("to,want", [
    ("multiRowCard", {"a": "3", "b": "1"}),
    ("column", [("a", 3.0), ("b", 1.0)]),
    ("line", [("a", 3.0), ("b", 1.0)]),
    ("gauge", 4.0),
    ("kpi", [("a", 3.0), ("b", 1.0)]),
    ("scatter", [("a", 3.0, 3.0), ("b", 1.0, 1.0)]),
])
def test_matrix_pick_then_other_visual_counts(tables, size, to, want):
    controller, title = switched(tables, size, "c", "distinctcount", to)
    got = shown(tables, controller, title, to)
    assert got == want, (got, controller.visualErrorMessage(title))
    assert not controller.visualErrorMessage(title), controller.visualErrorMessage(title)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["min", "max", "distinctcount"])
def test_matrix_pick_on_a_number_column_stays_as_before(tables, size, pick):
    controller, title = switched(tables, size, "n", pick, "card")
    card = read(tables, controller, "visualCardData", title)
    # OI-829: the card shows the pick. n = 1, 1, 1, 2, 2, 4, 4
    want = {"min": ("1", "Min"), "max": ("4", "Max"), "distinctcount": ("3", "Distinct count")}[pick]
    assert (card["value"], card["aggregation"]) == want, card


@pytest.mark.parametrize("size", SIZES)
def test_date_column_with_min_changed_to_a_card(tables, size):
    """A date column is not a Text column, so the rule does not count it: the saved Min is read as Sum, as before."""
    controller, title = switched(tables, size, "when", "min", "card")
    card = read(tables, controller, "visualCardData", title)
    if size == "small":
        assert (card["value"], card["aggregation"]) == ("\u2014", "Sum"), card
    else:
        assert card.get("kind") == "message", card


# ---- OI-825: Top N ordered by a counted column -------------------------------------------------------------
#
# Items q: a has 3 filled cells of c (sum 12), b has 1 (sum 900), d has none. So by count the order is a, b.
def top_n_chart(tables, size, direction, count, vtype="column", wells=(("X-axis", "q"), ("Y-axis", "n"))):
    app, controller, title = make(tables, size, vtype, list(wells))
    table = controller._active_model_table_id()
    assert controller.addVisualTopNFilter(title, table, "q", direction, count, "c"), controller.statusMessage
    return app, controller, title


def labels(series):
    return sorted((p["label"], p["value"]) for p in series)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("direction,want", [("top", [("a", 3.0)]), ("bottom", [("b", 4.0)])])
def test_top_n_ranks_by_the_count(tables, size, direction, want):
    """Bottom 1: the group d holds only blanks, so it is not ranked."""
    _, controller, title = top_n_chart(tables, size, direction, 1)
    assert labels(read(tables, controller, "visualSeries", title)) == want, controller.visualErrorMessage(title)


@pytest.mark.parametrize("size", SIZES)
def test_top_n_bottom_two_leaves_out_the_blank_group(tables, size):
    _, controller, title = top_n_chart(tables, size, "bottom", 2)
    assert labels(read(tables, controller, "visualSeries", title)) == [("a", 3.0), ("b", 4.0)]


@pytest.mark.parametrize("size", SIZES)
def test_top_n_on_a_table_and_a_scatter(tables, size):
    _, controller, title = top_n_chart(tables, size, "top", 1, "table", (("Fields", "q"), ("Fields", "n")))
    data = read(tables, controller, "visualTableData", title)
    assert [row["values"] for row in data["rows"]] == [["a", "3"]], data
    _, controller, title = top_n_chart(tables, size, "top", 1, "scatter",
                                       (("Details", "q"), ("X-axis", "n"), ("Y-axis", "n")))
    assert [(p["label"], p["x"]) for p in read(tables, controller, "visualScatterData", title)] == [("a", 3.0)]


@pytest.mark.parametrize("size", SIZES)
def test_top_n_in_small_multiples(tables, size):
    _, controller, title = top_n_chart(tables, size, "top", 1, "column",
                                       (("X-axis", "q"), ("Y-axis", "n"), ("Small multiples", "lat")))
    panels = read(tables, controller, "visualPanels", title)["panels"]
    got = {str(p["label"]): labels(p.get("series") or []) for p in panels if p.get("series")}  # "3" holds only blanks
    assert got == {"1": [("a", 3.0)], "2": [("b", 4.0)]}, got


@pytest.mark.parametrize("size", SIZES)
def test_top_n_still_counts_when_a_filter_hides_the_word(tables, size):
    _, controller, title = top_n_chart(tables, size, "top", 1)
    table = controller._active_model_table_id()
    page = controller._active_page()
    page.setdefault("visual_filters", []).append({
        "visual_name": title, "table_id": table, "column": "c", "logic": "and", "column_type": "text",
        "clauses": [{"operator": "not_equals", "value": "x"}]})
    controller._report_filter_context_cache.clear()
    controller._refresh_report()
    assert labels(read(tables, controller, "visualSeries", title)) == [("a", 2.0)]


@pytest.mark.parametrize("size", SIZES)
def test_top_n_tied_counts_go_by_name(size):
    app, small, large = pair("q,c,n\nb,1,2\nb,x,2\na,9,1\na,9,1\ne,7,5\n")
    controller = {"small": small, "large": large}[size]
    assert controller._store_tables_loaded() == (size == "large")
    for direction, want in (("top", [("a", 2.0)]), ("bottom", [("e", 5.0)])):
        title = f"t{direction}"
        star.add(controller, "column", title, [("X-axis", "sales", "q"), ("Y-axis", "sales", "n")])
        table = controller._active_model_table_id()
        assert controller.addVisualTopNFilter(title, table, "q", direction, 1, "c"), controller.statusMessage
        assert labels(star.pump(app, controller, lambda c: c.visualSeries(title))) == want


@pytest.mark.parametrize("size,refusal", [
    ("small", "The order-by field has no numeric values in the active table."),
    ("large", "w is not a number column, so it cannot be added up to rank")])
def test_top_n_refuses_a_column_with_no_number(size, refusal):
    """A words-only column is no order-by column; numbers with a word is one, also while a filter hides every number."""
    app, small, large = pair("q,w,c,n\na,red,5,1\nb,blue,x,2\nb,blue,x,2\n")
    controller = {"small": small, "large": large}[size]
    assert controller._store_tables_loaded() == (size == "large")
    star.add(controller, "column", "k", [("X-axis", "sales", "q"), ("Y-axis", "sales", "n")])
    table = controller._active_model_table_id()
    assert not controller.addVisualTopNFilter("k", table, "q", "top", 1, "w")
    assert refusal in controller.statusMessage, controller.statusMessage
    assert controller.addPageFilter(table, "c", "x"), controller.statusMessage
    assert controller.addVisualTopNFilter("k", table, "q", "top", 1, "c"), controller.statusMessage
    assert labels(star.pump(app, controller, lambda c: c.visualSeries("k"))) == [("b", 4.0)]


@pytest.mark.parametrize("size", SIZES)
def test_top_n_list_names_the_count_and_a_saved_project_reopens(tmp_path, size):
    app, small, large = pair("q,Units,n\na,100,1\nb,1,2\nb,1,2\nb,x,2\n")
    controller = {"small": small, "large": large}[size]
    listed = {item["column"]: item["label"] for item in controller.topNOrderByFields}
    assert listed["Units"] == "Count of Units", listed
    star.add(controller, "column", "k", [("X-axis", "sales", "q"), ("Y-axis", "sales", "n")])
    table = controller._active_model_table_id()
    assert controller.addVisualTopNFilter("k", table, "q", "top", 1, "Units"), controller.statusMessage
    assert labels(star.pump(app, controller, lambda c: c.visualSeries("k"))) == [("b", 6.0)]
    path = tmp_path / "p.npa"
    assert controller._save_to(path), controller.statusMessage
    assert controller.open_project_path(path), controller.statusMessage
    assert labels(star.pump(app, controller, lambda c: c.visualSeries("k"))) == [("b", 6.0)]
#
# (end of OI-825)


# ---- OI-821: Scatter ---------------------------------------------------------------------------------------
#
def points(tables, size, wells, getter="visualScatterData", vtype="scatter", title=None):
    app, controller, title = make(tables, size, vtype, list(wells), title)
    data = read(tables, controller, getter, title)
    assert not controller.visualErrorMessage(title), controller.visualErrorMessage(title)
    return controller, title, data


def xys(data):
    return sorted((p["label"], p["x"], p["y"], p.get("size")) for p in data)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("wells,want", [
    ([("Details", "q"), ("X-axis", "c"), ("Y-axis", "n")], [("a", 3.0, 3.0, None), ("b", 1.0, 4.0, None)]),
    ([("Details", "q"), ("X-axis", "n"), ("Y-axis", "c")], [("a", 3.0, 3.0, None), ("b", 4.0, 1.0, None)]),
    ([("Details", "q"), ("X-axis", "c"), ("Y-axis", "c")], [("a", 3.0, 3.0, None), ("b", 1.0, 1.0, None)]),
    ([("Details", "q"), ("X-axis", "n"), ("Y-axis", "n"), ("Size", "c")],
     [("a", 3.0, 3.0, 3.0), ("b", 4.0, 4.0, 1.0), ("d", 8.0, 8.0, None)]),
    ([("X-axis", "c"), ("Y-axis", "n")], [("c", 4.0, 15.0, None)]),
])
def test_scatter_counts(tables, size, wells, want):
    got = points(tables, size, wells)[2]
    if len(wells) == 2:
        assert [(p["x"], p["y"]) for p in got] == [(want[0][1], want[0][2])], got
    else:
        assert xys(got) == want


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("group", ["Details", "Legend"])
def test_scatter_counted_column_groups_and_sizes(tables, size, group):
    """The same column in Details or Legend and in Size: one point per cell of c, its size the rows holding it."""
    wells = [("X-axis", "n"), ("Y-axis", "n"), (group, "c"), ("Size", "c")]
    got = points(tables, size, wells)[2]
    sized = sorted((p["label"], p["size"]) for p in got if p.get("size") is not None)
    assert sized == [("5", 1.0), ("7", 1.0), ("900", 1.0), ("x", 1.0)], got


# c = 5 twice, x once, 900 once: a point grouped by c counts 2 for "5" and 1 for the others.
REPEATED = "q,c,n\na,5,1\na,5,1\na,x,1\nb,900,2\n"
CELLS = [("5", 2.0), ("900", 1.0), ("x", 1.0)]


def repeated(size, wells):
    app, small, large = pair(REPEATED)
    controller = {"small": small, "large": large}[size]
    assert controller._store_tables_loaded() == (size == "large")
    star.add(controller, "scatter", "r", [(well, "sales", field) for well, field in wells])
    return app, controller


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("group", ["Details", "Legend"])
@pytest.mark.parametrize("axis", ["X-axis", "Y-axis"])
def test_scatter_same_counted_column_in_axis_and_size(size, group, axis):
    other = "Y-axis" if axis == "X-axis" else "X-axis"
    app, controller = repeated(size, [(axis, "c"), (other, "n"), (group, "c"), ("Size", "c")])
    got = star.pump(app, controller, lambda c: c.visualScatterData("r"))
    assert not controller.visualErrorMessage("r"), controller.visualErrorMessage("r")
    name = "label" if group == "Details" else "group"
    assert sorted((p[name], p[axis[0].lower()], p["size"]) for p in got) == [(k, n, n) for k, n in CELLS], got


@pytest.mark.parametrize("size", SIZES)
def test_scatter_same_counted_column_in_panels_axis_and_size(size):
    app, controller = repeated(size, [("X-axis", "c"), ("Y-axis", "n"), ("Size", "c"), ("Small multiples", "c")])
    panels = star.pump(app, controller, lambda c: c.visualPanels("r"))["panels"]
    assert not controller.visualErrorMessage("r"), controller.visualErrorMessage("r")
    got = sorted((str(p["label"]), x["x"], x["size"]) for p in panels for x in p.get("scatterPoints") or [])
    assert got == [(k, n, n) for k, n in CELLS], got


@pytest.mark.parametrize("size", SIZES)
def test_scatter_popup_names_the_count(tables, size):
    controller, title, got = points(tables, size, [("Details", "q"), ("X-axis", "n"), ("Y-axis", "c")])
    point = next(p for p in got if p["label"] == "a")
    popup = read(tables, controller, "defaultTooltipContent", title, point["id"])
    assert [(r["name"], r["value"]) for r in popup["rows"]] == [("q", "a"), ("n", "3"), ("Count of c", "3")], popup


@pytest.mark.parametrize("size", SIZES)
def test_scatter_panels_export_and_highlight(tables, size, tmp_path):
    wells = [("Details", "q"), ("X-axis", "n"), ("Y-axis", "c"), ("Small multiples", "lat")]
    controller, title, _ = points(tables, size, wells)
    panels = read(tables, controller, "visualPanels", title)["panels"]
    got = {str(p["label"]): [(x["x"], x["y"]) for x in p.get("scatterPoints") or []] for p in panels if p.get("scatterPoints")}
    assert got == {"1": [(3.0, 3.0)], "2": [(4.0, 1.0)]}, got
    _, _, plain = make(tables, size, "scatter", [("Details", "q"), ("X-axis", "n"), ("Y-axis", "c")])
    read(tables, controller, "visualScatterData", plain)
    path = tmp_path / "o.csv"
    assert star.pump(tables[0], controller, lambda c: c.export_visual_data_path(plain, path)), controller.statusMessage
    assert path.read_text(encoding="utf-8-sig").split() == ["q,n,c", "a,3,3", "b,4,1"]
    _, _, chart = make(tables, size, "column", [("X-axis", "lat"), ("Y-axis", "n")])
    read(tables, controller, "visualSeries", chart)
    controller.set_visual_interaction(chart, plain, "highlight")
    controller.toggle_cross_filter(chart, "1")  # lat 1: the three rows of a
    lit = read(tables, controller, "visualScatterData", plain, True)
    assert [(p["label"], p["x"], p["y"]) for p in lit] == [("a", 3.0, 3.0)], (lit, controller.statusMessage)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("saved,want", [  # OI-850: n of a is 1, 1, 1; of b 2, 2; of d 4, 4
    ("count", [("a", 3.0, 3.0, None), ("b", 2.0, 2.0, None), ("d", 2.0, 2.0, None)]),
    ("average", [("a", 1.0, 1.0, None), ("b", 2.0, 2.0, None), ("d", 4.0, 4.0, None)]),
])
def test_scatter_shows_a_saved_choice_on_a_number_column(tables, size, saved, want):
    controller, title, _ = points(tables, size, [("Details", "q"), ("X-axis", "n"), ("Y-axis", "n")])
    visual_of(controller, title)["field_aggregations"] = {"n": saved}
    controller._report_filter_context_cache.clear()
    controller._refresh_report()
    got = read(tables, controller, "visualScatterData", title)
    assert xys(got) == want


@pytest.mark.parametrize("size", SIZES)
def test_scatter_text_column_of_only_numbers_is_as_before(tables, size):
    """Account Balance is Text and holds only numbers: added on a small table; a large one refuses it (OI-823)."""
    app, controller, title = make(tables, size, "scatter", [("Details", "q"), ("X-axis", "n"), ("Y-axis", "Account Balance")])
    got = read(tables, controller, "visualScatterData", title)
    if size == "small":
        assert xys(got) == [("a", 3.0, 20.0, None), ("b", 4.0, 2.0, None), ("d", 8.0, 2.0, None)]
    else:
        assert got == [] and "number columns" in controller.visualErrorMessage(title)
#
# (end of OI-821)


# ---- OI-822: Map Size --------------------------------------------------------------------------------------
#
MAP = [("Latitude", "lat"), ("Longitude", "lon")]


def bubbles(data):
    return sorted((p["label"], p["size"]) for p in data)


@pytest.mark.parametrize("size", SIZES)
def test_map_size_counts_and_exports(tables, size, tmp_path):
    """Two rows and more on one place; d holds only blanks, so its bubble keeps the plain size 1."""
    controller, title, got = points(tables, size, MAP + [("Location", "q"), ("Size", "c")], "visualMapData", "map")
    assert bubbles(got) == [("a", 3.0), ("b", 1.0), ("d", 1.0)], got
    path = tmp_path / "o.csv"
    assert star.pump(tables[0], controller, lambda c: c.export_visual_data_path(title, path)), controller.statusMessage
    assert path.read_text(encoding="utf-8-sig").split()[:3] == ["q,c", "a,3", "b,1"]  # "d" exports the paint default


@pytest.mark.parametrize("size", SIZES)
def test_map_counted_column_is_both_location_and_size(tables, size):
    got = points(tables, size, MAP + [("Location", "c"), ("Size", "c")], "visualMapData", "map")[2]
    sized = {p["label"]: p["size"] for p in got}
    assert [sized[k] for k in ("5", "7", "x", "900")] == [1.0] * 4, got


@pytest.mark.parametrize("size", SIZES)
def test_map_number_size_is_added_as_before(tables, size):
    got = points(tables, size, MAP + [("Location", "q"), ("Size", "n")], "visualMapData", "map")[2]
    assert bubbles(got) == [("a", 3.0), ("b", 4.0), ("d", 8.0)], got


@pytest.mark.parametrize("size", SIZES)
def test_map_size_text_column_of_only_numbers_is_added(tables, size):
    got = points(tables, size, MAP + [("Location", "q"), ("Size", "Account Balance")], "visualMapData", "map")[2]
    assert bubbles(got) == [("a", 20.0), ("b", 2.0), ("d", 2.0)], got


@pytest.mark.parametrize("size", SIZES)
def test_filled_map_counts_a_text_column(tables, size, tmp_path):
    boundary = tmp_path / "b.geojson"
    boundary.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"id": key}, "geometry": {
            "type": "Polygon", "coordinates": [[[i, 0], [i + 1, 0], [i + 1, 1], [i, 0]]]}}
        for i, key in enumerate("ab")]}))
    app, controller, title = make(tables, size, "shapeMap", [("Location", "q"), ("Values", "c")])
    visual_of(controller, title).update(shape_map_file=str(boundary), shape_map_key="id")
    got = read(tables, controller, "visualShapeMapData", title)
    assert sorted((p["label"], p["value"]) for p in got) == [("a", 3.0), ("b", 1.0)], got
#
# (end of OI-822)
