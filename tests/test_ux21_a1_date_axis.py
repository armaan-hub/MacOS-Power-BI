"""UX21.A1 OI-451: a date axis of a column with blanks groups the same on a large table as in memory."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import drawn, pair, sweep

DAYS = ("2026-01-02", "", "2026-02-03")
ROWS = [[f"R{i % 3}", DAYS[i % 3], "1", "1"] for i in range(900)]


@pytest.mark.parametrize("convert", [(), (("Day", "date"),)], ids=["detected", "converted"])
def test_a_blank_date_axis_reads_as_in_memory(tmp_path_factory, convert):
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], ROWS, convert)
    for vtype, well in (("column", "X-axis"), ("line", "X-axis"), ("pie", "Legend")):
        memory, store = drawn(both, lambda c: sweep.add(c, vtype, [(well, "Day"), ("Y-axis", "Amount")]), sweep.getter(vtype))
        # plain Python: three members of 300 rows each, named by their own day
        assert {p["label"]: p["value"] for p in store} == {"(Blank)": 300, "2026-01-02": 300, "2026-02-03": 300}, (vtype, convert, store, memory)
        assert not sweep.first_difference(memory, store), (vtype, sweep.first_difference(memory, store))


@pytest.mark.parametrize("picked,expected", [("2026-01-02", 300), ("(Blank)", 300)])
def test_a_click_on_a_day_of_that_axis_filters_the_same(tmp_path_factory, picked, expected):
    """plain Python: every Day member has 300 rows of Amount 1."""
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], ROWS)
    app = both[0]
    for controller in both[1:]:
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Day"), ("Y-axis", "Amount")], title="d")
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        sweep.settle(app, controller, lambda c: c.visualSeries("d"))
        controller.toggle_cross_filter("d", picked)
        series = sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        assert sum(p["value"] for p in series) == expected, (picked, controller is both[1], series, controller._cross_filters, controller.statusMessage)


def _unnull(value):
    if isinstance(value, dict):
        return {key: _unnull(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_unnull(item) for item in value]
    return "" if value == "(null)" else value


@pytest.mark.parametrize("wells", [[("Rows", "Day"), ("Values", "Amount")],
                                   [("Rows", "Region"), ("Columns", "Day"), ("Values", "Amount")]], ids=["rows", "columns"])
def test_a_matrix_over_that_date_reads_as_in_memory(tmp_path_factory, wells):
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], ROWS)
    memory, store = drawn(both, lambda c: sweep.add(c, "matrix", wells), sweep.getter("matrix"))
    # the blank header is spelled "" in memory and "(null)" on a large table (noted in the report, not this row)
    assert not sweep.first_difference(memory, _unnull(store))
    # plain Python: 300 rows of Amount 1 for each day
    for found in (memory, store):
        if wells[0] == ("Rows", "Day"):
            totals = {row["values"][0]: row["values"][1] for row in found["rows"]}
        else:
            totals = {name: sum(int(row["values"][i] or 0) for row in found["rows"])
                      for i, name in enumerate(found["columns"]) if i}
        for day in ("2026-01-02", "2026-02-03"):
            assert float(str(totals[day]).replace(",", "")) == 300, (day, totals, found)


NOT_BLANK = ("is_not_blank", "", "", "", "and")
FROM_2026 = ("greater_than_or_equal", "2026-01-01", "", "", "and")
BLANKS = ("2026-01-02", "", "2026-02-03")
CASES = {
    "months_not_blank": (BLANKS, NOT_BLANK, ["Jan", "Feb"]),
    "months_from_february": (BLANKS, ("greater_than_or_equal", "2026-02-01", "", "", "and"), ["Feb"]),
    "years_not_blank": (("2025-01-02", "", "2026-02-03"), NOT_BLANK, ["2025", "2026"]),
    "two_years_to_one": (("2025-01-02", "2026-02-03", "2026-03-04"), FROM_2026, ["Feb", "Mar"]),
}


@pytest.mark.parametrize("case", list(CASES))
def test_a_click_matches_the_labels_the_filtered_axis_drew(tmp_path_factory, case):
    """plain Python: every day has 300 rows of Amount 1, so each label the chart draws totals 300."""
    days, rule, labels = CASES[case]
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"],
                [[f"R{i % 3}", days[i % 3], "1", "1"] for i in range(900)])
    app = both[0]
    wrong = []
    for name, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        assert controller.addPageFilterRule(controller._active_model_table_id(), "Day", *rule)
        sweep.add(controller, "column", [("X-axis", "Day"), ("Y-axis", "Amount")], title="d")
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        drew = sweep.settle(app, controller, lambda c: c.visualSeries("d"))
        assert [p["label"] for p in drew] == labels, (name, drew)
        for label in labels:
            controller.toggle_cross_filter("d", label)
            series = sweep.settle(app, controller, lambda c: c.visualSeries("r"))
            if sum(p["value"] for p in series) != 300:
                wrong.append((name, label, sum(p["value"] for p in series), controller.statusMessage))
            controller.toggle_cross_filter("d", label)
            sweep.settle(app, controller, lambda c: c.visualSeries("r"))
    assert not wrong, wrong


@pytest.mark.parametrize("days,label", [(BLANKS, "Jan"), (("2025-01-02", "", "2026-02-03"), "2025")], ids=["month", "year"])
def test_a_saved_pick_of_an_old_label_still_filters(tmp_path_factory, days, label):
    """A pick made when the blank-date axis was still grouped: 300 rows of Amount 1 lie in it."""
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"],
                [[f"R{i % 3}", days[i % 3], "1", "1"] for i in range(900)])
    app = both[0]
    for name, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Day"), ("Y-axis", "Amount")], title="d")
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        sweep.settle(app, controller, lambda c: c.visualSeries("d"))
        controller._cross_filters["d"] = [label]
        controller._cross_filter_sources["d"] = controller._cross_filter_source_of("d")
        controller._refresh_report()
        series = sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        assert sum(p["value"] for p in series) == 300, (name, series, controller.statusMessage)


def test_picks_on_two_filtered_date_axes_do_not_recurse(tmp_path_factory):
    """Each pick's years are read through the other's filter: both picks must still settle (300 rows)."""
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"],
                [[f"R{i % 3}", BLANKS[i % 3], "1", "1"] for i in range(900)])
    app = both[0]
    for name, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        assert controller.addPageFilterRule(controller._active_model_table_id(), "Day", *NOT_BLANK)
        for title in ("d", "e"):
            sweep.add(controller, "column", [("X-axis", "Day"), ("Y-axis", "Amount")], title=title)
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        sweep.settle(app, controller, lambda c: c.visualSeries("d"))
        controller.toggle_cross_filter("d", "Jan")
        controller.toggle_cross_filter("e", "Jan")
        series = sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        assert sum(p["value"] for p in series) == 300, (name, series, controller.statusMessage)
