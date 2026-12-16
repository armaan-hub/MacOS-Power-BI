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

from analytics_studio.controller import StudioController, _visual_measure_binding
from analytics_studio.file_import import parse_file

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
        # the controller always supplies complete per-column filter context (the refusal guard relies on it)
        context = {"id": "sales-id", "name": "Sales", "headers": SALES_HEADERS, "rows": SALES, "filter_context_complete": True}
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


CSV_TEXT = (
    "Region,Year,Amount,Date\n"
    "East,2024,100,2024-06-01\n"
    "East,2025,110,2025-06-01\n"
    "West,2024,40,2024-06-01\n"
    "West,2025,60,2025-06-01\n"
    ",2024,5,2024-06-01\n"
)
REPORT_MEASURES = {
    "AllSelTotal": "SUMX(ALLSELECTED('Sales'), 'Sales'[Amount])",
    "HasOne": "IF(HASONEFILTER('Sales'[Region]),1,0)",
    "HasOneSum": "IF(HASONEFILTER('Sales'[Region]),SUM('Sales'[Amount]),-1)",
    "YTD": "TOTALYTD(SUM('Sales'[Amount]), 'Sales'[Date])",
    "Sum": "SUM('Sales'[Amount])",
}


class ReportVisualTests(unittest.TestCase):
    """The same fault list through the real controller: CSV import, visuals, wells, page filters, slicers, clicks."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["allsel1 report tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        csv_path = os.path.join(self.temp_dir.name, "Sales.csv")
        with open(csv_path, "w", encoding="utf-8") as handle:
            handle.write(CSV_TEXT)
        self.controller = StudioController(
            self.app,
            QSettings(os.path.join(self.temp_dir.name, "report.ini"), QSettings.Format.IniFormat),
        )
        self.assertTrue(self.controller._commit_import(csv_path, parse_file(csv_path)))
        self.table_id = self.controller._table_catalog[0]["id"]
        self.controller._project["model"]["measures"] = [
            {"name": name, "expression": expression} for name, expression in REPORT_MEASURES.items()
        ]
        self.controller.setCurrentView("Report")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def bar(self, title: str, x_column: str, measure: str) -> dict[str, float]:
        self.controller.add_visual("bar", title, 10, 10, 300, 200)
        self.controller.add_field_to_well("X-axis", x_column)
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding(measure))
        return {label: value for label, value in _pairs(self.controller._generate_dynamic_visual_series(title))}

    def test_table_rows_show_the_visual_total(self) -> None:
        self.controller.add_visual("table", "Table", 10, 10, 300, 200)
        self.controller.add_field_to_well("Fields", "Region")
        self.controller.add_field_to_well("Fields", _visual_measure_binding("AllSelTotal"))
        rows = self.controller.visualTableData("Table")["rows"]
        self.assertEqual(len(rows), 3)  # East, West and the blank group
        self.assertEqual({row["values"][-1] for row in rows}, {"315"})

    def test_matrix_cells_show_the_visual_total(self) -> None:
        self.controller.add_visual("matrix", "Matrix", 10, 10, 300, 200)
        self.controller.add_field_to_well("Rows", "Region")
        self.controller.add_field_to_well("Columns", "Year")
        self.controller.add_field_to_well("Values", _visual_measure_binding("AllSelTotal"))
        matrix = self.controller.visualMatrixData("Matrix")
        cells = {cell for row in matrix["rows"] for cell in row["values"][1:] if cell}
        self.assertEqual(cells, {"315"})
        east = next(row for row in matrix["rows"] if row["category"] == "East")
        self.assertEqual(east["values"], ["East", "315", "315"])

    def test_bar_family_sees_the_visual_total(self) -> None:
        self.assertEqual(self.bar("Bar", "Region", "AllSelTotal"), {"": 315.0, "East": 315.0, "West": 315.0})

    def test_kpi_trend_sees_the_visual_total(self) -> None:
        self.controller.add_visual("kpi", "KPI", 10, 10, 200, 200)
        self.controller.add_field_to_well("Indicator", _visual_measure_binding("AllSelTotal"))
        self.controller.add_field_to_well("Trend axis", "Year")
        data = self.controller.visualKpiData("KPI")
        self.assertEqual(data["value"], 315.0)
        self.assertEqual([point["value"] for point in data["trend"]], [315.0, 315.0])

    def test_page_filter_on_year_is_kept_by_the_visual_total(self) -> None:
        self.assertTrue(self.controller.addPageFilter(self.table_id, "Year", "2025"))
        self.assertEqual(self.bar("Bar", "Region", "AllSelTotal"), {"East": 170.0, "West": 170.0})

    def test_slicer_selection_is_kept_by_the_visual_total(self) -> None:
        self.controller.add_visual("slicer", "Slicer", 10, 10, 200, 200)
        self.controller.add_field_to_well("Fields", "Region")
        self.controller.toggle_cross_filter("Slicer", "East")
        self.assertEqual(self.bar("Bar", "Region", "AllSelTotal"), {"East": 210.0})

    def test_cross_filter_click_is_kept_by_the_visual_total(self) -> None:
        self.bar("Source", "Region", "Sum")
        self.controller.toggle_cross_filter("Source", "East")
        # grouped by Year so each group differs from the East total (a group's own value would be 100 and 110)
        self.assertEqual(self.bar("Peer", "Year", "AllSelTotal"), {"2024": 210.0, "2025": 210.0})

    def test_date_axis_keeps_the_year_page_filter(self) -> None:
        self.assertTrue(self.controller.addPageFilter(self.table_id, "Year", "2025"))
        self.controller.add_visual("bar", "Dated", 10, 10, 300, 200)
        self.controller.add_field_to_well("X-axis", "Date")
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding("AllSelTotal"))
        self.assertEqual(_pairs(self.controller._generate_dynamic_visual_series("Dated")), [("Jun", 170.0)])  # UX2.2: one year, by month

    def test_time_intelligence_on_date_axis_is_unchanged(self) -> None:
        self.controller.add_visual("bar", "YTD", 10, 10, 300, 200)
        self.controller.add_field_to_well("X-axis", "Date")
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding("YTD"))
        self.assertEqual(_pairs(self.controller._generate_dynamic_visual_series("YTD")),
                         [("2024", 145.0), ("2025", 170.0)])  # UX2.2: two years, by year

    def test_blank_group_has_one_filter_stays_true(self) -> None:
        # the blank group holds the stored "" and BLANK as one value, so HASONEFILTER is TRUE there
        self.assertEqual(self.bar("Flag", "Region", "HasOne"), {"": 1.0, "East": 1.0, "West": 1.0})
        self.assertEqual(self.bar("Flagged sum", "Region", "HasOneSum"), {"": 5.0, "East": 210.0, "West": 100.0})


if __name__ == "__main__":
    unittest.main()
