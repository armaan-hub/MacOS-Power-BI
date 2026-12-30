"""UX35.A1: a count of nothing is no number (OI-832, OI-831), Min and Max of a Text column are counts (OI-842), and a
scatter adds X or Y of the Size column once per row (OI-830). Small and large tables; expected values are plain Python
on the rows below."""

from __future__ import annotations

import csv
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

import test_ux11_store_relationship as star  # noqa: E402
from ux28_b4_large_pair import pair  # noqa: E402

# t: Text with words. m: Text of only numbers, the same text 2 times (a) and 3 times (e). b holds only blanks.
# f: the first row is blank, a later row has a number.
ROWS = """q,n,t,m,lat,lon,p
a,3,x,AED 5,1,1,2
a,4,k,AED 5,1,1,2
b,,,,2,2,2
b,,,,2,2,2
d,8,y,AED 7,3,3,2
e,1,z,AED 6,4,4,3
e,1,z,AED 6,4,4,3
e,1,,AED 6,4,4,3
f,,,,5,5,2
f,4,w,AED 4,5,5,2
"""
NAMES = ["q", "n", "t", "m", "lat", "lon", "p"]
DATA = [dict(zip(NAMES, line.split(","))) for line in ROWS.strip().split("\n")[1:]]
GROUPS = sorted({r["q"] for r in DATA})
SIZES = ("small", "large")
DASH = "\u2014"


def cells(q: str, column: str) -> list[str]:
    return [r[column] for r in DATA if r["q"] == q and r[column]]


def number(text: str) -> int:
    return int(text.replace("AED ", ""))


def size_of(q: str, column: str):
    """The Size of one place or point by hand: the filled cells of a words column counted, else the numbers added."""
    found = cells(q, column)
    if not found:
        return None
    return len(found) if column == "t" else sum(map(number, found))


@pytest.fixture
def tables():
    app, small, large = pair(ROWS)
    assert large._store_tables_loaded() and not small._store_tables_loaded()
    return app, {"small": small, "large": large}


def make(tables, size, vtype, title, wells):
    app, both = tables
    c = both[size]
    star.add(c, vtype, title, [(well, "sales", field) for well, field in wells])
    c.selectVisual(title)
    return app, c


def read(app, c, getter, *args):
    return star.pump(app, c, lambda x: getattr(x, getter)(*args))


def visual_of(c, title):
    return next(v for v in c._active_page()["visuals"] if v["title"] == title)


def exported(app, c, title, tmp_path) -> list[list[str]]:
    path = tmp_path / f"{title}.csv"
    assert star.pump(app, c, lambda x: x.export_visual_data_path(title, path)), c.statusMessage
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))[1:]


def only_b(c):
    assert c.addPageFilter(star.table_source(c, "sales"), "q", "b"), c.statusMessage


# ---- OI-832: a count of nothing is blank -----------------------------------------------------------------------

@pytest.mark.parametrize("size", SIZES)
def test_one_value_card_of_only_blanks_shows_a_dash(tables, tmp_path, size):
    app, c = make(tables, size, "card", "one", [("Fields", "t")])
    whole = str(sum(len(cells(q, "t")) for q in GROUPS))
    assert read(app, c, "visualCardData", "one")["value"] == whole
    only_b(c)
    card = read(app, c, "visualCardData", "one")
    assert (card["value"], card["aggregation"]) == (DASH, "Count"), card
    assert exported(app, c, "one", tmp_path) in ([[""]], [[]])


@pytest.mark.parametrize("size", SIZES)
def test_card_with_several_fields_shows_dashes(tables, tmp_path, size):
    app, c = make(tables, size, "card", "tiles", [("Fields", "t"), ("Fields", "n")])
    c.set_field_aggregation("Fields", "n", "Count")
    whole = [str(sum(len(cells(q, f)) for q in GROUPS)) for f in ("t", "n")]
    assert [t["value"] for t in read(app, c, "visualCardData", "tiles")["tiles"]] == whole
    only_b(c)
    assert [t["value"] for t in read(app, c, "visualCardData", "tiles")["tiles"]] == [DASH, DASH]
    assert exported(app, c, "tiles", tmp_path) == [["", ""]]


@pytest.mark.parametrize("size", SIZES)
def test_multi_row_card_row_of_only_blanks(tables, tmp_path, size):
    app, c = make(tables, size, "multiRowCard", "rows", [("Fields", "q"), ("Fields", "t")])

    def shown():
        return {r["title"]: r["cells"][0]["value"] for r in read(app, c, "visualCardData", "rows")["rows"]}

    want = {q: str(len(cells(q, "t"))) if cells(q, "t") else DASH for q in GROUPS}
    assert shown() == want
    assert dict(exported(app, c, "rows", tmp_path)) == {q: "" if v == DASH else v for q, v in want.items()}
    only_b(c)
    assert shown() == {"b": DASH}


@pytest.mark.parametrize("size", SIZES)
def test_highlighted_part_of_only_blanks_shows_a_dash(tables, size):
    app, c = make(tables, size, "column", "src", [("X-axis", "q"), ("Y-axis", "p")])
    make(tables, size, "card", "one", [("Fields", "t")])
    read(app, c, "visualSeries", "src")
    c.set_visual_interaction("src", "one", "highlight")
    c.toggle_cross_filter("src", "b")
    card = read(app, c, "visualCardData", "one")
    assert card["has_highlights"] and card["highlight_value"] == DASH, card


@pytest.mark.parametrize("size", SIZES)
def test_report_page_tooltip_card_of_only_blanks_shows_a_dash(tables, size):
    app, c = make(tables, size, "column", "src", [("X-axis", "q"), ("Y-axis", "p")])
    first = c.activePageIndex
    c.add_page()
    make(tables, size, "card", "tip card", [("Fields", "t")])
    c.setPageTooltip(True)
    name = c._active_page()["name"]
    c.setActivePage(first)
    c.selectVisual("src")
    c.set_visual_property("tooltip_type", "Report page")
    c.set_visual_property("tooltip_page", name)
    read(app, c, "visualSeries", "src")
    for label, want in (("b", DASH), ("a", str(len(cells("a", "t"))))):
        tip = star.pump(app, c, lambda x: x.tooltipPageContent("src", label))
        assert tip["ok"] and tip["visuals"][0]["cardData"]["value"] == want, (label, tip)


# ---- OI-831: a place without any Size number has no Size number ------------------------------------------------

@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("column", ["n", "t", "m"])
def test_map_place_without_a_size_number(tables, tmp_path, size, column):
    app, c = make(tables, size, "map", "map", [("Location", "q"), ("Latitude", "lat"), ("Longitude", "lon"), ("Size", column)])
    points = {p["label"]: p for p in read(app, c, "visualMapData", "map")}
    assert sorted(points) == GROUPS
    # the bubble of a place without a number keeps its size of 1; f has a blank first row and a number later
    assert {q: p["size"] for q, p in points.items()} == {q: float(size_of(q, column) or 1) for q in GROUPS}
    want = {q: "" if size_of(q, column) is None else str(size_of(q, column)) for q in GROUPS}
    assert dict(exported(app, c, "map", tmp_path)) == want
    table = read(app, c, "visualTableColumns", "map")
    got = {row[0]: None if row[1] in (None, "") else float(row[1]) for row in table["rows"]}
    assert got == {q: size_of(q, column) for q in GROUPS}, table


@pytest.mark.parametrize("size", SIZES)
def test_map_without_a_size_field_is_unchanged(tables, tmp_path, size):
    app, c = make(tables, size, "map", "map", [("Location", "q"), ("Latitude", "lat"), ("Longitude", "lon")])
    points = read(app, c, "visualMapData", "map")
    assert [(p["label"], p["size"]) for p in points] == [(q, 1.0) for q in GROUPS]
    assert all(set(p) == {"id", "label", "latitude", "longitude", "size", "group"} for p in points), points
    assert exported(app, c, "map", tmp_path) == [[q] for q in GROUPS]


# ---- OI-842: Min and Max of a Text column are not picked, and a saved one counts -------------------------------

def matrix_of(app, c, title):
    return {r["values"][0]: r["values"][1] for r in read(app, c, "visualMatrixData", title)["rows"]}


def counts(column="t"):
    return {q: str(len(cells(q, column))) if cells(q, column) else "" for q in GROUPS}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["Min", "Max"])
def test_min_and_max_of_a_text_column_are_refused_as_sum_is(tables, size, pick):
    app, c = make(tables, size, "matrix", "mx", [("Rows", "q"), ("Values", "t")])
    c._set_status("")
    c.set_field_aggregation("Values", "t", "Sum")
    refusal = c.statusMessage
    assert "text column" in refusal
    c._set_status("")
    c.set_field_aggregation("Values", "t", pick)
    assert c.statusMessage == refusal
    assert matrix_of(app, c, "mx") == counts(), c.visualErrorMessage("mx")
    c.set_field_aggregation("Values", "t", "Distinct count")
    assert matrix_of(app, c, "mx") == {q: str(len(set(cells(q, "t")))) if cells(q, "t") else "" for q in GROUPS}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", ["min", "max"])
def test_saved_min_on_a_text_column_opens_as_a_count(tables, tmp_path, monkeypatch, size, pick):
    said = []
    for name in ("critical", "warning", "information", "question"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(
            lambda *a, **k: (said.append(a[1:3]), QMessageBox.StandardButton.Yes)[1]))
    app, c = make(tables, size, "matrix", "mx", [("Rows", "q"), ("Values", "t")])
    visual_of(c, "mx")["field_aggregations"] = {"t": pick}  # what the earlier app saved
    path = tmp_path / "old.npa"
    assert c._save_to(path), (c.statusMessage, said)
    assert c.open_project_path(path), (c.statusMessage, said)
    app.processEvents()
    assert matrix_of(app, c, "mx") == counts(), c.visualErrorMessage("mx")
    assert visual_of(c, "mx")["field_aggregations"] == {"t": pick}


@pytest.mark.parametrize("pick,how", [("Min", min), ("Max", max)])
def test_min_and_max_of_a_text_column_of_numbers_stay(tables, pick, how):
    app, c = make(tables, "small", "matrix", "mx", [("Rows", "q"), ("Values", "m")])
    c.set_field_aggregation("Values", "m", pick)
    want = {q: str(how(map(number, cells(q, "m")))) if cells(q, "m") else "" for q in GROUPS}
    assert matrix_of(app, c, "mx") == want


# ---- OI-830: X or Y of the Size column is added once per row ---------------------------------------------------

@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("x,y", [("m", "p"), ("p", "m"), ("m", "m"), ("p", "p"), ("t", "p"), ("p", "t"), ("t", "t")])
def test_scatter_axis_on_the_size_column(tables, size, x, y):
    sized = "t" if "t" in (x, y) else "m"
    app, c = make(tables, size, "scatter", "s", [("Details", "q"), ("X-axis", x), ("Y-axis", y), ("Size", sized)])
    got = {p["label"]: (p["x"], p["y"], p.get("size")) for p in read(app, c, "visualScatterData", "s")}
    want = {}
    for q in GROUPS:
        values = [size_of(q, column) for column in (x, y)]
        if None not in values:
            want[q] = (float(values[0]), float(values[1]), None if size_of(q, sized) is None else float(size_of(q, sized)))
    assert got == want, c.visualErrorMessage("s")
