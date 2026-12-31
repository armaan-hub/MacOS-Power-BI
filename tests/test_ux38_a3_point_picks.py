"""UX38.A3: a scatter (X, Y, Size) and a bubble map (Size) show the pick of a number column (OI-850).

Every expected number is counted here in plain Python over the CSV rows. Small and large table."""
import csv
import io
import sys
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QSettings, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).parent))
import test_ux11_store_relationship as star
from analytics_studio import file_import
from analytics_studio.controller import StudioController
from ux28_b4_large_pair import pair

SIZES = ["small", "large"]
PICKS = ["Sum", "Count", "Average", "Min", "Max", "Distinct count"]
REFUSED = "is not available on a large table yet."

# q=c has no n; tl is a latitude kept as text ("1" and "AED 1" are one place); k is a number saved as Text by the test
ROWS = (
    "q,g,n,e,s,lat,lon,k,tl\n"
    "a,r,3,1.5,P,1,1,10,1\n"
    "a,r,3,2,P,1,1,10,1\n"
    "a,u,8,4,Q,1,1,20,AED 1\n"
    "a,u,,1,Q,1,1,20,AED 1\n"
    "b,r,10,5,P,2,2,30,2\n"
    "b,r,20,,Q,2,2,30,2\n"
    "b,u,1,7,P,2,2,5,2\n"
    "c,r,,2,P,3,3,,x\n"
)


def fold(cells, pick):
    """The plain-Python count of one group of cells (texts of the CSV)."""
    filled = [Decimal(v) for v in cells if v != ""]
    if not filled:
        return None
    return {"Sum": sum(filled), "Count": len(filled), "Average": sum(filled) / len(filled), "Min": min(filled),
            "Max": max(filled), "Distinct count": len(set(filled))}[pick]


def grouped(rows, keys):
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row[k] for k in keys), []).append(row)
    return groups


def number(value):
    return round(float(value), 9)


def want(rows, keys, x, y, size=None, picks=None):
    """{group: {x, y, size}}: a point needs an X and a Y; without a Size it has none."""
    picks = picks or {}
    out = {}
    for key, found in grouped(rows, keys).items():
        value = lambda column: fold([r[column] for r in found], picks.get(column, "Sum"))
        if value(x) is None or value(y) is None:
            continue
        point = {"x": number(value(x)), "y": number(value(y))}
        if size and value(size) is not None:
            point["size"] = number(value(size))
        out[key] = point
    return out


def got(points, keys):
    out = {}
    for p in points:
        key = tuple(p[{"q": "label", "g": "group"}[k]] for k in keys)
        out[key] = {name: number(p[name]) for name in ("x", "y", "size") if name in p}
    return out


class Tables:
    def __init__(self, source):
        self.rows = list(csv.DictReader(io.StringIO(source)))
        self.app, small, large = pair(source)
        self.of = {"small": small, "large": large}
        for c in self.of.values():
            c._project["model"]["tables"][0]["column_types"]["k"] = "text"

    def make(self, size, wells, picks=(), kind="scatter", **props):
        c = self.of[size]
        page = c._active_page()
        page["visuals"].clear()
        page["visual_interactions"] = []
        page["visual_filters"] = []
        c._cross_filters.clear()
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

    def scatter(self, c, keys=("q",), highlights=False):
        return got(self.read(c, lambda x: x.visualScatterData("v", highlights)), keys)

    def bubbles(self, c, highlights=False):
        points = self.read(c, lambda x: x.visualMapData("v", highlights))
        return {p["label"]: None if p.get("no_size") else number(p["size"]) for p in points}


@pytest.fixture(scope="module")
def tables():
    return Tables(ROWS)


def said(c):
    return c._store_visual_spec("v", include_highlights=False, value_well="points")[1]


def scatter_wells(x="n", y="e", size="n"):
    return [("Details", "q"), ("X-axis", x), ("Y-axis", y), ("Size", size)]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_scatter_shows_the_pick_and_the_same_column_twice(tables, size, pick):
    picks = [("X-axis", "n", pick), ("Y-axis", "e", pick)]
    c = tables.make(size, scatter_wells(), picks)
    expected = want(tables.rows, ("q",), "n", "e", "n", {"n": pick, "e": pick})
    assert expected[("a",)]["x"] == {"Sum": 14, "Count": 3, "Average": number(Decimal(14) / 3), "Min": 3,
                                     "Max": 8, "Distinct count": 2}[pick]  # by hand: 3, 3, 8
    assert tables.scatter(c) == expected
    assert c.visualFieldAggregation("Size", "n") == pick


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_size_pick_and_a_point_without_a_size(tables, size, pick):
    c = tables.make(size, scatter_wells("e", "e", "n"), [("Size", "n", pick)])
    expected = want(tables.rows, ("q",), "e", "e", "n", {"n": pick})
    assert "size" not in expected[("c",)]
    assert tables.scatter(c) == expected


@pytest.mark.parametrize("size", SIZES)
def test_legend_and_details(tables, size):
    wells = [*scatter_wells(), ("Legend", "g")]
    c = tables.make(size, wells, [("X-axis", "n", "Average"), ("Y-axis", "e", "Max")])
    expected = want(tables.rows, ("q", "g"), "n", "e", "n", {"n": "Average", "e": "Max"})
    assert expected[("a", "r")] == {"x": 3, "y": 2, "size": 3}  # by hand
    assert tables.scatter(c, ("q", "g")) == expected


@pytest.mark.parametrize("size", SIZES)
def test_small_multiples(tables, size):
    wells = [*scatter_wells(), ("Small multiples", "s")]
    c = tables.make(size, wells, [("X-axis", "n", "Max"), ("Y-axis", "e", "Average")])
    panels = tables.read(c, lambda x: x.visualPanels("v"))["panels"]
    found = {p["label"]: got(p["scatterPoints"], ("q",)) for p in panels}
    expected = {panel: want([r for r in tables.rows if r["s"] == panel], ("q",), "n", "e", "n",
                            {"n": "Max", "e": "Average"}) for panel in ("P", "Q")}
    assert expected["Q"][("a",)] == {"x": 8, "y": 2.5, "size": 8}  # by hand: n 8, blank; e 4, 1
    assert found == expected


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("kind", ["scatter", "map"])
def test_highlight(tables, size, kind):
    if kind == "scatter":
        c = tables.make(size, scatter_wells(), [("X-axis", "n", "Max"), ("Y-axis", "e", "Min")])
    else:
        c = tables.make(size, MAP, [("Size", "n", "Max")], kind="map")
    star.add(c, "slicer", "src", [("Fields", "sales", "s")])
    c.set_visual_interaction("src", "v", "highlight")
    c.toggle_cross_filter("src", "P")
    part = [r for r in tables.rows if r["s"] == "P"]
    try:
        if kind == "scatter":
            assert tables.scatter(c, highlights=True) == want(part, ("q",), "n", "e", "n", {"n": "Max", "e": "Min"})
        else:
            expected = {q: None if (v := fold([r["n"] for r in found], "Max")) is None else number(v)
                        for (q,), found in grouped(part, ("q",)).items()}
            assert tables.bubbles(c, highlights=True) == expected
    finally:
        c.toggle_cross_filter("src", "P")


@pytest.mark.parametrize("size", SIZES)
def test_top_n(tables, size):
    c = tables.make(size, scatter_wells(), [("X-axis", "n", "Max"), ("Y-axis", "e", "Average")])
    assert c.addVisualTopNFilter("v", c._active_model_table_id(), "q", "top", 1, "n"), c.statusMessage
    part = [r for r in tables.rows if r["q"] == "b"]  # Top N ranks by the sum of n: b 31, a 14
    assert tables.scatter(c) == want(part, ("q",), "n", "e", "n", {"n": "Max", "e": "Average"})


@pytest.mark.parametrize("size", SIZES)
def test_popup_names_the_pick(tables, size):
    c = tables.make(size, scatter_wells(), [("X-axis", "n", "Max"), ("Y-axis", "e", "Distinct count")])
    point = next(p for p in tables.read(c, lambda x: x.visualScatterData("v", False)) if p["label"] == "a")
    content = tables.read(c, lambda x: x.defaultTooltipContent("v", point["id"]))
    assert [(r["name"], r["value"]) for r in content["rows"]] == [
        ("q", "a"), ("Max of n", "8"), ("Distinct count of e", "4"), ("Max of n", "8")]
    c.set_field_aggregation("X-axis", "n", "Sum")
    c.set_field_aggregation("Y-axis", "e", "Sum")
    point = next(p for p in tables.read(c, lambda x: x.visualScatterData("v", False)) if p["label"] == "a")
    content = tables.read(c, lambda x: x.defaultTooltipContent("v", point["id"]))
    assert [r["name"] for r in content["rows"]] == ["q", "n", "e", "n"]


def exported(tables, c, path):
    ok = tables.read(c, lambda x: x.export_visual_data_path("v", path))
    assert ok, c.statusMessage
    with open(path, encoding="utf-8-sig") as handle:
        return list(csv.reader(handle))


@pytest.mark.parametrize("size", SIZES)
def test_export_data(tables, size, tmp_path):
    c = tables.make(size, scatter_wells(), [("X-axis", "n", "Max"), ("Y-axis", "e", "Min")])
    found = {row[0]: [number(v) if v else "" for v in row[1:4]] for row in exported(tables, c, tmp_path / "s.csv")[1:]}
    expected = want(tables.rows, ("q",), "n", "e", "n", {"n": "Max", "e": "Min"})
    assert found == {q: [p["x"], p["y"], p.get("size", "")] for (q,), p in expected.items()}
    c = tables.make(size, MAP, [("Size", "n", "Average")], kind="map")
    found = {row[0]: row[1] for row in exported(tables, c, tmp_path / "m.csv")[1:]}
    assert found["c"] == ""  # no number at this place
    assert number(found["b"]) == number(Decimal(31) / 3)


MAP = [("Latitude", "lat"), ("Longitude", "lon"), ("Location", "q"), ("Size", "n")]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_bubble_map_shows_the_pick(tables, size, pick):
    c = tables.make(size, MAP, [("Size", "n", pick)], kind="map")
    expected = {q: None if (v := fold([r["n"] for r in found], pick)) is None else number(v)
                for (q,), found in grouped(tables.rows, ("q",)).items()}
    assert expected["c"] is None
    assert tables.bubbles(c) == expected
    assert c.visualFieldAggregation("Size", "n") == pick
    assert c.visualFieldAggregation("Latitude", "lat") == ""


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_two_rows_of_the_answer_at_one_place(tables, size, pick):
    """A latitude kept as text: "1" and "AED 1" are two groups of a large table and one place."""
    wells = [("Latitude", "tl"), ("Longitude", "lon"), ("Size", "n")]
    c = tables.make(size, wells, [("Size", "n", pick)], kind="map")
    expected = sorted(number(fold([r["n"] for r in tables.rows if r["q"] == q], pick)) for q in "ab")
    points = tables.read(c, lambda x: x.visualMapData("v", False))
    assert len(points) == 2, points
    if size == "large" and pick == "Distinct count":  # two distinct counts cannot be merged: no number, never a wrong one
        assert [p["size"] for p in points if not p.get("no_size")] == [3.0]  # only b (10, 20, 1) is one row of the answer
        return
    assert sorted(number(p["size"]) for p in points) == expected


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pick", PICKS)
def test_beside_a_size_kept_as_text(tables, size, pick):
    """The large table groups by the Size cell too, so several rows of its answer reach one point."""
    c = tables.make(size, scatter_wells("n", "e", "k"), [("X-axis", "n", pick), ("Y-axis", "e", pick)])
    if size == "large" and pick == "Distinct count":
        assert said(c) == f"v: distinctcount of n {REFUSED}"
        return
    expected = want(tables.rows, ("q",), "n", "e", "k", {"n": pick, "e": pick})
    assert expected[("a",)]["size"] == 60  # read as before: the sum, whatever n shows
    assert tables.scatter(c) == expected
    assert c.visualFieldAggregation("Size", "k") == ""


@pytest.mark.parametrize("size", SIZES)
def test_text_columns_take_no_pick(tables, size):
    c = tables.make(size, scatter_wells("g", "e", "k"))
    before = tables.read(c, lambda x: x.visualScatterData("v", False))
    for well, column in (("X-axis", "g"), ("Size", "k")):
        assert c.visualFieldAggregation(well, column) == ""
        c.set_field_aggregation(well, column, "Max")
    assert not next(v for v in c._active_page()["visuals"] if v["title"] == "v").get("field_aggregations")
    assert tables.read(c, lambda x: x.visualScatterData("v", False)) == before


@pytest.mark.parametrize("size", SIZES)
def test_matrix_max_to_scatter_and_back(tables, size):
    c = tables.make(size, [("Rows", "q"), ("Values", "n")], [("Values", "n", "Max")], kind="matrix")
    c.set_visual_type("v", "scatter")
    c.selectVisual("v")
    visual = next(v for v in c._active_page()["visuals"] if v["title"] == "v")
    for well in ("X-axis", "Y-axis"):
        if not visual["fields"].get(well):
            c.add_field_to_well(well, "n")
    if not visual["fields"].get("Details"):
        c.add_field_to_well("Details", "q")
    expected = want(tables.rows, ("q",), "n", "n", None, {"n": "Max"})
    assert {k: (p["x"], p["y"]) for k, p in tables.scatter(c).items()} == {
        k: (p["x"], p["y"]) for k, p in expected.items()}
    assert c.visualFieldAggregation("X-axis", "n") == "Max"
    c.set_visual_type("v", "matrix")
    assert c.visualFieldAggregation("Values", "n") == "Max"


@pytest.mark.parametrize("size", SIZES)
def test_removing_from_one_well_keeps_the_pick_of_the_others(tables, size):
    wells = [("Details", "q"), ("X-axis", "n"), ("Y-axis", "n"), ("Size", "n")]
    c = tables.make(size, wells, [("X-axis", "n", "Max")])
    c.remove_field_from_well("Y-axis", "n")
    assert c.visualFieldAggregation("X-axis", "n") == "Max"
    assert c.visualFieldAggregation("Size", "n") == "Max"
    c.remove_field_from_well("X-axis", "n")
    assert c.visualFieldAggregation("Size", "n") == "Max"


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("kind,well", [("scatter", "X-axis"), ("scatter", "Size"), ("map", "Size")])
def test_removing_the_last_well_forgets_the_pick(tables, size, kind, well):
    wells = MAP if kind == "map" else [("Details", "q"), ("X-axis", "e"), ("Y-axis", "e"), ("Size", "e")]
    wells = [(w, "n" if w == well else column) for w, column in wells]
    c = tables.make(size, wells, [(well, "n", "Max")], kind=kind)
    c.remove_field_from_well(well, "n")
    c.add_field_to_well(well, "n")
    assert c.visualFieldAggregation(well, "n") == "Sum"


@pytest.mark.parametrize("size", SIZES)
def test_save_and_reopen(tables, size, tmp_path):
    c = tables.make(size, scatter_wells(), [("X-axis", "n", "Max"), ("Y-axis", "e", "Average")])
    expected = want(tables.rows, ("q",), "n", "e", "n", {"n": "Max", "e": "Average"})
    path = tmp_path / "t.npa"
    assert c._save_to(path), c.statusMessage
    assert tables.scatter(c) == expected
    again = StudioController(tables.app, QSettings(str(tmp_path / "again.ini"), QSettings.Format.IniFormat))
    again._effective_app_data_dir = c._effective_app_data_dir
    if size == "large":
        c._close_project_store()
    assert again.open_project_path(path), again.statusMessage
    try:
        assert tables.scatter(again) == expected
    finally:
        again._dirty = False
        again._close_project_store()
        if size == "large":
            assert c.open_project_path(path), c.statusMessage
            tables.read(c, lambda x: None)


def _items(item: QQuickItem) -> Iterator[QQuickItem]:
    yield item
    for child in item.childItems():
        yield from _items(child)


def test_pick_buttons_on_number_columns_of_a_scatter_and_a_map(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "sales.csv"
    path.write_text(ROWS)
    c = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert c._commit_import(path, file_import.parse_file(path))
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml")))
    window = component.createWithInitialProperties({"studioController": c})
    assert window is not None, "\n".join(error.toString() for error in component.errors())
    try:
        window.show()
        c.setCurrentView("Report")
        c.add_visual("scatter", "v", 14, 14, 300, 200)
        c.selectVisual("v")
        for well, column in (("Details", "q"), ("X-axis", "n"), ("Y-axis", "g"), ("Size", "e")):
            c.add_field_to_well(well, column)
        app.processEvents()

        def buttons():
            return [i for i in _items(window.contentItem()) if i.objectName() == "visualFieldAggregation" and i.isVisible()]

        assert [b.property("text") for b in buttons()] == ["Sum", "Sum"]
        buttons()[0].click()
        app.processEvents()
        menu = window.findChild(QObject, "visualAggregationMenu")
        assert menu.property("fieldName") == "n" and menu.property("extraChoices") is True
        menu.chooseAggregation("Max")
        app.processEvents()
        assert [b.property("text") for b in buttons()] == ["Max", "Sum"]
        c.add_visual("map", "m", 14, 300, 300, 200)
        c.selectVisual("m")
        for well, column in (("Latitude", "lat"), ("Longitude", "lon"), ("Size", "n")):
            c.add_field_to_well(well, column)
        app.processEvents()
        assert [b.property("text") for b in buttons()] == ["Sum"]
        buttons()[0].click()
        app.processEvents()
        assert menu.property("fieldName") == "n" and menu.property("extraChoices") is True
        menu.chooseAggregation("Distinct count")
        app.processEvents()
        assert [b.property("text") for b in buttons()] == ["Distinct count"]
    finally:
        c._dirty = False
        window.close()
        window.deleteLater()
        engine.deleteLater()
