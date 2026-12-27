"""UX24.A2: chart options by chart type, in memory and on a large table. Expected values are plain Python on the rows below."""
from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from test_ux19_a3_large import pair, sweep

HEADERS = ["Region", "City", "Amount", "Qty"]
AMOUNT = (3, 1, 5, 2, 4)  # of C0 to C4
ROWS = [[f"R{i % 3}", f"C{(i // 3) % 5}", str(AMOUNT[(i // 3) % 5]), "1"] for i in range(900)]
SIZES = ("memory", "large")
TYPES = ("bar", "column", "stackedBar", "stackedColumn", "bar100", "column100", "line", "area", "stackedArea", "area100",
         "ribbon", "waterfall", "funnel", "treemap", "pie", "donut", "lineStackedColumn", "lineClusteredColumn")
SORTABLE = ("column", "bar", "line", "area", "pie", "donut", "stackedColumn", "stackedBar", "bar100", "column100")
# the default order tools/chart_sweep.py sorted_ok expects on a text axis; the other non-sortable types have no measured order
DEFAULT_BY_VALUE = ("funnel", "treemap")
DEFAULT_BY_NAME = ("stackedArea", "area100")
OPTIONS = {"show_data_labels": True, "show_legend": True, "legend_position": "bottom", "show_x_title": True, "show_y_title": True}


def totals() -> dict[str, float]:
    out: dict[str, float] = {}
    for row in ROWS:
        out[row[1]] = out.get(row[1], 0.0) + float(row[2])
    return out


WANT = totals()
BY_VALUE = sorted(WANT, key=lambda city: -WANT[city])
BY_NAME = sorted(WANT)


def test_the_expected_numbers():
    assert WANT == {"C0": 540, "C1": 180, "C2": 900, "C3": 360, "C4": 720} and sum(WANT.values()) == 2700
    assert BY_VALUE == ["C2", "C4", "C0", "C3", "C1"]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, HEADERS, ROWS)
    assert both[2]._store_tables_loaded()
    return both


def wells(vtype):
    if vtype in ("pie", "donut"):
        return [("Legend", "City"), ("Y-axis", "Amount")]
    if vtype.startswith("line") and vtype != "line":
        return [("X-axis", "City"), ("Column Y-axis", "Amount")]
    if vtype == "scatter":
        return [("Details", "City"), ("X-axis", "Qty"), ("Y-axis", "Amount")]
    if vtype == "table":
        return [("Fields", "City"), ("Fields", "Amount")]
    if vtype == "matrix":
        return [("Rows", "City"), ("Values", "Amount")]
    return [("X-axis", "City"), ("Y-axis", "Amount")]


def start(built, size, vtype):
    app, c = built[0], built[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, vtype, wells(vtype), title="v")
    return app, c


def points(app, c, vtype):
    """[(city, amount)] in the order the visual lists them; the Total step of a waterfall is not a city."""
    if vtype == "scatter":
        data = sweep.settle(app, c, lambda x: x.visualScatterData("v"))
        return [(str(p["label"]), float(p["y"])) for p in data]
    if vtype in ("table", "matrix"):
        data = sweep.settle(app, c, lambda x: x.visualTableData("v") if vtype == "table" else x.visualMatrixData("v"))
        return [(_city(row), _number(row["values"][-1])) for row in data["rows"] if _city(row) in WANT]
    out = []
    for item in sweep.settle(app, c, lambda x: x.visualSeries("v")):
        if str(item.get("label")) in WANT:
            segments = item.get("segments")
            value = sum(float(s["value"]) for s in segments) if segments else float(item["value"])
            out.append((str(item["label"]), value))
    return out


def _city(row):
    return str(row.get("category", row["values"][0]))


def _number(value):
    return float(str(value).replace(",", ""))


# Failing cases that need a function outside UX24.A2's list; the Runner gives each its OPEN row (coder report, a to c).
COMBO_LARGE = "OI-588: large lineStackedColumn without a line is refused (needs _store_rows_spec)"
OPEN_CASES = {
    **{key: COMBO_LARGE for key in ("g1-lineStackedColumn-value-large", "g1-lineStackedColumn-category-large",
                                    "g2-lineStackedColumn-large", "g3-lineStackedColumn-large")},
}


def cases(group, rows):
    out = []
    for row in rows:
        name = "-".join((group, *row))
        marks = [pytest.mark.xfail(strict=True, reason=OPEN_CASES[name])] if name in OPEN_CASES else []
        out.append(pytest.param(*row, id=name, marks=marks))
    return out


# ---- G1 sort -----------------------------------------------------------------------------------------------------
G1 = [(vtype, by, size) for vtype in TYPES for by in ("value", "category") for size in SIZES]


@pytest.mark.parametrize("vtype,by,size", cases("g1", G1))
def test_sort(built, vtype, by, size):
    app, c = start(built, size, vtype)
    before = points(app, c, vtype)
    c.selectVisual("v")
    c.set_visual_sort({"sort_by": by, "sort_order": "desc" if by == "value" else "asc"})
    after = points(app, c, vtype)
    assert dict(after) == WANT, c.statusMessage
    order = [city for city, _ in after]
    if vtype in SORTABLE:
        assert order == (BY_VALUE if by == "value" else BY_NAME)
    else:
        assert order == [city for city, _ in before]
        if vtype in DEFAULT_BY_VALUE:
            assert order == BY_VALUE
        elif vtype in DEFAULT_BY_NAME:
            assert order == BY_NAME


# ---- G2 Top N ----------------------------------------------------------------------------------------------------
G2 = [(vtype, size) for vtype in TYPES + ("scatter", "table", "matrix") for size in SIZES]


@pytest.mark.parametrize("vtype,size", cases("g2", G2))
def test_top_two_cities(built, vtype, size):
    app, c = start(built, size, vtype)
    sweep.add(c, "card", [("Fields", "Amount")], title="total")
    c.selectVisual("v")
    assert c.addVisualTopNFilter("v", c._active_model_table_id(), "City", "top", 2, "Amount"), c.statusMessage
    assert dict(points(app, c, vtype)) == {"C2": 900, "C4": 720}, c.statusMessage
    if vtype.startswith("line") and vtype != "line":  # the line of a combo keeps the same two cities
        c.selectVisual("v")
        c.add_field_to_well("Line Y-axis", "Qty")
        line = sweep.settle(app, c, lambda x: x.visualLineSeries("v"))
        assert {str(p["label"]): float(p["value"]) for p in line} == {"C2": 180, "C4": 180}, line
    if vtype == "table":
        c.selectVisual("v")
        c.set_visual_property("table_totals", True)
        sweep.settle(app, c, lambda x: x.visualTableData("v"))
        shown = sweep.settle(app, c, lambda x: x.visualTableTotals("v"))
        assert 1620.0 in _numbers(shown), shown
    if vtype == "matrix":  # a matrix has its Total as a row, drawn with Row subtotals on
        c.selectVisual("v")
        c.set_visual_property("matrix_row_subtotals", True)
        data = sweep.settle(app, c, lambda x: x.visualMatrixData("v"))
        assert [_number(row["values"][-1]) for row in data["rows"] if _city(row) == "Total"] == [1620.0], data
    assert _number(sweep.settle(app, c, lambda x: x.visualCardData("total"))["value"]) == 2700


def _numbers(value):
    if isinstance(value, dict):
        return [n for item in value.values() for n in _numbers(item)]
    if isinstance(value, (list, tuple)):
        return [n for item in value for n in _numbers(item)]
    try:
        return [_number(value)]
    except ValueError:
        return []


# ---- G3 data labels, legend, axis titles --------------------------------------------------------------------------
G3 = [(vtype, size) for vtype in TYPES for size in SIZES]


def _offered(c):
    keys = set()
    for group in c.activeVisualPropertyGroups:
        keys.add(group.get("toggleKey"))
        keys.update(p["key"] for p in group.get("properties", []))
    return keys


def _saved(c):
    return next(v for v in c._active_page()["visuals"] if v.get("title") == "v")


def _reopen(app, c, size, path):
    """Save, then open the file in the same controller (a second one finds the large store locked)."""
    from PySide6.QtWidgets import QMessageBox

    from analytics_studio import file_import
    from analytics_studio.controller import StudioController

    assert c._save_to(path), c.statusMessage
    warned = []
    limit = 500 if size == "large" else file_import.MAX_DATA_ROWS
    with patch.object(file_import, "MAX_DATA_ROWS", limit), \
            patch.object(QMessageBox, "warning", lambda *args: warned.append(str(args[2]))), \
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(StudioController, "_run_store_summary_dialog", lambda self, candidate: None):
        assert c.open_project_path(path), c.statusMessage
        deadline = time.monotonic() + 100
        while c._large_import_job is not None:
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(0.01)
    assert not warned, warned


# the Format pane offers no axis titles on these (named in the coder report); anything else that is missing fails
NOT_OFFERED = {vtype: {"show_x_title", "show_y_title"} for vtype in TYPES
               if vtype not in ("bar", "column", "line", "area", "lineClusteredColumn")}


@pytest.mark.parametrize("vtype,size", cases("g3", G3))
def test_labels_legend_and_titles_change_no_number(built, tmp_path, vtype, size):
    app, c = start(built, size, vtype)
    before = points(app, c, vtype)
    assert dict(before) == WANT
    c.selectVisual("v")
    offered = _offered(c)
    missing = set()
    wanted = {}
    for key, value in OPTIONS.items():
        c.selectVisual("v")
        if key != "legend_position" and key not in _offered(c):
            missing.add(key)
            continue
        c.set_visual_property(key, value)
        wanted[key] = value
    assert missing == NOT_OFFERED.get(vtype, set()), (missing, offered)
    assert {key: _saved(c).get(key) for key in wanted} == wanted, c.statusMessage
    assert points(app, c, vtype) == before
    _reopen(app, c, size, tmp_path / "options.npa")
    assert c._store_tables_loaded() == (size == "large")
    c.setActivePage(0)
    assert {key: _saved(c).get(key) for key in wanted} == wanted
    assert points(app, c, vtype) == before, c.statusMessage


# ---- G4 colour by rule on a table and a matrix -------------------------------------------------------------------
RULES = ("background", "font", "databars", "icons")
G4 = [(vtype, rule, size) for vtype in ("table", "matrix") for rule in RULES for size in SIZES]


@pytest.mark.parametrize("vtype,rule,size", cases("g4", G4))
def test_colour_by_rule(built, vtype, rule, size):
    app, c = start(built, size, vtype)
    before = points(app, c, vtype)
    assert dict(before) == WANT

    def put(key, value):
        c.selectVisual("v")
        c._set_status("")
        c.set_visual_property(key, value)
        assert not c.statusMessage, (key, value, c.statusMessage)

    base = f"cf_{rule}"
    put(base, True)
    if rule in ("background", "font"):
        put(f"{base}_style", "Rules")
    if rule != "databars":
        put(f"{base}_rule_action", "Add rule")
        put(f"{base}_r0_op", ">=")
        put(f"{base}_r0_value", 700)
        if rule != "icons":
            put(f"{base}_r0_color", "#FF0000")
    read = (lambda x: x.visualTableData("v")) if vtype == "table" else (lambda x: x.visualMatrixData("v"))
    data = sweep.settle(app, c, read)
    cells = {_city(row): (row.get("formats") or [None])[-1] or {} for row in data["rows"] if _city(row) in WANT}
    assert set(cells) == set(WANT), data
    if rule == "databars":
        length = {city: cell["bar_end"] - cell["bar_start"] for city, cell in cells.items()}
        assert length == pytest.approx({city: length["C2"] * WANT[city] / 900 for city in WANT})
        assert max(length, key=length.get) == "C2" and length["C2"] > 0
    elif rule == "icons":
        assert sorted(city for city, cell in cells.items() if cell.get("icon")) == ["C2", "C4"], cells
    else:
        assert sorted(city for city, cell in cells.items() if cell.get(rule) == "#ff0000") == ["C2", "C4"], cells
    assert points(app, c, vtype) == before


# ---- G11 totals of a measure table with a visual Top N (OI-592) --------------------------------------------------
N_ROWS = [(f"c{i % 5}", i % 7 + i % 5) for i in range(3000)]
N_MEASURES = {"Total Amount": ("SUM(sales[Amount])", sum), "Mean Amount": ("AVERAGE(sales[Amount])", lambda v: sum(v) / len(v))}


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    from PySide6.QtWidgets import QMessageBox

    both = pair(tmp_path_factory, ["City", "Amount", "Qty"], [[c, str(a), "1"] for c, a in N_ROWS], convert=[("Amount", "whole_number")])
    assert both[2]._store_tables_loaded()
    with patch.object(QMessageBox, "warning"):
        for controller in both[1:]:
            for name, (formula, _) in N_MEASURES.items():
                assert controller.create_measure(name, formula), controller.statusMessage
    return both


@pytest.mark.parametrize("size", SIZES)
def test_the_total_of_a_measure_table_follows_the_top_n(measured, size):
    from analytics_studio.controller import _visual_measure_binding

    by_city: dict[str, int] = {}
    for city, amount in N_ROWS:
        by_city[city] = by_city.get(city, 0) + amount
    top = sorted(by_city, key=lambda c: (-by_city[c], c))[:2]
    kept = [amount for city, amount in N_ROWS if city in top]
    assert sum(by_city.values()) == 14994 and sum(kept) == 7800
    app, c = measured[0], measured[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "table", [("Fields", "City")], title="v")
    page = c._active_page()
    fields = next(v for v in page["visuals"] if v["title"] == "v")["fields"]["Fields"]
    fields.extend(_visual_measure_binding(name) for name in N_MEASURES)
    c.selectVisual("v")
    c.set_visual_property("table_totals", True)
    assert c.addVisualTopNFilter("v", c._active_model_table_id(), "City", "top", 2, "Amount"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualTableData("v"))
    cells = sweep.settle(app, c, lambda x: x.visualTableTotals("v"))["cells"]
    assert [_number(cell) for cell in cells[1:]] == [fold(kept) for _, fold in N_MEASURES.values()], cells


# ---- G12 Small multiples: each panel has its own Top N (OI-593) --------------------------------------------------
P_ROWS = [(f"R{i % 2}", f"c{i % 5}", i % 5 if i % 2 else (4 - i % 5) * 5) for i in range(3000)]


@pytest.fixture(scope="module")
def panelled(tmp_path_factory):
    both = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], [[r, c, str(a), "1"] for r, c, a in P_ROWS],
                convert=[("Amount", "whole_number")])
    assert both[2]._store_tables_loaded()
    return both


@pytest.mark.parametrize("direction", ["top", "bottom"])
@pytest.mark.parametrize("size", SIZES)
def test_each_small_multiples_panel_has_its_own_top_n(panelled, size, direction):
    want = {}
    for region in ("R0", "R1"):
        sums: dict[str, int] = {}
        for r, city, amount in P_ROWS:
            if r == region:
                sums[city] = sums.get(city, 0) + amount
        sign = -1 if direction == "top" else 1
        want[region] = {c: sums[c] for c in sorted(sums, key=lambda c: (sign * sums[c], c))[:2]}
    if direction == "top":
        assert want == {"R0": {"c0": 6000, "c1": 4500}, "R1": {"c4": 1200, "c3": 900}}
    app, c = panelled[0], panelled[1 + SIZES.index(size)]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "City"), ("Y-axis", "Amount"), ("Small multiples", "Region")], title="v")
    c.selectVisual("v")
    assert c.addVisualTopNFilter("v", c._active_model_table_id(), "City", direction, 2, "Amount"), c.statusMessage
    panels = sweep.settle(app, c, lambda x: x.visualPanels("v"))["panels"]
    got = {p["label"]: {str(s["label"]): float(s["value"]) for s in p["series"]} for p in panels}
    assert got == want, (got, c.statusMessage)


# ---- G13 a Highlight slicer flags only the rows the picks reach (OI-594) -----------------------------------------
H_ROWS = [(f"c{k}", "hi" if k % 2 == 0 and k >= 120 else "lo", i % 7)
          for i in range(3000) for k in [(i + 110) % 200]]  # c110 is read first, so the first 50 hold picked rows


@pytest.fixture(scope="module")
def highlighting(tmp_path_factory):
    both = pair(tmp_path_factory, ["City", "Seg", "Amount", "Qty"], [[c, s, str(a), "1"] for c, s, a in H_ROWS],
                convert=[("Amount", "whole_number")])
    assert both[2]._store_tables_loaded()
    return both


@pytest.mark.parametrize("shape", ["sorted", "unsorted", "matrix"])
@pytest.mark.parametrize("size", SIZES)
def test_a_highlight_slicer_flags_only_the_picked_rows(highlighting, size, shape):
    app, c = highlighting[0], highlighting[1 + SIZES.index(size)]
    sweep.reset(c)
    c._active_page()["visual_interactions"] = []
    sweep.add(c, "slicer", [("Fields", "Seg")], title="s")
    if shape == "matrix":
        sweep.add(c, "matrix", [("Rows", "City"), ("Values", "Amount")], title="v")
    else:
        sweep.add(c, "table", [("Fields", "City"), ("Fields", "Amount")], title="v")
    if shape == "sorted":
        c.toggleVisualTableSort("v", "City")
    c.set_visual_interaction("s", "v", "highlight")
    c.toggle_cross_filter("s", "hi")
    assert c._cross_filters.get("s") == ["hi"], c.statusMessage
    read = (lambda x: x.visualMatrixData("v")) if shape == "matrix" else (lambda x: x.visualTableData("v"))
    picked = {city for city, seg, _ in H_ROWS if seg == "hi"}
    for _ in range(3):  # a large table answers the highlight request after the rows
        data = sweep.settle(app, c, read)
    rows = [row for row in data["rows"] if not row.get("total")]
    assert rows and any(_city(row) in picked for row in rows), data
    assert {_city(row) for row in rows if row["highlighted"]} == {_city(row) for row in rows} & picked, c.statusMessage
