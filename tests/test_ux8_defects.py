"""UX8.2: D27 chart over a relationship, D38 number filter typed as text, Subtotals / Totals switches, Navigator and Expand dialogs.

Values are plain Python on the synthetic rows below; the screens are driven through the real controller and, for the
visual checks, the real app offscreen (PNGs go to UX8_PNG_DIR, default a temp folder, never into the repo).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.relationships import RELATIONSHIP_VERSION
from tests.hide_windows import restore_style_sheet  # noqa: F401  (autouse)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PNG_DIR = os.environ.get("UX8_PNG_DIR") or os.path.join(tempfile.gettempdir(), "ux8_2_png")

CUSTOMERS = [("C1", "Retail", "East"), ("C2", "Retail", "West"), ("C3", "Wholesale", "East"), ("C4", "Online", "West")]
# CustomerId C9 matches no customer; the empty key matches none either: both are (Blank) on a Segment axis
ORDERS = [("C1", 100, "East"), ("C1", 50, "West"), ("C2", 70, "East"), ("C3", 200, "West"), ("C4", 30, "East"),
          ("C3", 25, "East"), ("C9", 11, "West"), ("", 4, "East")]


def _csv(header: str, rows: list[tuple]) -> str:
    return header + "\n" + "\n".join(",".join(str(cell) for cell in row) for row in rows) + "\n"


def plain_sums_by_segment() -> dict[str, float]:
    """Plain Python join of ORDERS to CUSTOMERS by CustomerId, summed by Segment (the Power BI relationship rule)."""
    segment = {customer[0]: customer[1] for customer in CUSTOMERS}
    totals: dict[str, float] = defaultdict(float)
    for customer_id, amount, _region in ORDERS:
        totals[segment.get(customer_id, "(Blank)")] += amount
    return dict(totals)


class ChartOverRelationshipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["ux8 defects tests"])
        for name in ("information", "warning", "critical", "question"):
            patcher = mock.patch.object(QMessageBox, name, return_value=QMessageBox.StandardButton.Ok)
            patcher.start()
            cls.addClassCleanup(patcher.stop)

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.controller = StudioController(
            self.app, QSettings(os.path.join(self.temp_dir.name, "ux8.ini"), QSettings.Format.IniFormat))
        self.ids: dict[str, str] = {}

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def load(self, related: bool = True, orientation: str = "one_to_many", active: bool = True) -> None:
        tables = {"Customers": _csv("CustomerId,Segment,Region", CUSTOMERS), "Orders": _csv("CustomerId,Amount,Region", ORDERS)}
        for name, text in tables.items():
            path = os.path.join(self.temp_dir.name, f"{name}.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertTrue(self.controller._commit_import(path, parse_file(path)))
        for entry in self.controller._table_catalog:
            self.ids[str(entry["name"])] = str(entry["id"])
        one, many = ("Customers", "Orders") if orientation == "one_to_many" else ("Orders", "Customers")
        self.controller._project["model"]["relationships"] = [{
            "relationship_version": RELATIONSHIP_VERSION, "id": "link-0",
            "from": f"{one}[CustomerId]", "to": f"{many}[CustomerId]",
            "from_table_id": self.ids[one], "from_column": "CustomerId",
            "to_table_id": self.ids[many], "to_column": "CustomerId",
            "cardinality": orientation, "cross_filter_direction": "single", "is_active": active,
        }] if related else []
        self.controller.setCurrentView("Report")

    def select(self, table: str) -> None:
        self.assertTrue(self.controller.selectTable(self.ids[table]))

    def build(self, v_type: str, title: str, order: str, dimension_well: str = "X-axis", dimension_field: str = "Segment") -> None:
        """order "value-first": Amount (Orders) goes in first, then the Customers field; "axis-first": the other way round."""
        steps = [("Orders", "Y-axis", "Amount"), ("Customers", dimension_well, dimension_field)]
        if order == "axis-first":
            steps.reverse()
        self.select(steps[0][0])
        self.controller.add_visual(v_type, title, 10, 10, 300, 200)
        self.controller.add_field_to_well(steps[0][1], steps[0][2])
        self.select(steps[1][0])
        self.controller.selectVisual(title)
        self.controller.add_field_to_well(steps[1][1], steps[1][2])

    def series(self, title: str) -> dict[str, float]:
        return {str(item["label"]): float(item["value"]) for item in self.controller.visualSeries(title)}

    def test_column_over_relationship_both_orders_match_plain_python(self) -> None:
        want = plain_sums_by_segment()
        self.assertEqual(want, {"Retail": 220.0, "Wholesale": 225.0, "Online": 30.0, "(Blank)": 15.0})
        for order in ("value-first", "axis-first"):
            with self.subTest(order=order):
                self.setUp()
                self.load()
                self.build("column", "Segment x Amount", order)
                self.assertEqual(self.series("Segment x Amount"), want)
                self.assertNotIn("bound to another table", self.controller.statusMessage)

    def test_a_relationship_saved_from_the_orders_side_works_the_same(self) -> None:
        """The Manage relationships dialog saves Orders[CustomerId] -> Customers[CustomerId] as many-to-one (D27's own relationship)."""
        want = plain_sums_by_segment()
        for order in ("value-first", "axis-first"):
            with self.subTest(order=order):
                self.setUp()
                self.load(orientation="many_to_one")
                self.build("column", "Segment x Amount", order)
                self.assertEqual(self.series("Segment x Amount"), want)

    def test_an_inactive_relationship_keeps_the_refusal_text(self) -> None:
        self.load(active=False)
        self.build("column", "Inactive", "value-first")
        self.assertIn("This visual is bound to another table", self.controller.statusMessage)

    def test_bar_line_and_pie_group_through_the_relationship(self) -> None:
        want = plain_sums_by_segment()
        for v_type, well in (("bar", "X-axis"), ("line", "X-axis"), ("pie", "Legend"), ("stackedColumn", "X-axis")):
            with self.subTest(v_type=v_type):
                self.setUp()
                self.load()
                self.build(v_type, "Related", "value-first", dimension_well=well)
                self.assertEqual(self.series("Related"), want)

    def test_legend_over_the_relationship_splits_the_columns(self) -> None:
        self.load()
        self.select("Orders")
        self.controller.add_visual("column", "Split", 10, 10, 300, 200)
        self.controller.add_field_to_well("Y-axis", "Amount")
        self.controller.add_field_to_well("X-axis", "Region")  # the Orders column of the same name stays on the fact table
        self.select("Customers")
        self.controller.selectVisual("Split")
        self.controller.add_field_to_well("Legend", "Segment")
        rows = self.controller.visualSeries("Split")
        got = {str(r["label"]): {str(s["label"]): float(s["value"]) for s in r["segments"]} for r in rows}
        segment = {c[0]: c[1] for c in CUSTOMERS}
        want: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for customer_id, amount, region in ORDERS:
            want[region][segment.get(customer_id, "(Blank)")] += amount
        for region, segments in want.items():
            for name, value in segments.items():
                self.assertEqual(got[region][name], value, (region, name))

    def test_same_column_name_in_both_tables_is_kept_apart(self) -> None:
        """Region exists in Orders and in Customers: the Customers region (over the relationship) groups the Orders amount."""
        self.load()
        self.build("column", "Region by customer", "value-first", dimension_field="Region")
        region = {c[0]: c[2] for c in CUSTOMERS}
        want: dict[str, float] = defaultdict(float)
        for customer_id, amount, _order_region in ORDERS:
            want[region.get(customer_id, "(Blank)")] += amount
        self.assertEqual(self.series("Region by customer"), dict(want))

    def test_no_relationship_keeps_the_refusal_text(self) -> None:
        self.load(related=False)
        self.build("column", "Unrelated", "value-first")
        self.assertIn("This visual is bound to another table", self.controller.statusMessage)
        page = self.controller._active_page()
        visual = next(v for v in page["visuals"] if v.get("title") == "Unrelated")
        self.assertEqual(visual["fields"].get("X-axis", []), [])

    def test_an_axis_naming_an_unrelated_table_keeps_drawing_from_the_bound_table(self) -> None:
        """No relationship: a saved X-axis naming another table is ignored and the column resolves on the bound table (as fix37)."""
        self.load(related=False)
        self.select("Orders")
        self.controller.add_visual("column", "Unrelated axis", 10, 10, 300, 200)
        self.controller.add_field_to_well("Y-axis", "Amount")
        page = self.controller._active_page()
        visual = next(v for v in page["visuals"] if v.get("title") == "Unrelated axis")
        visual["fields"]["X-axis"] = [{"table_id": self.ids["Customers"], "column": "Region"}]
        want: dict[str, float] = defaultdict(float)
        for _customer_id, amount, region in ORDERS:
            want[region] += amount
        self.assertEqual(self.series("Unrelated axis"), dict(want))

    def test_saved_binding_survives_save_and_reload(self) -> None:
        self.load()
        self.build("column", "Saved", "value-first")
        page = self.controller._active_page()
        visual = next(v for v in page["visuals"] if v.get("title") == "Saved")
        self.assertEqual(visual["table_id"], self.ids["Orders"])
        self.assertEqual(visual["fields"]["X-axis"], [{"table_id": self.ids["Customers"], "column": "Segment"}])
        self.assertEqual(visual["fields"]["Y-axis"], ["Amount"])


# ---------------------------------------------------------------------------------------------------------- D38
# the synthetic rows of tests/fixtures/ux82_old_source.csv: (Region, Product, Qty, Amount, OrderDate)
SALES = [("East", "P1", 2, 120, "2026-01-05"), ("East", "P2", 3, 80, "2026-01-17"), ("West", "P1", 2, 150, "2026-02-03"),
         ("West", "P2", 5, 60, "2026-02-20"), ("North", "P1", 3, 200, "2026-03-08"), ("North", "P2", 2, 90, "2026-03-22"),
         ("East", "P1", 5, 40, "2026-04-01"), ("West", "P2", 3, 110, "2026-04-15")]


def sums_by_region(keep) -> dict[str, float]:
    totals: dict[str, float] = defaultdict(float)
    for region, product, qty, amount, day in SALES:
        if keep(region, product, qty, amount, day):
            totals[region] += amount
    return dict(totals)


class _OldProjectBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["ux8 defects tests"])
        for name in ("information", "warning", "critical", "question"):
            patcher = mock.patch.object(QMessageBox, name, return_value=QMessageBox.StandardButton.Ok)
            patcher.start()
            cls.addClassCleanup(patcher.stop)

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.temp_dir.name)
        self.controller = StudioController(self.app, QSettings(str(self.tmp / "o.ini"), QSettings.Format.IniFormat))

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def open_old(self) -> None:
        for name in ("ux82_old_project.npa", "ux82_old_source.csv"):
            shutil.copy(FIXTURES / name, self.tmp / name)
        self.assertTrue(self.controller.open_project_path(self.tmp / "ux82_old_project.npa"), self.controller.statusMessage)

    def table_id(self) -> str:
        return str(self.controller._table_catalog[0]["id"])

    def chart(self, title: str) -> dict[str, float]:
        return {str(r["label"]): float(r["value"]) for r in self.controller.visualSeries(title)}


class TypedNumberFilterTests(_OldProjectBase):
    """D38: a number typed into the Filters pane is a number, not text."""

    def fresh_chart(self) -> None:
        self.open_old()
        self.controller.add_visual("column", "Fresh", 10, 400, 300, 200)
        self.controller.add_field_to_well("X-axis", "Region")
        self.controller.add_field_to_well("Y-axis", "Amount")
        self.controller.selectVisual("Fresh")

    def add(self, operator: str, value: str) -> bool:
        return self.controller.addVisualFilterRule("Fresh", self.table_id(), "Amount", operator, value, "", "", "and")

    def filters(self) -> list[dict]:
        page = self.controller._active_page()
        return [f for f in page.get("visual_filters", []) if f["visual_name"] == "Fresh"]

    def test_typed_value_and_list_value_filter_the_same_rows_as_plain_python(self) -> None:
        want = sums_by_region(lambda r, p, q, amount, d: amount > 100)
        self.fresh_chart()
        self.assertTrue(self.add("greater_than", "100"))
        self.assertEqual(self.chart("Fresh"), want)
        self.assertIn("Amount > 100", self.controller.statusMessage)
        self.assertNotIn("(Text)", self.controller.statusMessage)
        self.assertEqual(self.filters()[0]["clauses"], [{"operator": "greater_than", "value": "100"}])

    def test_a_list_pick_stored_as_a_text_token_becomes_the_plain_number(self) -> None:
        """The Filters pane value box takes the list entry whose text equals the typed text: that entry is a text token."""
        self.fresh_chart()
        token = next(v["value"] for v in self.controller.pageFilterValues(self.table_id(), "Amount") if v["label"] == "110")
        self.assertTrue(self.add("greater_than", token))
        self.assertEqual(self.chart("Fresh"), sums_by_region(lambda r, p, q, amount, d: amount > 110))
        self.assertEqual(self.filters()[0]["clauses"], [{"operator": "greater_than", "value": "110"}])
        self.assertNotIn("(Text)", self.controller.statusMessage)

    def test_every_ordering_operator_matches_plain_python(self) -> None:
        cases = {"greater_than": lambda a: a > 90, "greater_than_or_equal": lambda a: a >= 90,
                 "less_than": lambda a: a < 90, "less_than_or_equal": lambda a: a <= 90}
        for operator, test in cases.items():
            with self.subTest(operator=operator):
                self.tearDown()
                self.setUp()
                self.fresh_chart()
                token = next(v["value"] for v in self.controller.pageFilterValues(self.table_id(), "Amount") if v["label"] == "90")
                self.assertTrue(self.add(operator, token))
                self.assertEqual(self.chart("Fresh"), sums_by_region(lambda r, p, q, amount, d: test(amount)))

    def test_text_that_is_not_a_number_is_refused_in_words_and_no_filter_is_added(self) -> None:
        self.fresh_chart()
        before = self.chart("Fresh")
        self.assertFalse(self.add("greater_than", "abc"))
        self.assertIn("Amount is a number field", self.controller.statusMessage)
        self.assertIn("'abc' is not a whole number", self.controller.statusMessage)
        self.assertIn("filter was not applied", self.controller.statusMessage)
        self.assertEqual(self.filters(), [])
        self.assertEqual(self.chart("Fresh"), before)
        self.assertFalse(self.add("greater_than", "12,5x"))  # no number (OI-427: a fraction such as 12.5 is now accepted)
        self.assertEqual(self.filters(), [])

    def test_date_column_typed_value_is_parsed_as_a_date_and_refused_when_it_is_not(self) -> None:
        self.fresh_chart()
        good = self.controller.addVisualFilterRule("Fresh", self.table_id(), "OrderDate", "greater_than", "2026-03-01", "", "", "and")
        self.assertTrue(good, self.controller.statusMessage)
        self.assertEqual(self.chart("Fresh"), sums_by_region(lambda r, p, q, a, day: day > "2026-03-01"))
        bad = self.controller.addVisualFilterRule("Fresh", self.table_id(), "OrderDate", "greater_than", "last week", "", "", "and")
        self.assertFalse(bad)
        self.assertIn("'last week' is not one", self.controller.statusMessage)

    def test_old_saved_filters_keep_their_meaning(self) -> None:
        """tests/fixtures/ux82_old_project.npa was written by fix37 code: a text-token filter (Qty equals 2) and a plain greater-than."""
        self.open_old()
        expected = json.loads((FIXTURES / "ux82_old_expected_fix37.json").read_text(encoding="utf-8"))
        for title in ("Chart qty", "Chart amount"):
            self.assertEqual([{"label": r["label"], "value": r["value"]} for r in self.controller.visualSeries(title)], expected[title])
        self.assertEqual(self.chart("Chart qty"), sums_by_region(lambda r, p, q, a, d: q == 2))
        self.assertEqual(self.chart("Chart amount"), sums_by_region(lambda r, p, q, a, d: a > 100))


# ---------------------------------------------------------------------------------------------------------- D34 / D35
def _fmt(value: float) -> str:
    return f"{int(value):,}" if float(value).is_integer() else f"{value:,.2f}"


class TotalsSwitchTests(_OldProjectBase):
    """Format > Subtotals (matrix) and Totals (table): off keeps today's look; on adds the Total row / column = plain sums."""

    def new_visual(self, v_type: str, title: str, wells: list[tuple[str, str]]) -> dict:
        self.open_old()
        self.controller.add_visual(v_type, title, 10, 400, 400, 240)
        self.controller.selectVisual(title)
        for well, field in wells:
            self.controller.add_field_to_well(well, field)
        return next(v for v in self.controller._active_page()["visuals"] if v.get("title") == title)

    def matrix(self, title: str = "Totals matrix") -> dict:
        return self.new_visual("matrix", title, [("Rows", "Region"), ("Columns", "Product"), ("Values", "Amount")])

    def grid(self, title: str = "Totals matrix") -> tuple[list[str], dict[str, list[str]]]:
        data = self.controller.visualMatrixData(title)
        return data["columns"], {row["values"][0]: row["values"][1:] for row in data["rows"]}

    def test_matrix_default_is_off_and_draws_as_before(self) -> None:
        self.matrix()
        columns, rows = self.grid()
        self.assertEqual(columns, ["Region", "P1", "P2"])
        self.assertNotIn("Total", rows)
        for title in ("Chart qty", "Chart amount"):  # an old project: the other visuals are untouched
            self.assertTrue(self.controller.visualSeries(title))

    def test_row_and_column_subtotals_are_plain_sums(self) -> None:
        self.matrix()
        self.controller.set_visual_property("matrix_row_subtotals", True)
        self.controller.set_visual_property("matrix_column_subtotals", True)
        columns, rows = self.grid()
        self.assertEqual(columns, ["Region", "P1", "P2", "Total"])
        cell = defaultdict(float)
        for region, product, _q, amount, _d in SALES:
            cell[(region, product)] += amount
        for region in ("East", "North", "West"):
            p1, p2 = cell[(region, "P1")], cell[(region, "P2")]
            self.assertEqual(rows[region], [_fmt(p1), _fmt(p2), _fmt(p1 + p2)], region)
        p1_all = sum(a for r, p, q, a, d in SALES if p == "P1")
        p2_all = sum(a for r, p, q, a, d in SALES if p == "P2")
        self.assertEqual(rows["Total"], [_fmt(p1_all), _fmt(p2_all), _fmt(p1_all + p2_all)])
        self.assertEqual(self.controller.visualMatrixData("Totals matrix")["rows"][-1].get("total"), True)

    def test_row_subtotals_alone_add_only_the_total_row(self) -> None:
        self.matrix()
        self.controller.set_visual_property("matrix_row_subtotals", True)
        columns, rows = self.grid()
        self.assertEqual(columns, ["Region", "P1", "P2"])
        self.assertEqual(rows["Total"], [_fmt(sum(a for r, p, q, a, d in SALES if p == "P1")),
                                          _fmt(sum(a for r, p, q, a, d in SALES if p == "P2"))])

    def test_column_subtotals_alone_add_only_the_total_column(self) -> None:
        self.matrix()
        self.controller.set_visual_property("matrix_column_subtotals", True)
        columns, rows = self.grid()
        self.assertEqual(columns, ["Region", "P1", "P2", "Total"])
        self.assertNotIn("Total", rows)
        self.assertEqual(rows["East"][2], _fmt(sum(a for r, p, q, a, d in SALES if r == "East")))

    def test_average_total_is_the_average_over_the_group_not_the_average_of_averages(self) -> None:
        self.matrix("Avg matrix")
        self.controller.set_field_aggregation("Values", "Amount", "average")
        self.controller.set_visual_property("matrix_row_subtotals", True)
        self.controller.set_visual_property("matrix_column_subtotals", True)
        columns, rows = self.grid("Avg matrix")
        every = [a for r, p, q, a, d in SALES]
        self.assertEqual(rows["Total"][2], _fmt(sum(every) / len(every)))
        east = [a for r, p, q, a, d in SALES if r == "East"]
        self.assertEqual(rows["East"][2], _fmt(sum(east) / len(east)))

    def test_matrix_switches_are_saved_and_reopen(self) -> None:
        self.matrix()
        self.controller.set_visual_property("matrix_row_subtotals", True)
        self.controller.set_visual_property("matrix_column_subtotals", True)
        path = self.tmp / "saved.npa"
        self.assertTrue(self.controller._save_to(path), self.controller.statusMessage)
        self.controller = StudioController(self.app, QSettings(str(self.tmp / "again.ini"), QSettings.Format.IniFormat))
        self.assertTrue(self.controller.open_project_path(path), self.controller.statusMessage)
        columns, rows = self.grid()
        self.assertEqual(columns[-1], "Total")
        self.assertIn("Total", rows)

    def test_format_pane_card_lists_the_switches(self) -> None:
        self.matrix()
        groups = {g["name"]: g for g in self.controller.activeVisualPropertyGroups}
        keys = {p["key"]: p for p in groups["Subtotals"]["properties"]}
        self.assertEqual([keys["matrix_row_subtotals"]["label"], keys["matrix_column_subtotals"]["label"]],
                         ["Row subtotals", "Column subtotals"])
        self.assertEqual((keys["matrix_row_subtotals"]["value"], keys["matrix_column_subtotals"]["value"]), (False, False))
        self.assertNotIn("Totals", groups)
        self.assertIn("Cell elements", groups)

    def test_table_total_is_off_by_default_then_the_plain_sum(self) -> None:
        self.new_visual("table", "Totals table", [("Fields", "Region"), ("Fields", "Product"), ("Fields", "Amount")])
        self.assertEqual(self.controller.visualTableTotals("Totals table"), {})
        self.controller.set_visual_property("table_totals", True)
        cells = self.controller.visualTableTotals("Totals table")["cells"]
        self.assertEqual(cells, ["Total", "", _fmt(sum(a for r, p, q, a, d in SALES))])

    def test_table_total_covers_every_row_not_only_the_fifty_shown(self) -> None:
        # 120 rows (the table draws 50 per page): the Total must be the plain-Python sum of all 120, not of the first 50
        rows = [(f"R{i:03d}", 7 * i % 53 + i) for i in range(120)]
        path = self.tmp / "many.csv"
        path.write_text(_csv("Row,Amount", rows), encoding="utf-8")
        self.assertTrue(self.controller._commit_import(str(path), parse_file(str(path))))
        self.assertTrue(self.controller.selectTable(self.table_id()))
        self.controller.setCurrentView("Report")
        self.controller.add_visual("table", "Many rows", 10, 10, 400, 300)
        self.controller.selectVisual("Many rows")
        for field in ("Row", "Amount"):
            self.controller.add_field_to_well("Fields", field)
        self.controller.set_visual_property("table_totals", True)
        want = sum(amount for _row, amount in rows)
        self.assertGreater(want, sum(amount for _row, amount in rows[:50]))  # the first fifty alone would give another number
        cells = self.controller.visualTableTotals("Many rows")["cells"]
        self.assertEqual(cells[0], "Total")
        self.assertEqual(float(cells[1].replace(",", "")), float(want), cells)  # shown as 10215 or 10,215: the number is what is pinned

    def test_table_with_a_measure_keeps_its_total_unless_switched_off(self) -> None:
        self.open_old()
        self.controller._project["model"]["measures"] = [
            {"name": "Sum Amount", "expression": "SUM('ux82_old_source'[Amount])", "home_table_id": self.table_id()}]
        from analytics_studio.controller import _visual_measure_binding
        self.controller.add_visual("table", "Measure table", 10, 400, 400, 240)
        self.controller.selectVisual("Measure table")
        self.controller.add_field_to_well("Fields", "Region")
        self.controller.add_field_to_well("Fields", _visual_measure_binding("Sum Amount"))
        self.assertEqual(self.controller.visualTableTotals("Measure table")["cells"][1], _fmt(sum(a for *_x, a, _d in
                         [(r, p, q, a, d) for r, p, q, a, d in SALES])))
        groups = {g["name"]: g for g in self.controller.activeVisualPropertyGroups}
        self.assertTrue(groups["Totals"]["properties"][0]["value"])  # the switch shows today's look: on
        self.controller.set_visual_property("table_totals", False)
        self.assertEqual(self.controller.visualTableTotals("Measure table"), {})

    def test_old_project_matrix_and_table_are_unchanged(self) -> None:
        """The fix37 fixture's saved visuals carry no totals key: the data is what fix37 gave (ux82_old_expected_fix37.json)."""
        self.open_old()
        expected = json.loads((FIXTURES / "ux82_old_expected_fix37.json").read_text(encoding="utf-8"))
        for title in ("Matrix", "Table"):
            got = json.loads(json.dumps(self.controller.visualMatrixData(title) if title == "Matrix"
                                        else self.controller.visualTableData(title), default=str))
            self.assertEqual(got, expected[title], title)
        self.assertEqual(self.controller.visualTableTotals("Table"), {})


# ---------------------------------------------------------------------------------------------------------- E
def _png_dir() -> Path:
    path = Path(PNG_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_e_the_navigator_kind_column_is_whole_and_a_long_name_is_cut_instead(tmp_path: Path) -> None:
    """OI-039: the Name column no longer pushes the Kind column out of the tree: every Kind text fits, nothing scrolls sideways."""
    from tests.test_ux6_transfer import _book, _click_select_multiple, _click_tick, _controller as transfer_controller, _import

    import openpyxl
    from openpyxl.worksheet.table import Table

    from analytics_studio.app_theme import apply_app_theme

    app = QApplication.instance() or QApplication(["ux8 defects tests"])
    apply_app_theme(app)
    path = _book(tmp_path)
    book = openpyxl.load_workbook(path)
    extra = book.create_sheet("Long")
    extra.append(["Region", "Units"])
    extra.append(["North", 1])
    extra.add_table(Table(displayName="QuarterlyRevenueSummaryByRegionAndProductFamilyTable", ref="A1:B2"))
    book.save(path)
    controller = transfer_controller(app, tmp_path)
    seen: dict = {}

    def drive(dialog) -> None:
        _click_select_multiple(app, dialog)
        _click_tick(app, dialog, "SalesTable", "Table")
        tree = dialog.navigator_tree
        header = tree.header()
        top = tree.topLevelItem(0)
        kinds = {top.child(i).text(1) for i in range(top.childCount())}
        need_kind = max(tree.fontMetrics().horizontalAdvance(kind) for kind in kinds) + 6
        seen["kind"], seen["need"] = header.sectionSize(1), need_kind
        assert header.sectionSize(1) >= need_kind, f"Kind column {header.sectionSize(1)} px, its texts need {need_kind} px"
        right_edge = header.sectionPosition(1) + header.sectionSize(1)
        assert right_edge <= tree.viewport().width() + 1, f"Kind column ends at {right_edge}, the tree shows {tree.viewport().width()} px"
        assert not tree.horizontalScrollBar().isVisible() or tree.horizontalScrollBar().maximum() == 0
        assert dialog.grab().save(str(_png_dir() / "ux8_2_E_navigator_kind_column.png"))

    result = _import(app, controller, path, drive, expected_kind="excel")
    assert result["result"] is True, result["messages"]
    assert seen, "the Navigator was not driven"


def test_e_expand_dialog_select_all_unticks_with_a_field_and_ticks_with_the_last(tmp_path: Path) -> None:
    """OI-023: "(Select All Columns)" is ticked only while every field is ticked; it still ticks / unticks the whole list."""
    from analytics_studio.local_table_dialogs import ExpandNestedColumnDialog
    from analytics_studio.power_query_values import NestedRecord
    from PySide6.QtCore import Qt

    app = QApplication.instance() or QApplication(["ux8 defects tests"])
    dialog = ExpandNestedColumnDialog("Info", [{"Info": NestedRecord({"Name": "a", "City": "b", "Code": "c"})}])
    try:
        dialog.show()
        app.processEvents()
        assert dialog.select_all.isChecked()
        dialog.field_list.item(1).setCheckState(Qt.CheckState.Unchecked)
        assert not dialog.select_all.isChecked(), "(Select All Columns) stays ticked after a field is unticked"
        assert [dialog.field_list.item(i).checkState() for i in range(3)] == [
            Qt.CheckState.Checked, Qt.CheckState.Unchecked, Qt.CheckState.Checked]  # the box did not retick the list
        assert dialog.ok_button.isEnabled()
        dialog.field_list.item(1).setCheckState(Qt.CheckState.Checked)
        assert dialog.select_all.isChecked()
        dialog.select_all.setChecked(False)  # the box still unticks every field
        assert not dialog._checked_fields() and not dialog.ok_button.isEnabled()
        dialog.select_all.setChecked(True)
        assert dialog._checked_fields() == ["Name", "City", "Code"]
        dialog.field_list.item(0).setCheckState(Qt.CheckState.Unchecked)
        assert dialog.grab().save(str(_png_dir() / "ux8_2_E_expand_dialog_select_all.png"))
    finally:
        dialog.close()


if __name__ == "__main__":
    unittest.main()
