"""Render every dialog and the main views offscreen under a dark and a light palette, with an objective report.

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/ui_screenshots.py --out <folder> [--only NAME[,NAME]] [--palettes dark,light]

Each palette runs in a fresh child process (--child, internal). The parent merges the child results, measures the
dark-to-light pixel difference, writes contact sheets, report.json and report.md, and prints a short summary.
Exit 0 when the run completes (defects are reported, not failed). Exit 2 when an analytics_studio QDialog class is
neither in FACTORY nor in SKIPPED.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import importlib.util
import json
import os
import pkgutil
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402

from ui_contrast import image_channels, text_contrast_from_image  # noqa: E402

from analytics_studio.drive.palettes import apply_simulated_palette  # noqa: E402
from analytics_studio.drive.snapshot import widget_ink  # noqa: E402

CHECKS = ("low_contrast", "clipped_text", "disabled_without_reason", "missing_icon", "tab_order", "default_button")
QML_TABS = ("File", "Home", "Insert", "Modeling", "View", "Optimize", "Help")
MAX_CHILD_SECONDS = 1500

SKIPPED: dict[str, str] = {}


# ---------------------------------------------------------------- discovery

def discover_dialog_classes() -> dict[str, type]:
    """Import every analytics_studio module and return the QDialog subclasses defined there, by class name."""
    import analytics_studio
    from PySide6.QtWidgets import QDialog

    for info in pkgutil.walk_packages(analytics_studio.__path__, "analytics_studio."):
        try:
            importlib.import_module(info.name)
        except Exception as exc:  # a module that cannot import is reported, not hidden
            print(f"warning: cannot import {info.name}: {exc}", file=sys.stderr)
    found: dict[str, type] = {}
    stack = [QDialog]
    while stack:
        for sub in stack.pop().__subclasses__():
            stack.append(sub)
            if sub.__module__.startswith("analytics_studio."):
                found[sub.__name__] = sub
    return found


# ---------------------------------------------------------------- synthetic data

class Workspace:
    """Synthetic inputs only: no real company, file or folder names."""

    HEADERS = ["Region", "Product", "Amount", "Date"]

    def __init__(self, tmp: Path) -> None:
        from analytics_studio.file_import import ImportCandidate
        from analytics_studio.store.stats import ColumnStat, TableStats

        self.tmp = tmp
        rows = [
            {"Region": "North", "Product": "Alpha", "Amount": "100", "Date": "2024-01-05"},
            {"Region": "South", "Product": "Beta", "Amount": "200", "Date": "2024-02-07"},
            {"Region": "North", "Product": "Gamma", "Amount": "150", "Date": "2024-03-09"},
            {"Region": "East", "Product": "Alpha", "Amount": "90", "Date": "2024-04-11"},
            {"Region": "West", "Product": "Beta", "Amount": "260", "Date": "2024-05-13"},
            {"Region": "South", "Product": "Gamma", "Amount": "310", "Date": "2024-06-15"},
        ]
        self.headers = list(self.HEADERS)
        self.candidate = ImportCandidate("inline", self.headers, rows, {}, [])
        self.targets = ImportCandidate("inline", ["Region", "Target"], [
            {"Region": "North", "Target": "500"}, {"Region": "South", "Target": "400"},
        ], {}, [])
        column_types = {"Region": "text", "Product": "text", "Amount": "whole_number", "Date": "date"}
        self.table_list = [
            {"id": "sales", "sourceId": "sales", "name": "Sales", "displayName": "Sales", "kind": "inline", "loaded": True,
             "loadEnabled": True, "headers": self.headers, "columnTypes": column_types,
             "calculatedColumns": [], "queryOperation": ""},
            {"id": "targets", "sourceId": "targets", "name": "Targets", "displayName": "Targets", "kind": "inline", "loaded": True,
             "loadEnabled": True, "headers": ["Region", "Target"],
             "columnTypes": {"Region": "text", "Target": "whole_number"},
             "calculatedColumns": [], "queryOperation": ""},
        ]
        self.candidates = {"sales": self.candidate, "targets": self.targets}
        self.query_list = [
            {"id": "source", "name": "Sales", "query_definition": {}},
            {"id": "reference", "name": "Sales Reference",
             "query_definition": {"operation": "reference", "source_ids": ["source"]}},
        ]
        self.stats = TableStats(
            table="Sales", rows=6,
            columns=tuple(
                ColumnStat(name=name, label=name, stored_type=kind, rows=6, null_count=0, empty_count=0,
                           distinct_approx=distinct, max_chars=max_chars, avg_chars=avg_chars,
                           approx_bytes=approx, warnings=())
                for name, kind, distinct, max_chars, avg_chars, approx in (
                    ("Region", "text", 3, 5, 5.0, 40),
                    ("Product", "text", 3, 5, 4.7, 40),
                    ("Amount", "whole_number", 6, 3, 3.0, 48),
                    ("Date", "date", 6, 10, 10.0, 48),
                )
            ),
            approx_bytes=176, warnings=(),
        )
        self.xlsx = tmp / "synthetic-workbook.xlsx"
        self._write_workbook()
        self.folder = tmp / "synthetic-folder"
        self.folder.mkdir(exist_ok=True)
        (self.folder / "part-one.csv").write_text("Region,Amount\nNorth,100\n", encoding="utf-8")
        (self.folder / "part-two.csv").write_text("Region,Amount\nSouth,200\n", encoding="utf-8")

    def _write_workbook(self) -> None:
        import openpyxl

        wb = openpyxl.Workbook()
        sales = wb.active
        sales.title = "Sales"
        sales.append(["Region", "Amount"])
        sales.append(["North", 100])
        sales.append(["South", 200])
        titled = wb.create_sheet("Titled")
        titled.append(["Quarterly summary"])
        titled.append([])
        titled.append(["Region", "Amount"])
        titled.append(["East", 90])
        other = wb.create_sheet("Other")
        other.append(["Code"])
        other.append(["A1"])
        wb.save(self.xlsx)


# ---------------------------------------------------------------- pixel and widget checks

def _font_pt_and_bold(font) -> tuple[float, bool]:
    from PySide6.QtGui import QFont

    pt = font.pointSizeF()
    if pt <= 0:
        pt = font.pixelSize() * 0.75 if font.pixelSize() > 0 else 9.0
    return pt, font.weight() >= QFont.Weight.Bold


def _threshold(font) -> float:
    pt, bold = _font_pt_and_bold(font)
    return 3.0 if (pt >= 18 or (pt >= 14 and bold)) else 4.5


def _fully_transparent(qimage) -> bool:
    channels = image_channels(qimage)
    return not bool(np.any(channels[:, :, 3]))


def _column_count(model) -> int:
    try:
        return int(model.columnCount())
    except TypeError:
        return 1


def _ancestor_named(widget, object_name: str) -> bool:
    parent = widget.parentWidget()
    while parent is not None:
        if parent.objectName() == object_name:
            return True
        parent = parent.parentWidget()
    return False


def _describe(widget) -> str:
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QTextEdit

    text = ""
    if isinstance(widget, (QLabel, QAbstractButton, QLineEdit)):
        text = widget.text()
    elif isinstance(widget, QComboBox):
        text = widget.currentText()
    elif isinstance(widget, (QPlainTextEdit, QTextEdit)):
        text = widget.toPlainText()
    name = widget.objectName() or widget.metaObject().className()
    return f"{name} [{widget.metaObject().className()}] {text[:40]}".rstrip()


def analyse(root, img) -> dict:
    """Run the six checks on a rendered root widget. img is root.grab().toImage() (same coordinates)."""
    from PySide6.QtCore import QPoint, QRect, QSize, Qt
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import (
        QAbstractButton, QAbstractItemView, QComboBox, QGroupBox, QHeaderView, QLabel, QLineEdit,
        QPlainTextEdit, QPushButton, QTabBar, QTextEdit, QToolButton, QWidget,
    )

    widgets = [root] + root.findChildren(QWidget)
    screen = QRect(0, 0, img.width(), img.height())
    low = {"enabled": [], "disabled": [], "unmeasured": []}
    clipped: list[dict] = []
    disabled_no_reason: list[dict] = []
    missing_icon: list[dict] = []
    default_buttons: list[str] = []
    ribbon_default_buttons: list[str] = []
    samples: list[dict] = []

    def visible(widget) -> bool:
        return widget.isVisibleTo(root) and widget.width() > 0 and widget.height() > 0

    def sample(obj, text: str, rect: QRect, enabled: bool, font, kind: str) -> None:
        if not text or rect.width() < 3 or rect.height() < 3:
            return
        samples.append({
            "objectName": obj.objectName() if hasattr(obj, "objectName") else "", "class": kind,
            "text": text, "rect": rect.intersected(screen), "enabled": enabled, "font": font,
        })

    def to_root(widget, point: QPoint) -> QPoint:
        return widget.mapTo(root, point)

    def clip_check(widget, text: str, enabled: bool, icon_width: int) -> None:
        shown = text.replace("&&", "\0").replace("&", "").replace("\0", "&")
        metrics = QFontMetrics(widget.font())
        need = max(metrics.horizontalAdvance(line) for line in shown.splitlines() or [""]) + icon_width
        avail = widget.contentsRect().width()
        if need > avail + 1:
            clipped.append({"objectName": widget.objectName(), "class": widget.metaObject().className(),
                            "text": text[:40], "needed_px": need, "available_px": avail, "enabled": enabled})

    for widget in widgets:
        if not visible(widget):
            # UX4.4 (UI-031): the dialog's default QPushButton may sit on a ribbon tab that is not shown. Rule: "Power BI
            # keeps Close & Apply on the Home tab only" (from docs, not measured: Microsoft "The Power Query editor"
            # ribbon page), so on the other tabs the default is on the hidden Home page; it still counts for the dialog.
            if (isinstance(widget, QPushButton) and widget.isDefault() and widget.isEnabledTo(root)
                    and _ancestor_named(widget, "powerQueryRibbonTabs")):
                ribbon_default_buttons.append(_describe(widget))
            continue
        enabled = widget.isEnabledTo(root)
        origin = to_root(widget, QPoint(0, 0))
        rect = QRect(origin, widget.size())
        kind = widget.metaObject().className()

        if isinstance(widget, QLabel):
            text = widget.text()
            if text and not (widget.pixmap() is not None and not widget.pixmap().isNull()):
                flags = int(widget.alignment()) | (int(Qt.TextFlag.TextWordWrap) if widget.wordWrap() else 0)
                text_box = QFontMetrics(widget.font()).boundingRect(widget.contentsRect(), flags, text)
                sample(widget, text[:40], QRect(to_root(widget, text_box.topLeft()), text_box.size()),
                       enabled, widget.font(), kind)
                if not widget.wordWrap():
                    clip_check(widget, text, enabled, 0)

        elif isinstance(widget, QAbstractButton):
            text = widget.text()
            icon = widget.icon()
            beside = not (isinstance(widget, QToolButton)
                          and widget.toolButtonStyle() != Qt.ToolButtonStyle.ToolButtonTextBesideIcon) \
                and not widget.property("iconOverText")  # a custom-painted button (UX3.5 Close & Apply)
            icon_width = 0 if icon.isNull() or not beside else widget.iconSize().width() + 4
            if text:
                under_icon = not icon.isNull() and (
                    (isinstance(widget, QToolButton)
                     and widget.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                    or bool(widget.property("iconOverText")))
                align = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom if under_icon \
                    else Qt.AlignmentFlag.AlignCenter
                text_box = QFontMetrics(widget.font()).boundingRect(widget.contentsRect(), int(align), text)
                sample(widget, text[:40], QRect(to_root(widget, text_box.topLeft()), text_box.size()),
                       enabled, widget.font(), kind)
                clip_check(widget, text, enabled, icon_width)
            if not widget.isEnabled():
                explained = bool(widget.toolTip())
                parent = widget.parentWidget()
                if not explained and parent is not None:
                    explained = any(label.text().strip() and visible(label)
                                    for label in parent.findChildren(QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly))
                if not explained:
                    disabled_no_reason.append({"objectName": widget.objectName(), "class": kind, "text": text[:40]})
            if isinstance(widget, QPushButton) and widget.isDefault():
                default_buttons.append(_describe(widget))
            if isinstance(widget, QToolButton):
                name = widget.objectName()
                if (name.startswith("powerQuery") and name.endswith("Button")) or _ancestor_named(widget, "powerQueryRibbonTabs"):
                    pixmap_image = icon.pixmap(QSize(32, 32)).toImage() if not icon.isNull() else None
                    if icon.isNull() or _fully_transparent(pixmap_image):
                        missing_icon.append({"objectName": name, "class": kind, "text": text[:40]})

        elif isinstance(widget, QLineEdit):
            text = widget.text() or widget.placeholderText()
            sample(widget, text[:40], widget_ink(widget, rect, text[:40]), enabled, widget.font(), kind)

        elif isinstance(widget, (QPlainTextEdit, QTextEdit)):
            text = widget.toPlainText()[:40].split("\n")[0]
            sample(widget, text, widget_ink(widget, rect, text), enabled, widget.font(), kind)

        elif isinstance(widget, QComboBox):
            text = widget.currentText()[:40]
            sample(widget, text, widget_ink(widget, rect, text), enabled, widget.font(), kind)

        elif isinstance(widget, QGroupBox):
            title = widget.title()
            if title:
                fm = QFontMetrics(widget.font())
                title_rect = QRect(origin.x() + 10, origin.y(), fm.horizontalAdvance(title) + 4, fm.height() + 4)
                sample(widget, title[:40], title_rect, enabled, widget.font(), kind)

        elif isinstance(widget, QTabBar):
            for index in range(widget.count()):
                tab_rect = widget.tabRect(index)
                origin_tab = widget.mapTo(root, tab_rect.topLeft())
                sample(widget, widget.tabText(index)[:40], QRect(origin_tab, tab_rect.size()),
                       enabled and widget.isTabEnabled(index), widget.font(), kind)

        elif isinstance(widget, QHeaderView):
            for index in range(widget.count()):
                if widget.isSectionHidden(index):
                    continue
                section_at = widget.sectionViewportPosition(index)
                if widget.orientation() == Qt.Orientation.Horizontal:
                    section_rect = QRect(widget.mapTo(root, QPoint(section_at, 0)),
                                         QSize(widget.sectionSize(index), widget.height()))
                else:
                    section_rect = QRect(widget.mapTo(root, QPoint(0, section_at)),
                                         QSize(widget.width(), widget.sectionSize(index)))
                text = widget.model().headerData(index, widget.orientation(), Qt.ItemDataRole.DisplayRole) if widget.model() else None
                if text is not None:
                    label = str(text)[:40]
                    band = section_rect.adjusted(1, 1, -1, -1)
                    flags = int(Qt.AlignmentFlag.AlignCenter)
                    if hasattr(widget, "_HEADER_ROW_HEIGHT"):
                        band = QRect(section_rect.x(), section_rect.y(), section_rect.width(),
                                     int(widget._HEADER_ROW_HEIGHT))
                        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                    box = QFontMetrics(widget.font()).boundingRect(band, flags, label)
                    box = box if not box.isEmpty() else band
                    # A section scrolled out of the header is not painted: clip to the visible header and skip text
                    # that is less than half visible (same visibility rule as drive/snapshot.py), so the rect never
                    # lands on the border or the window background below the header.
                    shown_box = box.intersected(QRect(origin, widget.size()))
                    if shown_box.isEmpty() or shown_box.width() * shown_box.height() * 2 < box.width() * box.height():
                        continue
                    sample(widget, label, shown_box, enabled, widget.font(), kind)

        elif isinstance(widget, QAbstractItemView):
            model = widget.model()
            viewport = widget.viewport()
            viewport_rect = QRect(0, 0, viewport.width(), viewport.height())
            if model is not None:
                rows_done = 0
                for row in range(model.rowCount()):
                    if rows_done >= 5:
                        break
                    drew = False
                    for column in range(_column_count(model)):
                        index = model.index(row, column)
                        item_rect = widget.visualRect(index).intersected(viewport_rect)
                        if item_rect.isEmpty():
                            continue
                        text = index.data(Qt.ItemDataRole.DisplayRole)
                        if text is None:
                            continue
                        item_origin = viewport.mapTo(root, item_rect.topLeft())
                        cell = QRect(item_origin, item_rect.size())
                        label = str(text)[:40]
                        align = index.data(Qt.ItemDataRole.TextAlignmentRole)
                        flags = int(align) if align is not None else \
                            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                        box = QFontMetrics(widget.font()).boundingRect(cell, flags, label)
                        sample(widget, label, box.intersected(cell) if not box.isEmpty() else cell,
                               enabled and bool(index.flags() & Qt.ItemFlag.ItemIsEnabled),
                               widget.font(), kind)
                        drew = True
                    rows_done += 1 if drew else 0

    for item in samples:
        threshold = _threshold(item["font"])
        measured = text_contrast_from_image(img, item["rect"], item["text"])
        if measured is None:
            low["unmeasured"].append({"objectName": item["objectName"], "class": item["class"],
                                      "text": item["text"]})
            continue
        ratio, bg, fg = measured
        if ratio < threshold:
            record = {"objectName": item["objectName"], "class": item["class"], "text": item["text"],
                      "ratio": round(ratio, 2), "required": threshold, "fg": fg, "bg": bg}
            low["enabled" if item["enabled"] else "disabled"].append(record)

    focus_order: list[str] = []
    first = root.nextInFocusChain()
    current = first
    for _ in range(len(widgets) + 2):
        if current is None or current == root:
            break
        if (current.isVisibleTo(root) and current.isEnabledTo(root)
                and current.focusPolicy() != Qt.FocusPolicy.NoFocus):
            focus_order.append(_describe(current))
        current = current.nextInFocusChain()
        if current == first:
            break

    auto_default = []
    for widget in widgets:
        if isinstance(widget, QPushButton) and visible(widget) and widget.autoDefault():
            auto_default.append(_describe(widget))

    return {
        "low_contrast": low,
        "clipped_text": clipped,
        "disabled_without_reason": disabled_no_reason,
        "missing_icon": missing_icon,
        "tab_order": focus_order,
        "default_button": {"is_default": default_buttons, "ribbon_page_default": ribbon_default_buttons,
                          "auto_default": auto_default},
    }


# ---------------------------------------------------------------- child: one palette, one process

def settle(app, seconds: float = 0.4) -> None:
    """Pump events for a fixed time. PySide6 exposes no idle signal, so this is a bounded wait, not an idle wait."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def _safe(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_+." else "_" for ch in name)


class Recorder:
    def __init__(self, app, palette: str, folder: Path, only: set[str] | None) -> None:
        self.app = app
        self.palette = palette
        self.folder = folder
        self.only = only
        self.group = ""
        self.screens: dict[str, dict] = {}
        self.errors: dict[str, str] = {}
        self.skipped: dict[str, str] = {}
        folder.mkdir(parents=True, exist_ok=True)

    def wants(self, group: str) -> bool:
        return not self.only or group in self.only

    def capture(self, root, screen: str) -> None:
        settle(self.app)
        img = root.grab().toImage()
        png = self.folder / f"{_safe(screen)}.png"
        img.save(str(png))
        self.screens[screen] = {"group": self.group, "png": png.name, "size": [img.width(), img.height()],
                                "checks": analyse(root, img)}

    def dialog(self, dialog, screen: str | None = None) -> None:
        name = screen or self.group
        try:
            dialog.show()
            self.capture(dialog, name)
        except Exception:
            self.errors[name] = traceback.format_exc(limit=4)
        finally:
            dialog.close()
            dialog.deleteLater()
            settle(self.app, 0.2)

    def nested(self, owner, opener, screen: str) -> None:
        """Open a dialog from a parent dialog (its button's own method) and capture the dialog that appears."""
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog

        state = {"done": False}

        def grab() -> None:
            if state["done"]:
                return
            target = QApplication.activeModalWidget()
            if target is None or target is owner:
                target = next((w for w in QApplication.topLevelWidgets()
                               if isinstance(w, QDialog) and w is not owner and w.isVisible()), None)
            if target is None:
                return
            state["done"] = True
            try:
                self.capture(target, screen)
            except Exception:
                self.errors[screen] = traceback.format_exc(limit=4)
            finally:
                target.reject()
                settle(self.app, 0.2)

        QTimer.singleShot(700, grab)
        try:
            opener()
        except Exception:
            self.errors[screen] = traceback.format_exc(limit=4)
            return
        if not state["done"]:
            settle(self.app, 1.0)
            grab()
        if not state["done"]:
            self.errors.setdefault(screen, "no dialog appeared")

    def image_screen(self, grab, screen: str) -> None:
        try:
            settle(self.app)
            img = grab()
            png = self.folder / f"{_safe(screen)}.png"
            img.save(str(png))
            self.screens[screen] = {"group": self.group, "png": png.name, "size": [img.width(), img.height()],
                                    "checks": None}
        except Exception as exc:
            self.skipped[screen] = f"{type(exc).__name__}: {exc}"


def simple(make):
    def run(rec: Recorder, ws: Workspace) -> None:
        widget = make(ws)
        widget.resize(max(widget.width(), 900), max(widget.height(), 600))
        rec.dialog(widget)
    return run


def _custom_column_error_dialog(ws: Workspace):
    from analytics_studio.local_table_dialogs import CustomColumnDialog

    dialog = CustomColumnDialog(ws.headers)
    dialog.expression_edit.setPlainText('if [Rate] = (null) then "0%" else "5%')
    return dialog


def run_transform(rec: Recorder, ws: Workspace) -> None:
    from analytics_studio.local_table_dialogs import TransformDataDialog

    dialog = TransformDataDialog(ws.candidate, query_name="Sheet_1")
    dialog.resize(1300, 800)
    dialog.show()
    settle(rec.app)
    for index in range(dialog.ribbon_tabs.count()):
        dialog.ribbon_tabs.setCurrentIndex(index)
        rec.capture(dialog, f"TransformDataDialog-{dialog.ribbon_tabs.tabText(index)}")
    dialog.ribbon_tabs.setCurrentIndex(0)
    rec.nested(dialog, dialog._launch_custom_column_dialog, "TransformDataDialog+CustomColumnDialog")
    rec.nested(dialog, dialog._open_conditional_dialog, "TransformDataDialog+ConditionalColumnDialog")
    rec.nested(dialog, dialog._open_advanced_editor, "TransformDataDialog+PowerQueryMEditorDialog")
    dialog.close()
    dialog.deleteLater()


def _build_factory() -> dict:
    from analytics_studio.calculated_column_dialog import CalculatedColumnDialog
    from analytics_studio.calendar_table_dialog import CalendarTableDialog
    from analytics_studio.power_query_values import NestedRecord
    from analytics_studio.conditional_column_dialog import ConditionalColumnDialog
    from analytics_studio.date_table_dialog import DateTableDialog
    from analytics_studio.folder_import_dialog import FolderImportDialog
    from analytics_studio.import_preview_dialog import FileImportPreviewDialog
    from analytics_studio.measure_dialog import MeasureDialog
    from analytics_studio.odata_dialog import ODataFeedImportDialog
    from analytics_studio.power_query_m import PowerQueryMEditorDialog
    from analytics_studio.query_dependencies_dialog import QueryDependenciesDialog
    from analytics_studio.relationship_dialog import RelationshipDialog
    from analytics_studio.group_by_columns_dialog import GroupByColumnsDialog
    from analytics_studio.sql_server_dialog import SQLServerImportDialog
    from analytics_studio.store.summary_dialog import LargeTableSummaryDialog
    from analytics_studio.web_import_dialog import WebImportDialog
    from analytics_studio.local_table_dialogs import (
        AddIndexColumnDialog, AppendQueriesDialog, CalculatedTableDialog, ChooseColumnsDialog, CustomColumnDialog,
        EnterDataDialog, ExpandNestedColumnDialog, GroupByDialog, InvokeCustomFunctionDialog, ManageQueryFunctionsDialog, ManageQueryParametersDialog,
        MergeQueriesDialog, PivotColumnDialog, QueryFunctionDefinitionDialog, QueryParameterDefinitionDialog,
        ReplaceErrorsDialog, ReplaceValuesDialog, SplitColumnByDelimiterDialog, _PowerQueryConditionDialog,
        _PowerQueryValueFilterDialog,
    )

    return {
        "AddIndexColumnDialog": simple(lambda ws: AddIndexColumnDialog()),
        "AppendQueriesDialog": simple(lambda ws: AppendQueriesDialog(ws.table_list, ws.candidates)),
        "InvokeCustomFunctionDialog": simple(lambda ws: InvokeCustomFunctionDialog(ws.headers, [{
            "name": "DoublePlusOne", "parameter": "x", "parameter_type": "decimal_number", "return_type": "decimal_number", "expression": "x * 2 + 1"}])),
        "CalculatedColumnDialog": simple(lambda ws: CalculatedColumnDialog([])),
        "CalculatedTableDialog": simple(lambda ws: CalculatedTableDialog(ws.table_list, ws.candidates)),
        "CalendarTableDialog": simple(lambda ws: CalendarTableDialog(ws.table_list, ws.candidates)),
        "ChooseColumnsDialog": simple(lambda ws: ChooseColumnsDialog(ws.headers, checked={"Region", "Amount"})),
        "ConditionalColumnDialog": simple(lambda ws: ConditionalColumnDialog(ws.headers)),
        "CustomColumnDialog": simple(lambda ws: CustomColumnDialog(ws.headers)),
        "CustomColumnDialog_error": simple(lambda ws: _custom_column_error_dialog(ws)),
        "DateTableDialog": simple(lambda ws: DateTableDialog(ws.table_list, ws.candidates)),
        "EnterDataDialog": simple(lambda ws: EnterDataDialog(replacing=False, initial_text="Region\nNorth")),
        "ExpandNestedColumnDialog": simple(lambda ws: ExpandNestedColumnDialog("address", [
            {"address": NestedRecord([("city", "Paris"), ("zip", 75001)])},
            {"address": NestedRecord([("city", "Rome"), ("zip", 100)])},
        ])),
        "FileImportPreviewDialog": simple(lambda ws: FileImportPreviewDialog(ws.xlsx, replacing=False)),
        "FolderImportDialog": simple(lambda ws: FolderImportDialog(ws.folder, replacing=False)),
        "GroupByColumnsDialog": simple(lambda ws: GroupByColumnsDialog("Sales", "Region", ws.headers, ["Region"])),
        "GroupByDialog": simple(lambda ws: GroupByDialog(ws.headers)),
        "LargeTableSummaryDialog": simple(lambda ws: LargeTableSummaryDialog("Sales", ws.stats)),
        "ManageQueryFunctionsDialog": simple(lambda ws: ManageQueryFunctionsDialog([], set())),
        "ManageQueryParametersDialog": simple(lambda ws: ManageQueryParametersDialog([])),
        "MeasureDialog": simple(lambda ws: MeasureDialog(["Amount"], [])),
        "MergeQueriesDialog": simple(lambda ws: MergeQueriesDialog(ws.table_list, ws.candidates)),
        "ODataFeedImportDialog": simple(lambda ws: ODataFeedImportDialog()),
        "PivotColumnDialog": simple(lambda ws: PivotColumnDialog("Region", ["Amount"])),
        "PowerQueryMEditorDialog": simple(lambda ws: PowerQueryMEditorDialog(ws.candidate, [], "Sheet_1")),
        "QueryDependenciesDialog": simple(lambda ws: QueryDependenciesDialog(ws.query_list)),
        "QueryFunctionDefinitionDialog": simple(lambda ws: QueryFunctionDefinitionDialog()),
        "QueryParameterDefinitionDialog": simple(lambda ws: QueryParameterDefinitionDialog()),
        "RelationshipDialog": simple(lambda ws: RelationshipDialog([], [], lambda items: [])),
        "ReplaceErrorsDialog": simple(lambda ws: ReplaceErrorsDialog(["Amount"], {"Amount": "whole_number"})),
        "ReplaceValuesDialog": simple(lambda ws: ReplaceValuesDialog("Amount", column_type="whole_number")),
        "SplitColumnByDelimiterDialog": simple(lambda ws: SplitColumnByDelimiterDialog("Region", candidate=ws.candidate)),
        "SQLServerImportDialog": simple(lambda ws: SQLServerImportDialog()),
        "WebImportDialog": simple(lambda ws: WebImportDialog()),
        "_PowerQueryConditionDialog": simple(lambda ws: _PowerQueryConditionDialog("Region", "Contains", 1)),
        "_PowerQueryValueFilterDialog": simple(lambda ws: _PowerQueryValueFilterDialog("Region", ["North", "South"])),
        "TransformDataDialog": run_transform,
    }


FACTORY: dict = _build_factory()


def _qml(rec: Recorder, ws: Workspace) -> None:
    from PySide6.QtCore import QObject, QSettings, QUrl, Q_ARG, QMetaObject
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

    from analytics_studio.controller import StudioController

    rec.group = "QML"
    app = rec.app
    settings = QSettings(str(ws.tmp / "qml-settings.ini"), QSettings.Format.IniFormat)
    controller = StudioController(app, settings)
    engine = QQmlApplicationEngine(app)
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(ROOT / "analytics_studio/qml/Main.qml")))
    if component.isError():
        rec.errors["QML"] = "; ".join(error.toString() for error in component.errors())
        return
    window = component.createWithInitialProperties({"studioController": controller})
    if window is None:
        rec.errors["QML"] = "Main.qml did not create a window"
        return
    window.resize(1600, 900)
    window.show()
    settle(app)
    if not controller._commit_inline(ws.candidate):
        rec.skipped["QML data"] = "synthetic table could not be committed; QML screens show an empty model"
    controller.setCurrentView("Report")
    settle(app)

    def grab():
        return window.grabWindow()

    rec.image_screen(grab, "QML-Report")
    for tab in QML_TABS:
        window.setProperty("ribbonTabName", tab)
        rec.image_screen(grab, f"QML-ribbon-{tab}")
    window.setProperty("ribbonTabName", "Home")
    controller.setCurrentView("Data")
    rec.image_screen(grab, "QML-Data")
    controller.setCurrentView("Model")
    rec.image_screen(grab, "QML-Model")
    controller.setCurrentView("Report")
    settle(app)

    get_data = window.findChild(QObject, "getDataDialog")
    if get_data is None or not QMetaObject.invokeMethod(get_data, "open"):
        rec.skipped["QML-GetDataDialog"] = "getDataDialog could not be opened (object or open() missing)"
    else:
        rec.image_screen(grab, "QML-GetDataDialog")
        QMetaObject.invokeMethod(get_data, "close")
        settle(app, 0.3)

    host = window.contentItem()
    opened = QMetaObject.invokeMethod(window, "showRibbonPopup", Q_ARG("QVariant", "moreVisuals"),
                                      Q_ARG("QVariant", host), Q_ARG("QVariant", host))
    if not opened:
        rec.skipped["QML-RibbonPopup"] = "showRibbonPopup() could not be invoked on Main.qml"
    else:
        rec.image_screen(grab, "QML-RibbonPopup")
    popup = window.findChild(QObject, "ribbonPopupMenu")
    if popup is not None:
        QMetaObject.invokeMethod(popup, "close")
    settle(app, 0.3)


def apply_palette(app, palette: str) -> None:
    apply_simulated_palette(app, palette)


def apply_app_theme(app) -> None:
    if importlib.util.find_spec("analytics_studio.app_theme") is None:
        return
    module = importlib.import_module("analytics_studio.app_theme")
    function = getattr(module, "apply_app_theme", None)
    if callable(function):
        function(app)


def child_main(args) -> int:
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtWidgets import QApplication, QMessageBox

    from analytics_studio.fonts import install_bundled_fonts, prepare_fontconfig

    palette = args.child
    folder = Path(args.out) / palette
    only = set(args.only.split(",")) if args.only else None
    QQuickStyle.setStyle("Basic")
    prepare_fontconfig()
    app = QApplication(["Analytics Studio UI screenshots"])
    install_bundled_fonts()
    available = {name.casefold(): name for name in QFontDatabase.families()}
    ui_font = next((available[name.casefold()] for name in ("Segoe UI", "Arial", "Helvetica Neue")
                    if name.casefold() in available), "Arial")
    app.setFont(QFont(ui_font))
    app.setCursorFlashTime(0)
    apply_app_theme(app)
    apply_palette(app, palette)
    apply_app_theme(app)

    rec = Recorder(app, palette, folder, only)
    window_color = app.palette().color(app.palette().ColorRole.Window).name()
    with _fixed_temp_folder(args.temp_name) as tmp, \
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No), \
            patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Ok), \
            patch.object(QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok), \
            patch.object(QMessageBox, "critical", return_value=QMessageBox.StandardButton.Ok):
        ws = Workspace(Path(tmp))
        for name, run in FACTORY.items():
            if name in SKIPPED or not rec.wants(name):
                continue
            rec.group = name
            try:
                run(rec, ws)
            except Exception:
                rec.errors[name] = traceback.format_exc(limit=4)
        if rec.wants("QML"):
            try:
                _qml(rec, ws)
            except Exception:
                rec.errors["QML"] = traceback.format_exc(limit=4)
    part = {"palette": palette, "window_color": window_color, "screens": rec.screens,
            "errors": rec.errors, "skipped": rec.skipped}
    (folder / "part.json").write_text(json.dumps(part, indent=1), encoding="utf-8")
    sys.stdout.flush()
    os._exit(0)


@contextlib.contextmanager
def _fixed_temp_folder(temp_name: str):
    """A fresh empty work folder named after the parent run, so the dark and light renders print the same paths
    and two runs at once never delete each other's files."""
    folder = Path(tempfile.gettempdir()) / temp_name / "work"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------- parent: palettes, report, sheets

def _image_rgb(qimage) -> np.ndarray:
    return image_channels(qimage)[:, :, [2, 1, 0]].astype(np.int16)


def dark_light_diff(dark_png: Path, light_png: Path):
    from PySide6.QtGui import QImage

    dark, light = QImage(str(dark_png)), QImage(str(light_png))
    if dark.size() != light.size():
        return "size differs"
    delta = np.abs(_image_rgb(dark) - _image_rgb(light)).max(axis=2) > 24
    return round(100.0 * float(delta.mean()), 2)


def _tile(path: Path, max_width: int):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    image = QImage(str(path))
    if image.width() > max_width:
        image = image.scaledToWidth(max_width, Qt.TransformationMode.SmoothTransformation)
    return image


def write_contact_sheets(out: Path, palette: str, names: list[str], screen_pngs: dict[str, Path]) -> list[str]:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter

    written: list[str] = []
    label_height, cell_width, gap = 30, 900, 16
    for sheet_index, start in enumerate(range(0, len(names), 6), start=1):
        group = names[start:start + 6]
        tiles = [(name, _tile(screen_pngs[name], cell_width)) for name in group]
        rows = [tiles[i:i + 2] for i in range(0, len(tiles), 2)]
        row_heights = [max(img.height() for _, img in row) + label_height + gap for row in rows]
        sheet = QImage(2 * cell_width + gap, sum(row_heights), QImage.Format.Format_RGB32)
        sheet.fill(QColor("#7a7a7a"))
        painter = QPainter(sheet)
        painter.setFont(QFont("Arial", 14))
        y = 0
        for row, height in zip(rows, row_heights):
            for column, (name, image) in enumerate(row):
                x = column * (cell_width + gap)
                painter.setPen(QColor("#ffffff"))
                painter.drawText(QRect(x, y, cell_width, label_height), Qt.AlignmentFlag.AlignLeft, name)
                painter.drawImage(x, y + label_height, image)
            y += height
        painter.end()
        file_name = f"contact_{palette}_{sheet_index:02d}.png"
        sheet.save(str(out / file_name))
        written.append(file_name)
    return written


def write_pairs(out: Path, names: list[str], dark_pngs: dict[str, Path], light_pngs: dict[str, Path]) -> list[str]:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter

    written: list[str] = []
    label_height, tile_width, gap = 30, 700, 16
    for sheet_index, start in enumerate(range(0, len(names), 4), start=1):
        group = names[start:start + 4]
        rows = []
        for name in group:
            dark = _tile(dark_pngs[name], tile_width) if name in dark_pngs else None
            light = _tile(light_pngs[name], tile_width) if name in light_pngs else None
            rows.append((name, dark, light))
        row_heights = [max([img.height() for img in (dark, light) if img is not None] or [60]) + label_height + gap
                       for _, dark, light in rows]
        sheet = QImage(2 * tile_width + gap, sum(row_heights), QImage.Format.Format_RGB32)
        sheet.fill(QColor("#7a7a7a"))
        painter = QPainter(sheet)
        painter.setFont(QFont("Arial", 14))
        y = 0
        for (name, dark, light), height in zip(rows, row_heights):
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRect(0, y, 2 * tile_width, label_height), Qt.AlignmentFlag.AlignLeft,
                             f"{name}   (left: dark, right: light)")
            if dark is not None:
                painter.drawImage(0, y + label_height, dark)
            if light is not None:
                painter.drawImage(tile_width + gap, y + label_height, light)
            y += height
        painter.end()
        file_name = f"pairs_{sheet_index:02d}.png"
        sheet.save(str(out / file_name))
        written.append(file_name)
    return written


def _run_palette(out: Path, palette: str, only: str | None, temp_name: str) -> dict:
    command = [sys.executable, str(Path(__file__).resolve()), "--child", palette, "--out", str(out),
               "--temp-name", temp_name]
    if only:
        command += ["--only", only]
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(ROOT))
    folder = out / palette
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "run.log").open("w", encoding="utf-8") as log:
        try:
            subprocess.run(command, cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
                           timeout=MAX_CHILD_SECONDS, check=False)
        except subprocess.TimeoutExpired:
            log.write("\nTIMEOUT: palette child exceeded the time limit\n")
    part_path = folder / "part.json"
    if not part_path.exists():
        return {"palette": palette, "window_color": None, "screens": {}, "errors": {"run": "no result; see run.log"},
                "skipped": {}}
    return json.loads(part_path.read_text(encoding="utf-8"))


def dialog_has_default(checks: dict) -> bool:
    """True when the dialog has a default QPushButton: a visible one, or one on the ribbon page that is not shown."""
    default = checks["default_button"]
    return bool(default["is_default"] or default.get("ribbon_page_default"))


def _count_defects(checks: dict | None) -> dict[str, int]:
    if checks is None:
        return {}
    return {
        "low_contrast": len(checks["low_contrast"]["enabled"]),
        "low_contrast_disabled": len(checks["low_contrast"]["disabled"]),
        "clipped_text": len(checks["clipped_text"]),
        "disabled_without_reason": len(checks["disabled_without_reason"]),
        "missing_icon": len(checks["missing_icon"]),
        "no_default_button": 0 if dialog_has_default(checks) else 1,
    }


def write_reports(out: Path, palettes: list[str], parts: dict[str, dict], names: list[str]) -> dict:
    skipped: dict[str, str] = {}
    errors: dict[str, dict[str, str]] = {}
    for palette, part in parts.items():
        skipped.update(part.get("skipped", {}))
        for name, message in part.get("errors", {}).items():
            errors.setdefault(palette, {})[name] = message
    skipped.update(SKIPPED)

    screens: dict[str, dict] = {}
    counts = {palette: {} for palette in palettes}
    worst: list[dict] = []
    for name in names:
        entry = {"group": "", "palettes": {}, "dark_light_diff": None}
        for palette in palettes:
            screen = parts.get(palette, {}).get("screens", {}).get(name)
            if screen is None:
                continue
            entry["group"] = screen["group"]
            checks = screen["checks"]
            png = (out / palette / screen["png"]).relative_to(out).as_posix()
            entry["palettes"][palette] = {"png": png, "size": screen["size"], **(checks or {
                key: "n/a: QML screens are rendered, not pixel-checked" for key in CHECKS})}
            for key, value in _count_defects(checks).items():
                counts[palette][key] = counts[palette].get(key, 0) + value
            if checks is not None:
                for record in checks["low_contrast"]["enabled"]:
                    worst.append({"palette": palette, "screen": name, **record})
        if "dark" in entry["palettes"] and "light" in entry["palettes"]:
            entry["dark_light_diff"] = dark_light_diff(out / entry["palettes"]["dark"]["png"],
                                                       out / entry["palettes"]["light"]["png"])
        screens[name] = entry
    worst.sort(key=lambda item: item["ratio"])
    report = {
        "palettes": palettes,
        "window_color": {palette: parts.get(palette, {}).get("window_color") for palette in palettes},
        "screens_rendered": {palette: sum(1 for s in screens.values() if palette in s["palettes"]) for palette in palettes},
        "skipped": skipped,
        "errors": errors,
        "counts": counts,
        "worst_low_contrast": worst[:10],
        "screens": screens,
    }
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    write_markdown(out, report)
    return report


def write_markdown(out: Path, report: dict) -> None:
    lines = ["# UI see report", "", f"Palettes: {', '.join(report['palettes'])}", ""]
    lines += ["## Skipped", ""] + [f"- {name}: {reason}" for name, reason in report["skipped"].items()] + [""]
    if report["errors"]:
        lines += ["## Errors", ""]
        for palette, items in report["errors"].items():
            for name, message in items.items():
                lines += [f"- {palette} {name}: `{message.strip().splitlines()[-1]}`"]
        lines.append("")
    lines += ["## Counts", ""]
    for palette, values in report["counts"].items():
        lines.append(f"- {palette}: {json.dumps(values)}")
    lines += ["", "## Worst 10 low-contrast items", ""]
    for item in report["worst_low_contrast"]:
        lines.append(f"- {item['palette']} {item['screen']}: {item['class']} `{item['text']}` "
                     f"{item['ratio']}:1 (needs {item['required']}) fg {item['fg']} on {item['bg']}")
    lines += ["", "## Screens", ""]
    for name, entry in report["screens"].items():
        lines.append(f"### {name}")
        lines.append(f"- dark-light pixels differing >24: {entry['dark_light_diff']}%")
        for palette, data in entry["palettes"].items():
            checks = data if isinstance(data.get("low_contrast"), dict) else None
            if checks is None:
                lines.append(f"- {palette}: {data.get('low_contrast')}")
                continue
            lines.append(
                f"- {palette}: low contrast {len(checks['low_contrast']['enabled'])} enabled / "
                f"{len(checks['low_contrast']['disabled'])} disabled / "
                f"{len(checks['low_contrast']['unmeasured'])} unmeasured; clipped {len(checks['clipped_text'])}; "
                f"disabled without reason {len(checks['disabled_without_reason'])}; "
                f"missing icons {len(checks['missing_icon'])}; tab stops {len(checks['tab_order'])}; "
                f"default buttons {checks['default_button']['is_default'] or checks['default_button'].get('ribbon_page_default')}"
            )
        lines.append("")
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")


def parent_main(args) -> int:
    from PySide6.QtWidgets import QApplication

    discovered = discover_dialog_classes()
    unlisted = sorted(name for name in discovered if name not in FACTORY and name not in SKIPPED)
    if unlisted:
        print("UNLISTED QDIALOG CLASSES (add each to FACTORY or SKIPPED in tools/ui_screenshots.py): "
              + ", ".join(unlisted), file=sys.stderr)
        return 2
    stale = sorted(name for name in list(FACTORY) + list(SKIPPED) if name.split("_")[0] not in discovered)
    if stale:
        print("warning: FACTORY/SKIPPED names with no matching class: " + ", ".join(stale), file=sys.stderr)

    palettes = [p.strip() for p in args.palettes.split(",") if p.strip()]
    for palette in palettes:
        if palette not in ("dark", "light"):
            print(f"unknown palette {palette}", file=sys.stderr)
            return 1
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    temp_name = f"ui_screenshots_{uuid.uuid4().hex}"
    try:
        parts = {palette: _run_palette(out, palette, args.only, temp_name) for palette in palettes}
    finally:
        shutil.rmtree(Path(tempfile.gettempdir()) / temp_name, ignore_errors=True)

    QApplication.instance() or QApplication(["ui-see-report"])
    names: list[str] = []
    for palette in palettes:
        for name in parts[palette].get("screens", {}):
            if name not in names:
                names.append(name)
    names.sort(key=lambda n: (n.startswith("QML"), n.lower()))
    report = write_reports(out, palettes, parts, names)

    def png_of(screen: str, palette: str) -> Path:
        return out / report["screens"][screen]["palettes"][palette]["png"]

    for palette in palettes:
        shown = [n for n in names if palette in report["screens"][n]["palettes"]]
        write_contact_sheets(out, palette, shown, {n: png_of(n, palette) for n in shown})
    if "dark" in palettes and "light" in palettes:
        both = [n for n in names if all(p in report["screens"][n]["palettes"] for p in ("dark", "light"))]
        write_pairs(out, both, {n: png_of(n, "dark") for n in both}, {n: png_of(n, "light") for n in both})

    print("screens rendered: " + ", ".join(f"{p} {report['screens_rendered'][p]}" for p in palettes))
    print("skipped: " + ("; ".join(f"{k} ({v})" for k, v in report["skipped"].items()) or "none"))
    print("errors: " + (str(sum(len(v) for v in report["errors"].values())) if report["errors"] else "none"))
    for palette in palettes:
        print(f"counts {palette}: " + json.dumps(report["counts"][palette]))
    diffs = [e["dark_light_diff"] for e in report["screens"].values() if isinstance(e["dark_light_diff"], float)]
    if diffs:
        print(f"dark/light pixel difference: median {np.median(diffs):.1f}%, max {max(diffs):.1f}%")
    for item in report["worst_low_contrast"][:10]:
        print(f"worst {item['ratio']}:1 {item['palette']} {item['screen']} {item['class']} "
              f"'{item['text']}' fg {item['fg']} bg {item['bg']}")
    print(f"report: {out / 'report.md'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=False)
    parser.add_argument("--only", default="")
    parser.add_argument("--palettes", default="dark,light")
    parser.add_argument("--child", default="")
    parser.add_argument("--temp-name", default="")
    parser.add_argument("--charts", action="store_true")
    parser.add_argument("--only-types", default="")
    args = parser.parse_args(argv)
    if args.charts:
        if not args.out:
            parser.error("--out is required")
        import ui_charts
        return ui_charts.run(Path(args.out), args.only_types)
    if args.child:
        if not args.temp_name:
            parser.error("--temp-name is required with --child")
        return child_main(args)
    if not args.out:
        parser.error("--out is required")
    return parent_main(args)


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
