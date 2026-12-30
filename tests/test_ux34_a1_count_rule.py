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
    controller.set_field_aggregation("Values", column, pick)
    assert visual_of(controller, title)["field_aggregations"][column] == pick
    controller.set_visual_type(title, to)
    return controller, title


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["min", "max", "distinctcount"])
def test_matrix_pick_then_card_counts_a_text_column(tables, size, pick):
    controller, title = switched(tables, size, "c", pick, "card")
    card = read(tables, controller, "visualCardData", title)
    assert (card["value"], card["aggregation"]) == ("4", "Count"), card
    assert visual_of(controller, title)["field_aggregations"]["c"] == pick  # the saved choice is not rewritten
    controller.set_visual_type(title, "matrix")
    assert controller._field_aggregation(visual_of(controller, title), "c") == pick


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("to", ["multiRowCard", "column", "line", "gauge", "kpi"])
def test_matrix_pick_then_other_visual_counts(tables, size, to):
    controller, title = switched(tables, size, "c", "distinctcount", to)
    visual = visual_of(controller, title)
    column = next(star_field for bindings in visual["fields"].values() for star_field in
                  [b.get("column") if isinstance(b, dict) else b for b in bindings] if star_field == "c")
    assert controller._field_aggregation(visual, column) == "count"
    assert not controller.visualErrorMessage(title), controller.visualErrorMessage(title)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["min", "max", "distinctcount"])
def test_matrix_pick_on_a_number_column_stays_as_before(tables, size, pick):
    controller, title = switched(tables, size, "n", pick, "card")
    card = read(tables, controller, "visualCardData", title)
    assert (card["value"], card["aggregation"]) == ("15", "Sum"), card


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
# Expected counts are by hand from the rows named in this section.
# (OI-821 cases follow.)
#
# (end of OI-821)


# ---- OI-822: Map Size --------------------------------------------------------------------------------------
#
# Expected counts are by hand from the rows named in this section.
# (OI-822 cases follow.)
#
# (end of OI-822)
