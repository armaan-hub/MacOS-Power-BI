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
b,9,2,1,2026-01-05,2,2
d,,4,1,2026-01-06,3,3
d,"   ",4,1,2026-01-07,3,3
"""
SIZES = ("small", "large")


@pytest.fixture(scope="module")
def tables():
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
# Expected counts are by hand from the rows named in this section.
# (OI-825 cases follow.)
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
