"""XFILTER1: a visual's click selection is cleared when the field it came from is removed or replaced in that visual.

Peers must return to their unfiltered values. Selections from other visuals, page, slicer and visual filters are kept.
Each path runs through the real controller on a CSV import.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio.controller import StudioController, _visual_measure_binding
from analytics_studio.file_import import parse_file

CSV_TEXT = (
    "Region,Year,Amount\n"
    "East,2024,100\n"
    "East,2025,110\n"
    "West,2024,40\n"
    "West,2025,60\n"
)
MEASURES = {"Sum": "SUM('Sales'[Amount])"}


class CrossFilterSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["xfilter1 tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.csv_path = self.root / "Sales.csv"
        self.csv_path.write_text(CSV_TEXT, encoding="utf-8")
        self.patchers = [
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
            patch.object(QMessageBox, "warning"),
            patch.object(QMessageBox, "critical"),
            patch.object(QMessageBox, "information"),
        ]
        for patcher in self.patchers:
            patcher.start()
        self.controller = self.new_controller("xfilter1.ini")
        self.assertTrue(self.controller._commit_import(str(self.csv_path), parse_file(str(self.csv_path))))
        self.controller._project["model"]["measures"] = [
            {"name": name, "expression": expression} for name, expression in MEASURES.items()
        ]
        self.controller.setCurrentView("Report")
        self.build_source_and_peer()

    def tearDown(self) -> None:
        for patcher in self.patchers:
            patcher.stop()
        self.temp_dir.cleanup()

    def new_controller(self, settings_name: str) -> StudioController:
        return StudioController(
            self.app,
            QSettings(str(self.root / settings_name), QSettings.Format.IniFormat),
        )

    def build_source_and_peer(self) -> None:
        self.add_bar("Source", "Region")
        self.add_bar("Peer", "Year")
        self.baseline = self.series("Peer")

    def add_bar(self, title: str, column: str) -> None:
        self.controller.add_visual("bar", title, 10, 10, 300, 200)
        self.controller.add_field_to_well("X-axis", column)
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding("Sum"))

    def series(self, title: str) -> dict[str, float]:
        return {
            str(item["label"]): float(item["value"])
            for item in self.controller.visualSeries(title)
        }

    def visual_id(self, title: str) -> str:
        page = self.controller._active_page()
        return next(
            str(item["id"]) for item in page["visuals"] if item.get("title") == title
        )

    def click_source_east(self) -> None:
        self.controller.toggle_cross_filter("Source", "East")
        self.assertEqual(self.series("Peer"), {"2024": 100.0, "2025": 110.0})

    # --- fault paths: the selection must be cleared, peers must return to their unfiltered values ---

    def test_remove_axis_field_clears_click_and_peer_returns(self) -> None:
        self.click_source_east()
        self.controller.selectVisual("Source")
        self.controller.remove_field_from_well("X-axis", "Region")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
        self.assertEqual(self.series("Peer"), self.baseline)

    def test_swap_axis_field_clears_click_and_old_value_is_not_applied(self) -> None:
        self.click_source_east()
        self.controller.selectVisual("Source")
        self.controller.remove_field_from_well("X-axis", "Region")
        self.controller.add_field_to_well("X-axis", "Year")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
        self.assertEqual(self.series("Peer"), self.baseline)

    def test_readding_the_old_field_does_not_reapply_the_old_value(self) -> None:
        self.click_source_east()
        self.controller.selectVisual("Source")
        self.controller.remove_field_from_well("X-axis", "Region")
        self.controller.add_field_to_well("X-axis", "Region")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
        self.assertEqual(self.series("Peer"), self.baseline)

    def test_visual_type_change_that_drops_the_well_clears_click(self) -> None:
        self.click_source_east()
        self.controller.set_visual_type("Source", "kpi")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
        self.assertEqual(self.series("Peer"), self.baseline)

    def test_visual_delete_clears_its_click_and_keeps_other_selection(self) -> None:
        self.add_bar("Other", "Year")
        self.controller.toggle_cross_filter("Other", "2024")
        self.controller.toggle_cross_filter("Source", "East")
        self.controller.remove_visual(self.visual_id("Source"))
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Other"), ["2024"])

    def test_visual_gone_by_any_path_clears_click_at_the_next_refresh(self) -> None:
        self.click_source_east()
        page = self.controller._active_page()
        page["visuals"] = [item for item in page["visuals"] if item.get("title") != "Source"]
        self.controller._refresh_report()
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])

    def test_page_delete_clears_the_click_on_that_page(self) -> None:
        self.click_source_east()
        self.controller.add_page()
        page_id = self.controller._project["report"]["pages"][0]["id"]
        self.controller.delete_page(page_id)
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])

    # --- must keep the selection ---

    def test_adding_an_unrelated_field_keeps_the_click(self) -> None:
        self.click_source_east()
        self.controller.selectVisual("Source")
        self.controller.add_field_to_well("Legend", "Year")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), ["East"])
        self.assertEqual(self.series("Peer"), {"2024": 100.0, "2025": 110.0})

    def test_visual_type_change_to_another_chart_clears_click(self) -> None:
        self.click_source_east()
        self.controller.set_visual_type("Source", "line")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
        self.assertEqual(self.series("Peer"), self.baseline)

    def test_setting_the_same_type_again_keeps_click(self) -> None:
        self.click_source_east()
        self.controller.set_visual_type("Source", "bar")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), ["East"])
        self.assertEqual(self.series("Peer"), {"2024": 100.0, "2025": 110.0})

    def test_other_visual_selection_stays_when_a_different_visual_changes(self) -> None:
        self.add_bar("Other", "Year")
        self.controller.toggle_cross_filter("Other", "2024")
        self.controller.toggle_cross_filter("Source", "East")
        self.controller.selectVisual("Source")
        self.controller.remove_field_from_well("X-axis", "Region")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Other"), ["2024"])

    def test_highlight_mode_selection_is_cleared_with_its_highlight(self) -> None:
        self.controller.set_visual_interaction("Source", "Peer", "highlight")
        self.controller.toggle_cross_filter("Source", "East")
        self.assertTrue(self.controller.visualHighlightSeries("Peer"))
        self.controller.selectVisual("Source")
        self.controller.remove_field_from_well("X-axis", "Region")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
        self.assertFalse(self.controller.visualHighlightSeries("Peer"))
        self.assertEqual(self.series("Peer"), self.baseline)

    def test_save_and_reopen_after_removal_has_no_stale_click(self) -> None:
        self.click_source_east()
        self.controller.selectVisual("Source")
        self.controller.remove_field_from_well("X-axis", "Region")
        project_path = self.root / "xfilter1.npa"
        self.assertTrue(self.controller._save_to(project_path))
        reopened = self.new_controller("xfilter1-reopened.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual(reopened.selectedCrossFiltersForVisual("Source"), [])
        self.assertEqual({
            str(item["label"]): float(item["value"]) for item in reopened.visualSeries("Peer")
        }, self.baseline)


    # --- XFILTER1 column-identity paths: the filter's own column decides, not the first Fields entry ---

    def add_table(self, title: str) -> None:
        self.controller.add_visual("table", title, 10, 10, 300, 200)
        self.controller.add_field_to_well("Fields", _visual_measure_binding("Sum"))
        self.controller.add_field_to_well("Fields", "Region")

    def test_table_swap_region_for_year_clears_click_and_is_not_applied_to_year(self) -> None:
        self.add_table("Table")
        self.controller.toggle_cross_filter("Table", "East")
        self.assertEqual(self.series("Peer"), {"2024": 100.0, "2025": 110.0})
        self.controller.selectVisual("Table")
        self.controller.remove_field_from_well("Fields", "Region")
        self.controller.add_field_to_well("Fields", "Year")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Table"), [])
        self.assertEqual(self.series("Peer"), self.baseline)

    def test_table_remove_region_then_readd_does_not_reapply_click(self) -> None:
        self.add_table("Table")
        self.controller.toggle_cross_filter("Table", "East")
        self.controller.selectVisual("Table")
        self.controller.remove_field_from_well("Fields", "Region")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Table"), [])
        self.controller.add_field_to_well("Fields", "Region")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Table"), [])
        self.assertEqual(self.series("Peer"), self.baseline)

    def test_table_remove_only_measure_keeps_region_click(self) -> None:
        self.add_table("Table")
        self.controller.toggle_cross_filter("Table", "East")
        self.controller.selectVisual("Table")
        self.controller.remove_field_from_well("Fields", _visual_measure_binding("Sum"))
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Table"), ["East"])
        self.assertEqual(self.series("Peer"), {"2024": 100.0, "2025": 110.0})

    def test_every_type_change_clears_click(self) -> None:
        for v_type in (
            "line", "treemap", "pie", "scatter", "waterfall", "card", "gauge", "matrix", "slicer", "table",
            "multiRowCard", "azureMaps", "decomposition", "keyInfluencers", "smartVisual",
        ):
            with self.subTest(v_type=v_type):
                self.controller.set_visual_type("Source", "bar")
                self.controller.toggle_cross_filter("Source", "East")
                self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), ["East"])
                self.controller.set_visual_type("Source", v_type)
                self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
                self.assertEqual(self.series("Peer"), self.baseline)

    def test_table_click_does_not_survive_a_change_to_card(self) -> None:
        self.controller.add_visual("table", "Table", 10, 10, 300, 200)
        self.controller.add_field_to_well("Fields", "Region")
        self.controller.toggle_cross_filter("Table", "East")
        self.assertEqual(self.series("Peer"), {"2024": 100.0, "2025": 110.0})
        self.controller.set_visual_type("Table", "card")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Table"), [])
        self.assertEqual(self.series("Peer"), self.baseline)

    def test_bar_changed_to_slicer_lists_categories_and_click_filters_peer(self) -> None:
        self.controller.set_visual_type("Source", "slicer")
        self.assertEqual(list(self.series("Source")), ["East", "West"])
        self.click_source_east()

    def test_saved_slicer_with_leftover_x_axis_filters_peer_after_reopen(self) -> None:
        self.controller.set_visual_type("Source", "slicer")
        project_path = self.root / "xfilter1-slicer.npa"
        self.assertTrue(self.controller._save_to(project_path))
        self.controller = self.new_controller("xfilter1-slicer-reopened.ini")
        self.assertTrue(self.controller.open_project_path(project_path))
        self.controller.setCurrentView("Report")
        self.click_source_east()

    def test_removing_the_leftover_x_axis_field_from_a_slicer_clears_click(self) -> None:
        self.controller.set_visual_type("Source", "slicer")
        self.click_source_east()
        self.controller.selectVisual("Source")
        self.controller.toggleFieldInVisual("Region", False)
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
        self.assertEqual(self.series("Peer"), self.baseline)

    # --- a dropped selection must leave no cached filtered values behind ---

    def test_type_change_recomputes_cached_cards_measures_and_region_chart(self) -> None:
        csv_path = self.root / "Rev.csv"
        csv_path.write_text(CSV_TEXT.replace("Amount", "Revenue"), encoding="utf-8")
        self.controller = self.new_controller("xfilter1-cached.ini")
        self.assertTrue(self.controller._commit_import(str(csv_path), parse_file(str(csv_path))))
        self.controller._project["model"]["measures"] = [{"name": "Sum", "expression": "SUM('Rev'[Revenue])"}]
        self.controller.setCurrentView("Report")
        self.add_bar("Source", "Region")
        self.controller.add_visual("card", "Sum KPI", 10, 220, 200, 100)
        self.controller.add_visual("bar", "Region revenue", 320, 10, 300, 200)

        def cached() -> tuple[object, object, object]:
            return (
                [item["value"] for item in self.controller.modelMeasures],
                self.controller.visualCardData("Sum KPI")["value"],
                self.controller.regionSeriesForVisual("Region revenue"),
            )

        self.controller._refresh_report()
        unfiltered = cached()
        self.controller.toggle_cross_filter("Source", "East")
        self.controller._refresh_report()
        filtered = cached()
        for before, after in zip(unfiltered, filtered):
            self.assertNotEqual(before, after)
        self.controller.set_visual_type("Source", "card")
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), [])
        self.assertEqual(cached(), unfiltered)

    def test_type_change_recomputes_large_table_cards(self) -> None:
        from tests.test_controller_dax_async import (
            make_store_controller, qty_sum, set_measures, small_rows, text_of, wait_store_idle,
        )

        controller, _project_store = make_store_controller(self.root, small_rows(), async_mode=True)
        try:
            set_measures(controller)
            # the cards read a selection only when the page has another visual it filters
            controller.add_visual("bar", "By product", 320, 0, 300, 200)
            controller.add_field_to_well("X-axis", "product")
            controller.add_visual("slicer", "Region slicer", 0, 0, 300, 200)
            controller.add_field_to_well("Fields", "region")
            wait_store_idle(controller)
            self.assertEqual(controller._measure_values["Qty Sum"], text_of(qty_sum()))
            controller.toggle_cross_filter("Region slicer", "East")
            wait_store_idle(controller)
            self.assertEqual(controller._measure_values["Qty Sum"], text_of(qty_sum(parity=0)))
            controller.set_visual_type("Region slicer", "card")
            wait_store_idle(controller)
            self.assertEqual(controller.selectedCrossFiltersForVisual("Region slicer"), [])
            self.assertEqual(controller._measure_values["Qty Sum"], text_of(qty_sum()))
        finally:
            controller._close_project_store()

    def test_adding_legend_or_readding_value_keeps_click_on_bar(self) -> None:
        self.click_source_east()
        self.controller.selectVisual("Source")
        self.controller.add_field_to_well("Legend", "Year")
        self.controller.remove_field_from_well("Y-axis", _visual_measure_binding("Sum"))
        self.controller.add_field_to_well("Y-axis", _visual_measure_binding("Sum"))
        self.assertEqual(self.controller.selectedCrossFiltersForVisual("Source"), ["East"])


if __name__ == "__main__":
    unittest.main()
