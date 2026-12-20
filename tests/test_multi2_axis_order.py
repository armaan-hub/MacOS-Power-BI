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
REGIONS_ZONE_CSV = "RegionID,Region,Zone\n1,East,North\n2,West,South\n"
STORES_CSV = "StoreID,RegionID\n10,1\n11,2\n"
STORE_SALES_CSV = "StoreID,Qty\n10,4\n11,6\n10,1\n"

CHART_TYPES = [
    "column", "bar", "stackedBar", "stackedColumn", "bar100", "column100",
    "line", "area", "stackedArea", "area100", "pie", "donut", "funnel", "treemap",
    "waterfall", "ribbon",
]
QTY = "__dax_measure__:Qty"


# UX5.5 CG-001: a text axis is sorted by the value, largest first, so the (Blank) member sits at its value (Learn, "Change how a
# chart is sorted in a Power BI report"; from docs, not measured)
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
    def load(self, tables: dict[str, str], links: list[tuple], measures: dict[str, str],
             direction: str = "single") -> None:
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
                "cardinality": cardinality, "cross_filter_direction": direction, "is_active": active,
            })
        self.controller._project["model"]["relationships"] = relationships
        self.controller._project["model"]["measures"] = [
            {"name": name, "expression": expression, "home_table_id": self.ids["Sales"]}
            for name, expression in measures.items()
        ]
        self.controller.setCurrentView("Report")

    def products_sales(self, measures: dict[str, str] | None = None, active: bool = True,
                       direction: str = "single") -> None:
        self.load(
            {"Products": PRODUCTS_CSV, "Sales": SALES_CSV},
            [("Products", "ProductID", "Sales", "ProductID", "one_to_many", active)],
            measures or {"Qty": "SUM('Sales'[Qty])"},
            direction,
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

    def pairs(self, title: str) -> list[tuple[object, object]]:
        return [(item["label"], item["value"]) for item in self.series(title)]

    def remove_and_readd(self, title: str, table: str, old: str, new: str, well: str = "X-axis") -> None:
        self.controller.selectVisual(title)
        self.controller.remove_field_from_well(well, old)
        self.select(table)
        self.controller.selectVisual(title)
        self.controller.add_field_to_well(well, new)

    def visual(self, title: str) -> dict[str, object]:
        page = self.controller._active_page()
        return next(item for item in page["visuals"] if item.get("title") == title)

    # ----- tests -----
    def test_both_orders_give_identical_series_for_each_chart_type(self) -> None:
        self.products_sales()
        for v_type in CHART_TYPES:
            with self.subTest(chart=v_type):
                category_well = "Legend" if v_type in {"pie", "donut"} else "X-axis"  # UX2.2: a pie's category well
                self.axis_first(v_type, f"A {v_type}", "Name", axis_well=category_well)
                self.measure_first(v_type, f"M {v_type}", "Name", axis_well=category_well)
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

    def test_related_x_axis_is_stored_as_a_related_binding_and_groups_through_the_relationship(self) -> None:
        # UX8.2 D27 (expectation change, rule 6): a visual that holds a plain column of the measure table used to refuse a
        # related-table axis; it now groups that column through the saved relationship (plain-Python join below). The refusal stays
        # where no relationship joins the tables (tests/test_ux8_defects.py test_no_relationship_keeps_the_refusal_text).
        self.products_sales()
        self.select("Sales")
        self.controller.add_visual("bar", "Mixed", 10, 10, 300, 200)
        self.controller.add_field_to_well("Y-axis", "Qty")
        self.controller.selectVisual("Mixed")
        self.select("Products")
        self.controller.add_field_to_well("X-axis", "Name")
        self.assertEqual(self.visual("Mixed")["fields"].get("X-axis", []), [{"column": "Name", "table_id": self.ids["Products"]}])
        self.assertEqual(self.visual("Mixed")["table_id"], self.ids["Sales"])
        # SALES_CSV rows (ProductID, Qty): 1/10, 1/20, 2/5, blank/7, 9/3; Products: 1 = Alpha, 2 = Beta
        self.assertEqual({item["label"]: item["value"] for item in self.series("Mixed")}, {"Alpha": 30.0, "Beta": 5.0, "(Blank)": 10.0})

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

    def test_removing_axis_keeps_the_axis_table_binding(self) -> None:
        # as on base e67665c: removing the axis leaves the binding alone and the chart empty
        self.products_sales()
        self.measure_first("bar", "Removed", "Name")
        self.assertEqual(self.visual("Removed")["table_id"], self.ids["Products"])
        self.controller.selectVisual("Removed")
        self.controller.remove_field_from_well("X-axis", "Name")
        self.assertEqual(self.visual("Removed")["table_id"], self.ids["Products"])
        self.assertEqual(self.pairs("Removed"), [])
        self.remove_and_readd("Removed", "Products", "Name", "Category")
        self.assertEqual(self.visual("Removed")["table_id"], self.ids["Products"])
        self.assertEqual(self.pairs("Removed"), [("Tools", 30.0), ("(Blank)", 10.0), ("Toys", 5.0)])

    def test_single_direction_remove_and_swap_axis(self) -> None:
        self.products_sales()
        self.axis_first("bar", "Single", "Name")
        self.assertEqual(self.pairs("Single"), [("Alpha", 30.0), ("(Blank)", 10.0), ("Beta", 5.0)])
        self.remove_and_readd("Single", "Products", "Name", "Category")
        self.assertEqual(self.pairs("Single"), [("Tools", 30.0), ("(Blank)", 10.0), ("Toys", 5.0)])
        self.assertEqual(self.visual("Single")["table_id"], self.ids["Products"])

    def test_both_direction_remove_and_swap_axis(self) -> None:
        self.products_sales(direction="both")
        self.axis_first("bar", "Both", "Name")
        self.assertEqual(self.pairs("Both"), [("Alpha", 30.0), ("(Blank)", 10.0), ("Beta", 5.0)])
        self.remove_and_readd("Both", "Products", "Name", "Category")
        self.assertEqual(self.pairs("Both"), [("Tools", 30.0), ("(Blank)", 10.0), ("Toys", 5.0)])
        self.assertEqual(self.visual("Both")["table_id"], self.ids["Products"])

    def test_two_hop_remove_and_swap_axis(self) -> None:
        self.load(
            {"Regions": REGIONS_ZONE_CSV, "Stores": STORES_CSV, "Sales": STORE_SALES_CSV},
            [
                ("Regions", "RegionID", "Stores", "RegionID", "one_to_many", True),
                ("Stores", "StoreID", "Sales", "StoreID", "one_to_many", True),
            ],
            {"Qty": "SUM('Sales'[Qty])"},
        )
        self.select("Regions")
        self.controller.add_visual("bar", "Hop", 10, 10, 300, 200)
        self.controller.add_field_to_well("X-axis", "Region")
        self.select("Sales")
        self.controller.selectVisual("Hop")
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding("Qty"))
        self.assertEqual(self.pairs("Hop"), [("West", 6.0), ("East", 5.0)])
        self.remove_and_readd("Hop", "Regions", "Region", "Zone")
        self.assertEqual(self.pairs("Hop"), [("South", 6.0), ("North", 5.0)])
        self.assertEqual(self.visual("Hop")["table_id"], self.ids["Regions"])

    def test_inactive_remove_and_swap_axis(self) -> None:
        self.products_sales(active=False)
        self.axis_first("bar", "Inactive axis", "Name")
        self.assertEqual(self.pairs("Inactive axis"), [("Alpha", 45.0), ("Beta", 45.0)])
        self.remove_and_readd("Inactive axis", "Products", "Name", "Category")
        self.assertEqual(self.pairs("Inactive axis"), [("Tools", 45.0), ("Toys", 45.0)])

    def test_unrelated_remove_and_readd_axis(self) -> None:
        self.load(
            {"Products": PRODUCTS_CSV, "Sales": SALES_CSV, "Regions": REGIONS_CSV},
            [],
            {"Qty": "SUM('Sales'[Qty])"},
        )
        self.select("Regions")
        self.controller.add_visual("bar", "Unrelated axis", 10, 10, 300, 200)
        self.controller.add_field_to_well("X-axis", "Region")
        self.select("Sales")
        self.controller.selectVisual("Unrelated axis")
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding("Qty"))
        self.assertEqual(self.pairs("Unrelated axis"), [("East", 45.0), ("West", 45.0)])
        self.remove_and_readd("Unrelated axis", "Regions", "Region", "Region")
        self.assertEqual(self.pairs("Unrelated axis"), [("East", 45.0), ("West", 45.0)])
        self.assertEqual(self.visual("Unrelated axis")["table_id"], self.ids["Regions"])

    def test_measure_first_remove_then_related_column_keeps_working(self) -> None:
        self.products_sales()
        self.measure_first("bar", "Related again", "Name")
        self.remove_and_readd("Related again", "Products", "Name", "Category")
        self.assertEqual(self.pairs("Related again"), [("Tools", 30.0), ("(Blank)", 10.0), ("Toys", 5.0)])

    def test_measure_first_remove_then_fact_column_keeps_working(self) -> None:
        self.products_sales()
        self.measure_first("bar", "Fact again", "Name")
        self.controller.selectVisual("Fact again")
        self.controller.remove_field_from_well("X-axis", "Name")
        self.select("Sales")
        self.controller.selectVisual("Fact again")
        self.controller.add_field_to_well("X-axis", "ProductID")
        self.assertEqual(self.visual("Fact again")["table_id"], self.ids["Sales"])
        # literal values from base e67665c for the same chart built axis-first on Sales
        self.assertEqual(self.pairs("Fact again"), [("1", 30.0), ("", 7.0), ("2", 5.0), ("9", 3.0)])

    def test_measure_first_both_direction_stays_refused(self) -> None:
        self.products_sales(direction="both")
        self.measure_first("bar", "Both refused", "Name")
        self.assertEqual(self.visual("Both refused")["fields"].get("X-axis", []), [])

    def test_measure_first_one_to_one_stays_refused(self) -> None:
        self.load(
            {"Products": PRODUCTS_CSV, "Sales": SALES_CSV},
            [("Products", "ProductID", "Sales", "ProductID", "one_to_one", True)],
            {"Qty": "SUM('Sales'[Qty])"},
        )
        self.measure_first("bar", "One to one refused", "Name")
        self.assertEqual(self.visual("One to one refused")["fields"].get("X-axis", []), [])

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
