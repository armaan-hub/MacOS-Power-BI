"""UX17.4: the hunts' cause groups and old rows. Real editor / app offscreen, real clicks; values against plain Python on the rows below."""

from __future__ import annotations

import os
import unittest
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabBar, QToolButton

from analytics_studio.power_query_values import is_cell_error
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.transformations import apply_transformations, validate_steps

VALUES = [" east - one", "west-two", "plain", "", None, "a-b-c"]


def app() -> QApplication:
    return QApplication.instance() or QApplication(["Analytics Studio tests"])


def open_editor(rows: list[dict], headers: list[str]) -> TransformDataDialog:
    app()
    dialog = TransformDataDialog(ImportCandidate("inline", list(headers), [dict(r) for r in rows], {}, []), query_name="Q1")
    dialog.resize(1500, 850)
    dialog.show()
    QTest.qWait(50)
    return dialog


def close_editor(dialog: TransformDataDialog) -> None:
    sub = dialog._operation_dialog
    if sub is not None:
        sub.reject()
    dialog.hide()
    dialog.deleteLater()


def ribbon_click(dialog: TransformDataDialog, tab: str, object_name: str) -> None:
    for bar in dialog.findChildren(QTabBar):
        for index in range(bar.count()):
            if bar.tabText(index).replace("&", "") == tab and bar.isVisible():
                QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(index).center())
    QTest.qWait(50)
    buttons = [b for b in dialog.findChildren(QToolButton, object_name) if b.isVisible()]
    assert buttons, f"{object_name} is not visible on the {tab} tab"
    QTest.mouseClick(buttons[0], Qt.MouseButton.LeftButton)
    QTest.qWait(50)


def result(dialog: TransformDataDialog) -> ImportCandidate:
    return apply_transformations(dialog._source_candidate, validate_steps(dialog._steps))


# Power BI's measured rules (tests/pq_text*_answers.json): a null cell gives "" (tx1_0); Text.BetweenDelimiters keeps the
# rest of the text when only the end delimiter is missing (gm1_159).
def before_of(value):
    return "" if value is None else value.split("-", 1)[0]


def after_of(value):
    return "" if value is None else (value.split("-", 1)[1] if "-" in value else "")


def between_of(value):
    if value is None or "-" not in value:
        return ""
    return value.split("-", 1)[1].split("-", 1)[0]


class AddColumnDelimiterTests(unittest.TestCase):
    """OI-329: Add Column > Text Before / After / Between Delimiters must add a column and leave the source alone."""

    def run_command(self, tab: str, command: str, *, side: str | None = None, end: str | None = None):
        dialog = open_editor([{"Region": v, "Other": "k"} for v in VALUES], ["Region", "Other"])
        try:
            ribbon_click(dialog, tab, f"powerQueryCommand_{command}")
            dialog.column_combo.setCurrentText("Region")
            if side:
                dialog.option_combo.setCurrentIndex(dialog.option_combo.findData(side))
            dialog.delimiter_edit.setText("-")
            if end:
                dialog.end_delimiter_edit.setText(end)
            QTest.mouseClick(dialog._operation_dialog.ok_button, Qt.MouseButton.LeftButton)
            QTest.qWait(50)
            self.assertEqual(len(dialog._steps), 1, dialog.error_label.text())
            return result(dialog)
        finally:
            close_editor(dialog)

    def check_added(self, out: ImportCandidate, name: str, want) -> None:
        self.assertEqual(out.headers, ["Region", "Other", name])
        self.assertEqual([r["Region"] for r in out.rows], VALUES)
        self.assertEqual([r[name] for r in out.rows], [want(v) for v in VALUES])

    def test_add_column_text_before_keeps_the_source(self):
        out = self.run_command("Add Column", "extract_text_by_delimiter", side="before")
        self.check_added(out, "Text Before Delimiter", before_of)

    def test_add_column_text_after_keeps_the_source(self):
        out = self.run_command("Add Column", "extract_text_by_delimiter", side="after")
        self.check_added(out, "Text After Delimiter", after_of)

    def test_add_column_text_between_keeps_the_source(self):
        out = self.run_command("Add Column", "extract_text_between_delimiters", end="-")
        self.check_added(out, "Text Between Delimiters", between_of)

    def test_transform_text_before_still_replaces_the_column(self):
        out = self.run_command("Transform", "extract_text_by_delimiter", side="before")
        self.assertEqual(out.headers, ["Region", "Other"])
        self.assertEqual([r["Region"] for r in out.rows], [v if v in (None, "") else v.split("-", 1)[0] for v in VALUES])


class ChangeTypeDateTimeTests(unittest.TestCase):
    """OI-330: Date/Time reads month/day/year slash text, as Power BI en-US does (tests/pq_change_type_answers.json)."""

    def convert(self, values):
        dialog = open_editor([{"When": v} for v in values], ["When"])
        try:
            menu = dialog._build_change_type_menu(0)
            next(a for a in menu.actions() if a.text() == "Date/Time").trigger()
            QTest.qWait(50)
            self.assertEqual(len(dialog._steps), 1, dialog.error_label.text())
            return [r["When"] for r in result(dialog).rows]
        finally:
            close_editor(dialog)

    def test_slash_dates_and_times_convert(self):
        got = self.convert([
            "09/05/2026", "01/02/2024 13:45", "1/2/2024 1:45:30 PM", "2026-03-07 10:00:00", "2026-03-07",
        ])
        self.assertEqual(got, [
            datetime(2026, 9, 5), datetime(2024, 1, 2, 13, 45), datetime(2024, 1, 2, 13, 45, 30),
            datetime(2026, 3, 7, 10), datetime(2026, 3, 7),
        ])

    def test_day_first_and_hour_24_stay_errors(self):
        for got in self.convert(["31/12/2024 10:20:30", "1/2/2024 24:00", "13/13/2024", "abc"]):
            self.assertTrue(is_cell_error(got), got)


class PromoteHeadersSpacesTests(unittest.TestCase):
    """OI-331: the command keeps the header's spaces (tests/pq_promote_headers_answers.json h0004)."""

    ROWS = [{"Column1": " east", "Column2": "n "}, {"Column1": "1", "Column2": "2"}]

    def test_command_keeps_spaces(self):
        dialog = open_editor(self.ROWS, ["Column1", "Column2"])
        try:
            ribbon_click(dialog, "Home", "powerQueryCommand_promote_headers")
            self.assertEqual(result(dialog).headers, [" east", "n "], dialog.error_label.text())
        finally:
            close_editor(dialog)

    def test_a_saved_step_without_the_key_still_trims(self):
        source = ImportCandidate("inline", ["Column1", "Column2"], [dict(r) for r in self.ROWS], {}, [])
        out = apply_transformations(source, validate_steps([{"op": "promote_headers"}]))
        self.assertEqual(out.headers, ["east", "n"])


if __name__ == "__main__":
    unittest.main()
