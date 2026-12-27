"""UX4.7: conditional formatting of a table and a matrix (Background color, Font color, Data bars).

Synthetic data only; runs offscreen. Power BI rules (all from docs, not measured): Microsoft Learn "Apply conditional table
formatting in Power BI": Background and Font color default to a gradient (lowest value takes the minimum colour, highest the
maximum colour, linear between), a blank is not formatted, Data bars have a positive and a negative colour and run from the
lowest value (zero when all are positive) to the highest.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QSettings, QUrl  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtQml import QQmlComponent, QQmlEngine  # noqa: E402
from PySide6.QtQuickControls2 import QQuickStyle  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from analytics_studio.conditional_format import cell_formats, validate_conditional_formats  # noqa: E402
from analytics_studio.controller import StudioController, _visual_measure_binding  # noqa: E402
from analytics_studio.file_import import parse_file  # noqa: E402
from analytics_studio.project import (  # noqa: E402
    MAX_FORMAT_VERSION, ProjectFileError, UnsupportedProjectVersion, load_project, validate_project,
)

QQuickStyle.setStyle("Basic")
MAIN_QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"
# Category sums: A=-20, B=0, C=30, D=80 (lowest -20, highest 80, middle B/C)
CSV = "Category,Amount,Region\nA,-20,North\nB,0,North\nC,10,North\nC,20,South\nD,80,South\n"
RULE_BG = {"background": {"min_color": "#000000", "max_color": "#c8c8c8"}}


def _app() -> QApplication:
    return QApplication.instance() or QApplication(["ux4.7 conditional format tests"])


def _controller(tmp: Path, visual_type: str = "table") -> StudioController:
    csv_path = tmp / "sales.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    controller = StudioController(_app(), QSettings(str(tmp / "settings.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(csv_path, parse_file(csv_path))
    assert controller.create_measure("Total", "SUM(sales[Amount])"), controller.statusMessage
    binding = _visual_measure_binding("Total")
    if visual_type == "table":
        controller.add_visual("table", "Grid", 14, 14, 420, 260)
        controller.add_field_to_well("Fields", "Category")
        controller.add_field_to_well("Fields", binding)
    else:
        controller.add_visual("matrix", "Grid", 14, 14, 420, 260)
        controller.add_field_to_well("Rows", "Category")
        controller.add_field_to_well("Values", binding)
    return controller


class CellFormatFunctionTest(unittest.TestCase):
    def test_gradient_min_max_middle(self) -> None:
        result = cell_formats([0, 50, 100], RULE_BG)
        self.assertEqual([cell["background"] for cell in result], ["#000000", "#646464", "#c8c8c8"])

    def test_blanks_text_and_booleans_are_not_formatted(self) -> None:
        result = cell_formats([None, "", "abc", True, 10, 20], RULE_BG)
        self.assertEqual(result[:4], [None, None, None, None])
        self.assertEqual(result[4]["background"], "#000000")
        self.assertEqual(result[5]["background"], "#c8c8c8")

    def test_all_equal_values_take_the_minimum_colour_and_do_not_divide_by_zero(self) -> None:
        result = cell_formats([7, 7, 7], {**RULE_BG, "font": {"min_color": "#112233", "max_color": "#ffffff"}})
        self.assertTrue(all(cell["background"] == "#000000" and cell["font"] == "#112233" for cell in result))
        self.assertEqual(cell_formats([], RULE_BG), [])
        self.assertEqual(cell_formats([None, None], RULE_BG), [None, None])

    def test_data_bars_all_positive_run_from_zero(self) -> None:
        result = cell_formats([10, 20, 40], {"data_bars": {"positive_color": "#00ff00", "negative_color": "#ff0000"}})
        self.assertEqual([(cell["bar_start"], cell["bar_end"]) for cell in result], [(0.0, 0.25), (0.0, 0.5), (0.0, 1.0)])
        self.assertEqual({cell["bar_color"] for cell in result}, {"#00ff00"})

    def test_data_bars_with_negatives_grow_left_of_the_axis(self) -> None:
        result = cell_formats([-50, 0, 100], {"data_bars": {"positive_color": "#00ff00", "negative_color": "#ff0000"}})
        axis = 1 / 3
        self.assertAlmostEqual(result[0]["bar_start"], 0.0)
        self.assertAlmostEqual(result[0]["bar_end"], axis)
        self.assertEqual(result[0]["bar_color"], "#ff0000")
        self.assertAlmostEqual(result[1]["bar_start"], axis)
        self.assertAlmostEqual(result[1]["bar_end"], axis)
        self.assertAlmostEqual(result[2]["bar_start"], axis)
        self.assertAlmostEqual(result[2]["bar_end"], 1.0)
        self.assertEqual(result[2]["bar_color"], "#00ff00")

    def test_data_bars_of_all_zero_values_draw_nothing(self) -> None:
        self.assertEqual(cell_formats([0, 0], {"data_bars": {}}), [None, None])

    def test_validation_names_the_problem(self) -> None:
        self.assertIsNone(validate_conditional_formats({"Total": RULE_BG}))
        self.assertIn("object", validate_conditional_formats([]))
        self.assertIn("Unknown", validate_conditional_formats({"Total": {"sparkline": {}}}))
        self.assertIn("#RRGGBB", validate_conditional_formats({"Total": {"background": {"min_color": "red"}}}))


class ControllerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ux47_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _backgrounds(self, controller: StudioController, name: str = "visualTableData") -> list[str | None]:
        data = getattr(controller, name)("Grid")
        return [(row["formats"][1] or {}).get("background") for row in data["rows"]]

    def test_a_plain_visual_returns_exactly_the_old_data(self) -> None:
        controller = _controller(self.root)
        data = controller.visualTableData("Grid")
        self.assertEqual(set(data), {"columns", "rows", "total_rows"})
        for row in data["rows"]:
            self.assertEqual(set(row), {"values", "category", "highlighted"})

    def test_background_toggle_formats_the_value_column_only(self) -> None:
        controller = _controller(self.root)
        controller.set_visual_property("cf_background", True)
        data = controller.visualTableData("Grid")
        self.assertEqual([row["values"][1] for row in data["rows"]], ["-20", "0", "30", "80"])
        self.assertTrue(all(row["formats"][0] is None for row in data["rows"]))  # the Category text column
        backgrounds = [row["formats"][1]["background"] for row in data["rows"]]
        self.assertEqual(backgrounds[0], "#deefff")  # lowest value takes the minimum colour
        self.assertEqual(backgrounds[3], "#118dff")  # highest takes the maximum colour
        self.assertEqual(len(set(backgrounds)), 4)
        controller.set_visual_property("cf_background", False)
        self.assertNotIn("conditional_formats", controller.activeVisualObjects[0])

    def test_colour_edit_font_and_bars_are_saved_on_the_visual(self) -> None:
        controller = _controller(self.root)
        controller.set_visual_property("cf_background", True)
        controller.set_visual_property("cf_background_min_color", "#000000")
        controller.set_visual_property("cf_background_max_color", "#c8c8c8")
        controller.set_visual_property("cf_font", True)
        controller.set_visual_property("cf_databars", True)
        saved = controller.activeVisualObjects[0]["conditional_formats"]["Total"]
        self.assertEqual(saved["background"], {"min_color": "#000000", "max_color": "#c8c8c8"})
        self.assertEqual(set(saved), {"background", "font", "data_bars"})
        row = controller.visualTableData("Grid")["rows"][3]["formats"][1]
        self.assertEqual({"background", "font", "bar_start", "bar_end", "bar_color"}, set(row))
        controller.set_visual_property("cf_background_min_color", "red")
        self.assertIn("#RRGGBB", controller.statusMessage)

    def test_the_format_pane_lists_cell_elements_with_a_field_picker(self) -> None:
        controller = _controller(self.root)
        groups = {group["name"]: group for group in controller.activeVisualPropertyGroups}
        group = groups["Cell elements"]
        self.assertEqual(group["tab"], "Visual")
        keys = [item["key"] for item in group["properties"]]
        self.assertEqual(keys, ["cf_field", "cf_background", "cf_font", "cf_databars", "cf_icons"])  # UX7.5: Icons added
        self.assertEqual(group["properties"][0]["options"], ["Category", "Total"])
        controller.set_visual_property("cf_field", "Total")
        controller.set_visual_property("cf_databars", True)
        keys = [item["key"] for item in {g["name"]: g for g in controller.activeVisualPropertyGroups}["Cell elements"]["properties"]]
        self.assertIn("cf_databars_positive_color", keys)
        self.assertIn("cf_databars_negative_color", keys)

    def test_matrix_values_use_the_same_function(self) -> None:
        controller = _controller(self.root, "matrix")
        controller.set_visual_property("cf_background", True)
        data = controller.visualMatrixData("Grid")
        self.assertEqual([row["values"][1] for row in data["rows"]], ["-20", "0", "30", "80"])
        self.assertNotIn("column_fields", data)
        backgrounds = [row["formats"][1]["background"] for row in data["rows"]]
        self.assertEqual((backgrounds[0], backgrounds[3]), ("#deefff", "#118dff"))
        self.assertIsNone(data["rows"][0]["formats"][0])

    def test_matrix_with_columns_formats_each_value_column(self) -> None:
        controller = _controller(self.root, "matrix")
        controller.add_field_to_well("Columns", "Region")
        controller.set_visual_property("cf_databars", True)
        data = controller.visualMatrixData("Grid")
        self.assertEqual(data["columns"], ["Category", "North", "South"])
        # North column: A=-20, B=0, C=10, D blank; South: C=20, D=80, the others blank
        north = [row["formats"][1] for row in data["rows"]]
        self.assertIsNotNone(north[0])
        self.assertIsNone(north[3])  # blank cell: no format
        south = [row["formats"][2] for row in data["rows"]]
        self.assertIsNone(south[0])
        self.assertAlmostEqual(south[3]["bar_end"], 1.0)

    def test_save_and_reopen_keeps_the_formats_at_the_new_version(self) -> None:
        controller = _controller(self.root)
        controller.set_visual_property("cf_background", True)
        controller.set_visual_property("cf_databars", True)
        out = self.root / "formatted.npa"
        self.assertTrue(controller._save_to(out), controller.statusMessage)
        document = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(document["format_version"], 100)
        self.assertEqual(MAX_FORMAT_VERSION, 101)  # UX22.A3
        project, _ = load_project(out)
        visual = project["report"]["pages"][0]["visuals"][0]
        self.assertEqual(set(visual["conditional_formats"]["Total"]), {"background", "data_bars"})
        reopened_root = self.root / "reopen"
        reopened_root.mkdir()
        reopened = StudioController(_app(), QSettings(str(reopened_root / "s.ini"), QSettings.Format.IniFormat))
        with patch.object(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)):
            self.assertTrue(reopened.open_project_path(out))
        rows = reopened.visualTableData("Grid")["rows"]
        self.assertEqual(rows[3]["formats"][1]["background"], "#118dff")

    def test_a_project_without_formats_keeps_its_old_version(self) -> None:
        controller = _controller(self.root)
        out = self.root / "plain.npa"
        self.assertTrue(controller._save_to(out))
        document = json.loads(out.read_text(encoding="utf-8"))
        self.assertLess(document["format_version"], 100)
        self.assertNotIn("conditional_formats", json.dumps(document))
        controller.set_visual_property("cf_background", True)
        controller.set_visual_property("cf_background", False)
        self.assertTrue(controller._save_to(out))
        self.assertLess(json.loads(out.read_text(encoding="utf-8"))["format_version"], 100)

    def test_an_older_build_refuses_a_version_100_file_cleanly(self) -> None:
        controller = _controller(self.root)
        controller.set_visual_property("cf_background", True)
        out = self.root / "formatted.npa"
        self.assertTrue(controller._save_to(out))
        document = json.loads(out.read_text(encoding="utf-8"))
        import analytics_studio.project as project_module

        with patch.object(project_module, "MAX_FORMAT_VERSION", 99):
            with self.assertRaises(UnsupportedProjectVersion) as caught:
                validate_project(document)
        self.assertIn("supports up to 99", str(caught.exception))

    def test_a_malformed_saved_format_is_refused(self) -> None:
        controller = _controller(self.root)
        controller.set_visual_property("cf_background", True)
        out = self.root / "formatted.npa"
        self.assertTrue(controller._save_to(out))
        document = json.loads(out.read_text(encoding="utf-8"))
        document["report"]["pages"][0]["visuals"][0]["conditional_formats"]["Total"]["background"]["min_color"] = "blue"
        with self.assertRaises(ProjectFileError):
            validate_project(document)


class _Window:
    def __init__(self, controller: StudioController) -> None:
        self.engine = QQmlEngine()
        self.component = QQmlComponent(self.engine)
        self.component.loadUrl(QUrl.fromLocalFile(str(MAIN_QML)))
        assert not self.component.isError(), "\n".join(error.toString() for error in self.component.errors())
        self.window = self.component.createWithInitialProperties({"studioController": controller})
        assert self.window is not None
        self.window.show()
        controller.setCurrentView("Report")
        for _ in range(6):
            QApplication.processEvents()

    def items(self, root=None):
        root = root or self.window.contentItem()
        yield root
        for child in root.childItems():
            yield from self.items(child)

    def named(self, object_name: str):
        return next(item for item in self.items() if item.objectName() == object_name)

    def pixel(self, image, item, x: float, y: float) -> str:
        scene = item.mapToScene(QPointF(x, y))
        scale = image.width() / max(1, self.window.width())
        return QColor(image.pixel(int(scene.x() * scale), int(scene.y() * scale))).name()


class RenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ux47r_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _open(self, visual_type: str = "table"):
        controller = _controller(self.root, visual_type)
        for name in ("question", "warning", "information", "critical"):
            patcher = patch.object(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
            patcher.start()
            self.addCleanup(patcher.stop)
        return controller

    def _cell(self, window: _Window, row: int, column: int = 1):
        return window.named(f"tableCell_Grid_{row}_{column}")

    def test_three_cells_draw_the_gradient_background(self) -> None:
        controller = self._open()
        controller.set_visual_property("cf_background", True)
        controller.set_visual_property("cf_background_min_color", "#000000")
        controller.set_visual_property("cf_background_max_color", "#c8c8c8")
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        image = window.window.grabWindow()
        samples = [window.pixel(image, self._cell(window, row), self._cell(window, row).width() - 4, 5) for row in (0, 2, 3)]
        self.assertEqual(samples[0], "#000000")  # lowest value (-20)
        self.assertEqual(samples[2], "#c8c8c8")  # highest value (80)
        middle = QColor(samples[1])  # 30 of -20..80 is 50 %: 100 of 0..200
        self.assertAlmostEqual(middle.red(), 100, delta=2)
        self.assertEqual(window.pixel(image, self._cell(window, 0, 0), self._cell(window, 0, 0).width() - 4, 5), "#ffffff")  # category column untouched

    def test_data_bars_draw_left_aligned_with_two_pixel_padding(self) -> None:
        controller = self._open()
        controller.set_visual_property("cf_databars", True)
        controller.set_visual_property("cf_databars_positive_color", "#00aa00")
        controller.set_visual_property("cf_databars_negative_color", "#aa0000")
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        image = window.window.grabWindow()
        axis = 20 / 100  # values -20..80: the axis sits a fifth in
        for row, (start, end) in ((0, (0.0, axis)), (3, (axis, 1.0)), (2, (axis, 0.5))):
            cell = self._cell(window, row)
            bar = next(item for item in window.items(cell) if item.objectName() == "cellDataBar")
            self.assertTrue(bar.isVisible())
            inner = cell.width() - 4
            self.assertAlmostEqual(bar.x(), 2 + inner * start, delta=1.0)
            self.assertAlmostEqual(bar.width(), inner * (end - start), delta=1.0)
        negative = self._cell(window, 0)
        bar = next(item for item in window.items(negative) if item.objectName() == "cellDataBar")
        self.assertEqual(window.pixel(image, negative, bar.x() + 1, 3), "#aa0000")  # negative bar, left of the axis
        positive = self._cell(window, 3)
        bar = next(item for item in window.items(positive) if item.objectName() == "cellDataBar")
        self.assertEqual(window.pixel(image, positive, bar.x() + bar.width() - 2, 3), "#00aa00")

    def test_font_colour_is_drawn_on_the_cell_text(self) -> None:
        controller = self._open()
        controller.set_visual_property("cf_font", True)
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        texts = [item for item in window.items(self._cell(window, 3)) if item.property("text") == "80"]
        self.assertEqual(len(texts), 1)
        self.assertEqual(QColor(texts[0].property("color")).name(), "#0b3d75")  # highest value: maximum font colour
        plain = [item for item in window.items(self._cell(window, 3, 0)) if item.property("text") == "D"]
        self.assertEqual(QColor(plain[0].property("color")).name(), "#344251")

    def test_matrix_cells_draw_the_background(self) -> None:
        controller = self._open("matrix")
        controller.set_visual_property("cf_background", True)
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        image = window.window.grabWindow()
        cell = self._cell(window, 3)
        self.assertEqual(window.pixel(image, cell, cell.width() - 4, 5), "#118dff")


if __name__ == "__main__":
    unittest.main()
