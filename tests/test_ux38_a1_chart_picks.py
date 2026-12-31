"""UX38.A1: charts, gauge, KPI and filled map show the value pick (OI-850, OI-852, OI-853).

Every expected number is counted here in plain Python over the CSV rows. Small and large table."""
import csv
import io
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_ux11_store_relationship as star
from ux28_b4_large_pair import pair

REFUSED = "is not available on a large table yet."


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
