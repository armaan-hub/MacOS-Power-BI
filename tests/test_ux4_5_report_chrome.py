"""UX4.5: Report and Model view chrome: one type scale, equal pane headers, one chevron per combo, one File entry.

Synthetic data only; runs offscreen. Power BI rules: pane text about 12 px Segoe UI and one File entry (the File tab /
backstage), both from docs, not measured.
"""

from __future__ import annotations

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

from studio_drive import DriveError, StudioDriver  # noqa: E402

from journeys import common  # noqa: E402
from journeys.synthetic import write_sales_csv  # noqa: E402


def _walk(node):
    yield node
    for child in node.get("children", []):
        yield from _walk(child)


class SourceTest(unittest.TestCase):
    def test_type_scale_tokens(self) -> None:
        tokens = (QML / "ThemeTokens.qml").read_text(encoding="utf-8")
        self.assertRegex(tokens, r"readonly property int bodySize: 12\b")
        self.assertRegex(tokens, r"readonly property int smallSize: 11\b")
        self.assertRegex(tokens, r"readonly property int paneHeaderSize: 12\b")

    def test_no_text_under_11_px_in_report_and_model_chrome(self) -> None:
        for name in ("Main.qml", "ModelView.qml"):
            source = (QML / name).read_text(encoding="utf-8")
            small = re.findall(r"font\.pixelSize:\s*(\d+)\b", source)
            self.assertEqual([size for size in small if int(size) < 11], [], name)

    def test_every_combo_has_an_indicator_so_no_platform_up_down_pair(self) -> None:
        source = (QML / "Main.qml").read_text(encoding="utf-8")
        for match in re.finditer(r"\n( *)ComboBox \{", source):
            indent = match.group(1)
            end = re.search(r"\n" + indent + r"\}", source[match.end():])
            body = source[match.end():match.end() + end.start()]
            self.assertIn("indicator:", body, f"a combo near offset {match.start()} has no indicator")

    def test_file_commands_are_one_entry_with_working_command_ids(self) -> None:
        source = (QML / "Main.qml").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r'title: "File"', source)), 0)
        for command in ("project.new", "project.open", "project.save", "project.saveAs", "data.importFile", "app.quit"):
            self.assertRegex(source, rf'commandId: "{re.escape(command)}"', command)
            self.assertRegex(source, rf'case "{re.escape(command)}"', command)
        # The keyboard shortcuts still run the same command ids.
        for sequence, command in (("New", "project.new"), ("Open", "project.open"), ("Save", "project.save"),
                                  ("SaveAs", "project.saveAs")):
            self.assertRegex(source, rf'StandardKey\.{sequence}\][^\n]*runCommand\("{re.escape(command)}"\)')
        # Every in-window menu command is a handled command id (the Arrange ones live only in this bar).
        start = source.index("menuBar: MenuBar")
        end = source.index("Shortcut { sequences: [StandardKey.New]")
        for command in set(re.findall(r'runCommand\("([\w.]+)"\)', source[start:end])):
            self.assertRegex(source, rf'case "{re.escape(command)}"', command)


class RealAppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="ux45_")
        out = Path(cls.tmp.name)
        cls.csv = out / "sales.csv"
        write_sales_csv(cls.csv)
        cls.driver = StudioDriver(palette="light", out=out)
        cls.driver.start()
        cls.driver.resize(1280, 800)
        common.open_csv(cls.driver, cls.csv)
        cls.driver.click("name=navigatorLoadButton")
        cls.driver.wait("idle")

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    def _headers(self) -> dict[str, list[int]]:
        tree = self.driver.snapshot(json=True)["tree"]
        found: dict[str, list[int]] = {}
        for root in tree:
            for node in _walk(root):
                if (node.get("class") == "QQuickText" and node.get("text") in ("Filters", "Visualizations", "Data")
                        and node.get("geometry") and node["geometry"][1] > 150):
                    found[node["text"]] = node["geometry"]
        return found

    def test_pane_headers_sit_on_one_line_with_one_height(self) -> None:
        for size in ((1280, 800), (1000, 700)):
            self.driver.resize(*size)
            self.driver.wait("idle")
            headers = self._headers()
            self.assertEqual(set(headers), {"Filters", "Visualizations", "Data"}, headers)
            tops = {geometry[1] for geometry in headers.values()}
            heights = {geometry[3] for geometry in headers.values()}
            self.assertEqual(len(tops), 1, f"{size}: pane header tops differ {headers}")
            self.assertEqual(len(heights), 1, f"{size}: pane header heights differ {headers}")

    def test_table_selector_has_one_chevron_and_page_filter_combos_are_one_per_line(self) -> None:
        self.driver.resize(1280, 800)
        self.driver.wait("idle")
        text = self.driver.snapshot(scope="name=reportTableSelector")["text"]
        self.assertEqual(text.count("FilterChevron"), 1, text)
        filters = self.driver.snapshot(scope="name=reportFiltersPane")["text"]
        tops = [int(re.search(r"@-?\d+,(-?\d+)", line).group(1))
                for line in filters.splitlines()
                if re.search(r"#page(Field|Operator|Value)Combo", line) and "@" in line]
        self.assertEqual(len(tops), len(set(tops)), f"two page-filter combos share a line: {tops}")

    def test_visualizations_pane_has_no_clipped_text_for_a_column_chart(self) -> None:
        self.driver.click("name=visualTypeButton_column")
        self.driver.wait("idle")
        for size in ((1280, 800), (1000, 700)):
            self.driver.resize(*size)
            self.driver.wait("idle")
            nodes = [node for root in self.driver.snapshot(json=True)["tree"] for node in _walk(root)]
            hints = [node for node in nodes if node.get("class") == "QQuickText"
                     and str(node.get("text", "")).startswith("Small multiples: add")]
            self.assertEqual(len(hints), 1, f"{size}: the Small multiples hint is not shown")
            self.assertIsNone(hints[0].get("clipped"), f"{size}: {hints[0]}")
            hint_texts = [node for node in nodes if node.get("class") == "QQuickText"
                          and ("Add data fields here" in str(node.get("text", "")) or node is hints[0])]
            self.assertTrue(hint_texts)
            for node in hint_texts:
                self.assertIsNone(node.get("clipped"), f"{size}: {node}")
            findings = self.driver.snapshot()["findings"]
            clipped = [row for row in findings if row["kind"] == "clipped_text"
                       and "Ribbon" not in row["path"]]  # the ribbon at 1000 px is a separate, older finding
            self.assertEqual(clipped, [], f"{size}: {clipped}")


if __name__ == "__main__":
    unittest.main()
