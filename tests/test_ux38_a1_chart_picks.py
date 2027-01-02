"""UX38.A1: charts, gauge, KPI and filled map show the value pick (OI-850, OI-852, OI-853).

Every expected number is counted here in plain Python over the CSV rows. Small and large table."""
import csv
import io
import json
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_ux11_store_relationship as star
from analytics_studio.controller import StudioController
from ux28_b4_large_pair import pair

REFUSED = "is not available on a large table yet."
PICK_NAMES = ["Sum", "Count", "Average", "Min", "Max", "Distinct count"]


def D(text):
    return Decimal(str(text))


def fold(values, pick):
    """The plain-Python count of one group of cells (texts of the CSV)."""
    filled = [v for v in values if v != ""]
    if pick == "Count":
        return len(filled) or None
    numbers = [D(v) for v in filled]
    if pick == "Distinct count":
        return len(set(numbers)) or None
    if not numbers:
        return None
    return {"Sum": sum(numbers), "Average": sum(numbers) / len(numbers), "Min": min(numbers), "Max": max(numbers)}[pick]


def want(rows, keys, column, pick):
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row[k] for k in keys), []).append(row[column])
    return {key: float(value) for key, cells in groups.items() if (value := fold(cells, pick)) is not None}


class Tables:
    def __init__(self, text):
        self.rows = list(csv.DictReader(io.StringIO(text)))
        self.app, small, large = pair(text)
        self.of = {"small": small, "large": large}

    def make(self, size, kind, wells, picks=(), **props):
        c = self.of[size]
        page = c._active_page()
        page["visuals"].clear()
        page["visual_interactions"] = []
        page["visual_filters"] = []
        c._type_switches.clear()
        c._report_filter_context_cache.clear()
        c._refresh_report()
        star.add(c, kind, "v", [(well, "sales", column) for well, column in wells], **props)
        c.selectVisual("v")
        for well, column, pick in picks:
            c.set_field_aggregation(well, column, pick)
        return c

    def read(self, c, function):
        return star.pump(self.app, c, function)

    def series(self, c):
        return self.read(c, lambda x: x.visualSeries("v"))

    def visual(self, c):
        return next(v for v in c._active_page()["visuals"] if v["title"] == "v")


def name(label):
    return "" if label in ("(Blank)", "(null)", None) else str(label)


def flat(points):
    return {(name(p["label"]),): p["value"] for p in points}


def said(c):
    """The words of the large table's request for the visual: what the visual itself shows in the app."""
    return c._store_visual_spec("v", include_highlights=False, value_well=None)[1]


# ---- commit 1: OI-852, OI-853

DETAILS = "q,g,n\na,r,3\na,r,4\na,u,8\nb,r,10\nb,r,20\nb,u,\n"


@pytest.fixture(scope="module")
def details():
    return Tables(DETAILS)


@pytest.mark.parametrize("size", ["small", "large"])
@pytest.mark.parametrize("kind", ["pie", "donut"])
@pytest.mark.parametrize("pick", ["Sum", "Count", "Average"])
def test_pie_with_details_shows_the_pick(details, size, kind, pick):
    c = details.make(size, kind, [("Legend", "q"), ("Y-axis", "n"), ("Details", "g")], [("Y-axis", "n", pick)])
    expected = {f"{q} / {g}": v for (q, g), v in want(details.rows, ("q", "g"), "n", pick).items()}
    assert expected[f"a / r"] == {"Sum": 7, "Count": 2, "Average": 3.5}[pick]  # by hand
    assert {p["label"]: p["value"] for p in details.series(c)} == expected


def test_pie_with_details_and_no_legend_averages_each_slice(details):
    # small only: a large table groups no Details without a Legend (older, not part of this task)
    c = details.make("small", "pie", [("Y-axis", "n"), ("Details", "g")], [("Y-axis", "n", "Average")])
    expected = {g: v for (g,), v in want(details.rows, ("g",), "n", "Average").items()}
    assert {p["label"]: p["value"] for p in details.series(c)} == pytest.approx(expected)


# four rows on four days of one month: one group by month, four groups in the store
TIMED = "w,g,n\n2026-01-05 10:00:00,r,3\n2026-01-06 11:00:00,r,4\n2026-01-07 12:00:00,r,8\n2026-01-08 13:00:00,r,1\n"
TIMED_SHAPES = {
    "line": ("line", [("X-axis", "w"), ("Y-axis", "n")], "Y-axis"),
    "column": ("column", [("X-axis", "w"), ("Y-axis", "n")], "Y-axis"),
    "pie legend": ("pie", [("Legend", "w"), ("Y-axis", "n")], "Y-axis"),
    "line with a legend": ("line", [("X-axis", "w"), ("Y-axis", "n"), ("Legend", "g")], "Y-axis"),
    "kpi": ("kpi", [("Trend axis", "w"), ("Indicator", "n")], "Indicator"),
}
BY_HAND = {"Sum": 16, "Count": 4, "Average": 4, "Min": 1, "Max": 8, "Distinct count": 4}


@pytest.fixture(scope="module")
def timed():
    return Tables(TIMED)


def month_value(tables, c, kind):
    """What the one month draws, or None when nothing is drawn."""
    if kind == "kpi":
        data = tables.read(c, lambda x: x.visualKpiData("v", False))
        return data["value"] if data["has_value"] else None
    points = tables.series(c)
    if not points:
        return None
    assert len(points) == 1 and points[0]["label"] == "Jan"
    return points[0]["segments"][0]["value"] if "segments" in points[0] else points[0]["value"]


def check_timed(timed, size, shape, pick):
    kind, wells, well = TIMED_SHAPES[shape]
    assert fold([r["n"] for r in timed.rows], pick) == BY_HAND[pick]
    c = timed.make(size, kind, wells, [(well, "n", pick)])
    drawn = month_value(timed, c, kind)
    if size == "large" and pick not in ("Sum", "Count"):
        assert drawn is None
        assert f"of n {REFUSED}" in said(c)
    else:
        assert drawn == BY_HAND[pick]


@pytest.mark.parametrize("size", ["small", "large"])
@pytest.mark.parametrize("shape", list(TIMED_SHAPES))
@pytest.mark.parametrize("pick", ["Sum", "Count", "Average"])
def test_date_time_axis_never_adds_up_averages(timed, size, shape, pick):
    check_timed(timed, size, shape, pick)


@pytest.mark.parametrize("size", ["small", "large"])
def test_date_time_legend_beside_a_text_axis_keeps_its_average(timed, size):
    # the Legend keeps every time: nothing is added up, so nothing is refused
    c = timed.make(size, "column", [("X-axis", "g"), ("Y-axis", "n"), ("Legend", "w")], [("Y-axis", "n", "Average")])
    points = timed.series(c)
    assert [s["value"] for s in points[0]["segments"]] == [3, 4, 8, 1]


# a date in a field hierarchy: at its top level the chart adds the large table's days into months
MONTH = {"01": "Jan", "02": "Feb"}
DRILL_STATES = {"top": (), "drilled": ("drillToNextLevel",), "up again": ("drillToNextLevel", "drillUp"),
                "expanded": ("drillExpandAll",), "expanded and up": ("drillExpandAll", "drillUp")}


@pytest.fixture(scope="module", params=["date", "datetime"])
def dated(request):
    days = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-02-02", "2026-02-03"]
    if request.param == "datetime":
        days = [f"{day} {9 + i:02d}:00:00" for i, day in enumerate(days)]
    tables = Tables("w,g,n\n" + "".join(f"{d},{g},{n}\n" for d, g, n in zip(days, "rruuru", [3, 3, 8, 8, 1, 6])))
    for c in tables.of.values():
        assert c._model_column_type(c._active_model_table_id(), "w") == request.param
    return tables


def dated_want(rows, order, state, pick):
    """(label -> number, the chart adds days into months) of one drill state, counted over the CSV rows."""
    lower = state in ("drilled", "expanded")
    merged = not lower and order[0] == "w"
    groups = {}
    for row in rows:
        if state == "expanded":
            key = f"{row[order[0]]} {row[order[1]]}"
        elif merged:
            key = MONTH[row["w"][5:7]]
        else:
            key = row[order[1] if lower else order[0]]
        groups.setdefault(key, []).append(row["n"])
    return {key: float(fold(cells, pick)) for key, cells in groups.items()}, merged


@pytest.mark.parametrize("size", ["small", "large"])
@pytest.mark.parametrize("order", ["wg", "gw"])
@pytest.mark.parametrize("state", list(DRILL_STATES))
@pytest.mark.parametrize("pick", PICK_NAMES)
def test_a_date_in_a_field_hierarchy_never_adds_up_picks(dated, size, order, state, pick):
    wells = [("X-axis", order[0]), ("X-axis", order[1]), ("Y-axis", "n")]
    c = dated.make(size, "line", wells, [("Y-axis", "n", pick)])
    for step in DRILL_STATES[state]:
        getattr(c, step)()
    shown = c.visualDrillState("v")
    assert (shown["level"], shown["expanded"]) == (int(state in ("drilled", "expanded")), state == "expanded")
    expected, merged = dated_want(dated.rows, order, state, pick)
    drawn = {p["label"]: p["value"] for p in dated.series(c)}
    if size == "large" and merged and pick not in ("Sum", "Count"):
        assert drawn == {}
        assert f"{pick.lower().replace('distinct count', 'distinctcount')} of n {REFUSED}" in said(c)
    else:
        assert drawn == pytest.approx(expected), said(c)


# ---- commit 2: OI-850

CSV = ("q,g,n,e,t,w,s,f\n"
       "a,r,3,1.5,x,2026-01-05,P,TRUE\n"
       "a,r,4,2.25,k,2026-01-01,P,FALSE\n"
       "a,u,-9,2.25,x,2026-02-03,Q,TRUE\n"
       "a,u,4,,y,2026-02-04,Q,\n"
       "b,r,,,,2026-02-05,P,FALSE\n"
       "b,r,6,6,,2026-03-05,Q,FALSE\n"
       "d,u,8,-4,y,2026-03-03,P,TRUE\n"
       "d,r,8,-4,x,2026-03-04,Q,TRUE\n")
PICKS = ["Sum", "Count", "Average", "Min", "Max", "Distinct count"]
NEW = ["Min", "Max", "Distinct count"]
SIZES = ["small", "large"]
CATEGORY_KINDS = ["column", "bar", "line", "area", "pie", "donut", "treemap", "funnel", "waterfall", "ribbon",
                  "stackedColumn", "stackedBar", "bar100", "column100", "stackedArea", "area100",
                  "lineClusteredColumn", "lineStackedColumn"]


@pytest.fixture(scope="module")
def data():
    return Tables(CSV)


def y_well(kind):
    return "Column Y-axis" if kind.startswith(("lineC", "lineS")) else "Y-axis"


def nested(points):
    return {(name(p["label"]), name(s["label"])): s["value"] for p in points for s in p.get("segments", [])
            if not s.get("empty") and not s.get("blank")}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_every_chart_shows_the_pick(data, size, pick):
    expected = want(data.rows, ("q",), "n", pick)
    assert expected[("a",)] == {"Sum": 2, "Count": 4, "Average": 0.5, "Min": -9, "Max": 4, "Distinct count": 3}[pick]
    for kind in CATEGORY_KINDS:
        category = "Legend" if kind in ("pie", "donut") else "X-axis"
        c = data.make(size, kind, [(category, "q"), (y_well(kind), "n")], [(y_well(kind), "n", pick)])
        assert c.visualFieldAggregation(y_well(kind), "n") == pick, kind
        assert flat(data.series(c)) == pytest.approx(expected), (kind, said(c))


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_legend_split_details_and_small_multiples_show_the_pick(data, size, pick):
    expected = want(data.rows, ("q", "g"), "n", pick)
    for kind in ("column", "line", "stackedColumn", "waterfall", "lineClusteredColumn"):
        legend = {"waterfall": "Breakdown", "lineClusteredColumn": "Column legend"}.get(kind, "Legend")
        c = data.make(size, kind, [("X-axis", "q"), (y_well(kind), "n"), (legend, "g")], [(y_well(kind), "n", pick)])
        drawn = {key: v for key, v in nested(data.series(c)).items() if key in expected or v}
        assert drawn == pytest.approx(expected), (kind, said(c))
    c = data.make(size, "pie", [("Legend", "q"), ("Y-axis", "n"), ("Details", "g")], [("Y-axis", "n", pick)])
    assert {p["label"]: p["value"] for p in data.series(c)} == pytest.approx({f"{q} / {g}": v for (q, g), v in expected.items()})
    c = data.make(size, "column", [("X-axis", "q"), ("Y-axis", "n"), ("Small multiples", "s")], [("Y-axis", "n", pick)])
    panels = data.read(c, lambda x: x.visualPanels("v"))["panels"]
    drawn = {(name(p.get("title", p.get("label"))), name(x["label"])): x["value"]
             for p in panels for x in p.get("series", p.get("points", []))}
    assert drawn == pytest.approx(want(data.rows, ("s", "q"), "n", pick))


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_several_value_columns_show_their_own_picks(data, size, pick):
    one = {c: float(fold([r[c] for r in data.rows], p)) for c, p in (("n", pick), ("e", "Max"))}
    by_q = {c: want(data.rows, ("q",), c, p) for c, p in (("n", pick), ("e", "Max"))}
    for kind in ("column", "stackedColumn"):
        c = data.make(size, kind, [("Y-axis", "n"), ("Y-axis", "e")], [("Y-axis", "n", pick), ("Y-axis", "e", "Max")])
        points = data.series(c)
        assert {s["label"]: s["value"] for p in points for s in p.get("segments", [p])} == pytest.approx(one), kind
        c = data.make(size, kind, [("X-axis", "q"), ("Y-axis", "n"), ("Y-axis", "e")],
                      [("Y-axis", "n", pick), ("Y-axis", "e", "Max")])
        drawn = nested(data.series(c))
        assert drawn == pytest.approx({key + (column,): v for column, found in by_q.items() for key, v in found.items()}), kind


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_gauge_shows_the_pick_in_every_well(data, size, pick):
    value = float(fold([r["n"] for r in data.rows], pick))
    e = [r["e"] for r in data.rows]
    c = data.make(size, "gauge", [("Value", "n"), ("Minimum", "e"), ("Maximum", "w"), ("Target", "g")],
                  [("Value", "n", pick), ("Minimum", "e", "Min"), ("Maximum", "w", "Distinct count"),
                   ("Target", "g", "Distinct count")])
    drawn = data.read(c, lambda x: x.visualGaugeData("v", False))
    assert (drawn["value"], drawn["minimum"], drawn["maximum"], drawn["target"]) == pytest.approx(
        (value, float(fold(e, "Min")), len({r["w"] for r in data.rows}), 2)), said(c)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_kpi_shows_the_pick(data, size, pick):
    c = data.make(size, "kpi", [("Trend axis", "q"), ("Indicator", "n"), ("Target goals", "e")],
                  [("Indicator", "n", pick), ("Target goals", "e", "Max")])
    drawn = data.read(c, lambda x: x.visualKpiData("v", False))
    assert {(name(p["label"]),): p["value"] for p in drawn["trend"]} == pytest.approx(want(data.rows, ("q",), "n", pick))
    assert drawn["value"] == want(data.rows, ("q",), "n", pick)[("d",)]
    assert drawn["target"] == want(data.rows, ("q",), "e", "Max")[("d",)]


def light(c, value="P"):
    """A slicer on s that highlights v, with one value picked."""
    star.add(c, "slicer", "src", [("Fields", "sales", "s")])
    c.set_visual_interaction("src", "v", "highlight")
    c.toggle_cross_filter("src", value)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_highlighted_part_and_panels_of_a_combo_with_two_picks(data, size, pick):
    other = "Min" if pick == "Max" else "Max"
    wells = [("X-axis", "q"), ("Column Y-axis", "n"), ("Line Y-axis", "e")]
    picks = [("Column Y-axis", "n", pick), ("Line Y-axis", "e", other)]
    part = [r for r in data.rows if r["s"] == "P"]
    c = data.make(size, "lineClusteredColumn", wells, picks)
    light(c)
    try:
        assert flat(data.read(c, lambda x: x.visualHighlightSeries("v"))) == pytest.approx(want(part, ("q",), "n", pick))
        assert flat(data.read(c, lambda x: x.visualLineHighlightSeries("v"))) == pytest.approx(want(part, ("q",), "e", other))
    finally:
        c.toggle_cross_filter("src", "P")
    c = data.make(size, "lineClusteredColumn", wells + [("Small multiples", "s")], picks)
    panels = data.read(c, lambda x: x.visualPanels("v"))["panels"]
    assert [p.get("title", p.get("label")) for p in panels] == ["P", "Q"], said(c)
    for panel, s in zip(panels, ("P", "Q")):
        rows = [r for r in data.rows if r["s"] == s]
        assert flat(panel["series"]) == pytest.approx(want(rows, ("q",), "n", pick))
        line = next(v for k, v in panel.items() if k.lower().startswith("line"))
        assert flat(line) == pytest.approx(want(rows, ("q",), "e", other))


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_gauge_with_a_highlight(data, size, pick):
    c = data.make(size, "gauge", [("Value", "n")], [("Value", "n", pick)])
    light(c)
    try:
        whole = data.read(c, lambda x: x.visualGaugeData("v", False))
        assert whole["value"] == pytest.approx(float(fold([r["n"] for r in data.rows], pick)))
        part = data.read(c, lambda x: x.visualGaugeHighlightData("v"))
        if size == "small":
            assert part["value"] == pytest.approx(float(fold([r["n"] for r in data.rows if r["s"] == "P"], pick)))
        else:
            assert not part.get("has_value")  # a large gauge draws no highlighted part, with any pick (as before)
    finally:
        c.toggle_cross_filter("src", "P")


EMPTY = "q,n,x,s\na,3,,P\na,4,,P\nb,8,,P\nd,1,9,Q\n"  # x has no value under the filter s = P


@pytest.fixture(scope="module")
def empty():
    return Tables(EMPTY)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["Average"] + NEW)
def test_an_empty_column_beside_another_is_left_out_not_drawn_as_zero(empty, size, pick):
    c = empty.make(size, "column", [("Y-axis", "n"), ("Y-axis", "x")], [("Y-axis", "n", pick), ("Y-axis", "x", pick)])
    assert c.addVisualFilter("v", c._active_model_table_id(), "s", "P"), c.statusMessage
    assert [p["label"] for p in empty.series(c)] == ["n"], said(c)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", NEW)
def test_min_max_and_distinct_count_of_a_date_time_axis(timed, size, pick):
    for shape in TIMED_SHAPES:
        check_timed(timed, size, shape, pick)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", NEW)
def test_category_of_a_related_table(tmp_path, size, pick):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    if size == "large":
        c = star.build(app, tmp_path)
    else:
        with patch.object(star.file_import, "MAX_DATA_ROWS", 10_000_000):
            c = StudioController()
            c._effective_app_data_dir = lambda: str(tmp_path)
            for file_name, rows in (("customers", star.CUSTOMERS), ("sales", [["CustomerID", "Channel", "Amount"], *star.SALES])):
                path = star._write(tmp_path / f"{file_name}.csv", rows)
                assert c._commit_import(path, star.file_import.parse_file(path))
    star.relate(c)
    star.add(c, "column", "v", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", "Amount")])
    c.selectVisual("v")
    c.set_field_aggregation("Y-axis", "Amount", pick)
    groups = {}
    for row in star.SALES:
        groups.setdefault(star.by_segment(row), []).append(row[2])
    expected = {key: float(fold(cells, pick)) for key, cells in groups.items() if fold(cells, pick) is not None}
    drawn = {name(p["label"]): p["value"] for p in star.pump(app, c, lambda x: x.visualSeries("v"))}
    assert drawn == pytest.approx(expected), said(c)


@pytest.fixture
def boxes(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    for box in ("critical", "warning", "information", "question"):
        monkeypatch.setattr(QMessageBox, box, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))


@pytest.mark.parametrize("size", SIZES)
def test_a_pick_saves_reopens_exports_and_is_undone(data, boxes, tmp_path, size):
    c = data.make(size, "column", [("X-axis", "q"), ("Y-axis", "n")], [("Y-axis", "n", "Max")])
    path = tmp_path / "p.npa"
    assert c._save_to(path), c.statusMessage
    assert c.open_project_path(path), c.statusMessage
    c.selectVisual("v")
    assert c.visualFieldAggregation("Y-axis", "n") == "Max"
    assert flat(data.series(c)) == want(data.rows, ("q",), "n", "Max")
    out = tmp_path / "v.csv"
    assert data.read(c, lambda x: x.export_visual_data_path("v", out)), c.statusMessage
    lines = [line.split(",") for line in out.read_text(encoding="utf-8-sig").splitlines()[1:]]
    assert {(key,): float(value) for key, value in lines} == want(data.rows, ("q",), "n", "Max")
    c.set_field_aggregation("Y-axis", "n", "Min")
    assert flat(data.series(c)) == want(data.rows, ("q",), "n", "Min")
    assert c.undo(), c.statusMessage
    assert flat(data.series(c)) == want(data.rows, ("q",), "n", "Max")


@pytest.mark.parametrize("size", SIZES)
def test_matrix_max_to_column_and_back(data, size):
    c = data.make(size, "matrix", [("Rows", "q"), ("Values", "n")], [("Values", "n", "Max")])
    before = data.read(c, lambda x: x.visualMatrixData("v"))["rows"]
    c.set_visual_type("v", "column")
    assert c.visualFieldAggregation("Y-axis", "n") == "Max"
    assert flat(data.series(c)) == want(data.rows, ("q",), "n", "Max")
    c.set_visual_type("v", "matrix")
    assert data.read(c, lambda x: x.visualMatrixData("v"))["rows"] == before


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("kind,well", [("column", "Y-axis"), ("gauge", "Value"), ("kpi", "Indicator")])
def test_picks_are_refused_in_the_words_of_a_card(data, size, kind, well):
    for column in ("w", "f", "g"):  # a date, a True/False column, words
        c = data.make(size, kind, [(well, column)])
        for pick in ("Min", "Max"):
            c.set_field_aggregation(well, column, pick)
            assert c.statusMessage == "Choose Sum, Count, or Average for this field.", (column, pick)
        c.set_field_aggregation(well, column, "Distinct count")
        assert c.visualFieldAggregation(well, column) == "Distinct count", column


@pytest.mark.parametrize("size", SIZES)
def test_a_saved_min_of_a_date_reads_as_before_on_a_chart(data, size):
    c = data.make(size, "column", [("X-axis", "q"), ("Y-axis", "w")])
    data.visual(c)["field_aggregations"] = {"w": "min"}
    assert c.visualFieldAggregation("Y-axis", "w") == "Sum"


@pytest.mark.parametrize("size", SIZES)
def test_distinct_count_of_dates_and_words(data, size):
    for column in ("w", "g", "f"):
        c = data.make(size, "column", [("X-axis", "q"), ("Y-axis", column)], [("Y-axis", column, "Distinct count")])
        groups = {}
        for row in data.rows:
            if row[column] != "":
                groups.setdefault((row["q"],), set()).add(row[column])
        assert flat(data.series(c)) == {key: len(found) for key, found in groups.items()}, (column, said(c))


def test_a_scatter_takes_the_new_pick(data):
    c = data.make("small", "scatter", [("X-axis", "n"), ("Y-axis", "e")])
    c.set_field_aggregation("X-axis", "n", "Max")
    assert data.visual(c)["field_aggregations"] == {"n": "max"}
    points = data.read(c, lambda x: x.visualScatterData("v", False))
    # no Details, no Legend: the 8 rows are one point
    # n: 3, 4, -9, 4, blank, 6, 8, 8 -> Max 8
    # e: 1.5, 2.25, 2.25, blank, blank, 6, -4, -4 -> Sum (the default) 4
    assert [(p["x"], p["y"]) for p in points] == [(8.0, 4.0)]


def test_a_table_takes_the_new_pick(data):
    c = data.make("small", "table", [("Fields", "n")])
    c.set_field_aggregation("Fields", "n", "Max")
    assert data.visual(c)["field_aggregations"] == {"n": "max"}
    rows = data.read(c, lambda x: x.visualTableData("v"))["rows"]
    assert [list(r["values"]) for r in rows] == [["8"]]  # n: 3, 4, -9, 4, 6, 8, 8


@pytest.mark.parametrize("kind,wells,button_wells", [
    ("column", [("X-axis", "q"), ("Y-axis", "n")], 1),
    ("kpi", [("Indicator", "n"), ("Target goals", "e")], 2),
])
def test_the_menu_offers_the_new_picks(data, kind, wells, button_wells):
    from PySide6.QtCore import QObject, QPoint, QPointF, Qt, QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtQuick import QQuickWindow  # noqa: F401  (so the window has its contentItem)
    from PySide6.QtTest import QTest

    c = data.make("small", kind, wells)
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml")))
    window = component.createWithInitialProperties({"studioController": c})
    assert window is not None, "\n".join(error.toString() for error in component.errors())

    def items(item):
        yield item
        for child in item.childItems():
            yield from items(child)

    def buttons():
        return [i for i in items(window.contentItem()) if i.objectName() == "visualFieldAggregation" and i.isVisible()]

    def click(item):
        centre = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(centre.x()), int(centre.y())))
        QTest.qWait(200)

    try:
        window.setWidth(1600)
        window.setHeight(1000)
        window.show()
        c.setCurrentView("Report")
        c.selectVisual("v")
        QTest.qWait(300)
        assert len(buttons()) == button_wells
        click(buttons()[0])
        menu = window.findChild(QObject, "visualAggregationMenu")
        assert menu.property("opened") and menu.property("extraChoices")
        click(window.findChild(QObject, "visualAggregationMax"))
        assert data.visual(c)["field_aggregations"]["n"] == "max", c.statusMessage
    finally:
        c._dirty = False  # closing a changed project asks in a message box
        window.close()
        window.deleteLater()
        data.app.processEvents()


# ---- commit 3: OI-850 on the filled map and the shape map

# A and a are one region, two groups of a large table; u and r are two Legend groups of a region
REGIONS = ("q,g,n,x\n" "a,r,3,\n" "A,r,4,\n" "a,u,-9,\n" "A,u,4,\n" "b,r,,\n" "b,r,6,\n" "d,u,8,\n" "d,r,8,\n" "e,r,,\n")


@pytest.fixture(scope="module")
def regions(tmp_path_factory):
    path = tmp_path_factory.mktemp("shapes") / "regions.json"
    square = lambda i: [[[i, 0], [i + 1, 0], [i + 1, 1], [i, 1], [i, 0]]]
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": key}, "geometry": {"type": "Polygon", "coordinates": square(i)}}
        for i, key in enumerate("abde")]}))
    tables = Tables(REGIONS)
    tables.path = str(path)
    return tables


def region_values(tables, size, kind, column, pick, legend):
    wells = [("Location", "q"), ("Values", column)] + ([("Legend", "g")] if legend else [])
    c = tables.make(size, kind, wells, [("Values", column, pick)], shape_map_file=tables.path, shape_map_key="name")
    drawn = tables.read(c, lambda x: x.visualShapeMapData("v", False))
    return c, {p["label"]: p["value"] for p in drawn if p["value"] is not None}


def region_want(tables, column, pick):
    rows = [{**r, "q": r["q"].lower()} for r in tables.rows]
    return {key: v for (key,), v in want(rows, ("q",), column, pick).items()}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("kind", ["filledMap", "shapeMap"])
@pytest.mark.parametrize("legend", [False, True])
@pytest.mark.parametrize("pick", PICKS)
def test_a_region_map_shows_the_pick(regions, size, kind, legend, pick):
    expected = region_want(regions, "n", pick)
    assert expected["a"] == {"Sum": 2, "Count": 4, "Average": 0.5, "Min": -9, "Max": 4, "Distinct count": 3}[pick]
    if pick == "Count":
        expected["e"] = 0  # a region map draws 0 for a region without a filled cell, as before
    c, drawn = region_values(regions, size, kind, "n", pick, legend)
    assert c.visualFieldAggregation("Values", "n") == pick
    if size == "large" and pick == "Distinct count":
        assert drawn == {}
        assert said(c) == f"v: distinctcount of n {REFUSED}"
    else:
        assert drawn == pytest.approx(expected), said(c)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["Min", "Max"])
def test_a_region_map_draws_no_zero_for_an_empty_column(regions, size, pick):
    c = regions.make(size, "filledMap", [("Location", "q"), ("Values", "x")], shape_map_file=regions.path, shape_map_key="name")
    c._project["model"]["tables"][0]["column_types"]["x"] = "whole_number"
    c.set_field_aggregation("Values", "x", pick)
    drawn = regions.read(c, lambda x: x.visualShapeMapData("v", False))
    assert [p["value"] for p in drawn] == [None] * 4, said(c)
