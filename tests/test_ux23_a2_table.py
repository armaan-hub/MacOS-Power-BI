"""UX23.A2: the family table of slicers, sync, drill through, Back and bookmarks (180 cases, bounded by the brief).

Data: 900 rows, i = 0..899: Region = R{i%3}, k = (i//3)%10, N = k, D = 2026-01-01 + k days, Amount = 1. Every expected number
is counted here from those rows. Source page: chart "r" by Region, card "sc", slicer "s". Target page: drill-through field
Region, card "t". A visible slicer of the shown page must mark exactly what filters it."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [(f"R{i % 3}", (i // 3) % 10) for i in range(900)]  # (Region, k)


def _day(k: int) -> str:
    return (date(2026, 1, 1) + timedelta(days=k)).isoformat()


def _count(k=lambda k: True, region=None) -> int:
    return sum(1 for r, value in ROWS if (region is None or r == region) and k(value))


@pytest.fixture(scope="module")
def numbers(tmp_path_factory):
    rows = [[r, str(k), _day(k), "1", "1"] for r, k in ROWS]
    return pair(tmp_path_factory, ["Region", "N", "D", "Amount", "Qty"], rows, convert=[("N", "whole_number"), ("D", "date")])


def _card(app, c, title) -> int:
    found = sweep.settle(app, c, lambda x: x.visualCardData(title))
    return int(float(str(found["value"]).replace(",", "")))


def _reset(c) -> None:
    c._project["report"].pop("bookmarks", None)
    c._report_filter_context_cache.clear()
    sweep.reset(c)


def _style(c, title, label) -> None:
    c.selectVisual(title)
    c.set_visual_property("slicerStyle", label)


def _marked(app, c, title, picks) -> None:
    """A list, tile or dropdown slicer on the shown page ticks exactly `picks`."""
    items = sweep.settle(app, c, lambda x: x.slicerItems(title, ""))
    assert sorted(i["label"] for i in items if i["selected"]) == sorted(picks), (title, c._cross_filters)
    assert sorted(c.slicerSettings(title)["selected"]) == sorted(picks), (title, c._cross_filters)


def _ranged(c, title, low, high) -> None:
    """A Between slicer on the shown page shows `low` to `high` ('' and '': no range) and holds a filter exactly then."""
    found = c.slicerSettings(title)
    assert (found["rangeMin"], found["rangeMax"]) == (low, high), (title, c._cross_filters)
    assert (title in c._cross_filters) == bool(low), (title, c._cross_filters)


def _build(app, c, source_slicer, target_slicer, keep_all=True) -> str:
    """The two pages. `source_slicer` / `target_slicer` add the slicers; returns the target page id."""
    _reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    sweep.add(c, "card", [("Fields", "Amount")], title="sc")
    source_slicer()
    c.add_page()
    target = str(c._active_page_id)
    sweep.add(c, "card", [("Fields", "Amount")], title="t")
    target_slicer()
    c.setActivePage(0)
    c.setActivePage(1)  # the drill-through well takes no selected visual
    assert c.addDrillThroughField("Region"), c.statusMessage
    c.setDrillThroughKeepAll(keep_all)
    c.setActivePage(0)
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    return target


def _drill(app, c, target) -> None:
    sweep.settle(app, c, lambda x: x.visualSeries("r"))
    assert c.drillThrough("r", "R0", target), c.statusMessage


# ---- group 1: a list, dropdown or tile slicer on N, value 8 picked ------------------------------------------------------
STYLES = {"list": "Vertical list", "dropdown": "Dropdown", "tile": "Tile"}
TARGETS1 = ("copy", "hidden", "none", "between")
MOVES = ("page", "drill_keep", "drill_drop", "back", "bookmark")
SIZES = ("memory", "large")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("move", MOVES)
@pytest.mark.parametrize("target_kind", TARGETS1)
@pytest.mark.parametrize("style", STYLES)
def test_g1(numbers, style, target_kind, move, size):
    app, c = numbers[0], numbers[1 + SIZES.index(size)]

    def source_slicer():
        sweep.add(c, "slicer", [("Fields", "N")], title="s")
        _style(c, "s", STYLES[style])

    def target_slicer():
        if target_kind == "between":
            sweep.add(c, "slicer", [("Fields", "N")], title="b")
            _style(c, "b", "Between")

    target = _build(app, c, source_slicer, target_slicer, keep_all=move != "drill_drop")
    if target_kind == "copy":
        assert c.setSlicerVisibleOn("s", target, True), c.statusMessage
    elif target_kind != "none":
        assert c.setSlicerSync("s", target, True), c.statusMessage
    c.toggle_cross_filter("s", "8")
    eight = lambda k: k == 8  # noqa: E731
    paged = _count() if target_kind == "none" else _count(eight)

    def target_marks(picks=("8",)):
        if target_kind == "copy":
            _marked(app, c, "s", list(picks))
        elif target_kind == "between":
            _ranged(c, "b", "", "")

    if move == "page":
        c.setActivePage(1)
        assert _card(app, c, "t") == paged, c._cross_filters
        target_marks()
    elif move == "drill_keep":
        _drill(app, c, target)
        assert _card(app, c, "t") == _count(eight, "R0"), c._cross_filters
        target_marks()
    elif move == "drill_drop":
        _drill(app, c, target)
        assert _card(app, c, "t") == _count((lambda k: True) if target_kind == "none" else eight, "R0"), c._cross_filters
        target_marks()
    elif move == "back":
        _drill(app, c, target)
        picks = ["8"]
        if target_kind == "copy":
            sweep.settle(app, c, lambda x: x.visualSeries("s"))
            c.toggle_cross_filter("s", "3")
            picks = ["8", "3"]
        assert c.drillThroughBack(), c.statusMessage
        assert _card(app, c, "sc") == _count(lambda k: str(k) in picks), c._cross_filters
        _marked(app, c, "s", picks)
    else:
        made = c.addBookmark()
        c.toggle_cross_filter("s", "8")
        c.setActivePage(1)
        assert c.applyBookmark(made), c.statusMessage
        assert _card(app, c, "sc") == _count(eight), c._cross_filters
        _marked(app, c, "s", ["8"])
        c.setActivePage(1)
        assert _card(app, c, "t") == paged, c._cross_filters
        target_marks()


# ---- group 2: a Between slicer on N (2 to 3) or D (01-03 to 01-04), no sync ---------------------------------------------
FIELDS = {"N": (("2", "3"), ("3", "6")), "D": ((_day(2), _day(3)), (_day(3), _day(6)))}
TARGETS2 = ("none", "own", "list")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("move", MOVES)
@pytest.mark.parametrize("target_kind", TARGETS2)
@pytest.mark.parametrize("field", FIELDS)
def test_g2(numbers, field, target_kind, move, size):
    app, c = numbers[0], numbers[1 + SIZES.index(size)]
    mine, theirs = FIELDS[field]

    def source_slicer():
        sweep.add(c, "slicer", [("Fields", field)], title="s")
        _style(c, "s", "Between")

    def target_slicer():
        if target_kind != "none":
            sweep.add(c, "slicer", [("Fields", field)], title="o")
            if target_kind == "own":
                _style(c, "o", "Between")
                sweep.settle(app, c, lambda x: x.visualSeries("o"))
                assert c.set_slicer_range("o", *theirs), c.statusMessage

    target = _build(app, c, source_slicer, target_slicer, keep_all=move != "drill_drop")
    assert c.set_slicer_range("s", *mine), c.statusMessage
    in_mine = lambda k: 2 <= k <= 3  # noqa: E731
    on_target = (lambda k: 3 <= k <= 6) if target_kind == "own" else (lambda k: True)

    def target_marks():
        if target_kind == "own":
            _ranged(c, "o", *theirs)
        elif target_kind == "list":
            _marked(app, c, "o", [])

    if move == "page":
        c.setActivePage(1)
        assert _card(app, c, "t") == _count(on_target), c._cross_filters
        target_marks()
    elif move == "drill_keep":
        _drill(app, c, target)
        assert _card(app, c, "t") == _count(lambda k: in_mine(k) and on_target(k), "R0"), c._cross_filters
        target_marks()
    elif move == "drill_drop":
        _drill(app, c, target)
        assert _card(app, c, "t") == _count(on_target, "R0"), c._cross_filters
        target_marks()
    elif move == "back":
        _drill(app, c, target)
        assert c.drillThroughBack(), c.statusMessage
        assert _card(app, c, "sc") == _count(in_mine), c._cross_filters
        _ranged(c, "s", *mine)
    else:
        made = c.addBookmark()
        assert c.set_slicer_range("s", "", ""), c.statusMessage
        c.setActivePage(1)
        assert c.applyBookmark(made), c.statusMessage
        assert _card(app, c, "sc") == _count(in_mine), c._cross_filters
        _ranged(c, "s", *mine)
        c.setActivePage(1)
        assert _card(app, c, "t") == _count(on_target), c._cross_filters
        target_marks()
