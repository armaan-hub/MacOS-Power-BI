"""UX3.6: Report and Model view leftovers (NEW-7 clipped_text names what it flags, Share and Get data not clipped,
Quick measure contrast, Model view gap above the diagram, a disabled QML control's reason must be reachable, one source
for the "at least two tables" text). Offscreen, the real main window through the Studio Driver, synthetic data only."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from PySide6.QtCore import QUrl  # noqa: E402
from PySide6.QtQuick import QQuickView  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from analytics_studio.drive import snapshot as snap  # noqa: E402
from analytics_studio import controller as controller_module  # noqa: E402
from journeys import common  # noqa: E402
from journeys.synthetic import write_sales_csv  # noqa: E402
from studio_drive import DriveError, StudioDriver  # noqa: E402

FIXTURE = """
import QtQuick 6.5
import QtQuick.Controls 6.5
Item {
    width: 400; height: 300
    Text { objectName: "cutLabel"; x: 10; y: 10; width: 22; text: "Share"; font.pixelSize: 12; wrapMode: Text.NoWrap }
    Button {
        objectName: "noTip"; x: 10; y: 60; enabled: false; text: "No tip"
        property string disabledReason: "Load a table first."
    }
    Button {
        objectName: "withTip"; x: 10; y: 110; enabled: false; text: "With tip"
        property string disabledReason: "Load a table first."
        ToolTip.visible: hovered
        ToolTip.text: "Load a table first."
    }
    Row {
        x: 10; y: 160; spacing: 8
        Button {
            objectName: "withLabel"; enabled: false; text: "With label"
            property string disabledReason: "Pick a column first."
        }
        Text { text: "Pick a column first."; color: "#222222"; font.pixelSize: 12 }
    }
    Button {
        objectName: "wrongTip"; x: 10; y: 210; enabled: false; text: "Wrong tip"
        property string disabledReason: "Load a table first."
        ToolTip.visible: hovered
        ToolTip.text: "Something else."
    }
}
"""


def _walk(node: dict):
    yield node
    for child in node.get("children", []) or []:
        yield from _walk(child)


class QmlFixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory(prefix="ux36_fixture_")
        path = Path(cls.tmp.name) / "Fixture.qml"
        path.write_text(FIXTURE, encoding="utf-8")
        cls.view = QQuickView()
        cls.view.setSource(QUrl.fromLocalFile(str(path)))
        cls.view.resize(400, 300)
        cls.view.show()
        for _ in range(5):
            cls.app.processEvents()
        cls.findings = snap.snapshot(scope=None, findings=True)["findings"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.view.close()
        cls.view.deleteLater()
        cls.tmp.cleanup()

    def test_clipped_text_names_what_it_flags(self) -> None:
        rows = [row for row in self.findings if row["kind"] == "clipped_text" and row["text"] == "Share"]
        self.assertEqual(len(rows), 1, self.findings)
        evidence = rows[0]["evidence"]
        self.assertGreater(evidence["needed_px"], evidence["visible_px"])
        self.assertEqual(round(evidence["visible_px"]), 22)
        self.assertIn("#", rows[0]["path"], "the path of an unnamed text names its nearest named ancestor or window")
        from journeys.j08_views_theme import clipped_name

        note = clipped_name(rows[0])
        self.assertIn("Share", note)
        self.assertIn("22 px", note)

    def _unreasoned(self) -> dict[str, dict]:
        return {row["objectName"]: row for row in self.findings if row["kind"] == "disabled_without_reason"}

    def test_disabled_button_without_tooltip_or_label_fails(self) -> None:
        rows = self._unreasoned()
        self.assertIn("noTip", rows)
        self.assertTrue(rows["noTip"]["evidence"].get("unreachable"))

    def test_disabled_button_with_tooltip_or_visible_label_passes(self) -> None:
        rows = self._unreasoned()
        self.assertNotIn("withTip", rows)
        self.assertNotIn("withLabel", rows)

    def test_disabled_button_whose_tooltip_says_something_else_fails(self) -> None:
        self.assertIn("wrongTip", self._unreasoned())


class RealAppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="ux36_app_")
        cls.out = Path(cls.tmp.name)
        cls.driver = StudioDriver(palette="light", out=cls.out)
        cls.driver.start()
        cls.driver.resize(1280, 800)
        cls.driver.wait("idle", timeout=20)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    def _load_sales(self) -> None:
        driver = self.driver
        driver.click("name=ribbonTab_Home")
        driver.wait("idle", timeout=10)
        source = self.out / "sales.csv"
        write_sales_csv(source)
        common.open_csv(driver, source)
        driver.click("name=navigatorLoadButton")
        driver.wait("idle", timeout=30)
        type(self).loaded = True

    def _view(self, name: str) -> None:
        self.driver.click(f"name=workspaceNavigationButton_{name}")
        self.driver.wait("idle", timeout=10)

    def _nodes(self) -> list[dict]:
        return [node for root in self.driver.snapshot(json=True)["tree"] for node in _walk(root)]

    # One app per worker process: test_a loads the data. Under -n a test that reads it can run in a worker that never ran
    # test_a, so it loads the data itself (OI-231).
    loaded = False

    def test_a_share_and_get_data_not_clipped_at_1280x800(self) -> None:
        self.driver.click("name=ribbonTab_Home")
        self.driver.wait("idle", timeout=10)
        before = {row["text"] for row in self.driver.snapshot()["findings"] if row["kind"] == "clipped_text"}
        self.assertNotIn("Share", before)
        self.assertNotIn("Get data", before)
        nodes = self._nodes()
        share = [n for n in nodes if n["objectName"] == "shareReportButton"]
        self.assertEqual(len(share), 1)
        label = [n for n in _walk(share[0]) if n["class"] == "QQuickText" and n["text"] == "Share"]
        self.assertEqual(len(label), 1)
        self.assertIsNone(label[0]["clipped"])
        get_data = [n for n in nodes if n["objectName"] == "ribbonGetDataLabel"]
        self.assertTrue(get_data)
        self.assertIsNone(get_data[0]["clipped"])
        # UI-025: the Get data label has the line height of the other 11 px ribbon labels (a 9 px label is 11 px tall).
        other = [n for n in nodes if n["class"] == "QQuickText" and n["text"] == "Excel\nworkbook"]
        self.assertTrue(other)
        self.assertGreaterEqual(get_data[0]["geometry"][3], other[0]["geometry"][3] / 2 - 1)
        self._load_sales()

    def test_b_quick_measure_contrast(self) -> None:
        self._view("Report")
        self.driver.click("name=ribbonTab_Modeling")
        self.driver.wait("idle", timeout=10)
        found = [n for n in self._nodes() if n["class"] == "QQuickText" and n["text"] == "Quick\nmeasure"]
        self.assertTrue(found)
        self.assertGreaterEqual(found[0]["contrast"], 4.5)
        # The Home tab fits 1280 px (UX3.6 r2): Quick measure is fully visible, measured at 4.5:1 or more.
        self.driver.click("name=ribbonTab_Home")
        self.driver.wait("idle", timeout=10)
        findings = self.driver.snapshot()["findings"]
        self.assertFalse([row for row in findings if row["kind"] == "low_contrast"], findings)
        found = [n for n in self._nodes() if n["class"] == "QQuickText" and n["text"] == "Quick\nmeasure"]
        self.assertTrue(found)
        self.assertGreaterEqual(found[0]["contrast"], 4.5)
        self.driver.resize(1440, 900)
        self.driver.wait("idle", timeout=10)
        try:
            found = [n for n in self._nodes() if n["class"] == "QQuickText" and n["text"] == "Quick\nmeasure"]
            self.assertTrue(found)
            self.assertGreaterEqual(found[0]["contrast"], 4.5)
        finally:
            self.driver.resize(1280, 800)
            self.driver.wait("idle", timeout=10)

    def test_b2_report_home_fits_1280x800(self) -> None:
        """Quick measure, Sensitivity and Publish (the Share group) are fully inside the 1280x800 window on Home, and
        the Report view has no clipped_text (a ribbon cut at the edge with nothing showing more was the round 1 defect)."""
        self._view("Report")
        self.driver.click("name=ribbonTab_Home")
        self.driver.wait("idle", timeout=10)
        tree = self.driver.snapshot(json=True)["tree"]
        window = next(node for node in tree if node.get("geometry"))["geometry"]
        nodes = [node for root in tree for node in _walk(root)]
        for name in ("data.quickMeasure", "disabled.sensitivity", "service.publish"):
            found = [n for n in nodes if n["objectName"] == f"ribbonCommand_{name}"]
            self.assertEqual(len(found), 1, name)
            x, y, w, h = found[0]["geometry"]
            self.assertGreaterEqual(x, 0, name)
            self.assertLessEqual(x + w, window[2], f"{name} right edge {x + w} outside the {window[2]} px window")
        share = [n for n in nodes if n["objectName"] == "shareReportButton"]
        self.assertEqual(len(share), 1)
        sx, sy, sw, sh = share[0]["geometry"]
        self.assertLessEqual(sx + sw, window[2])
        findings = self.driver.snapshot()["findings"]
        clipped = [row for row in findings if row["kind"] == "clipped_text"]
        self.assertEqual(clipped, [], clipped)
        quick = [n for n in nodes if n["class"] == "QQuickText" and n["text"] == "Quick\nmeasure"]
        self.assertEqual(len(quick), 1)
        self.assertIsNone(quick[0]["clipped"])
        self.assertGreaterEqual(quick[0]["contrast"], 4.5)

    def test_b3_every_report_ribbon_tab_fits_1280x800(self) -> None:
        """UX3.6 r3: on EVERY Report ribbon tab at 1280x800 clipped_text is 0 and every ribbon command is inside the window."""
        self._view("Report")
        self.driver.resize(1280, 800)
        self.driver.wait("idle", timeout=10)
        for tab in ("Home", "Insert", "Modeling", "View", "Optimize", "Help"):
            self.driver.click(f"name=ribbonTab_{tab}")
            self.driver.wait("idle", timeout=10)
            tree = self.driver.snapshot(json=True)["tree"]
            window = next(node for node in tree if node.get("geometry"))["geometry"]
            commands = [n for root in tree for n in _walk(root)
                        if str(n["objectName"]).startswith("ribbonCommand_") and n["geometry"]]
            self.assertTrue(commands, tab)
            for node in commands:
                x, y, w, h = node["geometry"]
                self.assertTrue(x >= 0 and x + w <= window[2] and y >= 0 and y + h <= window[3],
                                f"{tab}: {node['objectName']} rect {node['geometry']} outside the window {window}")
            clipped = [row for row in self.driver.snapshot()["findings"] if row["kind"] == "clipped_text"]
            self.assertEqual(clipped, [], f"{tab}: {clipped}")

    def test_c_model_view_no_gap_above_diagram(self) -> None:
        if not self.loaded:
            self._load_sales()
        self._view("Model")
        for size in ((1280, 800), (1740, 1100)):
            self.driver.resize(*size)
            self.driver.wait("idle", timeout=10)
            nodes = self._nodes()
            scroll = [n for n in nodes if n["objectName"] == "modelCanvasScrollView"]
            heading = [n for n in nodes if n["class"] == "QQuickText" and n["text"] == "Model diagram"]
            self.assertTrue(scroll and heading, size)
            gap = heading[0]["geometry"][1] - scroll[0]["geometry"][1]
            self.assertLessEqual(gap, 16, f"gap above Model diagram at {size}: {gap}px")
            manage = [n for n in nodes if n["objectName"] == "modelManageRelationshipsButton"]
            saved = [n for n in nodes if n["objectName"] == "modelSavedSortRules"]
            self.assertTrue(manage and saved, size)
            between = saved[0]["geometry"][1] - (manage[0]["geometry"][1] + manage[0]["geometry"][3])
            self.assertLessEqual(between, 24, f"gap between Manage relationships and Saved sort rules at {size}: {between}px")
        self.driver.resize(1280, 800)
        self.driver.wait("idle", timeout=10)

    def test_d_manage_relationships_reason_is_on_screen(self) -> None:
        self._view("Model")
        nodes = self._nodes()
        reason = [n for n in nodes if n["objectName"] == "modelManageRelationshipsReason"]
        self.assertEqual(len(reason), 1)
        self.assertEqual(reason[0]["text"], controller_module.MANAGE_RELATIONSHIPS_NEEDS_TABLES[:60])
        self.assertGreater(reason[0]["geometry"][2], 0)
        findings = self.driver.snapshot()["findings"]
        self.assertFalse([row for row in findings if row["kind"] == "disabled_without_reason"], findings)


class OneSourceTest(unittest.TestCase):
    TEXT = "Load at least two tables before managing relationships."

    def test_text_lives_in_the_controller_only(self) -> None:
        self.assertEqual(controller_module.MANAGE_RELATIONSHIPS_NEEDS_TABLES, self.TEXT)
        hits = []
        for path in (ROOT / "analytics_studio").rglob("*"):
            if path.suffix in {".py", ".qml"} and self.TEXT in path.read_text(encoding="utf-8", errors="ignore"):
                hits.append(path.name)
        self.assertEqual(hits, ["controller.py"])

    def test_qml_reads_the_controller_property(self) -> None:
        for name in ("Main.qml", "ModelView.qml"):
            source = (ROOT / "analytics_studio" / "qml" / name).read_text(encoding="utf-8")
            self.assertIn("manageRelationshipsDisabledReason", source, name)

    def test_share_wording_matches_the_other_placeholders(self) -> None:
        source = (ROOT / "analytics_studio" / "qml" / "Main.qml").read_text(encoding="utf-8")
        self.assertNotIn("Sharing is not available in this release.", source)
        self.assertIn('property string disabledReason: "Not available in Analytics Studio."', source)


if __name__ == "__main__":
    unittest.main()
