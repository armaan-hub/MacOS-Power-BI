"""UX25.A3 OI-540: a Between range on a fixed decimal or percentage column filters by its two bounds, so it follows a page
filter that is removed later. Expected: plain Python on the rows below (in memory only: a large table takes neither type)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from test_ux19_a3_large import pair, sweep
from test_ux23_a2_table import _card, _reset, _style

ROWS = [(f"R{i % 3}", i % 1500) for i in range(3000)]  # (Region, k)
TYPES = ("fixed_decimal", "percentage")


def _scale(kind):
    return Decimal(1) if kind == "fixed_decimal" else Decimal(1000)


def _count(low, high, region=None):
    return sum(1 for r, k in ROWS if low <= k <= high and (region is None or r == region))


def _field(tmp_path_factory, kind, shift=0, amount=None):
    rows = [[r, str((k - shift) / _scale(kind)), "1", "1"] for r, k in ROWS]
    return _memory(tmp_path_factory, rows, kind)


def _memory(tmp_path_factory, rows, kind):
    """(app, in-memory controller): the type is given in memory only."""
    app, c, _ = pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], rows)
    assert c.setColumnType("N", kind), c.statusMessage
    return app, c


@pytest.fixture(scope="module", params=TYPES)
def field(request, tmp_path_factory):
    return request.param, _field(tmp_path_factory, request.param)


def _slicer(app, c):
    _reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    _style(c, "b", "Between")
    sweep.settle(app, c, lambda x: x.visualSeries("b"))


def _page_filter(c, value="R0"):
    assert c.addPageFilterRule(c._active_model_table_id(), "Region", "equals", value, "", "", "and"), c.statusMessage


def _range(c, kind, low, high):
    text = lambda k: str(k / _scale(kind))  # noqa: E731
    assert c.set_slicer_range("b", text(low), text(high)), c.statusMessage


def test_the_expected_number():
    assert _count(0, 299) == 600 and _count(0, 299, "R0") == 200


def test_the_range_follows_a_removed_page_filter(field):
    kind, (app, c) = field
    _slicer(app, c)
    _page_filter(c)
    _range(c, kind, 0, 299)
    assert _card(app, c, "k") == 200
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c, "k") == 600, (c._cross_filters, c.statusMessage)


def test_bookmark_page_change_and_an_own_filter(field, tmp_path):
    kind, (app, c) = field
    _slicer(app, c)
    _page_filter(c)
    _range(c, kind, 0, 299)
    assert c.addBookmark(), c.statusMessage
    assert c.removePageFilter(0), c.statusMessage
    assert c.set_slicer_range("b", "", ""), c.statusMessage
    assert _card(app, c, "k") == 3000
    assert c.applyBookmark(c._project["report"]["bookmarks"][0]["id"]), c.statusMessage
    assert c.removePageFilter(0) if c._active_page().get("filters") else True
    assert _card(app, c, "k") == 600, c.statusMessage
    c.add_page()
    c.setActivePage(0)
    assert _card(app, c, "k") == 600, c.statusMessage
    assert c.addVisualFilterRule("b", c._active_model_table_id(), "Region", "equals", "R1", "", "", "and"), c.statusMessage
    assert _card(app, c, "k") == _count(0, 299, "R1"), c.statusMessage


@pytest.mark.parametrize("kind", TYPES)
def test_reopen(tmp_path_factory, tmp_path, kind):
    app, c = _field(tmp_path_factory, kind)
    _slicer(app, c)
    _page_filter(c)
    _range(c, kind, 0, 299)
    path = tmp_path / "r.npa"
    assert c._save_to(path), c.statusMessage
    assert c.open_project_path(path), c.statusMessage
    assert _card(app, c, "k") == 200, c.statusMessage
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c, "k") == 600, (c._cross_filters, c.statusMessage)


@pytest.mark.parametrize("kind", TYPES)
def test_negative_numbers(tmp_path_factory, kind):
    app, c = _field(tmp_path_factory, kind, shift=750)  # values -750 to 749 (a thousandth of that as a percentage)
    _slicer(app, c)
    _page_filter(c)
    _range(c, kind, -100, 99)
    want = sum(1 for r, k in ROWS if -100 <= k - 750 <= 99)
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c, "k") == want == 400, (c._cross_filters, c.statusMessage)


def test_cents(tmp_path_factory):
    cells = ["12.34", "12.345", "12.35", "12.355", "-0.01"] * 6
    rows = [[f"R{i % 3}", value, "1", "1"] for i, value in enumerate(cells)]
    app, c = _memory(tmp_path_factory, rows, "fixed_decimal")
    _slicer(app, c)
    _page_filter(c)
    assert c.set_slicer_range("b", "12.345", "12.35"), c.statusMessage
    assert c.removePageFilter(0), c.statusMessage
    want = sum(1 for value in cells if Decimal("12.345") <= Decimal(value) <= Decimal("12.35"))
    assert want == 12
    assert _card(app, c, "k") == want, (c._cross_filters, c.statusMessage)


@pytest.mark.parametrize("kind", TYPES)
def test_a_large_table_cannot_be_given_the_type(tmp_path_factory, kind):
    rows = [[f"R{i % 3}", str(i % 5), "1", "1"] for i in range(900)]
    _, _, large = pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], rows)
    assert large._store_tables_loaded()
    assert not large.setColumnType("N", kind), large.statusMessage
    assert large.statusMessage


def test_an_own_filter_on_another_column_before_the_range(field):
    kind, (app, c) = field
    _slicer(app, c)
    _page_filter(c)
    assert c.addVisualFilterRule("b", c._active_model_table_id(), "Amount", "equals", "1", "", "", "and"), c.statusMessage
    _range(c, kind, 0, 299)
    assert _card(app, c, "k") == 200
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c, "k") == 600, (c._cross_filters, c.statusMessage)
