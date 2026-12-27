"""UX22.A1 OI-476: a (Blank) or hidden pick keeps its rows in every carried filter. Expected values: plain Python on the rows."""
from __future__ import annotations

import sys

import pytest

from test_ux19_a3_large import pair, sweep
from test_ux8_tooltip_pages import _card

BLANK = "(Blank)"
HIDDEN = "hidden k"
VARIANTS = {  # the K cell of k = (i // 3) % 10: k 0-4, k 5-7, k 8-9
    "text_empty": ("A", "", "B"),
    "text_literal": ("A", "", BLANK),
    "date_empty": ("2026-01-05", "", "2026-02-03"),
}
SIZES = ("memory", "large")
CASES = [
    (variant, "g1", kind, route, size)
    for variant in VARIANTS for kind in ("slicer", "click", "hidden")
    for route in ("tooltip", "drill_on", "drill_off", "card") for size in SIZES
] + [
    (variant, "g2", chart, route, size)
    for variant in VARIANTS for chart in ("column", "stacked")
    for route in ("tooltip", "drill_on", "drill_off") for size in SIZES
]


def _rows(variant):
    low, middle, high = VARIANTS[variant]
    cells = [low] * 5 + [middle] * 3 + [high] * 2
    return [[f"R{i % 3}", cells[(i // 3) % 10], "1", "1"] for i in range(900)]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    cache = {}

    def get(variant):
        if variant not in cache:
            cache[variant] = pair(tmp_path_factory, ["Region", "K", "Amount", "Qty"], _rows(variant))
        return cache[variant]

    return get


def _expected(variant, group, route):
    rows = _rows(variant)
    literal = any(r[1] == BLANK for r in rows)  # a literal wins (the app's rule)
    picked = [r for r in rows if r[1] == (BLANK if literal else "")]
    if group == "g2":
        return len(picked)
    if route == "card":
        return len(picked)
    if route == "drill_off":  # Keep all filters OFF drops the pick
        return sum(1 for r in rows if r[0] == "R0")
    return sum(1 for r in picked if r[0] == "R0")


def _tip_page(c):
    c.add_page()
    c.rename_page(c._active_page_id, "Tip")
    sweep.add(c, "card", [("Fields", "Amount")], title="total")
    c.setPageTooltip(True)
    c.setActivePage(0)


def _detail_page(c, field, keep_all):
    c.add_page()
    detail = c._active_page_id
    sweep.add(c, "card", [("Fields", "Amount")], title="total")
    c.setActivePage(0)
    c.setActivePage([p["id"] for p in c._project["report"]["pages"]].index(detail))
    assert c.addDrillThroughField(field), c.statusMessage
    c.setDrillThroughKeepAll(keep_all)
    c.setActivePage(0)
    return detail


def _blank_name(names):
    """The label the app lists for the blank member: (Blank), (null) or the empty text."""
    return next((n for n in (BLANK, "(null)", "") if n in names), None)


def _number(text):
    if str(text) == "—":
        return 0.0
    return float(str(text).replace(",", ""))


@pytest.mark.parametrize("variant,group,kind,route,size", CASES, ids=["-".join(case) for case in CASES])
def test_a_pick_keeps_its_rows(built, variant, group, kind, route, size):
    both = built(variant)
    app = both[0]
    c = both[1 + SIZES.index(size)]
    sweep.reset(c)
    if group == "g1":
        source, label, field = "r", "R0", "Region"
        sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    else:
        source, label, field = "s", BLANK, "K"
        wells = [("X-axis", "K"), ("Y-axis", "Amount")]
        if kind == "stacked":
            wells.append(("Y-axis", "Qty"))
        sweep.add(c, "column" if kind == "column" else "stackedColumn", wells, title="s")
    if route == "tooltip":
        _tip_page(c)
        c.selectVisual(source)
        c.set_visual_property("tooltip_type", "Report page")
        c.selectVisual(source)
        c.set_visual_property("tooltip_page", "Tip")
        c.selectVisual("")
    elif route != "card":
        detail = _detail_page(c, field, route == "drill_on")
    else:
        sweep.add(c, "card", [("Fields", "Amount")], title="total")

    if group == "g1":
        if kind == "click":
            sweep.add(c, "column", [("X-axis", "K"), ("Y-axis", "Amount")], title="s")
        elif kind == "slicer":
            sweep.add(c, "slicer", [("Fields", "K")], title="s")
        else:
            source_page = c._active_page_id
            c.add_page()
            sweep.add(c, "slicer", [("Fields", "K")], title=HIDDEN)
            assert c.setSlicerSync(HIDDEN, source_page, True), c.statusMessage
        picker = HIDDEN if kind == "hidden" else "s"
        if kind == "click":
            names = [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries(picker))]
        else:
            names = [i["label"] for i in sweep.settle(app, c, lambda x: x.slicerItems(picker, ""))]
        pick = _blank_name(names)
        if pick is None:
            pytest.skip(f"not drawable: no blank member in {names}")
        c.toggle_cross_filter(picker, pick)
        assert c._cross_filters.get(picker) == [pick], c.statusMessage
        c.setActivePage(0)
    else:
        names = [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]
        label = _blank_name(names)
        if label is None:
            pytest.skip(f"not drawable: no (Blank) bar in {names}")

    want = _expected(variant, group, route)
    if route == "tooltip":
        content = sweep.settle(app, c, lambda x: x.tooltipPageContent(source, label))
        assert content["ok"], content
        assert _number(_card(content, "total")) == want
    elif route == "card":
        assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == want
    else:
        sweep.settle(app, c, lambda x: x.visualSeries(source))
        assert c.drillThrough(source, label, detail), c.statusMessage
        assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == want
        shown = c.statusMessage + " " + " ".join(f["displayValue"] for f in c.activeDrillThroughFilters)
        assert "__npa_pqv1__" not in shown, shown  # the pane and the status keep the word, not an encoded null
        if group == "g2":
            assert c.statusMessage.endswith(f"K is {BLANK}"), c.statusMessage
            assert [f["displayValue"] for f in c.activeDrillThroughFilters] == [f"is {BLANK}"]


# the status and the Filters pane name the year or month the user clicked, not every day of it
DAYS = ("2025-01-05", "2025-01-06", "2025-02-03", "2026-03-04")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("level", [0, 2], ids=["year", "month"])
def test_a_drill_from_a_year_or_month_names_what_was_clicked(tmp_path_factory, level, size):
    rows = [[f"R{i % 3}", DAYS[i % 4], "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "K", "Amount", "Qty"], rows, [("K", "date")])
    app, c = both[0], both[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "K"), ("Y-axis", "Amount")], title="s")
    detail = _detail_page(c, "K", True)
    for _ in range(level):
        c.selectVisual("s")
        c.drillExpandAll()
        c.selectVisual("")
    labels = [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]
    label = labels[0]  # the first year, or (two levels down) the first month
    assert c.drillThrough("s", label, detail), c.statusMessage
    want = sum(1 for r in rows if r[1].startswith("2025" if level == 0 else "2025-01"))
    assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == want, labels
    assert c.statusMessage.endswith(f"K is {label}"), c.statusMessage
    assert [f["displayValue"] for f in c.activeDrillThroughFilters] == [f"is {label}"]


# OI-476: a text hierarchy names the value the filter holds, not the joined axis label
@pytest.mark.parametrize("size", SIZES)
def test_a_drill_from_a_two_field_bar_names_the_city(tmp_path_factory, size):
    rows = [[("North", "South")[i % 2], ("Ajman", "Dubai")[(i // 2) % 2], "1", "1"] for i in range(120)]
    both = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], rows)
    app, c = both[0], both[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")], title="s")
    detail = _detail_page(c, "City", True)
    c.selectVisual("s")
    c.drillExpandAll()
    c.selectVisual("")
    labels = [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]
    assert "North Ajman" in labels, labels
    assert c.drillThrough("s", "North Ajman", detail), c.statusMessage
    assert c.statusMessage.endswith("City is Ajman"), c.statusMessage
    assert [f["displayValue"] for f in c.activeDrillThroughFilters] == ["is Ajman"]


# OI-480: a bar of an expanded field hierarchy filters by every one of its fields. Expected: plain Python on the rows.
AXIS = ("Region", "City", "Shop")
TUPLES = (("North", "Ajman", "S1"), ("South", "Ajman", "S1"), ("North", "South Ajman", "S2"), ("South", "Dubai", "S2"),
          ("North", "Ajman", "S2"), ("North", "", "S1"), ("South", "", "S2"))


def _axis_rows():
    return [[*TUPLES[i % 7], f"G{i % 2}", "1", "1"] for i in range(900)]


@pytest.fixture(scope="module")
def axis_built(tmp_path_factory):
    return pair(tmp_path_factory, [*AXIS, "Grp", "Amount", "Qty"], _axis_rows())


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("route", ["tooltip", "drill_on", "drill_off"])
@pytest.mark.parametrize("source", ["bar", "carried"])  # the hovered / drilled bar, or a clicked bar of another chart
@pytest.mark.parametrize("point", [("North",), ("North", "Ajman"), ("North", "South Ajman"), ("North", ""),
                                   ("North", "Ajman", "S1")], ids=["one", "two", "space", "blank", "three"])
def test_a_bar_of_a_field_hierarchy_keeps_only_its_rows(axis_built, point, source, route, size):
    app, c = axis_built[0], axis_built[1 + SIZES.index(size)]
    sweep.reset(c)
    depth = len(point)
    sweep.add(c, "column", [*(("X-axis", f) for f in AXIS[:max(depth, 1)]), ("Y-axis", "Amount")], title="s")
    if source == "carried":
        sweep.add(c, "column", [("X-axis", "Grp"), ("Y-axis", "Amount")], title="g")
    hovered, field = ("s", AXIS[depth - 1]) if source == "bar" else ("g", "Grp")
    if route == "tooltip":
        _tip_page(c)
        c.selectVisual(hovered)
        c.set_visual_property("tooltip_type", "Report page")
        c.selectVisual(hovered)
        c.set_visual_property("tooltip_page", "Tip")
        c.selectVisual("")
    else:
        detail = _detail_page(c, field, route == "drill_on")
    for _ in range(depth - 1):
        c.selectVisual("s")
        c.drillExpandAll()
        c.selectVisual("")
    labels = [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]
    label = " ".join(point)
    assert label in labels, labels
    mine = [r for r in _axis_rows() if tuple(r[:depth]) == point]
    if source == "carried":
        c.toggle_cross_filter("s", label)
        assert c._cross_filters.get("s") == [label], c.statusMessage
        label = "G0"
        mine = [r for r in (_axis_rows() if route == "drill_off" else mine) if r[3] == "G0"]
    if route == "tooltip":
        content = sweep.settle(app, c, lambda x: x.tooltipPageContent(hovered, label))
        assert content["ok"], content
        assert _number(_card(content, "total")) == len(mine)
    else:
        sweep.settle(app, c, lambda x: x.visualSeries(hovered))
        assert c.drillThrough(hovered, label, detail), c.statusMessage
        assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == len(mine)


@pytest.mark.parametrize("size", SIZES)
def test_a_drilled_down_bar_keeps_the_member_drilled_into(axis_built, size):
    app, c = axis_built[0], axis_built[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")], title="s")
    detail = _detail_page(c, "City", False)
    c.selectVisual("s")
    c.setDrillMode(True)
    c.selectVisual("")
    c.toggle_cross_filter("s", "North")  # drill down into North
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    assert c.drillThrough("s", "Ajman", detail), c.statusMessage
    want = sum(1 for r in _axis_rows() if r[:2] == ["North", "Ajman"])
    assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == want


# an axis with more value pairs than one large-table query returns (10,000): a slicer narrows the chart, the drill still works
def test_a_drill_on_a_very_wide_hierarchy(tmp_path_factory):
    rows = [[("North", "South")[i % 2], f"C{i // 2}", "1", "1"] for i in range(12000)]
    both = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], rows)
    app, c = both[0], both[2]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")], title="s")
    detail = _detail_page(c, "City", False)
    sweep.add(c, "slicer", [("Fields", "Region")], title="pick")
    c.toggle_cross_filter("pick", "North")
    c.selectVisual("s")
    c.drillExpandAll()
    c.selectVisual("")
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    assert c.drillThrough("s", "North C5", detail), c.statusMessage
    want = sum(1 for r in rows if r[:2] == ["North", "C5"])
    assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == want


# OI-476 M1: a day beside a text field is named by its own value, not by the joined label
@pytest.mark.parametrize("size", SIZES)
def test_a_drill_from_a_text_and_date_bar_names_the_day(tmp_path_factory, size):
    rows = [[("North", "South")[i % 2], DAYS[(i // 2) % 4], "1", "1"] for i in range(400)]
    both = pair(tmp_path_factory, ["Region", "K", "Amount", "Qty"], rows, [("K", "date")])
    app, c = both[0], both[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "K"), ("Y-axis", "Amount")], title="s")
    detail = _detail_page(c, "K", True)
    c.selectVisual("s")
    c.drillExpandAll()
    c.selectVisual("")
    labels = [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]
    label = next((x for x in labels if x.startswith("North ")), None)
    assert label, labels
    assert c.drillThrough("s", label, detail), c.statusMessage
    day = label.removeprefix("North ")
    sweep.settle(app, c, lambda x: x.visualCardData("total"))
    assert c.statusMessage.endswith(f"K is {day}"), c.statusMessage
    assert [f["displayValue"] for f in c.activeDrillThroughFilters] == [f"is {day}"]


# OI-476 M2: a blank level reads (Blank), never an empty list or an internal null token
@pytest.mark.parametrize("size", SIZES)
def test_a_drill_from_a_blank_level_reads_blank(axis_built, size):
    app, c = axis_built[0], axis_built[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")], title="s")
    detail = _detail_page(c, "City", False)
    c.selectVisual("s")
    c.drillExpandAll()
    c.selectVisual("")
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    assert c.drillThrough("s", "North ", detail), c.statusMessage
    assert c.statusMessage.endswith(f"City is {BLANK}"), c.statusMessage
    assert [f["displayValue"] for f in c.activeDrillThroughFilters] == [f"is {BLANK}"]
    assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == sum(
        1 for r in _axis_rows() if r[:2] == ["North", ""])


# OI-480 M3: picks that one filter per field cannot say are refused in words; exact cross products still answer
CROSSED = (("North", "Ajman"), ("North", "Dubai"), ("South", "Ajman"), ("South", "Dubai"),
           ("North", "South Ajman"), ("North South", "Ajman"))
REFUSAL = "These picked points cannot be filtered together"


@pytest.fixture(scope="module")
def crossed_built(tmp_path_factory):
    rows = [[*CROSSED[i % 6], f"G{i % 2}", "1", "1"] for i in range(600)]
    return pair(tmp_path_factory, ["Region", "City", "Grp", "Amount", "Qty"], rows)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("route", ["tooltip", "drill"])
@pytest.mark.parametrize("picks,want", [
    (("North Ajman", "South Dubai"), None),
    (("North South Ajman",), None),  # two tuples share this label
    (("North Ajman", "North Dubai"), 100),
], ids=["crossed", "collided", "product"])
def test_picks_that_cross_are_refused(crossed_built, picks, want, route, size):
    app, c = crossed_built[0], crossed_built[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "City"), ("Y-axis", "Amount")], title="s")
    sweep.add(c, "column", [("X-axis", "Grp"), ("Y-axis", "Amount")], title="g")
    if route == "tooltip":
        _tip_page(c)
        c.selectVisual("g")
        c.set_visual_property("tooltip_type", "Report page")
        c.selectVisual("g")
        c.set_visual_property("tooltip_page", "Tip")
        c.selectVisual("")
    else:
        detail = _detail_page(c, "Grp", True)
    c.selectVisual("s")
    c.drillExpandAll()
    c.selectVisual("")
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    for pick in picks:
        c.toggle_cross_filter("s", pick)
    if want is None:  # OI-520: the click refuses it too; set the state directly to reach the refusal of this route
        assert REFUSAL in c.statusMessage, c.statusMessage
        assert c._cross_filters.get("s", []) == list(picks[:-1])
        c._cross_filters["s"] = list(picks)
    assert c._cross_filters.get("s") == list(picks), c.statusMessage
    if route == "tooltip":
        content = sweep.settle(app, c, lambda x: x.tooltipPageContent("g", "G0"))
        if want is None:
            assert not content["ok"] and REFUSAL in content["message"], content
        else:
            assert content["ok"] and _number(_card(content, "total")) == want, content
    else:
        sweep.settle(app, c, lambda x: x.visualSeries("g"))
        done = c.drillThrough("g", "G0", detail)
        if want is None:
            assert not done and REFUSAL in c.statusMessage, c.statusMessage
        else:
            assert done, c.statusMessage
            assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == want


# UX22.B7 OI-520: a clicked bar filters the rest of the page by every one of its axis fields
B7 = (("North", "Ajman", "S1"), ("North", "Dubai", "S1"), ("South", "Ajman", "S1"), ("South", "Dubai", "S1"),
      ("North", "", "S2"), ("South", "", "S2"), ("North", "Ajman", "S2"), ("North", "Ajman", ""))
B7_AXES = {1: ("City",), 2: ("Region", "City"), 3: ("Region", "City", "Shop")}
# (axis fields, blank part, kind) -> the tuples clicked, in click order
B7_PICKS = {
    (1, False, "single"): [("Ajman",)], (1, False, "multi"): [("Ajman",), ("Dubai",)],
    (1, True, "single"): [("",)], (1, True, "multi"): [("",), ("Dubai",)],
    (2, False, "single"): [("North", "Ajman")], (2, False, "multi"): [("North", "Ajman"), ("North", "Dubai")],
    (2, False, "crossed"): [("North", "Ajman"), ("South", "Dubai")],
    (2, True, "single"): [("North", "")], (2, True, "multi"): [("North", ""), ("North", "Ajman")],
    (2, True, "crossed"): [("North", ""), ("South", "Dubai")],
    (3, False, "single"): [("North", "Ajman", "S1")],
    (3, False, "multi"): [("North", "Ajman", "S1"), ("North", "Dubai", "S1")],
    (3, False, "crossed"): [("North", "Ajman", "S1"), ("South", "Dubai", "S1")],
    (3, True, "single"): [("North", "Ajman", "")], (3, True, "multi"): [("North", "Ajman", ""), ("North", "Ajman", "S2")],
    (3, True, "crossed"): [("North", "Ajman", ""), ("South", "Dubai", "S1")],
}


def _b7_rows():
    return [[*B7[i % 8], f"G{(i // 8) % 2}", str(1 + i % 5), "1"] for i in range(960)]


def _b7_sum(rows):
    return sum(int(r[4]) for r in rows)


def _b7_match(row, picks):
    at = {1: (1,), 2: (0, 1), 3: (0, 1, 2)}[len(picks[0])]
    return tuple(row[i] for i in at) in picks


@pytest.fixture(scope="module")
def b7_built(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "City", "Shop", "Grp", "Amount", "Qty"], _b7_rows())


def _b7_source(c, depth, chart="column", title="s"):
    axis = "Legend" if chart == "pie" else "X-axis"
    sweep.add(c, chart, [*((axis, f) for f in B7_AXES[depth]), ("Y-axis", "Amount")], title=title)
    for _ in range(depth - 1):
        c.selectVisual(title)
        c.drillExpandAll()
        c.selectVisual("")


def _b7_targets(c):
    sweep.add(c, "card", [("Fields", "Amount")], title="total")
    sweep.add(c, "table", [("Fields", "Grp"), ("Fields", "Amount")], title="tab")
    sweep.add(c, "column", [("X-axis", "Grp"), ("Y-axis", "Amount")], title="g")


def _b7_read(app, c):
    card = _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"])
    table = sweep.settle(app, c, lambda x: x.visualTableData("tab"))
    series = sweep.settle(app, c, lambda x: x.visualSeries("g"))
    at = table["columns"].index("Amount")
    tabled = sum(_number(row[at] if isinstance(row, list) else row["values"][at]) for row in table["rows"])
    return card, tabled, sum(p["value"] for p in series)


def _b7_labels(app, c, title="s"):
    return [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries(title))]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("slicer", [False, True], ids=["plain", "slicer"])
@pytest.mark.parametrize("case", list(B7_PICKS), ids=[f"{d}f-{'blank' if b else 'full'}-{k}" for d, b, k in B7_PICKS])
def test_a_clicked_bar_filters_the_page_by_every_axis_field(b7_built, case, slicer, size):
    app, c = b7_built[0], b7_built[1 + SIZES.index(size)]
    sweep.reset(c)
    depth, _blank, kind = case
    picks = B7_PICKS[case]
    _b7_source(c, depth)
    _b7_targets(c)
    rows = _b7_rows()
    if slicer:
        sweep.add(c, "slicer", [("Fields", "Grp")], title="sl")
        c.toggle_cross_filter("sl", "G0")
        rows = [r for r in rows if r[3] == "G0"]
    before = _b7_read(app, c)
    own = sweep.settle(app, c, lambda x: x.visualSeries("s"))
    labels = [p["label"] for p in own]
    clicked = [" ".join(p) for p in picks]
    if depth == 1:
        clicked = [x if x in labels else BLANK for x in clicked]
    assert set(clicked) <= set(labels), labels
    for label in clicked:
        c.toggle_cross_filter("s", label)
    applied = picks[:1] if kind == "crossed" else picks
    if kind == "crossed":
        assert REFUSAL in c.statusMessage, c.statusMessage
    assert c._cross_filters.get("s") == clicked[:len(applied)], c.statusMessage
    want = _b7_sum(r for r in rows if _b7_match(r, applied))
    assert _b7_read(app, c) == (want, want, want)
    assert sweep.settle(app, c, lambda x: x.visualSeries("s")) == own  # the clicked chart keeps every bar
    for label in clicked[:len(applied)]:
        c.toggle_cross_filter("s", label)
    assert "s" not in c._cross_filters
    assert _b7_read(app, c) == before


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("chart", ["column", "bar", "line", "pie"])
def test_every_chart_type_filters_by_its_axis_fields(b7_built, chart, size):
    app, c = b7_built[0], b7_built[1 + SIZES.index(size)]
    sweep.reset(c)
    _b7_source(c, 2, chart)
    _b7_targets(c)
    labels = _b7_labels(app, c)
    label = next((x for x in labels if x == "North Ajman"), labels[0])
    c.toggle_cross_filter("s", label)
    at = 1 if chart == "pie" else None  # a pie takes one Legend field (City)
    rows = [r for r in _b7_rows() if (r[at] == label if at else f"{r[0]} {r[1]}" == label)]
    want = _b7_sum(rows)
    assert _b7_read(app, c) == (want, want, want), labels


@pytest.mark.parametrize("size", SIZES)
def test_two_picked_hierarchy_charts_filter_together(b7_built, size):
    app, c = b7_built[0], b7_built[1 + SIZES.index(size)]
    sweep.reset(c)
    _b7_source(c, 2)
    sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "Shop"), ("Y-axis", "Amount")], title="t")
    c.selectVisual("t")
    c.drillExpandAll()
    c.selectVisual("")
    _b7_targets(c)
    _b7_labels(app, c), _b7_labels(app, c, "t")
    c.toggle_cross_filter("s", "North Ajman")
    _b7_labels(app, c, "t")
    c.toggle_cross_filter("t", "North S2")
    want = _b7_sum(r for r in _b7_rows() if r[:3] == ["North", "Ajman", "S2"])
    assert _b7_read(app, c) == (want, want, want), c.statusMessage


@pytest.mark.parametrize("size", SIZES)
def test_a_selection_that_becomes_crossed_is_cleared_in_words(b7_built, size):
    app, c = b7_built[0], b7_built[1 + SIZES.index(size)]
    sweep.reset(c)
    _b7_source(c, 2)
    _b7_targets(c)
    before = _b7_read(app, c)
    _b7_labels(app, c)
    c.toggle_cross_filter("s", "North Ajman")
    c._cross_filters["s"] = ["North Ajman", "South Dubai"]  # as new data would leave it
    c._refresh_report_async()
    assert "s" not in c._cross_filters and REFUSAL in c.statusMessage, c.statusMessage
    c._report_filter_context_cache.clear()
    assert _b7_read(app, c) == before


def test_the_highlight_of_a_clicked_bar_uses_both_fields(b7_built):
    app, c = b7_built[0], b7_built[1]
    sweep.reset(c)
    _b7_source(c, 2)
    sweep.add(c, "card", [("Fields", "Amount")], title="g")
    c.selectVisual("s")
    c.set_visual_interaction("s", "g", "highlight")
    c.selectVisual("")
    _b7_labels(app, c)
    c.toggle_cross_filter("s", "North Ajman")
    data = sweep.settle(app, c, lambda x: x.visualCardData("g"))
    assert _number(data["highlight_value"]) == _b7_sum(r for r in _b7_rows() if r[:2] == ["North", "Ajman"]), data


UNREAD = "could not be read from the large table"


def _refuse_pick_rows(monkeypatch, c):
    """Both axis-row queries of a clicked hierarchy bar are refused, as a time-out would be; all other queries run."""
    real = c._store_all_grains
    route = c._dax_route()

    def refuse(*args, **kwargs):
        if sys._getframe(1).f_code.co_name == "_pick_level_values":
            return route.RouteRefusal("The calculation took too long.", "test", route.CODE_BUSY)
        return real(*args, **kwargs)

    c._pick_rows_cache.clear()
    monkeypatch.setattr(c, "_store_all_grains", refuse)


@pytest.mark.parametrize("path", ["click", "refresh", "drill", "tooltip"])
def test_a_hierarchy_bar_whose_rows_cannot_be_read_is_refused_in_words(b7_built, monkeypatch, path):
    app, c = b7_built[0], b7_built[2]
    sweep.reset(c)
    c._pick_rows_cache.clear()  # OI-529: the refusal an earlier case injected is kept for the same data and filters
    _b7_source(c, 2)
    _b7_targets(c)
    if path == "drill":
        detail = _detail_page(c, "City", True)
    if path == "tooltip":
        _tip_page(c)
        c.selectVisual("s")
        c.set_visual_property("tooltip_type", "Report page")
        c.selectVisual("s")
        c.set_visual_property("tooltip_page", "Tip")
        c.selectVisual("")
    before = _b7_read(app, c)
    _b7_labels(app, c)
    if path == "refresh":
        c.toggle_cross_filter("s", "North Ajman")
        want = _b7_sum(r for r in _b7_rows() if r[:2] == ["North", "Ajman"])
        assert _b7_read(app, c) == (want, want, want), c.statusMessage
    _refuse_pick_rows(monkeypatch, c)
    if path == "click":
        c.toggle_cross_filter("s", "North Ajman")
        assert UNREAD in c.statusMessage, c.statusMessage
        assert "s" not in c._cross_filters
        assert _b7_read(app, c) == before
    elif path == "refresh":
        c._report_filter_context_cache.clear()
        c._refresh_report_async()
        card = sweep.settle(app, c, lambda x: x.visualCardData("total"))
        assert UNREAD in str(card), (card, c.statusMessage)
        c.toggle_cross_filter("s", "North Ajman")  # clearing is always possible
        monkeypatch.undo()
        assert _b7_read(app, c) == before
    elif path == "drill":
        page = c._active_page_id
        assert not c.drillThrough("s", "North Ajman", detail)
        assert UNREAD in c.statusMessage and c._active_page_id == page, c.statusMessage
    else:
        content = sweep.settle(app, c, lambda x: x.tooltipPageContent("s", "North Ajman"))
        assert not content["ok"] and UNREAD in content["message"], content


@pytest.mark.parametrize("size", SIZES)
def test_a_matrix_row_header_with_two_row_fields(b7_built, size):
    app, c = b7_built[0], b7_built[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "matrix", [("Rows", "Region"), ("Rows", "City"), ("Values", "Amount")], title="s")
    sweep.add(c, "card", [("Fields", "Amount")], title="total")
    shown = sweep.settle(app, c, lambda x: x.visualMatrixData("s"))
    before = _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"])
    label = str(shown["rows"][0]["category"])
    c.toggle_cross_filter("s", label)
    got = _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"])
    assert "s" in c._cross_filters, c.statusMessage
    assert got == _b7_sum(r for r in _b7_rows() if r[0] == label) != before, (label, shown["columns"])


def test_a_boolean_level_filters_a_large_table(tmp_path_factory):
    rows = [[("North", "South")[i % 2], ("TRUE", "FALSE")[(i // 2) % 2], "1", "1"] for i in range(400)]
    both = pair(tmp_path_factory, ["Region", "Flag", "Amount", "Qty"], rows, [("Flag", "boolean")])
    for app_c in both[1:3]:
        app, c = both[0], app_c
        sweep.reset(c)
        sweep.add(c, "column", [("X-axis", "Region"), ("X-axis", "Flag"), ("Y-axis", "Amount")], title="s")
        c.selectVisual("s")
        c.drillExpandAll()
        c.selectVisual("")
        sweep.add(c, "card", [("Fields", "Amount")], title="total")
        label = next(x for x in _b7_labels(app, c) if x.casefold() == "north true")
        c.toggle_cross_filter("s", label)
        assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == 100, c.statusMessage
