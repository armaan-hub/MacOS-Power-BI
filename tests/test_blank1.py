"""BLANK1: a chart on a dimension table shows a (Blank) category for fact rows whose key matches no dimension row.

The fact rows with a blank key or an unmatched key used to be dropped from bar, line, column, pie, stacked and KPI
trend series. The tests drive StudioController._measure_visual_series directly with the same table contexts the
report builds.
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

from analytics_studio.controller import BLANK_MEMBER_LABEL, StudioController, _BlankMemberRefusal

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

    def test_real_empty_text_name_keeps_only_its_own_rows(self) -> None:
        products = PRODUCTS + [{"ProductID": "3", "Name": "", "Category": "Misc"}]
        sales = SALES + [{"ProductID": "3", "Qty": 4}]
        series = self.bars(products=products, sales=sales)
        # "" sorts before the other names; the "" bar holds only its own 4 rows, never the unmatched 10
        self.assertEqual(_pairs(series), [(BLANK_MEMBER_LABEL, 10.0), ("", 4.0), ("Alpha", 30.0), ("Beta", 5.0)])
        self.assertFalse(series[1].get("blank_member", False))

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

    def test_two_hop_unmatched_keys_refuse_the_chart(self) -> None:
        # Region (axis) <- Product <- Sales: the unmatched Sales rows sit two links from Region
        regions = [{"RegionID": "R1", "Region": "North"}]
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
        with self.assertRaises(_BlankMemberRefusal):
            self.controller._measure_visual_series(
                "Qty", "Region", None, [{"Region": "North"}],
                [region_context, product_context, self.sales_context()],
                {"region-id", "product-id", "sales-id"}, "region-id",
                stacked=False, category_model_table_id="region-id", legend_model_table_id="",
                visual_axis_values=None,
            )

    def test_one_to_one_link_with_unmatched_keys_refuses(self) -> None:
        self.relationships[0]["cardinality"] = "one_to_one"
        with self.assertRaises(_BlankMemberRefusal):
            self.bars()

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


if __name__ == "__main__":
    unittest.main()
