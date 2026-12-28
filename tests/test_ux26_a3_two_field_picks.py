"""UX26.A3 OI-585 / OI-601: a pick on a two-field slicer or pie Legend of a large table filters as in memory.

Expected values: plain Python on the 900 synthetic rows below (Amount is 1 on every row, so a card is a row count)."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

HEADERS = ["Region", "City", "Amount", "Qty"]
# City C0..C4 stands under every Region; every 11th City is blank
ROWS = [[f"R{i % 3}", "" if i % 11 == 0 else f"C{(i // 3) % 5}", "1", "1"] for i in range(900)]
SIZES = [1, 2]
IDS = ["memory", "large"]


def _n(test):
    return sum(1 for r in ROWS if test(r[0], r[1]))


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return pair(tmp_path_factory, HEADERS, ROWS)


def _card(app, c, title="k"):
    value = sweep.settle(app, c, lambda x: x.visualCardData(title).get("value"))
    return int(float(str(value).replace(",", "")))


def _visual(c, title):
    return next(v for v in c._active_page()["visuals"] if v["title"] == title)


def _setup(built, size, vtype="pie"):
    app, c = built[0], built[size]
    sweep.reset(c)
    c._active_page().pop("visual_interactions", None)  # reset leaves them, and a save then refuses the stale ids
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    if vtype == "slicer":
        sweep.add(c, "slicer", [("Fields", "Region")], title="s")
        _visual(c, "s")["fields"]["Fields"] = ["Region", "City"]  # as a saved project holds it
    else:
        sweep.add(c, vtype, [("Legend", "Region"), ("Y-axis", "Amount")], title="s")
        _visual(c, "s")["fields"]["Legend"] = ["Region", "City"]
    c._refresh_report()
    c.selectVisual("")
    assert _card(app, c) == 900
    return app, c


def _labels(app, c):
    return [str(p.get("label")) for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("vtype", ["pie", "donut", "slicer"])
def test_first_level_pick_two_picks_and_clear(built, vtype, size):
    app, c = _setup(built, size, vtype)
    c.toggle_cross_filter("s", "R0")
    assert _card(app, c) == _n(lambda r, _c: r == "R0"), c.statusMessage
    c.toggle_cross_filter("s", "R2")
    assert _card(app, c) == _n(lambda r, _c: r in ("R0", "R2")), c.statusMessage
    c.toggle_cross_filter("s", "R0")
    c.toggle_cross_filter("s", "R2")
    assert _card(app, c) == 900, c._cross_filters


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_pick_with_a_page_filter_and_highlight(built, size):
    app, c = _setup(built, size)
    assert c.addPageFilter(c._active_model_table_id(), "City", "C1"), c.statusMessage
    c.toggle_cross_filter("s", "R1")
    assert _card(app, c) == _n(lambda r, city: r == "R1" and city == "C1"), c.statusMessage
    c.toggle_cross_filter("s", "R1")
    assert _card(app, c) == _n(lambda _r, city: city == "C1")
    c.set_visual_interaction("s", "k", "highlight")
    c.toggle_cross_filter("s", "R1")
    got = sweep.settle(app, c, lambda x: x.visualCardData("k"))
    assert got.get("has_highlights"), (got, c.statusMessage)
    assert float(got["highlight_value"]) == _n(lambda r, city: r == "R1" and city == "C1"), got


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("vtype", ["pie", "slicer"])
def test_reopen(built, tmp_path, vtype, size):
    app, c = _setup(built, size, vtype)
    c.toggle_cross_filter("s", "R2")
    assert _card(app, c) == _n(lambda r, _c: r == "R2"), c.statusMessage
    out = tmp_path / "two.npa"
    assert c._save_to(out), c.statusMessage
    assert c.open_project_path(out), c.statusMessage
    # a slicer's pick is saved with the project, a chart's is not (in memory too)
    assert _card(app, c) == (_n(lambda r, _c: r == "R2") if vtype == "slicer" else 900), c.statusMessage


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("step", ["drillExpandAll", "drillToNextLevel"])
def test_second_level_pick_and_blank_member(built, step, size):
    app, c = _setup(built, size)
    c.selectVisual("s")
    getattr(c, step)()
    c.selectVisual("")
    labels = _labels(app, c)
    if step == "drillExpandAll":  # the same City under two Regions is two points
        for label, test in (("R0 C1", lambda r, city: (r, city) == ("R0", "C1")),
                            ("R1 C1", lambda r, city: (r, city) == ("R1", "C1"))):
            assert label in labels, labels
            c.toggle_cross_filter("s", label)
            assert _card(app, c) == _n(test), c.statusMessage
            c.toggle_cross_filter("s", label)
    else:  # one point per City, over every Region
        assert "C1" in labels, labels
        c.toggle_cross_filter("s", "C1")
        assert _card(app, c) == _n(lambda _r, city: city == "C1"), c.statusMessage
        c.toggle_cross_filter("s", "C1")
        assert "(Blank)" in labels, labels
        c.toggle_cross_filter("s", "(Blank)")
        assert _card(app, c) == _n(lambda _r, city: city == ""), c.statusMessage
        c.toggle_cross_filter("s", "(Blank)")
    assert _card(app, c) == 900
