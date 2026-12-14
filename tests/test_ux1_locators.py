"""UX1.4: stable object names on the user's paths. Every name in REQUIRED_LOCATORS resolves to exactly one visible target
on the screens a journey opens, the field-list check boxes of a loaded synthetic CSV are named, and no two visible
siblings share an objectName.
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
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from studio_drive import DriveError, StudioDriver  # noqa: E402

MAIN_QML = ROOT / "analytics_studio" / "qml" / "Main.qml"

REQUIRED_LOCATORS = [
    "ribbonCommandPrimary_data.openPicker",
    "ribbonCommand_data.transform",
    "ribbonTab_File",
    "ribbonTab_Home",
    "ribbonTab_Insert",
    "ribbonTab_Modeling",
    "ribbonTab_View",
    "ribbonTab_Optimize",
    "ribbonTab_Help",
    "workspaceNavigationButton_Report",
    "workspaceNavigationButton_Data",
    "workspaceNavigationButton_Model",
    "visualTab_build",
    "visualTab_format",
    "visualFieldDrop_X_axis",
    "visualFieldDrop_Y_axis",
    "visualFieldDrop_Legend",
    "visualFieldDrop_Tooltips",
    "reportZoomSlider",
    "addReportPageButton",
]
GET_DATA_LOCATORS = ["getDataSearchField", "getDataSource_Text/CSV", "getDataCancelButton", "getDataConnectButton"]
NAVIGATOR_LOCATORS = ["navigatorLoadButton", "navigatorTransformDataButton", "navigatorCancelButton"]
POWER_QUERY_TAB_LOCATORS = {"Add Column": ["powerQueryCommand_add_custom_column", "powerQueryCommand_conditional_column"],
                            "Transform": ["powerQueryCommand_convert_type"]}
FILE_TAB_LOCATORS = ["ribbonCommand_project.new", "ribbonCommand_project.open", "ribbonCommand_project.save",
                     "ribbonCommand_project.saveAs"]


def _enabled_visual_types() -> list[str]:
    source = MAIN_QML.read_text(encoding="utf-8")
    found = re.findall(r'\{ type: "(\w+)", name: "[^"]*", icon: "[^"]*"(?:, accent: "#[0-9A-Fa-f]{6}")?, active: true \}',
                       source)
    return [f"visualTypeButton_{name}" for name in found]


def _walk(node: dict):
    yield node
    for child in node.get("children", []) or []:
        yield from _walk(child)


def _visible_siblings_duplicates(tree: list[dict]) -> list[str]:
    duplicates = []
    for root in tree:
        for node in _walk(root):
            seen: dict[str, int] = {}
            for child in node.get("children", []) or []:
                if child.get("visible") is False or not child.get("objectName"):
                    continue
                seen[child["objectName"]] = seen.get(child["objectName"], 0) + 1
            duplicates += [f"{name} x{count} under {node.get('class')}" for name, count in seen.items() if count > 1]
    return duplicates


class MainScreensLocatorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="ux1_locators_")
        out = Path(cls.tmp.name)
        cls.csv = out / "synthetic_sales.csv"
        cls.csv.write_text("Region,Product,Units,Revenue\nNorth,Widget,10,250.5\nSouth,Gadget,7,180.0\n"
                           "East,Widget,12,300.25\nWest,Gizmo,5,99.9\n", encoding="utf-8")
        cls.driver = StudioDriver(palette="dark", out=out)
        cls.driver.start()

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    def assertResolves(self, locator: str) -> None:
        try:
            self.driver.snapshot(scope=f"name={locator}")
        except DriveError as exc:
            self.fail(f"{locator} does not resolve to one visible target: {exc}")

    def test_1_main_window_names_resolve_once(self) -> None:
        driver = self.driver
        for tab in ("File", "Home", "Insert", "Modeling", "View", "Optimize", "Help"):
            driver.click(f"name=ribbonTab_{tab}")
        driver.click("name=ribbonTab_Home")
        for locator in REQUIRED_LOCATORS:
            if not locator.startswith("visualFieldDrop_") and locator != "visualTab_format":
                self.assertResolves(locator)
        for locator in _enabled_visual_types():
            self.assertResolves(locator)
        self.assertEqual(_visible_siblings_duplicates(driver.snapshot(json=True)["tree"]), [])

    def test_2_get_data_and_navigator_names(self) -> None:
        driver = self.driver
        driver.click("name=ribbonCommandPrimary_data.openPicker")
        for locator in GET_DATA_LOCATORS:
            self.assertResolves(locator)
        driver.files(self.csv)
        driver.click("name=getDataSource_Text/CSV")
        driver.click("name=getDataConnectButton")
        driver.wait("idle", timeout=20)
        for locator in NAVIGATOR_LOCATORS:
            self.assertResolves(locator)
        driver.click("name=navigatorTransformDataButton")
        driver.wait("idle", timeout=20)
        self.assertResolves("openPowerQueryMEditorHomeButton")
        for tab, locators in POWER_QUERY_TAB_LOCATORS.items():
            driver.click(f"window={self.csv.stem} - Power Query Editor text={tab}")
            for locator in locators:
                self.assertResolves(locator)
        driver.click(f"window={self.csv.stem} - Power Query Editor text=Home")
        self.assertResolves("powerQueryCloseApplyButton")
        driver.click("name=powerQueryCloseApplyButton")
        driver.wait("idle", timeout=20)

    def test_3_loaded_csv_field_list_and_wells(self) -> None:
        driver = self.driver
        driver.call("add_blank_visual", {"visual_type": "column"})
        driver.click("name=chartCard_Column chart")
        driver.click("name=visualTab_format")
        self.assertResolves("visualTab_format")
        driver.click("name=visualTab_build")
        for locator in ("visualFieldDrop_X_axis", "visualFieldDrop_Y_axis", "visualFieldDrop_Legend",
                        "visualFieldDrop_Tooltips"):
            self.assertResolves(locator)
        tree = driver.snapshot(json=True)["tree"]
        checks = [node["objectName"] for root in tree for node in _walk(root)
                  if str(node.get("objectName", "")).startswith("fieldCheck_")]
        for field in ("Region", "Product", "Units", "Revenue"):
            matches = [name for name in checks if name.endswith(f"_{field}")]
            self.assertEqual(len(matches), 1, f"field list check box for {field}: {matches}")
        driver.click("name=ribbonTab_File")
        for locator in FILE_TAB_LOCATORS:
            self.assertResolves(locator)
        self.assertEqual(_visible_siblings_duplicates(driver.snapshot(json=True)["tree"]), [])


if __name__ == "__main__":
    unittest.main()
