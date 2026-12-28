"""UX27.A1 OI-551: a Between box the user did not type in stays an open end.

Expected values: plain Python on 6,000 rows, N = i = 0..5999, Region = R{i % 6}."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair
from test_ux23_a4_slicer_table import _big, _card, _reset, _style, big, sweep  # noqa: F401
from test_ux6_slicer import _Window


def _setup(app, c):
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    assert c.addPageFilter(c._active_model_table_id(), "Region", "R0"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    return next(v["id"] for v in c._active_page()["visuals"] if v["title"] == "b")


def _saved(c):
    return next(v for v in c._active_page()["visuals"] if v["title"] == "b").get("slicerRange")


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("typed, saved, low, high", [
    ([("From", "10")], {"min": "10", "max": ""}, 10, 10**9),
    ([("To", "100")], {"min": "", "max": "100"}, 0, 100),
    ([("From", "10"), ("To", "100")], {"min": "10", "max": "100"}, 10, 100),
    ([("From", "10"), ("From", "")], None, 0, 10**9),
], ids=["from", "to", "both", "cleared"])
def test_an_untyped_between_box_stays_open(big, size, typed, saved, low, high, tmp_path):
    app, c = big[0], big[size]
    sid = _setup(app, c)
    window = _Window(c)
    try:
        for box, text in typed:
            name = f"slicer{box}_{sid}"
            if text:
                window.type_into(name, text)
            else:  # select all, delete, Enter
                from PySide6.QtCore import Qt
                from PySide6.QtTest import QTest

                window.click(name)
                QTest.keyClick(window.window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClick(window.window, Qt.Key.Key_Delete)
                QTest.keyClick(window.window, Qt.Key.Key_Return)
                window.settle(0.3)
    finally:
        window.window.hide()
    assert _saved(c) == saved, c.statusMessage
    assert c.removePageFilter(0)
    assert _card(app, c, "k") == _big(low, high)
    out = tmp_path / "p.astudio"
    assert c._save_to(out), c.statusMessage
    assert c.open_project_path(out), c.statusMessage
    assert _saved(c) == saved
    assert _card(app, c, "k") == _big(low, high)


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_the_range_slider_leaves_the_unmoved_end_open(big, size):
    app, c = big[0], big[size]
    _setup(app, c)
    assert c.slicer_range_from_slider("b", 10.0, c.slicerSettings("b")["highValue"]), c.statusMessage
    assert _saved(c) == {"min": "10", "max": ""}
    assert c.removePageFilter(0)
    assert _card(app, c, "k") == _big(10, 10**9)


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_text_set_without_textedited_is_typed(big, size):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    app, c = big[0], big[size]
    sid = _setup(app, c)
    window = _Window(c)
    try:
        name = f"slicerFrom_{sid}"
        window.click(name)
        window.find(name).setProperty("text", "10")  # as an accessibility set-value does
        QTest.keyClick(window.window, Qt.Key.Key_Return)
        window.settle(0.3)
    finally:
        window.window.hide()
    assert _saved(c) == {"min": "10", "max": ""}, c.statusMessage


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_the_range_slider_saves_whole_numbers_for_a_whole_number_field(big, size):
    app, c = big[0], big[size]
    _setup(app, c)
    assert c.slicer_range_from_slider("b", 128.8017799909346, 5000.4), c.statusMessage
    assert _saved(c) == {"min": "129", "max": "5000"}
    assert c.removePageFilter(0)
    assert _card(app, c, "k") == _big(129, 5000)


# ---- OI-585: a slicer with two grouping fields on a large table ----------------------------------------------------------
TWO_HEADERS = ["Region", "City", "Amount", "Qty"]
TWO_ROWS = [[f"R{i % 3}", f"C{(i // 3) % 5}", "1", "1"] for i in range(900)]


@pytest.fixture(scope="module")
def two(tmp_path_factory):
    return pair(tmp_path_factory, TWO_HEADERS, TWO_ROWS)


def _two_setup(app, c):
    sweep.reset(c)
    c._active_page().pop("visual_interactions", None)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "Region")], title="s")
    next(v for v in c._active_page()["visuals"] if v["title"] == "s")["fields"]["Fields"] = ["Region", "City"]  # as saved
    c._refresh_report()
    c.selectVisual("")


def _two_labels(app, c):
    return [str(p.get("label")) for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_a_two_field_slicer_shows_its_first_level_and_filters(two, size, tmp_path):
    app, c = two[0], two[size]
    _two_setup(app, c)
    want = sum(1 for r in TWO_ROWS if r[0] == "R1")
    assert _two_labels(app, c) == ["R0", "R1", "R2"], c.statusMessage
    for _ in range(2):  # pick, clear, pick again
        c.toggle_cross_filter("s", "R1")
        assert _card(app, c, "k") == want, c.statusMessage
        c.toggle_cross_filter("s", "R1")
        assert _card(app, c, "k") == 900, c.statusMessage
    c.toggle_cross_filter("s", "R1")
    out = tmp_path / "two.npa"
    assert c._save_to(out), c.statusMessage
    assert c.open_project_path(out), c.statusMessage
    assert _card(app, c, "k") == want, c.statusMessage
    assert _two_labels(app, c) == ["R0", "R1", "R2"]


# ---- OI-547: the ranking of a Top N has the time of the query it serves ----------------------------------------------------
def test_a_top_n_is_ranked_within_the_callers_budget(two, monkeypatch):
    from analytics_studio.store import dax_route

    c = two[2]
    real, budgets = dax_route.route_top_n, []

    def spy(*args, **kwargs):
        budgets.append(kwargs.get("budget_s", dax_route.DEFAULT_BUDGET_S))
        return real(*args, **kwargs)

    monkeypatch.setattr(dax_route, "route_top_n", spy)
    dax_route._TOP_N_CACHE.clear()
    answer = dax_route.route_rows(
        c._project, (("sales", "Region", None),), (("n", "SUM(sales[Amount])"),), project_store=c._project_store,
        filter_context=(dax_route.TopNPending("City", "Amount", False, 1, ()),), candidates=c._loaded_candidates,
        budget_s=dax_route.BACKGROUND_BUDGET_S)
    assert not isinstance(answer, dax_route.RouteRefusal), answer.message
    assert budgets == [dax_route.BACKGROUND_BUDGET_S]
