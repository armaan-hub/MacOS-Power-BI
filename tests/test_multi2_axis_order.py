"""MULTI2: a related-table column can open the empty category axis after the measures.

Both orders must give the same chart: measure first, then the related dimension column, must match the same chart
built axis-first. Cases that cannot be proven (no active direct one-to-many path, COUNTROWS or constant measures,
a second column) are refused. The tests drive the real StudioController through its public well methods.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio.controller import StudioController, _visual_measure_binding
from analytics_studio.file_import import parse_file
from analytics_studio.relationships import RELATIONSHIP_VERSION

PRODUCTS_CSV = "ProductID,Name,Category\n1,Alpha,Tools\n2,Beta,Toys\n"
# ProductID 9 matches no product and one key is empty: both draw as (Blank) on a product axis
SALES_CSV = "ProductID,Qty\n1,10\n1,20\n2,5\n,7\n9,3\n"
REGIONS_CSV = "RegionID,Region\n1,East\n2,West\n"
STORES_CSV = "StoreID,RegionID\n10,1\n11,2\n"
STORE_SALES_CSV = "StoreID,Qty\n10,4\n11,6\n10,1\n"

CHART_TYPES = [
    "column", "bar", "stackedBar", "stackedColumn", "bar100", "column100",
    "line", "area", "stackedArea", "area100", "pie", "donut", "funnel", "treemap",
    "waterfall", "ribbon",
]
QTY = "__dax_measure__:Qty"


class Multi2AxisOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["multi2 tests"])
        # no message box may appear during these tests
        for name in ("information", "warning", "critical", "question"):
            patcher = mock.patch.object(QMessageBox, name, return_value=QMessageBox.StandardButton.Ok)
            patcher.start()
            cls.addClassCleanup(patcher.stop)

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.controller = self.new_controller("multi2.ini")
        self.ids: dict[str, str] = {}

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def new_controller(self, name: str) -> StudioController:
        return StudioController(
            self.app, QSettings(os.path.join(self.temp_dir.name, name), QSettings.Format.IniFormat)
        )

    # ----- fixtures -----
    def load(self, tables: dict[str, str], links: list[tuple], measures: dict[str, str]) -> None:
        for name, text in tables.items():
            path = os.path.join(self.temp_dir.name, f"{name}.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertTrue(self.controller._commit_import(path, parse_file(path)))
        for entry in self.controller._table_catalog:
            self.ids[str(entry["name"])] = str(entry["id"])
        relationships = []
        for index, (one, one_col, many, many_col, cardinality, active) in enumerate(links):
            relationships.append({
                "relationship_version": RELATIONSHIP_VERSION, "id": f"link-{index}",
                "from": f"{one}[{one_col}]", "to": f"{many}[{many_col}]",
                "from_table_id": self.ids[one], "from_column": one_col,
                "to_table_id": self.ids[many], "to_column": many_col,
                "cardinality": cardinality, "cross_filter_direction": "single", "is_active": active,
            })
        self.controller._project["model"]["relationships"] = relationships
        self.controller._project["model"]["measures"] = [
            {"name": name, "expression": expression, "home_table_id": self.ids["Sales"]}
            for name, expression in measures.items()
        ]
        self.controller.setCurrentView("Report")

    def products_sales(self, measures: dict[str, str] | None = None, active: bool = True) -> None:
        self.load(
            {"Products": PRODUCTS_CSV, "Sales": SALES_CSV},
            [("Products", "ProductID", "Sales", "ProductID", "one_to_many", active)],
            measures or {"Qty": "SUM('Sales'[Qty])"},
        )

    def select(self, table: str) -> None:
        self.assertTrue(self.controller.selectTable(self.ids[table]))

    def axis_first(self, v_type: str, title: str, axis: str, measure: str = "Qty",
                   axis_well: str = "X-axis", value_well: str = "Y-axis") -> None:
        self.select("Products")
        self.controller.add_visual(v_type, title, 10, 10, 300, 200)
        self.controller.add_field_to_well(axis_well, axis)
        self.select("Sales")
        self.controller.selectVisual(title)
        self.controller.add_field_to_well(value_well, _visual_measure_binding(measure))

    def measure_first(self, v_type: str, title: str, axis: str, measure: str = "Qty",
                      axis_well: str = "X-axis", value_well: str = "Y-axis",
                      axis_table: str = "Products") -> None:
        self.select("Sales")
        self.controller.add_visual(v_type, title, 10, 10, 300, 200)
        self.controller.add_field_to_well(value_well, _visual_measure_binding(measure))
        self.controller.selectVisual(title)
        self.select(axis_table)
        self.controller.add_field_to_well(axis_well, axis)

    def series(self, title: str) -> list[dict[str, object]]:
        return self.controller.visualSeries(title)

    def visual(self, title: str) -> dict[str, object]:
        page = self.controller._active_page()
        return next(item for item in page["visuals"] if item.get("title") == title)

    # ----- tests -----
    def test_both_orders_give_identical_series_for_each_chart_type(self) -> None:
        self.products_sales()
        for v_type in CHART_TYPES:
            with self.subTest(chart=v_type):
                self.axis_first(v_type, f"A {v_type}", "Name")
                self.measure_first(v_type, f"M {v_type}", "Name")
                expected = self.series(f"A {v_type}")
                self.assertEqual(self.series(f"M {v_type}"), expected)
                self.assertTrue(expected)
                self.assertEqual(self.visual(f"M {v_type}")["table_id"], self.ids["Products"])

    def test_unmatched_keys_show_blank_member_in_both_orders(self) -> None:
        self.products_sales()
        self.axis_first("bar", "A bar", "Name")
        self.measure_first("bar", "M bar", "Name")
        labels = [item["label"] for item in self.series("M bar")]
        self.assertIn("(Blank)", labels)
        self.assertEqual(self.series("M bar"), self.series("A bar"))

    def test_combo_and_kpi_wells_give_identical_series(self) -> None:
        self.products_sales({"Qty": "SUM('Sales'[Qty])", "Line": "SUM('Sales'[Qty])"})
        self.select("Products")
        self.controller.add_visual("lineClusteredColumn", "A combo", 10, 10, 300, 200)
        self.controller.add_field_to_well("X-axis", "Name")
        self.select("Sales")
        self.controller.selectVisual("A combo")
        self.controller.add_field_to_well("Column Y-axis", _visual_measure_binding("Qty"))
        self.select("Products")
        self.controller.add_visual("lineClusteredColumn", "M combo", 10, 10, 300, 200)
        self.select("Sales")
        self.controller.add_field_to_well("Column Y-axis", _visual_measure_binding("Qty"))
        self.controller.selectVisual("M combo")
        self.select("Products")
        self.controller.add_field_to_well("X-axis", "Name")
        self.assertEqual(self.series("M combo"), self.series("A combo"))
        self.assertTrue(self.series("M combo"))

        self.select("Products")
        self.controller.add_visual("kpi", "A kpi", 10, 10, 300, 200)
        self.controller.add_field_to_well("Trend axis", "Name")
        self.select("Sales")
        self.controller.selectVisual("A kpi")
        self.controller.add_field_to_well("Indicator", _visual_measure_binding("Qty"))
        self.select("Sales")
        self.controller.add_visual("kpi", "M kpi", 10, 10, 300, 200)
        self.controller.add_field_to_well("Indicator", _visual_measure_binding("Qty"))
        self.controller.selectVisual("M kpi")
        self.select("Products")
        self.controller.add_field_to_well("Trend axis", "Name")
        self.assertEqual(self.series("M kpi"), self.series("A kpi"))

    def test_no_relationship_is_refused(self) -> None:
        self.load(
            {"Products": PRODUCTS_CSV, "Sales": SALES_CSV, "Regions": REGIONS_CSV},
            [],
            {"Qty": "SUM('Sales'[Qty])"},
        )
        self.select("Sales")
        self.controller.add_visual("bar", "Unrelated", 10, 10, 300, 200)
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding("Qty"))
        self.controller.selectVisual("Unrelated")
        self.select("Regions")
        self.controller.add_field_to_well("X-axis", "Region")
        self.assertEqual(self.visual("Unrelated")["fields"].get("X-axis", []), [])
        self.assertEqual(self.visual("Unrelated")["table_id"], self.ids["Sales"])

    def test_inactive_relationship_is_refused(self) -> None:
        self.products_sales(active=False)
        self.measure_first("bar", "Inactive", "Name")
        self.assertEqual(self.visual("Inactive")["fields"].get("X-axis", []), [])
        self.assertEqual(self.visual("Inactive")["table_id"], self.ids["Sales"])

    def test_reverse_direction_is_refused(self) -> None:
        # the one side is Sales, so a Products axis would need a many-to-one path
        self.load(
            {"Products": PRODUCTS_CSV, "Sales": SALES_CSV},
            [("Sales", "ProductID", "Products", "ProductID", "one_to_many", True)],
            {"Qty": "SUM('Sales'[Qty])"},
        )
        self.measure_first("bar", "Reverse", "Name")
        self.assertEqual(self.visual("Reverse")["fields"].get("X-axis", []), [])

    def test_two_hop_path_is_refused(self) -> None:
        self.load(
            {"Regions": REGIONS_CSV, "Stores": STORES_CSV, "Sales": STORE_SALES_CSV},
            [
                ("Regions", "RegionID", "Stores", "RegionID", "one_to_many", True),
                ("Stores", "StoreID", "Sales", "StoreID", "one_to_many", True),
            ],
            {"Qty": "SUM('Sales'[Qty])"},
        )
        self.select("Sales")
        self.controller.add_visual("bar", "Two hop", 10, 10, 300, 200)
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding("Qty"))
        self.controller.selectVisual("Two hop")
        self.select("Regions")
        self.controller.add_field_to_well("X-axis", "Region")
        self.assertEqual(self.visual("Two hop")["fields"].get("X-axis", []), [])

    def test_countrows_and_constant_measures_are_refused(self) -> None:
        self.products_sales({"Rows": "COUNTROWS('Sales')", "Const": "1", "Products count": "COUNTROWS(Products)"})
        for measure in ("Rows", "Const", "Products count"):
            with self.subTest(measure=measure):
                title = f"Refused {measure}"
                self.select("Sales")
                self.controller.add_visual("bar", title, 10, 10, 300, 200)
                self.controller.add_field_to_well("Y-axis", _visual_measure_binding(measure))
                self.controller.selectVisual(title)
                self.select("Products")
                self.controller.add_field_to_well("X-axis", "Name")
                self.assertEqual(self.visual(title)["fields"].get("X-axis", []), [])

    def test_second_column_is_refused(self) -> None:
        # a visual that already holds a column of the measure table cannot take a related-table axis
        self.products_sales()
        self.select("Sales")
        self.controller.add_visual("bar", "Mixed", 10, 10, 300, 200)
        self.controller.add_field_to_well("Y-axis", "Qty")
        self.controller.selectVisual("Mixed")
        self.select("Products")
        self.controller.add_field_to_well("X-axis", "Name")
        self.assertEqual(self.visual("Mixed")["fields"].get("X-axis", []), [])
        self.assertEqual(self.visual("Mixed")["table_id"], self.ids["Sales"])

    def test_same_table_legend_after_adopted_axis_matches_axis_first(self) -> None:
        self.products_sales()
        self.axis_first("stackedColumn", "A legend", "Name")
        self.controller.selectVisual("A legend")
        self.select("Products")
        self.controller.add_field_to_well("Legend", "Category")
        self.measure_first("stackedColumn", "M legend", "Name")
        self.controller.selectVisual("M legend")
        self.select("Products")
        self.controller.add_field_to_well("Legend", "Category")
        self.assertEqual(self.series("M legend"), self.series("A legend"))

    def test_removing_axis_restores_measure_table(self) -> None:
        self.products_sales()
        self.measure_first("bar", "Removed", "Name")
        before = self.series("Removed")
        self.controller.selectVisual("Removed")
        self.controller.remove_field_from_well("X-axis", "Name")
        self.assertEqual(self.visual("Removed")["table_id"], self.ids["Sales"])
        self.assertEqual(self.series("Removed"), [])
        self.select("Products")
        self.controller.selectVisual("Removed")
        self.controller.add_field_to_well("X-axis", "Name")
        self.assertEqual(self.series("Removed"), before)

    def test_click_filter_gives_the_same_chart_in_both_orders(self) -> None:
        outcomes = []
        for order in ("axis", "measure"):
            self.controller = self.new_controller(f"click-{order}.ini")
            self.ids = {}
            self.products_sales()
            if order == "axis":
                self.axis_first("bar", "Chart", "Name")
            else:
                self.measure_first("bar", "Chart", "Name")
            original = self.series("Chart")
            self.controller.toggle_cross_filter("Chart", "Alpha")
            filtered = (self.series("Chart"), self.controller.filterActive)
            self.controller.toggle_cross_filter("Chart", "Alpha")
            self.assertEqual(self.series("Chart"), original)
            outcomes.append(filtered)
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertTrue(outcomes[0][1])

    def test_save_and_reopen_keep_the_chart(self) -> None:
        self.products_sales()
        self.measure_first("column", "Saved", "Name")
        expected = self.series("Saved")
        project_path = os.path.join(self.temp_dir.name, "multi2.npa")
        self.assertTrue(self.controller._save_to(project_path))
        reopened = self.new_controller("multi2_reopen.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual(reopened.visualSeries("Saved"), expected)
        self.assertTrue(expected)


if __name__ == "__main__":
    unittest.main()
