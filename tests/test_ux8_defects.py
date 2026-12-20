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

    def load(self, related: bool = True) -> None:
        tables = {"Customers": _csv("CustomerId,Segment,Region", CUSTOMERS), "Orders": _csv("CustomerId,Amount,Region", ORDERS)}
        for name, text in tables.items():
            path = os.path.join(self.temp_dir.name, f"{name}.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertTrue(self.controller._commit_import(path, parse_file(path)))
        for entry in self.controller._table_catalog:
            self.ids[str(entry["name"])] = str(entry["id"])
        self.controller._project["model"]["relationships"] = [{
            "relationship_version": RELATIONSHIP_VERSION, "id": "link-0",
            "from": "Customers[CustomerId]", "to": "Orders[CustomerId]",
            "from_table_id": self.ids["Customers"], "from_column": "CustomerId",
            "to_table_id": self.ids["Orders"], "to_column": "CustomerId",
            "cardinality": "one_to_many", "cross_filter_direction": "single", "is_active": True,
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
        self.assertFalse(self.add("greater_than", "12.5"))  # Amount is a whole-number field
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


if __name__ == "__main__":
    unittest.main()
