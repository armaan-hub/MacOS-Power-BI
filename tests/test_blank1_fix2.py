"""BLANK1 second fix: no extra series per render, one-to-one draws unless rows drop, walk across one-to-one, page delete."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

from analytics_studio.controller import BLANK_MEMBER_LABEL, StudioController

try:  # the report helpers of the first BLANK1 tests
    from tests import test_blank1
except ImportError:
    import test_blank1

REFUSED = "No numbers are shown"
SALES_MATCHED = "ProductID,Qty\n1,10\n2,5\n"
ONE_TO_ONE = ("Products", "ProductID", "Detail", "ProductID", "one_to_one")


def _items(item: QQuickItem):
    yield item
    for child in item.childItems():
        yield from _items(child)


class BlankMemberSecondFixTests(unittest.TestCase):
    setUpClass = test_blank1.BlankMemberReportTests.__dict__["setUpClass"]
    setUp = test_blank1.BlankMemberReportTests.setUp
    tearDown = test_blank1.BlankMemberReportTests.tearDown
    load = test_blank1.BlankMemberReportTests.load
    products_sales = test_blank1.BlankMemberReportTests.products_sales
    bar = test_blank1.BlankMemberReportTests.bar
    series = test_blank1.BlankMemberReportTests.series
    pairs = test_blank1.BlankMemberReportTests.pairs

    def detail(self, detail_csv: str, measures: dict[str, str] | None = None, active: str = "Products") -> None:
        self.products_sales(SALES_MATCHED, extra_tables={"Detail": detail_csv}, extra_links=[ONE_TO_ONE],
                            measures=measures, active=active)

    # item 1
    def _open_window(self):
        engine = QQmlEngine()
        component = QQmlComponent(engine)
        qml_path = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"
        component.loadUrl(QUrl.fromLocalFile(str(qml_path)))
        self.assertFalse(component.isError(), "\n".join(error.toString() for error in component.errors()))
        window = component.createWithInitialProperties({"studioController": self.controller})
        self.assertIsNotNone(window)
        self.addCleanup(lambda keep=(engine, component, window): window.close())  # keeps the three alive
        window.show()
        self.controller.setCurrentView("Report")
        self.app.processEvents()
        QTest.qWait(50)
        return window, component, engine

    def _count_renders(self, titles: list[str]) -> dict[str, int]:
        """Series computed per chart during one render of the real Main.qml."""
        window, *_keep = self._open_window()
        counts = {title: 0 for title in titles}
        current: list[str] = []
        generate = StudioController._generate_dynamic_visual_series
        measure_series = StudioController._measure_visual_series

        def tracking_generate(controller, visual_name, **kwargs):
            current.append(visual_name)
            try:
                return generate(controller, visual_name, **kwargs)
            finally:
                current.pop()

        def tracking_series(controller, *args, **kwargs):
            counts[current[-1]] += 1
            return measure_series(controller, *args, **kwargs)

        with mock.patch.object(StudioController, "_generate_dynamic_visual_series", tracking_generate), \
                mock.patch.object(StudioController, "_measure_visual_series", tracking_series):
            self.controller.stateChanged.emit()
            self.app.processEvents()
            QTest.qWait(50)
        return counts

    def test_one_render_computes_each_chart_series_once(self) -> None:
        self.products_sales()
        titles = ["C1", "C2", "C3", "C4"]
        for title in titles:
            self.bar(title, "Name")
        self.assertEqual(self._count_renders(titles), {title: 1 for title in titles})

    def test_one_render_of_a_refused_chart_computes_its_series_once(self) -> None:
        self.detail("ProductID,Note\n1,x\n9,y\n", measures={"Qty": "COUNTROWS('Detail')"})
        self.bar("Refused", "Name")
        self.assertEqual(self._count_renders(["Refused"]), {"Refused": 1})

    def test_first_render_of_the_real_window_shows_the_refusal(self) -> None:
        self.detail("ProductID,Note\n1,x\n9,y\n", measures={"Qty": "COUNTROWS('Detail')"})
        self.bar("First render", "Name")
        window, *_keep = self._open_window()
        card = next(item for item in _items(window.contentItem()) if item.objectName() == "chartCard_First render")
        self.assertIn(REFUSED, card.property("emptyMessage"))

    # item 2
    def test_extra_detail_row_does_not_hide_a_sales_chart(self) -> None:
        self.detail("ProductID,Note\n1,x\n2,y\n99,z\n")
        self.bar("Extra detail", "Name")
        self.assertEqual(self.controller.visualErrorMessage("Extra detail"), "")
        self.assertEqual(self.pairs("Extra detail"), {"Alpha": 10.0, "Beta": 5.0})

    def test_measure_that_reads_the_dropped_rows_refuses(self) -> None:
        self.detail("ProductID,Note\n1,x\n2,y\n99,z\n",
                    measures={"Details": "COUNTROWS(Detail)", "Twice": "[Details] * 2"})
        self.bar("Dropped", "Name", measure="Details")
        self.bar("Through a measure", "Name", measure="Twice")
        for title in ("Dropped", "Through a measure"):
            self.assertIn(REFUSED, self.controller.visualErrorMessage(title))
            self.assertEqual(self.series(title), [])

    def test_detail_axis_refuses_when_sales_rows_would_drop(self) -> None:
        self.detail("ProductID,Note\n1,x\n", active="Detail")
        self.bar("By note", "Note")
        self.assertIn(REFUSED, self.controller.visualErrorMessage("By note"))
        self.assertEqual(self.series("By note"), [])

    # item 3
    def test_unmatched_sales_beyond_a_one_to_one_link_refuses(self) -> None:
        self.load(
            {"Products": test_blank1.PRODUCTS_CSV, "Detail": "ProductID,Note\n1,x\n2,y\n",
             "Sales": test_blank1.SALES_CSV},
            [ONE_TO_ONE, ("Detail", "ProductID", "Sales", "ProductID", "one_to_many")],
            {"Qty": "SUM('Sales'[Qty])"},
        )
        self.bar("Across", "Name")
        self.assertIn(REFUSED, self.controller.visualErrorMessage("Across"))
        self.assertEqual(self.series("Across"), [])

    # item 4
    def test_deleting_a_page_forgets_the_flags_of_its_visuals(self) -> None:
        self.products_sales()
        self.controller.add_page()
        page_id = self.controller._active_page_id
        self.bar("On page two", "Name")
        self.assertIn(BLANK_MEMBER_LABEL, self.pairs("On page two"))
        self.assertIn("On page two", self.controller._blank_member_visuals)
        self.controller.delete_page(page_id)
        self.assertNotIn("On page two", self.controller._blank_member_visuals)
        self.assertEqual(self.controller._blank_member_passes, {})


if __name__ == "__main__":
    unittest.main()
