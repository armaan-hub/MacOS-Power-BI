"""UX23.B2 OI-521..524: from the clicked point to the filters, the outer ring of test_ux22_a1_pick_family.py.

A case is one (kind of point, route, variant, size). Expected values are plain Python on the synthetic rows.
"""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep
from test_ux22_a1_pick_family import BLANK, REFUSAL, _detail_page, _number, _tip_page
from test_ux8_tooltip_pages import _card

HEADERS = ["Region", "City", "Shop", "T", "Grp", "Amount", "X", "Qty"]
SIZES = ("memory", "large")
ROUTES = ("card", "highlight", "tooltip", "drill")
KINDS = ("axis1", "axis2", "axis3", "nextlevel", "legend", "panels", "matrix", "pie", "scatter", "treemap")
WANT = {"axis1": 180, "axis2": 60, "axis3": 15, "nextlevel": 180, "legend": 180, "panels": 180, "matrix": 180,
        "pie": 180, "scatter": 180, "treemap": 180}
NO_TOOLTIP = {"matrix", "scatter", "treemap"}  # the Format pane offers no Report page tooltip on these
TYPES = {"axis1": "column", "axis2": "column", "axis3": "column", "nextlevel": "column", "legend": "stackedColumn",
         "panels": "column", "matrix": "matrix", "pie": "pie", "scatter": "scatter", "treemap": "treemap"}
WELLS = {
    "axis1": [("X-axis", "City"), ("Y-axis", "Amount")],
    "axis2": [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")],
    "axis3": [("X-axis", "Region"), ("X-axis", "Shop"), ("X-axis", "City"), ("Y-axis", "Amount")],
    "nextlevel": [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")],
    "legend": [("X-axis", "City"), ("Legend", "Region"), ("Y-axis", "Amount")],
    "panels": [("X-axis", "City"), ("Small multiples", "Region"), ("Y-axis", "Amount")],
    "matrix": [("Rows", "City"), ("Values", "Amount")],
    "pie": [("Legend", "City"), ("Y-axis", "Amount")],
    "scatter": [("Details", "City"), ("X-axis", "X"), ("Y-axis", "Amount")],
    "treemap": [("X-axis", "City"), ("Y-axis", "Amount")],
}


def _rows(variant):
    out = []
    for i in range(900):
        number = (i // 3) % 5
        city = "" if variant == "blank" and number == 4 else f"C{number}"
        out.append([f"R{i % 3}", city, f"S{(i // 15) % 4}", f"2026-01-01 {8 + number:02d}:00:00", f"G{i % 2}", "1", "1", "1"])
    return out


def _clicked(variant):
    return "" if variant == "blank" else "C0"


def _expected(variant, kind):
    city = _clicked(variant)
    mine = [r for r in _rows(variant) if r[1] == city]
    if kind in ("axis2", "axis3"):
        mine = [r for r in mine if r[0] == "R0"]
    if kind == "axis3":
        mine = [r for r in mine if r[2] == "S0"]
    return len(mine)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    cache = {}

    def get(variant):
        if variant not in cache:
            cache[variant] = pair(tmp_path_factory, HEADERS, _rows(variant), [("T", "datetime")])
        return cache[variant]

    return get


def _act(c, title, method):
    c.selectVisual(title)
    getattr(c, method)()
    c.selectVisual("")


def _labels(app, c, kind):
    if kind == "matrix":
        data = sweep.settle(app, c, lambda x: x.visualMatrixData("v"))
        return [str(row.get("category", "")) for row in data["rows"]]
    read = (lambda x: x.visualScatterData("v")) if kind == "scatter" else (lambda x: x.visualSeries("v"))
    return [str(p["label"]) for p in sweep.settle(app, c, read)]


def _find(names, prefix, variant, city):
    for name in ((BLANK, "(null)", "") if variant == "blank" else (city,)):
        label = " ".join([*prefix, name])
        if label in names:
            return label
    raise AssertionError(f"no point for {prefix} + {city!r} in {names}")


def _ready_route(app, c, route, source, field):
    """Add what the route reads; returns the drill-through page id (drill route only)."""
    if route == "card":
        sweep.add(c, "card", [("Fields", "Amount")], title="total")
    elif route == "highlight":
        sweep.add(c, "column", [("X-axis", "Grp"), ("Y-axis", "Amount")], title="g")
        c.set_visual_interaction(source, "g", "highlight")
    elif route == "tooltip":
        _tip_page(c)
        for name, value in (("tooltip_type", "Report page"), ("tooltip_page", "Tip")):
            c.selectVisual(source)
            c.set_visual_property(name, value)
        c.selectVisual("")
    else:
        return _detail_page(c, field, True)
    return ""


def _read_route(app, c, route, source, label, detail):
    if route == "card":
        c.toggle_cross_filter(source, label)
        assert c._cross_filters.get(source) == [label], c.statusMessage
        return _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"])
    if route == "highlight":
        c.toggle_cross_filter(source, label)
        assert c._cross_filters.get(source) == [label], c.statusMessage
        series = sweep.settle(app, c, lambda x: x.visualHighlightSeries("g"))
        if not series and "Highlight interactions are not available on a large table" in c.statusMessage:
            pytest.skip("not drawable: no Highlight interaction on a large table")
        assert series, c.statusMessage
        return sum(float(p["value"]) for p in series)
    if route == "tooltip":
        content = sweep.settle(app, c, lambda x: x.tooltipPageContent(source, label))
        assert content["ok"], content
        return _number(_card(content, "total"))
    assert [t["id"] for t in c.drillThroughTargets(source, label)] == [detail], c.statusMessage
    assert c.drillThrough(source, label, detail), c.statusMessage
    return _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"])


GROUP1 = [(kind, route, variant, size) for kind in KINDS for route in ROUTES
          for variant in ("full", "blank") for size in SIZES]


@pytest.mark.parametrize("kind,route,variant,size", GROUP1, ids=["g1-" + "-".join(case) for case in GROUP1])
def test_a_point_filters_to_its_rows(built, kind, route, variant, size):
    if route == "tooltip" and kind in NO_TOOLTIP:  # UX24.A2: not offered, so the choice is refused in words
        return _report_page_tooltip_is_refused(built(variant), kind, variant, size)
    want = _expected(variant, kind)
    assert want == WANT[kind]
    both = built(variant)
    app, c = both[0], both[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, TYPES[kind], WELLS[kind], title="v")
    detail = _ready_route(app, c, route, "v", "City")
    if kind in ("axis2", "axis3"):
        _act(c, "v", "drillExpandAll")
    if kind == "axis3":
        _act(c, "v", "drillExpandAll")
    if kind == "nextlevel":
        _act(c, "v", "drillToNextLevel")
    prefix = {"axis2": ["R0"], "axis3": ["R0", "S0"]}.get(kind, [])
    label = _find(_labels(app, c, kind), prefix, variant, "C0")
    assert _read_route(app, c, route, "v", label, detail) == want


def _report_page_tooltip_is_refused(both, kind, variant, size):
    app, c = both[0], both[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, TYPES[kind], WELLS[kind], title="v")
    _tip_page(c)
    label = _find(_labels(app, c, kind), [], variant, "C0")
    visual = next(v for v in c._active_page()["visuals"] if v.get("title") == "v")
    saved = dict(visual)
    default = sweep.settle(app, c, lambda x: x.defaultTooltipContent("v", label))
    c.selectVisual("v")
    c._set_status("")
    c.set_visual_property("tooltip_type", "Report page")
    assert c.statusMessage == "This visual has no tooltip setting yet."
    c.selectVisual("")
    assert next(v for v in c._active_page()["visuals"] if v.get("title") == "v") == saved
    assert sweep.settle(app, c, lambda x: x.defaultTooltipContent("v", label)) == default


GROUP2 = [(route, size) for route in ROUTES for size in SIZES]


@pytest.mark.parametrize("route,size", GROUP2, ids=["g2-" + "-".join(case) for case in GROUP2])
def test_a_date_and_time_point_filters_to_its_rows(built, route, size):  # OI-524
    both = built("full")
    app, c = both[0], both[1 + SIZES.index(size)]
    want = sum(1 for r in _rows("full") if r[0] == "R0" and r[3].endswith("08:00:00"))
    assert want == 60
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "T"), ("Y-axis", "Amount")], title="v")
    detail = _ready_route(app, c, route, "v", "T")
    _act(c, "v", "drillExpandAll")
    names = _labels(app, c, "axis2")
    label = next((n for n in names if n.startswith("R0 ") and "08:00" in n), None)
    assert label, names
    assert _read_route(app, c, route, "v", label, detail) == want


GROUP3 = [(route, size) for route in ("click", "tooltip", "drill") for size in SIZES]


@pytest.mark.parametrize("route,size", GROUP3, ids=["g3-" + "-".join(case) for case in GROUP3])
def test_crossed_picks_are_refused_and_nothing_moves(built, route, size):  # OI-521, DECIDED-KEEP
    both = built("full")
    app, c = both[0], both[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "column", WELLS["axis2"], title="v")
    sweep.add(c, "column", [("X-axis", "Grp"), ("Y-axis", "Amount")], title="g")
    detail = ""
    if route == "tooltip":
        _ready_route(app, c, "tooltip", "g", "Grp")
    elif route == "drill":
        detail = _detail_page(c, "Grp", True)
    _act(c, "v", "drillExpandAll")
    assert {"R0 C0", "R1 C1"} <= set(_labels(app, c, "axis2"))
    c.toggle_cross_filter("v", "R0 C0")
    page = c._active_page_id
    if route == "click":
        c.toggle_cross_filter("v", "R1 C1")
        assert REFUSAL in c.statusMessage, c.statusMessage
        assert c._cross_filters == {"v": ["R0 C0"]}
    else:  # the click refuses it, so the state is set directly to reach the refusal of this route
        c._cross_filters["v"] = ["R0 C0", "R1 C1"]
        if route == "tooltip":
            content = sweep.settle(app, c, lambda x: x.tooltipPageContent("g", "G0"))
            assert not content["ok"] and REFUSAL in content["message"], content
        else:
            sweep.settle(app, c, lambda x: x.visualSeries("g"))
            assert not c.drillThrough("g", "G0", detail)
            assert REFUSAL in c.statusMessage, c.statusMessage
        assert c._cross_filters == {"v": ["R0 C0", "R1 C1"]}
    assert c._active_page_id == page


def test_crossed_picks_stay_refused_with_a_slicer_and_above_ten_thousand_combinations(tmp_path_factory):
    rows = [[("North", "South")[i % 2], f"C{i // 2}", "1", "1"] for i in range(12000)]
    both = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], rows)
    app, c = both[0], both[2]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")], title="v")
    sweep.add(c, "slicer", [("Fields", "City")], title="pick")
    c.toggle_cross_filter("pick", "C0")
    c.toggle_cross_filter("pick", "C1")
    _act(c, "v", "drillExpandAll")
    sweep.settle(app, c, lambda x: x.visualSeries("v"))
    c.toggle_cross_filter("v", "North C0")
    c.toggle_cross_filter("v", "South C1")
    assert REFUSAL in c.statusMessage, c.statusMessage
    assert c._cross_filters.get("v") == ["North C0"]
    # OI-529: the pick's requery runs on a worker; the test ends after it, else its budget watcher is still running
    sweep.settle(app, c, lambda x: x.visualSeries("v"))


@pytest.mark.parametrize("size", SIZES)
def test_a_point_no_page_takes_says_why(built, size):  # OI-523
    both = built("full")
    app, c = both[0], both[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "scatter", WELLS["scatter"], title="v")
    _labels(app, c, "scatter")
    c._set_status("")
    assert c.drillThroughTargets("v", "C0") == []
    assert c.statusMessage == ""  # no page of the report has a drill-through field: silent
    _detail_page(c, "Shop", True)
    _labels(app, c, "scatter")
    c._set_status("")
    assert c.drillThroughTargets("v", "C0") == []
    assert c.statusMessage == "No drill-through page takes City."
