"""UX38.A2: a table shows the value pick, in its rows and its total (OI-850).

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

PICKS = ["Sum", "Count", "Average", "Min", "Max", "Distinct count"]
ROWS = "q,n,m\na,3,1.50\na,3,2.25\na,8,\nb,10,4\nb,20,4\nb,,7.5\nc,1,1\n"
# 60 groups: the order by Sum is neither the order by Count nor by Max, and most groups are beyond the 50 shown
MANY = "q,n,m\n" + "".join(
    f"g{i:02d},{(i * 37) % 101 + 1},{i}\n" * ((i * 7) % 5 + 1) + f"g{i:02d},{(i * 53) % 89 + 1},{i}\n" for i in range(60))


def fold(values, pick):
    """The plain-Python count of one group of cells (texts of the CSV)."""
    filled = [v for v in values if v != ""]
    if not filled:
        return None
    numbers = [Decimal(v) for v in filled]
    if pick == "Count":
        return Decimal(len(numbers))
    if pick == "Distinct count":
        return Decimal(len(set(numbers)))
    return {"Sum": sum(numbers), "Average": sum(numbers) / len(numbers), "Min": min(numbers), "Max": max(numbers)}[pick]


def text(value):
    """A number as a table prints it without a column format."""
    if value is None:
        return ""
    return f"{value:,.0f}" if value == value.to_integral_value() else f"{value:,.2f}"


def want(rows, column, pick, key="q"):
    groups = {}
    for row in rows:
        groups.setdefault(row[key], []).append(row[column])
    return {name: fold(cells, pick) for name, cells in groups.items()}


def parse(source):
    return list(csv.DictReader(io.StringIO(source)))


class Tables:
    def __init__(self, source):
        self.rows = parse(source)
        self.app, small, large = pair(source)
        self.of = {"small": small, "large": large}

    def make(self, size, wells, picks=(), kind="table", **props):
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
        for column, pick in picks:
            c.set_field_aggregation("Fields" if kind == "table" else "Values", column, pick)
        return c

    def data(self, c):
        found = star.pump(self.app, c, lambda x: x.visualTableData("v"))
        assert not found.get("error"), found
        return found

    def totals(self, c):
        return star.pump(self.app, c, lambda x: x.visualTableTotals("v")).get("cells")


def cells(data):
    """{first cell: the other cells} of the shown rows."""
    return {row["values"][0]: row["values"][1:] for row in data["rows"]}


@pytest.fixture(scope="module")
def few():
    return Tables(ROWS)


@pytest.fixture(scope="module")
def many():
    return Tables(MANY)


@pytest.mark.parametrize("size", ["small", "large"])
@pytest.mark.parametrize("pick", PICKS)
def test_rows_and_total_show_the_pick(few, size, pick):
    c = few.make(size, [("Fields", "q"), ("Fields", "n"), ("Fields", "m")], [("n", pick), ("m", pick)], table_totals=True)
    expected = {q: [text(want(few.rows, "n", pick)[q]), text(want(few.rows, "m", pick)[q])] for q in "abc"}
    assert cells(few.data(c)) == expected
    assert few.totals(c) == ["Total"] + [text(fold([r[col] for r in few.rows], pick)) for col in ("n", "m")]


@pytest.mark.parametrize("size", ["small", "large"])
def test_two_picks_side_by_side_and_no_saved_pick_is_sum(few, size):
    c = few.make(size, [("Fields", "q"), ("Fields", "n"), ("Fields", "m")], [("n", "Average")], table_totals=True)
    assert cells(few.data(c))["a"] == ["4.67", "3.75"]  # by hand: (3+3+8)/3 and 1.50+2.25
    assert cells(few.data(c))["b"] == ["15", "15.50"]
    assert few.totals(c) == ["Total", "7.50", "20.25"]  # 45/6 and 1.5+2.25+4+4+7.5+1


@pytest.mark.parametrize("size", ["small", "large"])
@pytest.mark.parametrize("pick", PICKS)
def test_only_number_columns_is_one_row(few, size, pick):
    c = few.make(size, [("Fields", "n"), ("Fields", "m")], [("n", pick)])
    row = few.data(c)["rows"][0]["values"]
    assert row == [text(fold([r["n"] for r in few.rows], pick)), "20.25"]


@pytest.mark.parametrize("size", ["small", "large"])
def test_a_text_column_stays_a_group_with_a_saved_pick(few, size):
    c = few.make(size, [("Fields", "q"), ("Fields", "n")])
    few.of[size]._active_page()["visuals"][0]["field_aggregations"] = {"q": "count"}
    c._refresh_report()
    assert cells(few.data(c)) == {"a": ["14"], "b": ["30"], "c": ["1"]}
    assert c.visualFieldAggregation("Fields", "q") == ""
    assert c.visualFieldAggregation("Fields", "n") == "Sum"
    c.set_field_aggregation("Fields", "q", "Count")
    assert c.statusMessage == "Choose an assigned field first."


@pytest.mark.parametrize("size", ["small", "large"])
@pytest.mark.parametrize("pick", PICKS)
def test_beside_a_measure(few, size, pick):
    c = few.of[size]
    if not any(m.get("name") == "Rows" for m in c._project["model"].get("measures", [])):
        assert c.create_measure("Rows", "COUNTROWS(sales)"), c.statusMessage
    c = few.make(size, [("Fields", "q"), ("Fields", "n"), ("Fields", "__dax_measure__:Rows")], [("n", pick)],
                 table_totals=True)
    expected = want(few.rows, "n", pick)
    assert cells(few.data(c)) == {q: [text(expected[q]), {"a": "3", "b": "3", "c": "1"}[q]] for q in "abc"}
    assert few.totals(c) == ["Total", text(fold([r["n"] for r in few.rows], pick)), "7"]


@pytest.mark.parametrize("size", ["small", "large"])
def test_total_off(few, size):
    c = few.make(size, [("Fields", "q"), ("Fields", "n")], [("n", "Max")], table_totals=False)
    assert cells(few.data(c)) == {"a": ["8"], "b": ["20"], "c": ["1"]}
    assert not few.totals(c)


@pytest.mark.parametrize("size", ["small", "large"])
def test_top_n_keeps_the_groups_and_totals_their_rows(few, size):
    c = few.make(size, [("Fields", "q"), ("Fields", "n")], [("n", "Average")], table_totals=True)
    table_id = c._active_model_table_id()
    assert c.addVisualTopNFilter("v", table_id, "q", "top", 2, "n"), c.statusMessage
    assert cells(few.data(c)) == {"a": ["4.67"], "b": ["15"]}  # Top N ranks by the sum: b 30, a 14
    assert few.totals(c) == ["Total", "8.80"]  # (3+3+8+10+20)/5


@pytest.mark.parametrize("size", ["small", "large"])
@pytest.mark.parametrize("pick", ["Count", "Average", "Max", "Distinct count"])
@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("order", [["q", "n", "m"], ["n", "q", "m"]], ids=["group first", "number first"])
def test_more_than_50_groups_sorted_by_the_picked_column(many, size, pick, descending, order):
    c = many.make(size, [("Fields", column) for column in order], [("n", pick)], table_totals=True)
    c.toggleVisualTableSort("v", "n")
    if descending:
        c.toggleVisualTableSort("v", "n")
    picked, summed = want(many.rows, "n", pick), want(many.rows, "m", "Sum")
    data = many.data(c)
    at = {column: order.index(column) for column in order}
    shown = [(row["values"][at["q"]], row["values"][at["n"]], row["values"][at["m"]]) for row in data["rows"]]
    assert len(shown) == 50 and data["total_rows"] == 60
    assert [n for _q, n, _m in shown] == [text(v) for v in sorted(picked.values(), reverse=descending)[:50]]
    assert all(n == text(picked[q]) and m == text(summed[q]) for q, n, m in shown)
    total = many.totals(c)
    assert total[at["n"]] == text(fold([r["n"] for r in many.rows], pick))


@pytest.mark.parametrize("size", ["small", "large"])
def test_more_than_50_groups_sorted_by_the_text_column(many, size):
    c = many.make(size, [("Fields", "q"), ("Fields", "n")], [("n", "Average")])
    c.toggleVisualTableSort("v", "q")
    c.toggleVisualTableSort("v", "q")
    picked = want(many.rows, "n", "Average")
    assert [row["values"] for row in many.data(c)["rows"]] == [
        [q, text(picked[q])] for q in sorted(picked, reverse=True)[:50]]


@pytest.mark.parametrize("size", ["small", "large"])
def test_conditional_format_reads_the_picked_number(few, size):
    c = few.make(size, [("Fields", "q"), ("Fields", "n")], [("n", "Count")])
    c.set_visual_property("cf_field", "n")
    c.set_visual_property("cf_databars", True)
    bars = {row["values"][0]: row["formats"][1]["bar_end"] for row in few.data(c)["rows"]}
    assert bars == {"a": 1.0, "b": pytest.approx(2 / 3), "c": pytest.approx(1 / 3)}  # 3, 2, 1 filled cells


@pytest.mark.parametrize("size", ["small", "large"])
def test_a_count_is_a_whole_number_under_a_column_format(few, size):
    c = few.of[size]
    table = next(t for t in c._project["model"]["tables"] if t.get("name") == "sales")
    table["column_formats"] = {"m": "#,##0.00"}
    try:
        for pick, shown, total in (("Count", "2", "6"), ("Distinct count", "2", "5"), ("Average", "1.88", "3.38")):
            c = few.make(size, [("Fields", "q"), ("Fields", "m")], [("m", pick)], table_totals=True)
            assert cells(few.data(c))["a"] == [shown]
            assert few.totals(c) == ["Total", total]
        c = few.make(size, [("Fields", "q"), ("Fields", "m")], [("m", "Max")])
        assert cells(few.data(c))["b"] == ["7.50"]
    finally:
        del table["column_formats"]


@pytest.mark.parametrize("size", ["small", "large"])
def test_matrix_average_to_table_and_back(few, size):
    c = few.make(size, [("Rows", "q"), ("Values", "n")], [("n", "Average")], kind="matrix")
    c.set_visual_type("v", "table")
    assert cells(few.data(c)) == {"a": ["4.67"], "b": ["15"], "c": ["1"]}
    assert c.visualFieldAggregation("Fields", "n") == "Average"
    c.set_visual_type("v", "matrix")
    assert c.visualFieldAggregation("Values", "n") == "Average"


@pytest.mark.parametrize("size", ["small", "large"])
def test_removing_the_field_forgets_the_pick(few, size):
    c = few.make(size, [("Fields", "q"), ("Fields", "n")], [("n", "Max")])
    c.remove_field_from_well("Fields", "n")
    c.add_field_to_well("Fields", "n")
    assert cells(few.data(c)) == {"a": ["14"], "b": ["30"], "c": ["1"]}


@pytest.mark.parametrize("size", ["small", "large"])
def test_save_and_reopen(few, size, tmp_path):
    c = few.make(size, [("Fields", "q"), ("Fields", "n")], [("n", "Distinct count")], table_totals=True)
    path = tmp_path / "t.npa"
    assert c._save_to(path), c.statusMessage
    assert cells(few.data(c)) == {"a": ["2"], "b": ["2"], "c": ["1"]}
    again = StudioController(few.app, QSettings(str(tmp_path / "again.ini"), QSettings.Format.IniFormat))
    again._effective_app_data_dir = c._effective_app_data_dir
    if size == "large":
        c._close_project_store()
    assert again.open_project_path(path), again.statusMessage
    try:
        assert cells(few.data(again)) == {"a": ["2"], "b": ["2"], "c": ["1"]}
        assert few.totals(again) == ["Total", "5"]  # 3, 8, 10, 20, 1
    finally:
        again._dirty = False
        again._close_project_store()
        if size == "large":
            assert c.open_project_path(path), c.statusMessage


def _related(tmp_path):
    app = QApplication.instance() or QApplication([])
    controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    controller._effective_app_data_dir = lambda: str(tmp_path)
    for name, rows in (("customers", "CustomerID,Segment,Credit\nC1,Retail,10\nC2,Retail,10\nC3,Trade,30\n"),
                       ("sales", "CustomerID,Amount\nC1,5\nC1,5\nC2,9\nC3,4\nC3,\n")):
        path = tmp_path / f"{name}.csv"
        path.write_text(rows)
        assert controller._commit_import(path, file_import.parse_file(path))
    star.relate(controller)
    return app, controller


AMOUNTS = [{"g": "Retail", "v": "5"}, {"g": "Retail", "v": "5"}, {"g": "Retail", "v": "9"},
           {"g": "Trade", "v": "4"}, {"g": "Trade", "v": ""}]


def _show(c, pick, column):
    c.selectVisual("v")
    c.set_field_aggregation("Fields", column, pick)
    data = c.visualTableData("v")
    assert not data.get("error"), data
    return cells(data), c.visualTableTotals("v").get("cells")


def test_a_related_table(tmp_path):
    _app, c = _related(tmp_path)
    star.add(c, "table", "v", [("Fields", "customers", "Segment"), ("Fields", "sales", "Amount")], table_totals=True)
    bound = c._active_page()["visuals"][-1]["table_id"]
    assert bound == star.ids(c)[1]
    for pick in [*PICKS, "Sum"]:  # Sum again: two picks never share one kept answer
        expected = {g: [text(v)] for g, v in want(AMOUNTS, "v", pick, key="g").items()}
        total = ["Total", text(fold([r["v"] for r in AMOUNTS], pick))]
        assert _show(c, pick, "Amount") == (expected, total), pick
    assert c.visualFieldAggregation("Fields", "Amount") == "Sum"
    assert c.visualFieldAggregation("Fields", "Segment") == ""


def test_a_number_of_the_dimension_table_beside_a_measure_of_the_other(tmp_path):
    _app, c = _related(tmp_path)
    assert c.create_measure("Sold", "SUM(sales[Amount])", home_table_id=star.ids(c)[0]), c.statusMessage
    c.selectTable(star.table_source(c, "customers"))
    star.add(c, "table", "v", [("Fields", "customers", "Segment")], table_totals=True)
    c.selectVisual("v")
    c.add_field_to_well("Fields", "__dax_measure__:Sold")  # the number goes in after the measure, or the app refuses it
    c.selectTable(star.table_source(c, "customers"))
    c.add_field_to_well("Fields", "Credit")
    assert _show(c, "Sum", "Credit") == ({"Retail": ["19", "20"], "Trade": ["4", "30"]}, ["Total", "23", "50"])
    assert _show(c, "Average", "Credit") == (
        {"Retail": ["19", "10"], "Trade": ["4", "30"]}, ["Total", "23", "16.67"])  # (10+10+30)/3
    assert _show(c, "Distinct count", "Credit") == (
        {"Retail": ["19", "1"], "Trade": ["4", "1"]}, ["Total", "23", "2"])


def _items(item: QQuickItem) -> Iterator[QQuickItem]:
    yield item
    for child in item.childItems():
        yield from _items(child)


def test_the_fields_well_has_a_pick_button_on_number_columns_only(tmp_path):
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
        c.add_visual("table", "v", 14, 14, 300, 200)
        c.selectVisual("v")
        c.add_field_to_well("Fields", "q")
        c.add_field_to_well("Fields", "n")
        app.processEvents()

        def buttons():
            return [i for i in _items(window.contentItem()) if i.objectName() == "visualFieldAggregation" and i.isVisible()]

        assert [b.property("text") for b in buttons()] == ["Sum"]
        buttons()[0].click()
        app.processEvents()
        menu = window.findChild(QObject, "visualAggregationMenu")
        assert menu.property("fieldName") == "n" and menu.property("extraChoices") is True
        menu.chooseAggregation("Distinct count")
        app.processEvents()
        assert [b.property("text") for b in buttons()] == ["Distinct count"]
        assert cells(c.visualTableData("v")) == {"a": ["2"], "b": ["2"], "c": ["1"]}
    finally:
        c._dirty = False
        window.close()
        window.deleteLater()
        engine.deleteLater()
