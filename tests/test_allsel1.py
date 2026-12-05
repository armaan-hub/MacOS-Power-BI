"""ALLSELECTED inside a visual: the visual's own grouping is a context transition, not a filter ALLSELECTED sees.

Each row of the fault list is checked under no filter, a page filter, a slicer, a cross-filter click and a visual
filter. The engine receives the last three as column filters on the table, so they are exercised the same way.
"""

from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController

SALES = [
    {"Region": "East", "Year": "2024", "Amount": 100, "ProductID": "1"},
    {"Region": "East", "Year": "2025", "Amount": 110, "ProductID": "2"},
    {"Region": "West", "Year": "2024", "Amount": 40, "ProductID": "1"},
    {"Region": "West", "Year": "2025", "Amount": 60, "ProductID": "2"},
]
PRODUCT = [{"ProductID": "1", "Category": "Tools"}, {"ProductID": "2", "Category": "Toys"}]
CATEGORY = {"1": "Tools", "2": "Toys"}
SALES_HEADERS = ["Region", "Year", "Amount", "ProductID"]

# measure name -> DAX; the rows of the fault list plus the forms that must not change
MEASURES = {
    "Sum": "SUM('Sales'[Amount])",
    "AllSelTotal": "SUMX(ALLSELECTED('Sales'), 'Sales'[Amount])",
    "AllSelCalc": "CALCULATE(SUM('Sales'[Amount]), ALLSELECTED('Sales'))",
    "CountAllSel": "COUNTROWS(ALLSELECTED('Sales'))",
    "AllSelRegionCount": "COUNTROWS(ALLSELECTED('Sales'[Region]))",
    "AllSelRegionSum": "SUMX(ALLSELECTED('Sales'[Region]), CALCULATE(SUM('Sales'[Amount])))",
    "RegionRank": "RANKX(ALLSELECTED('Sales'[Region]), CALCULATE(SUM('Sales'[Amount])))",
    "AllSelCatTotal": "CALCULATE(SUM('Sales'[Amount]), ALLSELECTED('Product'[Category]))",
    "AllTotal": "CALCULATE(SUM('Sales'[Amount]), ALL('Sales'))",
    "AllRegion": "CALCULATE(SUM('Sales'[Amount]), ALL('Sales'[Region]))",
    "Filtered": "IF(ISFILTERED('Sales'[Region]), 1, 0)",
    "SelVal": "SELECTEDVALUE('Sales'[Year], 0)",
    "KeepFilters": "CALCULATE(SUM('Sales'[Amount]), KEEPFILTERS(ALL('Sales'[Region])))",
}


def _pairs(series: list[dict[str, object]]) -> list[tuple[str, float]]:
    return [(str(item["label"]), float(item["value"])) for item in series]


class AllSelectedVisualGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["allsel1 tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.controller = StudioController(
            self.app,
            QSettings(os.path.join(self.temp_dir.name, "allsel1.ini"), QSettings.Format.IniFormat),
        )
        self.controller._project = {"model": {
            "measures": [{"name": name, "expression": expression} for name, expression in MEASURES.items()],
            "relationships": [{
                "relationship_version": 1,
                "id": "product-sales",
                "from": "Product[ProductID]",
                "to": "Sales[ProductID]",
                "from_table_id": "product-id",
                "from_column": "ProductID",
                "to_table_id": "sales-id",
                "to_column": "ProductID",
                "cardinality": "one_to_many",
                "cross_filter_direction": "single",
                "is_active": True,
            }],
        }}

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    @staticmethod
    def sales_context(rows=None, column_rows=None) -> dict:
        context = {"id": "sales-id", "name": "Sales", "headers": SALES_HEADERS, "rows": SALES}
        if rows is not None:
            context["filter_rows"] = rows
        if column_rows:
            context["filter_column_rows"] = column_rows
            context["filter_column_blank_allowed"] = {column: False for column in column_rows}
            context["filter_context_complete"] = True
        return context

    @staticmethod
    def product_context() -> dict:
        return {"id": "product-id", "name": "Product", "headers": ["ProductID", "Category"], "rows": PRODUCT}

    def series(self, measure: str, group_column: str, visual_rows, sales_context: dict, *, product: bool = False):
        table_context = [sales_context, self.product_context()]
        return _pairs(self.controller._measure_visual_series(
            measure,
            group_column,
            None,
            visual_rows,
            table_context,
            {"sales-id", "product-id"} if product else {"sales-id"},
            "product-id" if product else "sales-id",
            stacked=False,
            category_model_table_id="product-id" if product else "sales-id",
            legend_model_table_id="",
            visual_axis_values=None,
        ))

    def test_no_filter_bar_family_sees_the_whole_visual(self) -> None:
        by_region = [dict(row) for row in SALES]
        self.assertEqual(self.series("AllSelTotal", "Region", by_region, self.sales_context()),
                         [("East", 310.0), ("West", 310.0)])
        self.assertEqual(self.series("AllSelCalc", "Region", by_region, self.sales_context()),
                         [("East", 310.0), ("West", 310.0)])
        self.assertEqual(self.series("CountAllSel", "Region", by_region, self.sales_context()),
                         [("East", 4.0), ("West", 4.0)])
        self.assertEqual(self.series("AllSelRegionCount", "Region", by_region, self.sales_context()),
                         [("East", 2.0), ("West", 2.0)])
        self.assertEqual(self.series("AllSelRegionSum", "Region", by_region, self.sales_context()),
                         [("East", 310.0), ("West", 310.0)])
        self.assertEqual(self.series("RegionRank", "Region", by_region, self.sales_context()),
                         [("East", 1.0), ("West", 2.0)])
        self.assertEqual(self.series("Sum", "Region", by_region, self.sales_context()),
                         [("East", 210.0), ("West", 100.0)])

    def test_grouping_by_year_keeps_the_whole_total(self) -> None:
        self.assertEqual(self.series("AllSelTotal", "Year", SALES, self.sales_context()),
                         [("2024", 310.0), ("2025", 310.0)])
        self.assertEqual(self.series("Sum", "Year", SALES, self.sales_context()),
                         [("2024", 140.0), ("2025", 170.0)])

    def test_cross_table_group_on_a_related_column_sees_the_whole_visual(self) -> None:
        by_category = [dict(row, Category=CATEGORY[row["ProductID"]]) for row in SALES]
        self.assertEqual(self.series("AllSelTotal", "Category", by_category, self.sales_context(), product=True),
                         [("Tools", 310.0), ("Toys", 310.0)])
        self.assertEqual(self.series("CountAllSel", "Category", by_category, self.sales_context(), product=True),
                         [("Tools", 4.0), ("Toys", 4.0)])
        self.assertEqual(self.series("Sum", "Category", by_category, self.sales_context(), product=True),
                         [("Tools", 140.0), ("Toys", 170.0)])

    def test_page_filter_on_year_is_kept_by_the_visual_total(self) -> None:
        y2025 = [row for row in SALES if row["Year"] == "2025"]
        context = self.sales_context(rows=y2025, column_rows={"Year": frozenset({1, 3})})
        self.assertEqual(self.series("AllSelTotal", "Region", y2025, context),
                         [("East", 170.0), ("West", 170.0)])
        self.assertEqual(self.series("AllSelRegionSum", "Region", y2025, context),
                         [("East", 170.0), ("West", 170.0)])
        self.assertEqual(self.series("AllSelRegionCount", "Region", y2025, context),
                         [("East", 2.0), ("West", 2.0)])
        self.assertEqual(self.series("RegionRank", "Region", y2025, context),
                         [("East", 1.0), ("West", 2.0)])
        self.assertEqual(self.series("Sum", "Region", y2025, context),
                         [("East", 110.0), ("West", 60.0)])

    def test_slicer_and_cross_filter_click_on_region_are_kept_by_the_visual_total(self) -> None:
        east = [row for row in SALES if row["Region"] == "East"]
        context = self.sales_context(rows=east, column_rows={"Region": frozenset({0, 1})})
        self.assertEqual(self.series("AllSelTotal", "Year", east, context),
                         [("2024", 210.0), ("2025", 210.0)])
        self.assertEqual(self.series("AllSelRegionCount", "Year", east, context),
                         [("2024", 1.0), ("2025", 1.0)])

    def test_visual_filter_on_year_is_kept_by_the_visual_total(self) -> None:
        y2024 = [row for row in SALES if row["Year"] == "2024"]
        context = self.sales_context(rows=y2024, column_rows={"Year": frozenset({0, 2})})
        self.assertEqual(self.series("AllSelTotal", "Region", y2024, context),
                         [("East", 140.0), ("West", 140.0)])
        self.assertEqual(self.series("AllSelRegionCount", "Region", y2024, context),
                         [("East", 2.0), ("West", 2.0)])

    def test_date_axis_keeps_the_year_page_filter(self) -> None:
        # grouping by a date key must not remove the page filter on another column of its table (wiped transition)
        dated = [dict(row, Date="2024-06-01" if row["Year"] == "2024" else "2025-06-01") for row in SALES]
        y2025 = [row for row in dated if row["Year"] == "2025"]
        context = self.sales_context(rows=y2025, column_rows={"Year": frozenset({1, 3})})
        context["headers"] = SALES_HEADERS + ["Date"]
        context["rows"] = dated
        context["column_types"] = {"Date": "date"}
        context["date_column"] = "Date"
        self.assertEqual(self.series("AllSelTotal", "Date", y2025, context),
                         [("2025-06-01", 170.0)])
        self.assertEqual(self.series("Sum", "Date", y2025, context),
                         [("2025-06-01", 170.0)])

    def test_unchanged_forms_keep_their_values(self) -> None:
        by_region = [dict(row) for row in SALES]
        self.assertEqual(self.series("AllSelCatTotal", "Region", by_region, self.sales_context()),
                         [("East", 210.0), ("West", 100.0)])
        self.assertEqual(self.series("AllTotal", "Region", by_region, self.sales_context()),
                         [("East", 310.0), ("West", 310.0)])
        self.assertEqual(self.series("AllRegion", "Region", by_region, self.sales_context()),
                         [("East", 310.0), ("West", 310.0)])
        self.assertEqual(self.series("Filtered", "Region", by_region, self.sales_context()),
                         [("East", 1.0), ("West", 1.0)])
        self.assertEqual(self.series("SelVal", "Year", SALES, self.sales_context()),
                         [("2024", 2024.0), ("2025", 2025.0)])
        self.assertEqual(self.series("KeepFilters", "Region", by_region, self.sales_context()),
                         [("East", 210.0), ("West", 100.0)])


if __name__ == "__main__":
    unittest.main()
