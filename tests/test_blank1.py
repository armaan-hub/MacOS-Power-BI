"""BLANK1: a chart on a dimension table shows a (Blank) category for fact rows whose key matches no dimension row.

The fact rows with a blank key or an unmatched key used to be dropped from bar, line, column, pie, stacked and KPI
trend series. The tests drive StudioController._measure_visual_series directly with the same table contexts the
report builds. Literal series in the "as before" tests were recorded on d96b3d2, the commit before the feature.
"""

from __future__ import annotations

import copy
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.measures import MeasureError

BLANK_MEMBER_LABEL = "(Blank)"  # literal, so the file also imports without the feature
PRODUCTS = [
    {"ProductID": "1", "Name": "Alpha", "Category": "Tools"},
    {"ProductID": "2", "Name": "Beta", "Category": "Toys"},
]
# two unmatched rows: ProductID "9" matches no product, and one row has no product key
SALES = [
    {"ProductID": "1", "Qty": 10},
    {"ProductID": "1", "Qty": 20},
    {"ProductID": "2", "Qty": 5},
    {"ProductID": None, "Qty": 7},
    {"ProductID": "9", "Qty": 3},
]
MEASURES = {
    "Qty": "SUM('Sales'[Qty])",
    "Const": "1",
    "Rows": "COUNTROWS('Sales')",
}
PRODUCT_LINK = {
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
}


def _pairs(series: list[dict[str, object]]) -> list[tuple[str, float]]:
    return [(str(item["label"]), float(item["value"])) for item in series]


class BlankMemberTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["blank1 tests"])
        # no message box may appear during these tests
        for name in ("information", "warning", "critical", "question"):
            patcher = mock.patch.object(QMessageBox, name, return_value=QMessageBox.StandardButton.Ok)
            patcher.start()
            cls.addClassCleanup(patcher.stop)

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.controller = StudioController(
            self.app,
            QSettings(os.path.join(self.temp_dir.name, "blank1.ini"), QSettings.Format.IniFormat),
        )
        self.relationships = [copy.deepcopy(PRODUCT_LINK)]
        self.controller._project = {"model": {
            "measures": [{"name": name, "expression": expression} for name, expression in MEASURES.items()],
            "relationships": self.relationships,
        }}

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    # ----- helpers -----
    @staticmethod
    def product_context(products=None, **extra) -> dict:
        context = {
            "id": "product-id", "name": "Product", "headers": ["ProductID", "Name", "Category"],
            "rows": products if products is not None else PRODUCTS,
        }
        context.update(extra)
        return context

    @staticmethod
    def sales_context(sales=None) -> dict:
        return {"id": "sales-id", "name": "Sales", "headers": ["ProductID", "Qty"],
                "rows": sales if sales is not None else SALES}

    def bars(self, measure="Qty", *, products=None, product_extra=None, sales=None, axis="Name"):
        product = self.product_context(products, **(product_extra or {}))
        visual_rows = [dict(row) for row in (products if products is not None else PRODUCTS)]
        return self.controller._measure_visual_series(
            measure, axis, None, visual_rows, [product, self.sales_context(sales)],
            {"product-id", "sales-id"}, "product-id",
            stacked=False, category_model_table_id="product-id", legend_model_table_id="",
            visual_axis_values=None,
        )

    def stacked(self, measure="Qty", legend="Category"):
        product = self.product_context()
        visual_rows = [dict(row, **{}) for row in PRODUCTS]
        return self.controller._measure_visual_series(
            measure, "Name", legend, visual_rows, [product, self.sales_context()],
            {"product-id", "sales-id"}, "product-id",
            stacked=True, category_model_table_id="product-id", legend_model_table_id="product-id",
            visual_axis_values=None,
        )

    # ----- tests -----
    def test_bars_add_up_to_the_card_and_show_the_blank_member_first(self) -> None:
        series = self.bars()
        self.assertEqual(_pairs(series), [(BLANK_MEMBER_LABEL, 10.0), ("Alpha", 30.0), ("Beta", 5.0)])
        self.assertEqual(sum(float(item["value"]) for item in series), 45.0)  # the card: SUM over all 5 rows
        self.assertTrue(series[0].get("blank_member"))

    def test_real_empty_text_name_and_the_unmatched_rows_are_one_blank(self) -> None:
        products = PRODUCTS + [{"ProductID": "3", "Name": "", "Category": "Misc"}]
        sales = SALES + [{"ProductID": "3", "Qty": 4}]
        series = self.bars(products=products, sales=sales)
        # UX31.B1 OI-805: the "" name's own 4 rows and the unmatched 10 are one (Blank) bar, which can be clicked
        self.assertEqual(_pairs(series), [(BLANK_MEMBER_LABEL, 14.0), ("Alpha", 30.0), ("Beta", 5.0)])
        self.assertFalse(series[0].get("blank_member", False))

    def test_filter_on_the_same_column_hides_the_blank_member(self) -> None:
        series = self.bars(product_extra={"filter_column_blank_allowed": {"Name": False}})
        self.assertEqual(_pairs(series), [("Alpha", 30.0), ("Beta", 5.0)])

    def test_filter_on_another_column_that_allows_blank_keeps_the_blank_member(self) -> None:
        series = self.bars(product_extra={"filter_column_blank_allowed": {"Category": True}})
        self.assertEqual(_pairs(series)[0], (BLANK_MEMBER_LABEL, 10.0))

    def test_filter_on_another_column_that_excludes_blank_hides_the_blank_member(self) -> None:
        series = self.bars(product_extra={"filter_column_blank_allowed": {"Category": False}})
        self.assertEqual(_pairs(series), [("Alpha", 30.0), ("Beta", 5.0)])

    def test_constant_measure_has_no_phantom_member_without_unmatched_keys(self) -> None:
        matched = [row for row in SALES if row["ProductID"] in {"1", "2"}]
        self.assertEqual(_pairs(self.bars("Const", sales=matched)), [("Alpha", 1.0), ("Beta", 1.0)])

    def test_inactive_relationship_adds_nothing(self) -> None:
        # with the link inactive the engine answers per product without the link (the existing answer, unchanged)
        self.relationships[0]["is_active"] = False
        series = self.bars()
        self.assertNotIn(BLANK_MEMBER_LABEL, [label for label, _ in _pairs(series)])
        self.assertFalse(any(item.get("blank_member") for item in series))

    def test_no_unmatched_keys_gives_the_same_series_as_before(self) -> None:
        matched = [row for row in SALES if row["ProductID"] in {"1", "2"}]
        self.assertEqual(_pairs(self.bars(sales=matched)), [("Alpha", 30.0), ("Beta", 5.0)])

    def test_clicking_the_blank_member_does_nothing(self) -> None:
        self.controller._blank_member_visuals.add("Bar")
        self.controller.toggle_cross_filter("Bar", BLANK_MEMBER_LABEL)
        self.assertEqual(self.controller._cross_filters, {})
        self.assertIn("(Blank)", self.controller._status_message)

    def test_stacked_legend_from_the_same_table_has_the_blank_member_on_both_axes(self) -> None:
        series = self.stacked()
        labels = [item["label"] for item in series]
        self.assertEqual(labels[0], BLANK_MEMBER_LABEL)
        blank = series[0]
        self.assertEqual(float(blank["value"]), 10.0)
        self.assertTrue(blank.get("blank_member"))
        self.assertEqual([segment["label"] for segment in blank["segments"]], [BLANK_MEMBER_LABEL])

    def two_hop(self, region: str) -> list[dict[str, object]]:
        # Region (axis) <- Product <- Sales: the unmatched Sales rows sit two links from Region
        regions = [{"RegionID": "R1", "Region": region}]
        products = [{"RegionID": "R1", "ProductID": "1", "Name": "Alpha", "Category": "Tools"}]
        self.relationships.clear()
        self.relationships.extend([
            {**PRODUCT_LINK, "id": "region-product", "from": "Region[RegionID]", "to": "Product[RegionID]",
             "from_table_id": "region-id", "from_column": "RegionID", "to_table_id": "product-id",
             "to_column": "RegionID"},
            {**PRODUCT_LINK, "id": "product-sales", "from_table_id": "product-id",
             "from_column": "ProductID", "to_table_id": "sales-id", "to_column": "ProductID"},
        ])
        region_context = {"id": "region-id", "name": "Region", "headers": ["RegionID", "Region"], "rows": regions}
        product_context = {"id": "product-id", "name": "Product", "headers": ["RegionID", "ProductID", "Name", "Category"],
                           "rows": products}
        return self.controller._measure_visual_series(
            "Qty", "Region", None, [{"Region": region}],
            [region_context, product_context, self.sales_context()],
            {"region-id", "product-id", "sales-id"}, "region-id",
            stacked=False, category_model_table_id="region-id", legend_model_table_id="",
            visual_axis_values=None,
        )

    def test_two_hop_unmatched_keys_draw_as_before(self) -> None:
        self.assertEqual(self.two_hop("North"), [{"label": "North", "value": 45.0}])

    def test_two_hop_empty_name_draws_as_before(self) -> None:
        self.assertEqual(self.two_hop(""), [{"label": "", "value": 45.0}])

    def test_one_to_one_link_over_repeated_keys_fails_as_before(self) -> None:
        self.relationships[0]["cardinality"] = "one_to_one"
        with self.assertRaisesRegex(MeasureError, "Sales\\[ProductID\\] no longer has unique values"):
            self.bars()

    def test_single_group_empty_name_value_is_as_before(self) -> None:
        # the matrix, table and map paths ask for one group without a (Blank) member: "" still takes the unmatched rows
        products = PRODUCTS + [{"ProductID": "3", "Name": "", "Category": "Misc"}]
        value = self.controller._measure_value_for_visual_group(
            "Qty", [self.product_context(products), self.sales_context(SALES + [{"ProductID": "3", "Qty": 4}])],
            {"product-id", "sales-id"}, {"Name": ""}, "product-id",
        )
        self.assertEqual(value, 14)

    def test_two_hop_with_own_unmatched_keys_does_not_refuse(self) -> None:
        # Region has its own unmatched key (its CountryID matches no Country row), so the two-hop answer is not refused
        countries = [{"CountryID": "C1"}]
        regions = [{"RegionID": "R1", "Region": "North", "CountryID": "C9"}]
        products = [{"RegionID": "R1", "ProductID": "1", "Name": "Alpha", "Category": "Tools"}]
        self.relationships.clear()
        self.relationships.extend([
            {**PRODUCT_LINK, "id": "country-region", "from": "Country[CountryID]", "to": "Region[CountryID]",
             "from_table_id": "country-id", "from_column": "CountryID", "to_table_id": "region-id",
             "to_column": "CountryID"},
            {**PRODUCT_LINK, "id": "region-product", "from": "Region[RegionID]", "to": "Product[RegionID]",
             "from_table_id": "region-id", "from_column": "RegionID", "to_table_id": "product-id",
             "to_column": "RegionID"},
            {**PRODUCT_LINK, "id": "product-sales", "from_table_id": "product-id",
             "from_column": "ProductID", "to_table_id": "sales-id", "to_column": "ProductID"},
        ])
        contexts = [
            {"id": "country-id", "name": "Country", "headers": ["CountryID"], "rows": countries},
            {"id": "region-id", "name": "Region", "headers": ["RegionID", "Region", "CountryID"], "rows": regions},
            {"id": "product-id", "name": "Product", "headers": ["RegionID", "ProductID", "Name", "Category"],
             "rows": products},
            self.sales_context(),
        ]
        series = self.controller._measure_visual_series(
            "Qty", "Region", None, [{"Region": "North"}], contexts,
            {"region-id", "product-id", "sales-id", "country-id"}, "region-id",
            stacked=False, category_model_table_id="region-id", legend_model_table_id="",
            visual_axis_values=None,
        )
        self.assertNotIn(BLANK_MEMBER_LABEL, [label for label, _ in _pairs(series)])

    def test_sort_by_column_order_of_real_categories_is_unchanged(self) -> None:
        # the blank member sits first; the real categories keep the order they have without unmatched keys
        with_blank = [label for label, _ in _pairs(self.bars())][1:]
        without = [label for label, _ in _pairs(self.bars(sales=[row for row in SALES if row["ProductID"] == "1"]
                                                       + [row for row in SALES if row["ProductID"] == "2"]))]
        self.assertEqual(with_blank, without)

    def test_no_blank_member_when_the_axis_has_a_stored_blank_name(self) -> None:
        products = PRODUCTS + [{"ProductID": "4", "Name": None, "Category": "Misc"}]
        series = self.bars(products=products)
        self.assertFalse(any(item.get("blank_member") for item in series))
        # the stored blank name already holds the unmatched rows: the chart total still matches the card (45)
        self.assertEqual(sum(float(item["value"]) for item in series), 45.0)


# ----- BLANK1 fix round: the same items through the real controller (CSV import, relationships, visuals) -----
from analytics_studio.controller import _visual_measure_binding  # noqa: E402
from analytics_studio.relationships import RELATIONSHIP_VERSION  # noqa: E402

PRODUCTS_CSV = "ProductID,Name,Category\n1,Alpha,Tools\n2,Beta,Toys\n"
SALES_CSV = "ProductID,Qty\n1,10\n1,20\n2,5\n,7\n9,3\n"
DATES_CSV = "DateKey,Year\n2025,2025\n2026,2026\n"


class BlankMemberReportTests(unittest.TestCase):
    """BLANK1 fix round, driven through StudioController: CSV import, relationships, visuals and wells."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["blank1 report tests"])
        for name in ("information", "warning", "critical", "question"):
            patcher = mock.patch.object(QMessageBox, name, return_value=QMessageBox.StandardButton.Ok)
            patcher.start()
            cls.addClassCleanup(patcher.stop)

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.controller = StudioController(
            self.app,
            QSettings(os.path.join(self.temp_dir.name, "blank1_report.ini"), QSettings.Format.IniFormat),
        )
        self.ids: dict[str, str] = {}

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def load(self, tables: dict[str, str], links: list[tuple], measures: dict[str, str],
             active: str = "Products") -> None:
        """tables: name -> CSV text. links: (one table, one column, many table, many column, cardinality).
        The table imported last is the one the model shows, so the active table is imported last."""
        for name, text in sorted(tables.items(), key=lambda item: item[0] == active):
            path = os.path.join(self.temp_dir.name, f"{name}.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertTrue(self.controller._commit_import(path, parse_file(path)))
        for entry in self.controller._table_catalog:
            self.ids[str(entry["name"])] = str(entry["id"])
        relationships = []
        for index, (one, one_col, many, many_col, cardinality) in enumerate(links):
            relationships.append({
                "relationship_version": RELATIONSHIP_VERSION, "id": f"link-{index}",
                "from": f"{one}[{one_col}]", "to": f"{many}[{many_col}]",
                "from_table_id": self.ids[one], "from_column": one_col,
                "to_table_id": self.ids[many], "to_column": many_col,
                "cardinality": cardinality, "cross_filter_direction": "single", "is_active": True,
            })
        self.controller._project["model"]["relationships"] = relationships
        self.controller._project["model"]["measures"] = [
            {"name": name, "expression": expression} for name, expression in measures.items()
        ]
        self.controller.setCurrentView("Report")

    def products_sales(self, sales_csv: str = SALES_CSV, extra_tables=None, extra_links=(), measures=None,
                       active: str = "Products") -> None:
        tables = {"Products": PRODUCTS_CSV, "Sales": sales_csv, **(extra_tables or {})}
        links = [("Products", "ProductID", "Sales", "ProductID", "one_to_many"), *extra_links]
        self.load(tables, links, measures or {"Qty": "SUM('Sales'[Qty])"}, active=active)

    def bar(self, title: str, axis: str, measure: str = "Qty", legend: str | None = None,
            v_type: str = "bar") -> str:
        visual_id = self.controller.add_visual(v_type, title, 10, 10, 300, 200)
        self.controller.add_field_to_well("X-axis", axis)
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding(measure))
        if legend:
            self.controller.add_field_to_well("Legend", legend)
        return visual_id

    def series(self, title: str, **kwargs):
        return self.controller._generate_dynamic_visual_series(title, **kwargs)

    def pairs(self, title: str) -> dict[str, float]:
        return {str(item["label"]): float(item["value"]) for item in self.series(title)}

    # item 1: the walk goes only from the axis table down
    def test_star_with_a_blank_date_key_still_draws_the_product_bars(self) -> None:
        sales = "ProductID,DateKey,Qty\n1,2025,10\n1,,20\n2,2025,12\n"
        self.products_sales(sales, extra_tables={"Dates": DATES_CSV},
                            extra_links=[("Dates", "DateKey", "Sales", "DateKey", "one_to_many")])
        self.controller._project["model"]["relationships"][1]["from_column"] = "DateKey"
        self.bar("Star", "Name")
        self.assertEqual(self.pairs("Star"), {"Alpha": 30.0, "Beta": 12.0})

    TWO_DIMENSION_SALES = "ProductID,DateKey,Qty\n1,2025,10\n1,2025,20\n2,2025,12\n,2025,7\n1,9,3\n"

    def test_products_chart_gets_its_blank_member_when_dates_also_have_unmatched_keys(self) -> None:
        self.products_sales(self.TWO_DIMENSION_SALES, extra_tables={"Dates": DATES_CSV},
                            extra_links=[("Dates", "DateKey", "Sales", "DateKey", "one_to_many")],
                            active="Products")
        self.bar("By product", "Name")
        self.assertEqual(self.pairs("By product")[BLANK_MEMBER_LABEL], 7.0)

    def test_dates_chart_gets_its_blank_member_when_products_also_have_unmatched_keys(self) -> None:
        self.products_sales(self.TWO_DIMENSION_SALES, extra_tables={"Dates": DATES_CSV},
                            extra_links=[("Dates", "DateKey", "Sales", "DateKey", "one_to_many")],
                            active="Dates")
        self.bar("By year", "Year")
        self.assertEqual(self.pairs("By year")[BLANK_MEMBER_LABEL], 3.0)

    def test_products_to_returns_from_stores_does_not_refuse(self) -> None:
        returns = "ProductID,StoreID,Qty\n1,S1,4\n2,S1,6\n1,,9\n"
        self.load(
            {"Products": PRODUCTS_CSV, "Returns": returns, "Stores": "StoreID\nS1\n"},
            [("Products", "ProductID", "Returns", "ProductID", "one_to_many"),
             ("Stores", "StoreID", "Returns", "StoreID", "one_to_many")],
            {"Qty": "SUM('Returns'[Qty])"},
        )
        self.bar("Returns by product", "Name")
        self.assertEqual(self.pairs("Returns by product"), {"Alpha": 13.0, "Beta": 6.0})  # Alpha: 4 + 9 (blank store)
        self.assertEqual(self.controller.visualErrorMessage("Returns by product"), "")

    # item 2: a one-to-one link refuses only when the other table has keys that match no axis row
    def test_one_to_one_with_a_product_lacking_a_detail_row_draws_as_before(self) -> None:
        sales = "ProductID,Qty\n1,10\n2,5\n"
        self.products_sales(
            sales, extra_tables={"Detail": "ProductID,Note\n1,x\n"},
            extra_links=[("Products", "ProductID", "Detail", "ProductID", "one_to_one")],
        )
        self.bar("With detail", "Name")
        self.assertEqual(self.pairs("With detail"), {"Alpha": 10.0, "Beta": 5.0})
        self.assertEqual(self.controller.visualErrorMessage("With detail"), "")

    def test_one_to_one_with_detail_rows_matching_no_product_draws_as_before(self) -> None:
        self.products_sales(
            "ProductID,Qty\n1,10\n2,5\n", extra_tables={"Detail": "ProductID,Note\n1,x\n9,y\n"},
            extra_links=[("Products", "ProductID", "Detail", "ProductID", "one_to_one")],
            measures={"Qty": "COUNTROWS('Detail')"},
        )
        self.bar("Orphan detail", "Name")
        self.assertEqual(self.controller.visualErrorMessage("Orphan detail"), "")  # read before any series
        self.assertEqual(self.series("Orphan detail"), [{"label": "Alpha", "value": 1.0}])

    def test_one_to_one_with_extra_detail_row_draws_and_bars_add_up_to_the_card(self) -> None:
        self.products_sales(
            "ProductID,Qty\n1,10\n2,5\n", extra_tables={"Detail": "ProductID,Note\n1,x\n2,y\n99,z\n"},
            extra_links=[("Products", "ProductID", "Detail", "ProductID", "one_to_one")],
        )
        self.bar("Extra detail draws", "Name")
        self.assertEqual(self.controller.visualErrorMessage("Extra detail draws"), "")
        self.assertEqual(self.pairs("Extra detail draws"), {"Alpha": 10.0, "Beta": 5.0})
        self.assertEqual(sum(self.pairs("Extra detail draws").values()), 15.0)  # the card: SUM over all Sales rows

    # item 3: the (Blank) axis member pairs only with the (Blank) legend member
    def test_stacked_with_axis_and_legend_on_one_table_pairs_blank_with_blank_only(self) -> None:
        self.products_sales(measures={"Const": "1"})
        self.bar("Stacked", "Name", measure="Const", legend="Category", v_type="stackedBar")
        series = {str(item["label"]): item for item in self.series("Stacked")}
        self.assertEqual([s["label"] for s in series["Alpha"]["segments"]], ["Tools"])
        self.assertEqual([s["label"] for s in series["Beta"]["segments"]], ["Toys"])
        self.assertEqual([s["label"] for s in series[BLANK_MEMBER_LABEL]["segments"]], [BLANK_MEMBER_LABEL])
        self.assertEqual(float(series[BLANK_MEMBER_LABEL]["value"]), 1.0)

    # items 4 and 5: no pass may clear another pass's (Blank) flag, in either order
    def _render_blank_then_plain(self, order: str) -> None:
        """One real render (with the (Blank) member) and one render whose series has no (Blank) point."""
        self.products_sales()
        self.bar("Flagged", "Name")
        plain = [{"label": "Alpha", "value": 30.0}, {"label": "Beta", "value": 5.0}]

        def plain_pass() -> None:
            with mock.patch.object(self.controller, "_measure_visual_series", return_value=plain):
                self.series("Flagged", include_highlights=True)

        if order == "plain-first":
            plain_pass()
            self.assertIn(BLANK_MEMBER_LABEL, self.pairs("Flagged"))
        else:
            self.assertIn(BLANK_MEMBER_LABEL, self.pairs("Flagged"))
            plain_pass()
        self.assertIn("Flagged", self.controller._blank_member_visuals)
        self.controller.toggle_cross_filter("Flagged", BLANK_MEMBER_LABEL)
        self.assertEqual(self.controller._cross_filters.get("Flagged", []), [])

    def test_highlight_pass_without_blank_does_not_clear_the_flag_blank_first(self) -> None:
        self._render_blank_then_plain("blank-first")

    def test_highlight_pass_without_blank_does_not_clear_the_flag_plain_first(self) -> None:
        self._render_blank_then_plain("plain-first")

    def test_combo_line_pass_without_blank_does_not_clear_the_column_flag(self) -> None:
        self.products_sales()
        self.controller._project["model"]["measures"].append({"name": "Line", "expression": "SUM('Sales'[Qty])"})
        self.controller.add_visual("lineClusteredColumn", "Combo", 10, 10, 300, 200)
        self.controller.add_field_to_well("X-axis", "Name")
        self.controller.add_field_to_well("Column Y-axis", _visual_measure_binding("Qty"))
        self.controller.add_field_to_well("Line Y-axis", _visual_measure_binding("Line"))
        self.assertIn(BLANK_MEMBER_LABEL, self.pairs("Combo"))  # the column pass, with the (Blank) member
        plain = [{"label": "Alpha", "value": 30.0}]
        with mock.patch.object(self.controller, "_measure_visual_series", return_value=plain):
            self.series("Combo", value_well="Line Y-axis")  # the line pass has no (Blank) point
        self.assertIn("Combo", self.controller._blank_member_visuals)
        self.controller.toggle_cross_filter("Combo", BLANK_MEMBER_LABEL)
        self.assertEqual(self.controller._cross_filters.get("Combo", []), [])

    def test_deleted_visual_leaves_no_flag_for_a_new_visual_with_the_same_title(self) -> None:
        self.products_sales()
        first = self.bar("Reused title", "Name")
        self.assertIn(BLANK_MEMBER_LABEL, self.pairs("Reused title"))
        self.assertIn("Reused title", self.controller._blank_member_visuals)
        self.controller.remove_visual(first)
        self.controller.add_visual("bar", "Reused title", 10, 10, 300, 200)  # same title, no fields yet
        self.assertNotIn("Reused title", self.controller._blank_member_visuals)

    def test_kpi_trend_has_the_blank_member(self) -> None:
        self.products_sales()
        self.controller.add_visual("kpi", "Trend", 10, 10, 300, 200)
        self.controller.add_field_to_well("Trend axis", "Name")
        self.controller.add_field_to_well("Indicator", _visual_measure_binding("Qty"))
        self.assertEqual(self.pairs("Trend"), {BLANK_MEMBER_LABEL: 10.0, "Alpha": 30.0, "Beta": 5.0})

    # UX2.1: a clustered chart splits by the Legend too (one slot per legend member, empty where a category has none)
    def test_clustered_chart_with_a_legend_splits_by_the_legend(self) -> None:
        # UX5.5 CG-001: largest first, so the (Blank) member (10) sits between Alpha (30) and Beta (5) (Learn, from docs, not measured)
        self.products_sales()
        self.bar("Clustered", "Name", legend="Category")
        self.assertEqual(self.series("Clustered"), [
            {"label": "Alpha", "value": 30.0, "segments": [
                {"label": BLANK_MEMBER_LABEL, "value": 0.0, "empty": True},
                {"label": "Tools", "value": 30.0},
                {"label": "Toys", "value": 0.0, "empty": True},
            ]},
            {"label": BLANK_MEMBER_LABEL, "value": 10.0, "blank_member": True, "segments": [
                {"label": BLANK_MEMBER_LABEL, "value": 10.0},
                {"label": "Tools", "value": 0.0, "empty": True},
                {"label": "Toys", "value": 0.0, "empty": True},
            ]},
            {"label": "Beta", "value": 5.0, "segments": [
                {"label": BLANK_MEMBER_LABEL, "value": 0.0, "empty": True},
                {"label": "Tools", "value": 0.0, "empty": True},
                {"label": "Toys", "value": 5.0},
            ]},
        ])

    def foreign_binding(self, title: str, well: str, table: str, column: str) -> None:
        """A stored binding to another table (the wells themselves only offer the active table's columns)."""
        visual = next(v for v in self.controller._active_page()["visuals"] if v.get("title") == title)
        visual["fields"][well] = [{"table_id": self.ids[table], "column": column}]

    def test_stacked_chart_with_a_legend_from_another_table_draws_as_before(self) -> None:
        self.products_sales()
        self.bar("Other legend", "Name", v_type="stackedBar")
        self.foreign_binding("Other legend", "Legend", "Sales", "Qty")
        self.assertEqual(self.series("Other legend"), [
            {"label": "Alpha", "value": 30.0, "segments": [{"label": "(Blank)", "value": 30.0}]},
            {"label": "Beta", "value": 5.0, "segments": [{"label": "(Blank)", "value": 5.0}]},
        ])

    def test_axis_outside_the_visuals_table_draws_as_before(self) -> None:
        self.products_sales(active="Sales")
        self.bar("Foreign axis", "Qty")
        self.foreign_binding("Foreign axis", "X-axis", "Products", "Name")
        self.assertEqual(self.series("Foreign axis"), [{"label": "(Blank)", "value": 45.0}])  # UX6.1 CL-016: a null category is "(Blank)" on a chart axis (from docs, not measured)

    def test_empty_name_on_a_one_to_one_link_draws_as_before(self) -> None:
        # no one-to-many link, so no (Blank) member: the "" bar keeps the unmatched 3 with its own 4
        self.load(
            {"Products": "ProductID,Name\n1,Alpha\n2,\n", "Sales": "ProductID,Qty\n1,10\n2,4\n9,3\n"},
            [("Products", "ProductID", "Sales", "ProductID", "one_to_one")], {"Qty": "SUM('Sales'[Qty])"},
        )
        self.bar("Empty name", "Name")
        # UX5.5 CG-001: largest first (Learn, "Change how a chart is sorted"; from docs, not measured)
        self.assertEqual(self.series("Empty name"), [{"label": "Alpha", "value": 10.0}, {"label": "", "value": 7.0}])


if __name__ == "__main__":
    unittest.main()
