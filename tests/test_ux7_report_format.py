"""UX7.5: conditional format rules, field value and icons; default text and bar contrast.

Synthetic data only; offscreen. Expected values are plain Python on the synthetic rows (category sums A=-20, B=0, C=30, D=80),
never taken from the code under test. The "between" operator (removed until measured) and the default icon thresholds are NOT
measured against Power BI (NEEDS-PBI-CHECK in OPEN_ITEMS.md).
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from analytics_studio.conditional_format import cell_formats, validate_conditional_formats  # noqa: E402
from analytics_studio.controller import StudioController, _visual_measure_binding  # noqa: E402
from analytics_studio.file_import import parse_file  # noqa: E402
from analytics_studio.project import load_project  # noqa: E402
from tests.test_ux4_conditional_format import _Window  # noqa: E402

PNG_DIR = Path(os.environ.get("UX7_5_PNG_DIR", str(Path(tempfile.gettempdir()) / "ux7_5_png")))
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ux75_old_project.npa"
CSV = (
    "Category,Amount,Shade\n"
    "A,-20,#ff0000\nB,0,#00ff00\nC,10,#0000ff\nC,20,#0000ff\nD,80,not a colour\n"
)
SUMS = {"A": -20, "B": 0, "C": 30, "D": 80}  # plain Python on the rows above
ORDER = ["A", "B", "C", "D"]


def _linked_here(fixture, folder, csv_text: str):
    """A copy of an old project whose linked CSV is written into `folder`: the saved temp path does not outlive a temp clean-up."""
    document = json.loads(fixture.read_text(encoding="utf-8"))
    source = document["data_sources"][0]
    linked = Path(folder) / source["name"]
    linked.write_text(csv_text, encoding="utf-8")
    source["path"] = str(linked)
    project = Path(folder) / fixture.name
    project.write_text(json.dumps(document), encoding="utf-8")
    return project


def _app() -> QApplication:
    return QApplication.instance() or QApplication(["ux7.5 report format tests"])


def _luminance(color: str) -> float:  # written again here, not imported: the checks must not use the code under test
    parts = []
    for offset in (1, 3, 5):
        value = int(color[offset:offset + 2], 16) / 255
        parts.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def _contrast(first: str, second: str) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _controller(tmp: Path) -> StudioController:
    csv_path = tmp / "sales.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    controller = StudioController(_app(), QSettings(str(tmp / "settings.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(csv_path, parse_file(csv_path))
    assert controller.create_measure("Total", "SUM(sales[Amount])"), controller.statusMessage
    controller.add_visual("table", "Grid", 14, 14, 480, 260)
    controller.add_field_to_well("Fields", "Category")
    controller.add_field_to_well("Fields", "Shade")
    controller.add_field_to_well("Fields", _visual_measure_binding("Total"))
    controller.set_visual_property("cf_field", "Total")
    return controller


def _rules(controller: StudioController, switch: str, rows: list[tuple[str, float, str]]) -> None:
    """Turn ``switch`` (cf_background / cf_font / cf_icons) on in Rules style with ``(op, value, colour-or-icon)`` rules."""
    controller.set_visual_property(switch, True)
    if switch != "cf_icons":
        controller.set_visual_property(f"{switch}_style", "Rules")
    for number, (op, value, last) in enumerate(rows):
        controller.set_visual_property(f"{switch}_rule_action", "Add rule")
        controller.set_visual_property(f"{switch}_r{number}_op", op)
        controller.set_visual_property(f"{switch}_r{number}_value", value)
        controller.set_visual_property(f"{switch}_r{number}_{'icon' if switch == 'cf_icons' else 'color'}", last)


class RuleFunctionTest(unittest.TestCase):
    VALUES = [10, 20, 30, None, "text"]

    def _hits(self, rule: dict) -> list[bool]:
        result = cell_formats(self.VALUES, {"background": {"style": "rules", "rules": [{**rule, "color": "#123456"}]}})
        return [cell is not None and cell.get("background") == "#123456" for cell in result]

    def test_every_operator_against_plain_python(self) -> None:
        checks = {
            ">=": lambda v: v >= 20, ">": lambda v: v > 20, "<": lambda v: v < 20, "<=": lambda v: v <= 20, "=": lambda v: v == 20,
        }
        for op, check in checks.items():
            expected = [check(v) for v in (10, 20, 30)] + [False, False]  # a blank and a text cell never match
            self.assertEqual(self._hits({"op": op, "value": 20}), expected, op)

    def test_a_between_rule_is_refused(self) -> None:
        for kind, key in (("background", "color"), ("icons", "icon")):
            rule = {"op": "between", "value": 1, key: "#ffffff" if key == "color" else "circle"}
            entry = {"style": "rules", "rules": [rule]} if kind == "background" else {"rules": [rule]}
            message = validate_conditional_formats({"Total": {kind: entry}}) or ""
            self.assertIn("needs an operator: >=, >, <, <=, =.", message, kind)

    def test_first_match_wins_in_the_saved_order(self) -> None:
        red, green = {"op": ">=", "value": 20, "color": "#ff0000"}, {"op": ">=", "value": 0, "color": "#00ff00"}
        first = cell_formats([10, 25], {"background": {"style": "rules", "rules": [red, green]}})
        second = cell_formats([10, 25], {"background": {"style": "rules", "rules": [green, red]}})
        self.assertEqual([c["background"] for c in first], ["#00ff00", "#ff0000"])
        self.assertEqual([c["background"] for c in second], ["#00ff00", "#00ff00"])

    def test_field_value_takes_a_colour_code_only(self) -> None:
        rule = {"background": {"style": "field_value", "field": "Shade"}}
        texts = {"Shade": ["#FF0000", " #00ff00 ", "red", "", None, "#12345"]}
        result = cell_formats([1, 2, 3, 4, 5, None], rule, texts)
        self.assertEqual([None if c is None else c["background"] for c in result[:2]], ["#ff0000", "#00ff00"])
        self.assertEqual(result[2:5], [None, None, None])
        self.assertIsNone(result[5])  # "#12345" is not #RRGGBB; the number is blank too

    def test_validation_names_the_problem(self) -> None:
        good = {"Total": {"background": {"style": "rules", "rules": [{"op": ">=", "value": 1, "color": "#ffffff"}]}}}
        self.assertIsNone(validate_conditional_formats(good))
        bad = [
            ({"background": {"style": "rules", "rules": [{"op": "!=", "value": 1, "color": "#ffffff"}]}}, "operator"),
            ({"background": {"style": "rules", "rules": [{"op": ">=", "value": "1", "color": "#ffffff"}]}}, "number"),
            ({"background": {"style": "rules", "rules": [{"op": ">=", "value": 1, "color": "red"}]}}, "#RRGGBB"),
            ({"background": {"style": "stripes"}}, "style"),
            ({"background": {"style": "field_value"}}, "field"),
            ({"icons": {"rules": [{"op": ">=", "value": 1, "icon": "star"}]}}, "icon"),
            ({"data_bars": {"style": "rules", "rules": []}}, "no style"),
        ]
        for entry, word in bad:
            self.assertIn(word, validate_conditional_formats({"Total": entry}) or "", entry)

    def test_icons_pick_the_first_matching_rule(self) -> None:
        rules = {"icons": {"rules": [
            {"op": ">=", "value": 50, "icon": "circle", "color": "#00aa00"},
            {"op": ">=", "value": 0, "icon": "triangle"},
        ]}}
        result = cell_formats([80, 5, -3, None], rules)
        self.assertEqual((result[0]["icon"], result[0]["icon_color"]), ("circle", "#00aa00"))
        self.assertEqual(result[1]["icon"], "triangle")
        self.assertEqual(result[2:], [None, None])  # no default thresholds: no rule, no icon


class ContrastTest(unittest.TestCase):
    def test_the_text_on_every_gradient_cell_reaches_4_5_to_1(self) -> None:
        values = list(range(0, 101, 5))
        for low, high in (("#DEEFFF", "#118DFF"), ("#000000", "#c8c8c8"), ("#0b3d75", "#118DFF"), ("#ffff00", "#ff0000")):
            result = cell_formats(values, {"background": {"min_color": low, "max_color": high}})
            for cell in result:
                self.assertGreaterEqual(_contrast(cell.get("font", "#344251"), cell["background"]), 4.5, (low, high, cell))

    def test_a_font_rule_the_user_set_is_kept(self) -> None:
        rules = {"background": {"min_color": "#000000", "max_color": "#000000"}, "font": {"min_color": "#111111", "max_color": "#111111"}}
        self.assertEqual(cell_formats([1], rules)[0]["font"], "#111111")

    def test_the_default_bar_colour_reaches_3_to_1_on_its_cell(self) -> None:
        for background in ("#DEEFFF", "#118DFF", "#000000", "#ffffff"):
            rules = {
                "background": {"min_color": background, "max_color": background},
                "data_bars": {"positive_color": "#118DFF", "negative_color": "#D64550"},
            }
            for cell in cell_formats([-5, 10, 40], rules):
                self.assertGreaterEqual(_contrast(cell["bar_color"], cell["background"]), 3.0, (background, cell))

    def test_a_bar_colour_the_user_chose_is_kept(self) -> None:
        rules = {"background": {"min_color": "#ffffff", "max_color": "#ffffff"}, "data_bars": {"positive_color": "#fefefe", "negative_color": "#fdfdfd"}}
        self.assertEqual(cell_formats([4, 8], rules)[1]["bar_color"], "#fefefe")


class ControllerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ux75_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        PNG_DIR.mkdir(parents=True, exist_ok=True)

    def _column(self, controller: StudioController, key: str, column: int = 2) -> list:
        rows = controller.visualTableData("Grid")["rows"]
        self.assertEqual([row["values"][0] for row in rows], ORDER)
        return [(row["formats"][column] or {}).get(key) for row in rows]

    def test_rules_in_order_first_match_wins(self) -> None:
        controller = _controller(self.root)
        _rules(controller, "cf_background", [(">=", 50, "#ff0000"), (">=", 0, "#00ff00")])
        expected = [None, "#00ff00", "#00ff00", "#ff0000"]  # A=-20 no rule, B=0, C=30, D=80
        self.assertEqual([(None if SUMS[c] < 0 else ("#ff0000" if SUMS[c] >= 50 else "#00ff00")) for c in ORDER], expected)
        self.assertEqual(self._column(controller, "background"), expected)
        controller.set_visual_property("cf_background_r0_value", -100)  # now the first rule holds for every cell
        self.assertEqual(self._column(controller, "background"), ["#ff0000"] * 4)

    def test_the_editor_refuses_a_between_operator(self) -> None:
        controller = _controller(self.root)
        _rules(controller, "cf_background", [(">=", 0, "#112233")])
        controller.set_visual_property("cf_background_r0_op", "between")
        visual = controller._active_page()["visuals"][0]
        self.assertEqual(visual["conditional_formats"]["Total"]["background"]["rules"][0]["op"], ">=")

    def test_a_non_number_is_refused_and_nothing_changes(self) -> None:
        controller = _controller(self.root)
        _rules(controller, "cf_font", [(">=", 5, "#ff0000")])
        controller.set_visual_property("cf_font_r0_value", "abc")
        self.assertEqual(controller._active_page()["visuals"][0]["conditional_formats"]["Total"]["font"]["rules"][0]["value"], 5)
        controller.set_visual_property("cf_font_r0_color", "red")
        self.assertEqual(controller._active_page()["visuals"][0]["conditional_formats"]["Total"]["font"]["rules"][0]["color"], "#ff0000")

    def test_field_value_colours_come_from_the_text_field(self) -> None:
        controller = _controller(self.root)
        controller.set_visual_property("cf_background", True)
        controller.set_visual_property("cf_background_style", "Field value")
        controller.set_visual_property("cf_background_field", "Shade")
        visual = controller._active_page()["visuals"][0]
        self.assertEqual(visual["conditional_formats"]["Total"]["background"], {"style": "field_value", "field": "Shade"})
        shade = {"A": "#ff0000", "B": "#00ff00", "C": "#0000ff", "D": None}  # the Shade text of each category in the CSV
        self.assertEqual(self._column(controller, "background"), [shade[c] for c in ORDER])  # "not a colour" gives none
        names = [item["key"] for item in {g["name"]: g for g in controller.activeVisualPropertyGroups}["Cell elements"]["properties"]]
        self.assertIn("cf_background_field", names)

    def test_pane_lists_rule_controls(self) -> None:
        controller = _controller(self.root)
        _rules(controller, "cf_background", [(">=", 1, "#ff0000")])
        properties = {g["name"]: g for g in controller.activeVisualPropertyGroups}["Cell elements"]["properties"]
        keys = [item["key"] for item in properties]
        for key in ("cf_background_style", "cf_background_r0_op", "cf_background_r0_value", "cf_background_r0_color", "cf_background_rule_action"):
            self.assertIn(key, keys)
        style = next(item for item in properties if item["key"] == "cf_background_style")
        self.assertEqual((style["value"], style["options"]), ("Rules", ["Gradient", "Rules", "Field value"]))
        controller.set_visual_property("cf_background_rule_action", "Remove last rule")
        self.assertEqual(controller._active_page()["visuals"][0]["conditional_formats"]["Total"]["background"]["rules"], [])

    def test_save_and_reopen_keeps_rules_field_value_and_icons(self) -> None:
        controller = _controller(self.root)
        _rules(controller, "cf_background", [(">=", 50, "#ff0000")])
        _rules(controller, "cf_icons", [(">", 0, "diamond")])
        out = self.root / "rules.npa"
        self.assertTrue(controller._save_to(out), controller.statusMessage)
        document = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(document["format_version"], 100)
        saved = document["report"]["pages"][0]["visuals"][0]["conditional_formats"]["Total"]
        self.assertEqual(saved["background"]["style"], "rules")
        self.assertEqual(saved["icons"], {"rules": [{"op": ">", "value": 0, "icon": "diamond"}]})
        project, _ = load_project(out)
        self.assertEqual(project["report"]["pages"][0]["visuals"][0]["conditional_formats"]["Total"], saved)
        reopened_root = self.root / "reopen"
        reopened_root.mkdir()
        reopened = StudioController(_app(), QSettings(str(reopened_root / "s.ini"), QSettings.Format.IniFormat))
        with patch.object(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)):
            self.assertTrue(reopened.open_project_path(out))
        rows = reopened.visualTableData("Grid")["rows"]
        self.assertEqual([(row["formats"][2] or {}).get("icon") for row in rows], [None, None, "diamond", "diamond"])
        self.assertEqual(rows[3]["formats"][2]["background"], "#ff0000")

    def test_an_old_project_written_by_fix37_opens_with_the_same_gradient(self) -> None:
        document = json.loads(FIXTURE.read_text(encoding="utf-8"))
        saved = document["report"]["pages"][0]["visuals"][0]["conditional_formats"]["Total"]
        self.assertEqual(saved["background"], {"min_color": "#000000", "max_color": "#c8c8c8"})
        self.assertNotIn("style", saved["background"])
        controller = StudioController(_app(), QSettings(str(self.root / "s.ini"), QSettings.Format.IniFormat))
        with patch.object(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)):
            self.assertTrue(controller.open_project_path(_linked_here(FIXTURE, self.root, CSV)), controller.statusMessage)
        rows = controller.visualTableData("Grid")["rows"]
        self.assertEqual([row["values"][0] for row in rows], ORDER)
        self.assertEqual([row["formats"][1]["background"] for row in rows], [f"#{v:02x}{v:02x}{v:02x}" for v in (round(200 * (SUMS[c] + 20) / 100) for c in ORDER)])
        # plain Python: the bar runs from the axis (zero, a fifth in) to the value on the -20..80 scale
        self.assertEqual([round(row["formats"][1]["bar_end"] - row["formats"][1]["bar_start"], 4) for row in rows], [0.2, 0.0, 0.3, 0.8])
        self.assertTrue(all(row["formats"][1].get("bar_color") for row in rows if row["formats"][1]["bar_end"] > row["formats"][1]["bar_start"]))

    def test_an_old_project_font_and_bar_colours_against_what_fix37_gave(self) -> None:
        # fix37 (conditional_format.py at 3fbd00ac): no "font" key without a font rule (the cell keeps the table text colour
        # #344251) and "bar_color" is the saved colour as written: #D64550 below zero, #118DFF at or above zero.
        controller = StudioController(_app(), QSettings(str(self.root / "s.ini"), QSettings.Format.IniFormat))
        with patch.object(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)):
            self.assertTrue(controller.open_project_path(_linked_here(FIXTURE, self.root, CSV)), controller.statusMessage)
        rows = controller.visualTableData("Grid")["rows"]
        formats = [row["formats"][1] for row in rows]
        fix37_bar = {"A": "#D64550", "B": "#118DFF", "C": "#118DFF", "D": "#118DFF"}
        # unchanged: the bar colour where the saved colour already reads on the cell colour (3:1)
        for category, cell in zip(ORDER, formats):
            if _contrast(fix37_bar[category], cell["background"]) >= 3.0:
                self.assertEqual(cell["bar_color"].lower(), fix37_bar[category].lower(), category)
        # CHANGED by UX7.5 part C (default look only): the bar colour on the cells where fix37's colour did not read, and a
        # white default text on the dark gradient cells; fix37 had no "font" key for any cell of this entry.
        self.assertEqual([cell["bar_color"].lower() for cell in formats], ["#d64550", "#118dff", "#031526", "#0d6abf"])
        self.assertEqual([cell.get("font") for cell in formats], ["#ffffff", "#ffffff", "#ffffff", None])
        for cell in formats:
            if "font" in cell:
                self.assertGreaterEqual(_contrast(cell["font"], cell["background"]), 4.5)
        # OI-071: round 1's background and bar lengths are the ones fix37 gave (plain Python: a grey of 200 * (sum + 20) / 100 on the
        # -20..80 scale; the bar runs from the axis, a fifth in, to the value)
        self.assertEqual([cell["background"] for cell in formats], [f"#{v:02x}{v:02x}{v:02x}" for v in (round(200 * (SUMS[c] + 20) / 100) for c in ORDER)])
        self.assertEqual([round(cell["bar_end"] - cell["bar_start"], 4) for cell in formats], [0.2, 0.0, 0.3, 0.8])


class RenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ux75r_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        for name in ("question", "warning", "information", "critical"):
            patcher = patch.object(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_rule_colours_and_icons_are_drawn(self) -> None:
        controller = _controller(self.root)
        _rules(controller, "cf_background", [(">=", 50, "#ff0000"), (">=", 0, "#00ff00")])
        _rules(controller, "cf_icons", [(">=", 50, "circle"), (">=", 10, "triangle"), (">=", 0, "diamond")])
        controller.set_visual_property("cf_icons_r0_color", "#102030")
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        image = window.window.grabWindow()
        image.save(str(PNG_DIR / "rules_icons.png"))
        cell = lambda row: window.named(f"tableCell_Grid_{row}_2")  # noqa: E731
        self.assertEqual(window.pixel(image, cell(3), cell(3).width() - 4, 3), "#ff0000")  # D=80
        self.assertEqual(window.pixel(image, cell(2), cell(2).width() - 4, 3), "#00ff00")  # C=30
        icon = lambda row: next(i for i in window.items(cell(row)) if i.objectName() == "cellIcon")  # noqa: E731
        self.assertFalse(icon(0).isVisible())  # A=-20 matches no icon rule
        self.assertEqual([icon(row).property("shape") for row in (1, 2, 3)], ["diamond", "triangle", "circle"])
        centre = window.pixel(image, icon(3), 6, 6)
        self.assertEqual(centre, "#102030")  # the circle of D, drawn in its rule colour
        text = next(i for i in window.items(cell(3)) if i.property("text") == "80")
        self.assertGreater(text.property("x") if text.property("x") else 0, -1)
        self.assertGreaterEqual(_contrast(QColor(text.property("color")).name(), "#ff0000"), 4.5)

    def test_field_value_colours_are_drawn(self) -> None:
        controller = _controller(self.root)
        controller.set_visual_property("cf_background", True)
        controller.set_visual_property("cf_background_style", "Field value")
        controller.set_visual_property("cf_background_field", "Shade")
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        image = window.window.grabWindow()
        image.save(str(PNG_DIR / "field_value.png"))
        cell = lambda row: window.named(f"tableCell_Grid_{row}_2")  # noqa: E731
        # the Shade text of A, B, C is #RRGGBB; D's "not a colour" gives no background: it keeps the plain row colour
        plain = window.pixel(image, window.named("tableCell_Grid_3_1"), window.named("tableCell_Grid_3_1").width() - 4, 3)
        self.assertEqual([window.pixel(image, cell(row), cell(row).width() - 4, 3) for row in range(4)],
                         ["#ff0000", "#00ff00", "#0000ff", plain])
        self.assertNotIn(plain, ("#ff0000", "#00ff00", "#0000ff"))
        # OI-071: the text drawn on the blue cell (C) reaches 4.5:1 against that cell (the picture is checked, not only the cell colour)
        shown = [i for i in window.items(cell(2)) if str(i.property("text") or "").strip()]
        self.assertTrue(shown, "no text item in the blue cell")
        for item in shown:
            self.assertGreaterEqual(_contrast(QColor(item.property("color")).name(), "#0000ff"), 4.5, item.property("text"))

    def test_default_text_is_readable_on_a_dark_gradient(self) -> None:
        controller = _controller(self.root)
        controller.set_visual_property("cf_background", True)
        controller.set_visual_property("cf_background_min_color", "#000000")
        controller.set_visual_property("cf_background_max_color", "#202020")
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        window.window.grabWindow().save(str(PNG_DIR / "dark_gradient_text.png"))
        cell = window.named("tableCell_Grid_3_2")
        text = next(i for i in window.items(cell) if i.property("text") == "80")
        self.assertEqual(QColor(text.property("color")).name(), "#ffffff")


# Category sums for the chart tests: Amount A=31 B=5 C=12, Qty A=1 B=9 C=4 (plain Python on the rows)
CHART_CSV = "Category,Amount,Qty\nB,5,9\nA,30,1\nC,12,4\nA,1,0\n"
AMOUNT = {"A": 31, "B": 5, "C": 12}
QTY = {"A": 1, "B": 9, "C": 4}


def _chart_controller(tmp: Path) -> StudioController:
    csv_path = tmp / "chart.csv"
    csv_path.write_text(CHART_CSV, encoding="utf-8")
    controller = StudioController(_app(), QSettings(str(tmp / "settings.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(csv_path, parse_file(csv_path))
    controller.add_visual("column", "Chart", 14, 14, 300, 200)
    controller.add_field_to_well("X-axis", "Category")
    controller.add_field_to_well("Y-axis", "Amount")
    controller.add_field_to_well("Y-axis", "Qty")
    return controller


class SortByAnotherFieldTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ux75s_")
        self.addCleanup(self.tmp.cleanup)
        self.controller = _chart_controller(Path(self.tmp.name))

    def _labels(self) -> list[str]:
        return [str(row["label"]) for row in self.controller.visualSeries("Chart")]

    def test_the_menu_offers_the_value_fields_of_the_wells(self) -> None:
        self.assertEqual(list(self.controller.visualSortFields("Chart")), ["Amount", "Qty"])

    def test_sort_by_the_second_field_both_directions(self) -> None:
        self.controller.set_visual_property("sort_field", "Qty")
        self.controller.set_visual_property("sort_by", "field")
        self.controller.set_visual_property("sort_order", "desc")
        self.assertEqual(self._labels(), sorted(QTY, key=lambda c: -QTY[c]))  # B, C, A
        self.controller.set_visual_property("sort_order", "asc")
        self.assertEqual(self._labels(), sorted(QTY, key=lambda c: QTY[c]))  # A, C, B
        self.controller.set_visual_property("sort_field", "Amount")
        self.assertEqual(self._labels(), sorted(AMOUNT, key=lambda c: AMOUNT[c]))  # B, C, A

    def test_a_field_not_in_the_wells_is_refused(self) -> None:
        self.controller.set_visual_property("sort_field", "Nothing")
        self.controller.set_visual_property("sort_by", "field")  # no field chosen: refused
        visual = self.controller.activeVisualObjects[0]
        self.assertNotIn("sort_field", visual)
        self.assertNotIn("sort_by", visual)

    def test_saved_and_reopened(self) -> None:
        self.controller.set_visual_property("sort_field", "Qty")
        self.controller.set_visual_property("sort_by", "field")
        self.controller.set_visual_property("sort_order", "desc")
        out = Path(self.tmp.name) / "sorted.npa"
        self.assertTrue(self.controller._save_to(out), self.controller.statusMessage)
        visual = load_project(out)[0]["report"]["pages"][0]["visuals"][0]
        self.assertEqual((visual["sort_by"], visual["sort_field"], visual["sort_order"]), ("field", "Qty", "desc"))
        root = Path(self.tmp.name) / "reopen"
        root.mkdir()
        reopened = StudioController(_app(), QSettings(str(root / "s.ini"), QSettings.Format.IniFormat))
        with patch.object(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)):
            self.assertTrue(reopened.open_project_path(out))
        self.assertEqual([str(r["label"]) for r in reopened.visualSeries("Chart")], ["B", "C", "A"])

    def test_one_value_field_has_nothing_to_choose(self) -> None:
        self.controller.remove_field_from_well("Y-axis", "Qty")
        self.assertEqual(list(self.controller.visualSortFields("Chart")), [])


class TableSortTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ux75t_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        for name in ("question", "warning", "information", "critical"):
            patcher = patch.object(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
            patcher.start()
            self.addCleanup(patcher.stop)

    def _order(self, controller: StudioController, column: int = 0) -> list[str]:
        return [row["values"][column] for row in controller.visualTableData("Grid")["rows"]]

    def test_toggle_is_ascending_then_descending(self) -> None:
        controller = _controller(self.root)
        self.assertEqual(self._order(controller), ORDER)  # the order the table had before any click
        controller.toggleVisualTableSort("Grid", "Total")
        self.assertEqual(self._order(controller), sorted(ORDER, key=lambda c: SUMS[c]))  # A(-20) B(0) C(30) D(80)
        controller.toggleVisualTableSort("Grid", "Total")
        self.assertEqual(self._order(controller), sorted(ORDER, key=lambda c: -SUMS[c]))
        controller.toggleVisualTableSort("Grid", "Total")
        self.assertEqual(self._order(controller), sorted(ORDER, key=lambda c: SUMS[c]))
        controller.toggleVisualTableSort("Grid", "Category")  # another column starts ascending again
        controller.toggleVisualTableSort("Grid", "Category")
        self.assertEqual(self._order(controller), sorted(ORDER, reverse=True))

    def test_numbers_sort_as_numbers_not_text(self) -> None:
        csv_path = self.root / "n.csv"
        csv_path.write_text("Name,Amount\nx,9\ny,10\nz,100\nw,\n", encoding="utf-8")
        controller = StudioController(_app(), QSettings(str(self.root / "n.ini"), QSettings.Format.IniFormat))
        assert controller._commit_import(csv_path, parse_file(csv_path))
        controller.add_visual("table", "Grid", 14, 14, 400, 260)
        controller.add_field_to_well("Fields", "Name")
        controller.add_field_to_well("Fields", "Amount")
        controller.toggleVisualTableSort("Grid", "Amount")
        self.assertEqual(self._order(controller, 1), ["9", "10", "100", ""])  # numbers, not text ("10" < "100" < "9"); the blank last
        controller.toggleVisualTableSort("Grid", "Amount")
        self.assertEqual(self._order(controller, 1), ["100", "10", "9", ""])  # the blank stays last when descending

    def test_cell_formats_follow_their_rows_after_a_sort(self) -> None:
        controller = _controller(self.root)
        _rules(controller, "cf_background", [(">=", 50, "#ff0000")])
        controller.toggleVisualTableSort("Grid", "Total")
        controller.toggleVisualTableSort("Grid", "Total")  # descending: D first
        rows = controller.visualTableData("Grid")["rows"]
        self.assertEqual(rows[0]["values"][0], "D")
        self.assertEqual(rows[0]["formats"][2]["background"], "#ff0000")
        self.assertIsNone(rows[1]["formats"][2])

    def test_a_header_click_with_the_real_mouse_sorts_and_shows_the_arrow(self) -> None:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        controller = _controller(self.root)
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        header = window.named("tableHeaderSort_Grid_2")
        for _click in range(2):  # first click ascending, second descending
            point = header.mapToScene(header.boundingRect().center()).toPoint()
            QTest.mouseClick(window.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(point.x(), point.y()))
            for _ in range(4):
                QApplication.processEvents()
        window.window.grabWindow().save(str(PNG_DIR / "table_sorted_desc.png"))
        self.assertEqual(self._order(controller), sorted(ORDER, key=lambda c: -SUMS[c]))
        texts = [i.property("text") for i in window.items(window.named("tableHeaderCell_Grid_2")) if i.property("text")]
        self.assertTrue(any("\u25bc" in str(t).lower() for t in texts), texts)


class HeaderHoverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ux75h_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        PNG_DIR.mkdir(parents=True, exist_ok=True)

    def test_the_header_follows_the_mouse_and_returns_to_the_selected_visual(self) -> None:
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtTest import QTest

        controller = _chart_controller(self.root)
        controller.add_visual("card", "Plain", 600, 400, 200, 120)
        controller.selectVisual("Chart")
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        header = window.named("visualHeader")
        body = window.named("reportPageBody")
        self.assertTrue(header.isVisible())  # selected visual: shown as before
        self.assertAlmostEqual(header.property("x") + header.property("width"), 14 + 300 - 4, delta=1)

        def move_to(page_x: float, page_y: float) -> None:
            scene = body.mapToScene(QPointF(page_x, page_y))
            QTest.mouseMove(window.window, QPoint(int(scene.x()), int(scene.y())))
            for _ in range(4):
                QApplication.processEvents()

        # hover another visual: its header shows (the card has a header in this build; a card is not a shape/button/image)
        move_to(700, 450)
        self.assertTrue(header.isVisible())
        self.assertAlmostEqual(header.property("x") + header.property("width"), 600 + 200 - 4, delta=1)
        window.window.grabWindow().save(str(PNG_DIR / "header_hover.png"))
        # hover empty page: back to the selected visual
        move_to(1000, 650)
        self.assertAlmostEqual(header.property("x") + header.property("width"), 14 + 300 - 4, delta=1)

    def test_an_unselected_visual_shows_a_header_on_hover(self) -> None:
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtTest import QTest

        controller = _chart_controller(self.root)
        controller.selectVisual("")  # nothing selected (an unknown title keeps the old selection, so clear it below)
        controller._selected_visual = ""
        controller._selected_visual_ids = []
        controller.stateChanged.emit()
        window = _Window(controller)
        self.addCleanup(lambda: window.window.hide())
        header = window.named("visualHeader")
        self.assertFalse(header.isVisible())
        body = window.named("reportPageBody")
        scene = body.mapToScene(QPointF(150, 100))
        QTest.mouseMove(window.window, QPoint(int(scene.x()), int(scene.y())))
        for _ in range(4):
            QApplication.processEvents()
        self.assertTrue(header.isVisible())
        window.window.grabWindow().save(str(PNG_DIR / "header_hover_unselected.png"))
        far = body.mapToScene(QPointF(1000, 650))
        QTest.mouseMove(window.window, QPoint(int(far.x()), int(far.y())))
        for _ in range(4):
            QApplication.processEvents()
        self.assertFalse(header.isVisible())


class ModelButtonStyleTest(unittest.TestCase):
    def test_model_view_buttons_are_flat_like_the_ribbon(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ux75m_") as tmp:
            controller = _controller(Path(tmp))
            window = _Window(controller)
            try:
                controller.setCurrentView("Model")
                for _ in range(6):
                    QApplication.processEvents()
                button = window.named("toggleModelDiagramButton")
                image = window.window.grabWindow()
                image.save(str(PNG_DIR / "model_buttons.png"))
                inside = window.pixel(image, button, 1, button.height() / 2)  # where the old outline was drawn
                outside = window.pixel(image, button, -4, button.height() / 2)
                centre_top = window.pixel(image, button, button.width() / 2, 1)
                self.assertEqual(inside, outside)  # no border and no fill at rest
                self.assertEqual(centre_top, outside)
            finally:
                window.window.hide()


if __name__ == "__main__":
    unittest.main()
