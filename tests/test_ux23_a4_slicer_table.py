"""UX23.A4: OI-546 (a slicer that is not synced keeps its pick across pages) and OI-540 (a Between range is its two bounds).

Expected values: plain Python on the synthetic rows. OI-546: the 900 rows of the A2 table, k = (i // 3) % 10.
OI-540: 6,000 rows i = 0..5999, N = i, Region = R{i % 6} (1,000 values each, the most a large slicer shows)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from test_ux19_a3_large import pair, sweep
from test_ux23_a2_table import _build, _card, _count, _drill, _marked, _reset, _style, numbers  # noqa: F401

SIZES = [1, 2]
IDS = ["memory", "large"]

# ---- OI-546 ---------------------------------------------------------------------------------------------------------------
STYLES = {"list": "Vertical list", "dropdown": "Dropdown", "tile": "Tile"}


def _picked(app, c, style, single=False):
    """Page 1: chart, card "sc" and slicer "s" with 8 picked; page 2 is the other page."""

    def source():
        sweep.add(c, "slicer", [("Fields", "N")], title="s")
        _style(c, "s", STYLES[style])
        if single:
            c.set_visual_property("slicerSelection", "Single select")

    target = _build(app, c, source, lambda: None)
    c.toggle_cross_filter("s", "8")
    assert _card(app, c, "sc") == _count(lambda k: k == 8)  # 90
    return target


def _away_and_back(c):
    c.setActivePage(1)
    c.setActivePage(0)


def _shows(app, c, picks):
    want = _count(lambda k: str(k) in picks) if picks else _count()
    assert _card(app, c, "sc") == want, c._cross_filters
    _marked(app, c, "s", picks)


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("style", STYLES)
def test_a_pick_survives_a_page_change(numbers, style, size):
    app, c = numbers[0], numbers[size]
    _picked(app, c, style)
    _away_and_back(c)
    _shows(app, c, ["8"])
    _away_and_back(c)
    _shows(app, c, ["8"])


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_a_cleared_pick_stays_cleared(numbers, size):
    app, c = numbers[0], numbers[size]
    _picked(app, c, "list")
    _away_and_back(c)
    _shows(app, c, ["8"])
    c.toggle_cross_filter("s", "8")
    _away_and_back(c)
    _shows(app, c, [])


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_a_single_select_slicer_keeps_one_value(numbers, size):
    app, c = numbers[0], numbers[size]
    _picked(app, c, "list", single=True)
    c.toggle_cross_filter("s", "3")
    _away_and_back(c)
    _shows(app, c, ["3"])


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_leaving_a_drill_through_by_its_tab_keeps_the_source_pick(numbers, size):
    app, c = numbers[0], numbers[size]
    target = _picked(app, c, "list")
    _drill(app, c, target)
    c.setActivePage(0)
    _shows(app, c, ["8"])
    _drill(app, c, target)
    assert c.drillThroughBack(), c.statusMessage
    _shows(app, c, ["8"])
    c.toggle_cross_filter("s", "8")
    _away_and_back(c)
    _shows(app, c, [])  # Back must not leave a stored copy that brings the cleared pick back


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_a_report_saved_from_another_page_keeps_the_pick(numbers, tmp_path, size):
    app, c = numbers[0], numbers[size]
    _picked(app, c, "list")
    c.setActivePage(1)
    out = tmp_path / "r.npa"
    assert c._save_to(out), c.statusMessage
    assert c.open_project_path(out), c.statusMessage
    c.setActivePage(0)
    _shows(app, c, ["8"])


# ---- OI-540 ---------------------------------------------------------------------------------------------------------------
BIG = [[f"R{i % 6}", str(i), "1", "1"] for i in range(6000)]


def _big(low, high, region=None):
    return sum(1 for r in BIG if low <= int(r[1]) <= high and (region is None or r[0] == region))


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], BIG, convert=[("N", "whole_number")])


def _ranged_under_r0(app, c, own_filter=False):
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    table = c._active_model_table_id()
    if own_filter:
        assert c.addVisualFilterRule("b", table, "N", "less_than", "5000", "", "", "and"), c.statusMessage
    assert c.addPageFilter(table, "Region", "R0"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    assert c.set_slicer_range("b", "0", "2999"), c.statusMessage
    assert _card(app, c, "k") == _big(0, 2999, "R0")  # 500


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("case", ["removed_filter", "own_visual_filter", "bookmark"])
def test_a_large_range_is_its_bounds(big, case, size):
    app, c = big[0], big[size]
    _ranged_under_r0(app, c, own_filter=case == "own_visual_filter")
    if case == "bookmark":
        made = c.addBookmark()
        assert c.set_slicer_range("b", "", "")
        assert c.applyBookmark(made), c.statusMessage
        assert _card(app, c, "k") == _big(0, 2999, "R0")
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c, "k") == _big(0, 2999), c.statusMessage  # 3,000


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_a_large_range_is_carried_by_drill_through(big, size):
    app, c = big[0], big[size]
    _reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    c.add_page()
    target = str(c._active_page_id)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    c.setActivePage(0)
    c.setActivePage(1)
    assert c.addDrillThroughField("Region"), c.statusMessage
    c.setActivePage(0)
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    table = c._active_model_table_id()
    assert c.addPageFilter(table, "Region", "R1"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    assert c.set_slicer_range("b", "0", "2999"), c.statusMessage
    assert c.removePageFilter(0), c.statusMessage
    _drill(app, c, target)
    assert _card(app, c, "k") == _big(0, 2999, "R0"), c.statusMessage  # 500


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("after", ["filter_removed", "reopened", "bookmark"])
def test_a_range_follows_the_own_filter_of_the_moment(big, tmp_path, after, size):
    """OI-553: the range is its two bounds; the slicer's own filter is read when the range is applied, never a stored copy."""
    app, c = big[0], big[size]
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    table = c._active_model_table_id()
    assert c.addVisualFilterRule("b", table, "N", "less_than", "2000", "", "", "and"), c.statusMessage
    assert c.addPageFilter(table, "Region", "R0"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    assert c.set_slicer_range("b", "0", "2999"), c.statusMessage
    assert _card(app, c, "k") == _big(0, 1999, "R0")  # 334
    kept = after == "bookmark"  # the bookmark brings its own filter back
    if kept:
        made = c.addBookmark()
        c.selectVisual("b")
        assert c.removeVisualFilter(0), c.statusMessage
        assert c.applyBookmark(made), c.statusMessage
    else:
        c.selectVisual("b")
        assert c.removeVisualFilter(0), c.statusMessage
    if after == "reopened":
        out = tmp_path / "r.npa"
        assert c._save_to(out), c.statusMessage
        assert c.open_project_path(out), c.statusMessage
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c, "k") == _big(0, 1999 if kept else 2999), c.statusMessage  # 2,000 / 3,000


# N repeats: the rows 2n and 2n+1 share N = n and sit in two regions.
TWICE = [[f"R{i % 6}", str(i // 2), "1", "1"] for i in range(6000)]


@pytest.fixture(scope="module")
def twice(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], TWICE, convert=[("N", "whole_number")])


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("below", [None, 2000], ids=["region", "n_and_region"])
def test_an_own_filter_on_another_column_filters_with_the_bounds(twice, below, size):
    """UX24.A3 (OI-581): the slicer's own Region filter filters with the bounds, in both sizes. NEEDS-PBI-CHECK."""
    app, c = twice[0], twice[size]
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    table = c._active_model_table_id()
    if below:
        assert c.addVisualFilterRule("b", table, "N", "less_than", str(below), "", "", "and"), c.statusMessage
    assert c.addVisualFilterRule("b", table, "Region", "equals", "R0", "", "", "and"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    assert c.set_slicer_range("b", "0", "2999"), c.statusMessage
    want = sum(1 for r in TWICE if r[0] == "R0" and int(r[1]) < (below or 3000))  # UX24.A3 OI-581: bounds AND own filter
    assert _card(app, c, "k") == want, c.statusMessage  # 1,000 / 667


STAMPS = [[f"R{i % 3}", f"2026-01-0{1 + i % 4} 10:30:00", "1", "1"] for i in range(400)]


@pytest.fixture(scope="module")
def stamps(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "D", "Amount", "Qty"], STAMPS, convert=[("D", "datetime")])


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_a_range_on_date_time_keeps_the_whole_last_day(stamps, size):
    app, c = stamps[0], stamps[size]
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "D")], title="b")
    _style(c, "b", "Between")
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    assert c.set_slicer_range("b", "2026-01-02", "2026-01-03"), c.statusMessage
    assert _card(app, c, "k") == sum(1 for r in STAMPS if "2026-01-02" <= r[1][:10] <= "2026-01-03"), c.statusMessage  # 200


# OI-553 / OI-540 (a): 6,000 rows N = i, Region = i % 3; the slicer's own filter N < 1000.
THIRDS = [[f"R{i % 3}", str(i), "1", "1"] for i in range(6000)]


@pytest.fixture(scope="module")
def thirds(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], THIRDS, convert=[("N", "whole_number")])


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("reopened", [False, True], ids=["live", "reopened"])
def test_a_removed_own_filter_stops_limiting_the_range(thirds, tmp_path, reopened, size):
    app, c = thirds[0], thirds[size]
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    table = c._active_model_table_id()
    assert c.addVisualFilterRule("b", table, "N", "less_than", "1000", "", "", "and"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    assert c.set_slicer_range("b", "0", "2999"), c.statusMessage
    assert _card(app, c, "k") == 1000
    assert c.addPageFilter(table, "Region", "R0"), c.statusMessage
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c, "k") == 1000, c.statusMessage
    c.selectVisual("b")
    assert c.removeVisualFilter(0), c.statusMessage
    assert _card(app, c, "k") == 3000, c.statusMessage
    if reopened:
        out = tmp_path / "r.npa"
        assert c._save_to(out), c.statusMessage
        assert c.open_project_path(out), c.statusMessage
        assert _card(app, c, "k") == 3000, c.statusMessage


# OI-541: more values than a slicer list shows (1,500) and more than any list holds (2,500).
def _long(n):
    return [[f"R{i % 3}", str(i % n), (date(2026, 1, 1) + timedelta(days=i % n)).isoformat(), "1", "1"] for i in range(2 * n)]


@pytest.fixture(scope="module", params=[1500, 2500])
def long_values(request, tmp_path_factory):
    n = request.param
    return pair(tmp_path_factory, ["Region", "N", "D", "Amount", "Qty"], _long(n),
                convert=[("N", "whole_number"), ("D", "date")]), _long(n), n


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("column", ["N", "D"])
def test_a_range_on_a_long_field_is_applied_and_reopened(long_values, tmp_path, column, size):
    both, data, n = long_values
    app, c = both[0], both[size]
    at = 1 if column == "N" else 2
    text = str if column == "N" else (lambda k: (date(2026, 1, 1) + timedelta(days=k)).isoformat())
    want = lambda low, high: sum(1 for r in data if low <= int(r[1]) <= high)  # noqa: E731
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", column)], title="b")
    _style(c, "b", "Between")
    cases = [((100, 299), want(100, 299))]  # 400
    cases.append(((3000, 4000), 0))  # no value inside: no rows, not all rows
    if n <= 2000 or size == 1:
        cases.append(((1400, None), want(1400, n)))  # only the lower box
    assert c.set_slicer_range("b", text(100), text(299)), c.statusMessage
    made = c.addBookmark()
    assert c.set_slicer_range("b", "", ""), c.statusMessage
    assert c.applyBookmark(made), c.statusMessage
    found = sweep.settle(app, c, lambda x: x.visualCardData("k"))
    assert int(float(str(found["value"]).replace(",", ""))) == want(100, 299), c.statusMessage
    for (low, high), expected in cases:
        assert c.set_slicer_range("b", text(low), "" if high is None else text(high)), c.statusMessage
        found = sweep.settle(app, c, lambda x: x.visualCardData("k"))
        got = str(found["value"]).replace(",", "")
        assert (0 if got in ("", "(Blank)", "—") else int(float(got))) == expected, (low, high, found)
        out = tmp_path / "r.npa"
        assert c._save_to(out), c.statusMessage
        assert c.open_project_path(out), c.statusMessage
        found = sweep.settle(app, c, lambda x: x.visualCardData("k"))
        got = str(found["value"]).replace(",", "")
        assert (0 if got in ("", "(Blank)", "—") else int(float(got))) == expected, (low, high, c.statusMessage)
