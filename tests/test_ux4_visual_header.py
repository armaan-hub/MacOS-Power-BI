"""UX4.6: the visual header: Focus mode, Show as table and Sort axis.

Synthetic data only; runs offscreen. Power BI rules (all from docs, not measured): Learn "Visual header" and "Show data
used to create a visual" (Focus mode and More options at the top right of a visual; More options holds Show as table and
Sort axis), Learn "Change how a chart is sorted in a Power BI report" (default: by the value, largest first).
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "analytics_studio" / "qml"
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from analytics_studio.controller import StudioController  # noqa: E402
from analytics_studio.file_import import parse_file  # noqa: E402
from analytics_studio.project import ProjectFileError, load_project, validate_project  # noqa: E402

CSV = "Category,Amount\nB,5\nA,30\nC,12\nA,1\n"  # A=31, C=12, B=5; first-seen order B, A, C; alphabetical A, B, C


def _app() -> QApplication:
    return QApplication.instance() or QApplication(["ux4.6 visual header tests"])


def _controller(tmp: Path, visual_type: str = "column") -> StudioController:
    csv_path = tmp / "sales.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    controller = StudioController(_app(), QSettings(str(tmp / "settings.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(csv_path, parse_file(csv_path))
    controller.add_visual(visual_type, "Chart", 14, 14, 300, 200)
    controller.add_field_to_well("Legend" if visual_type in {"pie", "donut"} else "X-axis", "Category")
    controller.add_field_to_well("Y-axis", "Amount")
    return controller


def _labels(controller: StudioController) -> list[str]:
    return [str(row["label"]) for row in controller.visualSeries("Chart")]


class SortOrderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ux46_")
        self.addCleanup(self.tmp.cleanup)
        self.controller = _controller(Path(self.tmp.name))

    def test_a_visual_without_the_keys_keeps_todays_order(self) -> None:
        self.assertEqual(_labels(self.controller), ["A", "C", "B"])  # by value, largest first (UX5.5 CG-001)
        visual = self.controller.activeVisualObjects[0]
        self.assertNotIn("sort_by", visual)
        self.assertNotIn("sort_order", visual)

    def test_sort_by_value_ascending_and_descending(self) -> None:
        self.controller.set_visual_property("sort_by", "value")
        self.controller.set_visual_property("sort_order", "asc")
        self.assertEqual(_labels(self.controller), ["B", "C", "A"])
        self.controller.set_visual_property("sort_order", "desc")
        self.assertEqual(_labels(self.controller), ["A", "C", "B"])

    def test_sort_by_category_ascending_and_descending(self) -> None:
        self.controller.set_visual_property("sort_by", "category")
        self.controller.set_visual_property("sort_order", "asc")
        self.assertEqual(_labels(self.controller), ["A", "B", "C"])
        self.controller.set_visual_property("sort_order", "desc")
        self.assertEqual(_labels(self.controller), ["C", "B", "A"])

    def test_the_values_stay_with_their_categories(self) -> None:
        self.controller.set_visual_property("sort_by", "category")
        self.controller.set_visual_property("sort_order", "desc")
        values = {str(row["label"]): row["value"] for row in self.controller.visualSeries("Chart")}
        self.assertEqual(values, {"A": 31.0, "B": 5.0, "C": 12.0})

    def test_an_unknown_sort_choice_is_refused_and_changes_nothing(self) -> None:
        self.controller.set_visual_property("sort_by", "sideways")
        self.controller.set_visual_property("sort_order", "up")
        self.assertNotIn("sort_by", self.controller.activeVisualObjects[0])
        self.assertNotIn("sort_order", self.controller.activeVisualObjects[0])
        self.assertEqual(_labels(self.controller), ["A", "C", "B"])

    def test_a_choice_with_only_one_key_keeps_the_default(self) -> None:
        self.controller.set_visual_property("sort_order", "asc")
        self.assertEqual(_labels(self.controller), ["A", "C", "B"])


class SortTypesTest(unittest.TestCase):
    def test_bar_line_pie_and_donut_follow_the_choice(self) -> None:
        for visual_type in ("bar", "line", "pie", "donut"):
            with self.subTest(visual_type), tempfile.TemporaryDirectory(prefix="ux46_") as tmp:
                controller = _controller(Path(tmp), visual_type)
                controller.set_visual_property("sort_by", "value")
                controller.set_visual_property("sort_order", "asc")
                self.assertEqual(_labels(controller), ["B", "C", "A"])
                controller.set_visual_property("sort_by", "category")
                controller.set_visual_property("sort_order", "desc")
                self.assertEqual(_labels(controller), ["C", "B", "A"])


class SaveReopenTest(unittest.TestCase):
    def test_the_choice_survives_save_and_reopen_and_an_old_project_is_unchanged(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ux46_") as tmp:
            controller = _controller(Path(tmp))
            old_path = Path(tmp) / "old.npa"
            self.assertTrue(controller._save_to(old_path))
            old = json.loads(old_path.read_text(encoding="utf-8"))
            for page in old["report"]["pages"]:
                for visual in page["visuals"]:
                    self.assertNotIn("sort_by", visual)
                    self.assertNotIn("sort_order", visual)
            controller.set_visual_property("sort_by", "category")
            controller.set_visual_property("sort_order", "asc")
            path = Path(tmp) / "sorted.npa"
            self.assertTrue(controller._save_to(path))
            saved = json.loads(path.read_text(encoding="utf-8"))
            visuals = [v for page in saved["report"]["pages"] for v in page["visuals"]]
            self.assertEqual([(v["sort_by"], v["sort_order"]) for v in visuals], [("category", "asc")])

            reopened = StudioController(_app(), QSettings(str(Path(tmp) / "again.ini"), QSettings.Format.IniFormat))
            self.assertTrue(reopened.open_project_path(path))
            reopened.selectVisual("Chart")
            self.assertEqual(_labels(reopened), ["A", "B", "C"])

            reopened_old = StudioController(_app(), QSettings(str(Path(tmp) / "old.ini"), QSettings.Format.IniFormat))
            self.assertTrue(reopened_old.open_project_path(old_path))
            self.assertEqual(_labels(reopened_old), ["A", "C", "B"])

    def test_validation_rejects_a_bad_sort_key_and_accepts_the_good_ones(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ux46_") as tmp:
            controller = _controller(Path(tmp))
            path = Path(tmp) / "p.npa"
            self.assertTrue(controller._save_to(path))
            project, _ = load_project(path)
            visual = project["report"]["pages"][0]["visuals"][0]
            visual.update(sort_by="value", sort_order="desc")
            validate_project(project)
            visual["sort_by"] = "sideways"
            with self.assertRaises(ProjectFileError):
                validate_project(project)
            visual.update(sort_by="value", sort_order="up")
            with self.assertRaises(ProjectFileError):
                validate_project(project)



if __name__ == "__main__":
    unittest.main()
