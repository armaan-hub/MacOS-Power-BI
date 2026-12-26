"""Snapshot of every visible window (widgets and QML) as a tree, a text rendering and automatic findings.

Colours are measured from pixels of one window grab per window (contrast.text_contrast_from_image), never from palette().
"""

from __future__ import annotations

import re
from typing import Any

from analytics_studio.drive import locators
from analytics_studio.drive.contrast import image_channels, text_contrast_from_image

HARDCODED = re.compile(r"(color|background)[^;{}]*?(#[0-9a-fA-F]{6}\b|rgb\()")


def _hardcoded_colour(style_sheet: str) -> bool:
    """A colour in a stylesheet that is not one of the theme tokens (analytics_studio/app_theme.py)."""
    from analytics_studio.app_theme import LIGHT_TOKENS

    tokens = {value.lower() for value in LIGHT_TOKENS.values()}
    return any(match.group(2).lower() not in tokens for match in HARDCODED.finditer(style_sheet))
QML_INTERACTIVE = re.compile(r"(Button|TextField|TextArea|ComboBox|CheckBox|RadioButton|Switch|Slider|SpinBox|TabButton)")
QML_BUTTON = re.compile(r"Button")  # UX2.6: a disabled QML button must carry a disabledReason property
QML_RIBBON = re.compile(r"^RibbonCommand")
CHECK_STATES = {0: "unchecked", 1: "partial", 2: "checked"}


def _clean(text: str) -> str:
    return str(text or "").replace("&&", "\0").replace("&", "").replace("\0", "&")


def _threshold(font) -> float:
    from PySide6.QtGui import QFont

    if not isinstance(font, QFont):
        return 4.5
    pt = font.pointSizeF()
    if pt <= 0:
        pt = font.pixelSize() * 0.75 if font.pixelSize() > 0 else 9.0
    bold = font.weight() >= QFont.Weight.Bold
    return 3.0 if (pt >= 18 or (pt >= 14 and bold)) else 4.5


def qml_prop(item, name: str, default: Any = None) -> Any:
    try:
        value = item.property(name)
    except (RuntimeError, TypeError):
        return default
    return default if value is None else value


def _fully_transparent(qimage) -> bool:
    return not bool(image_channels(qimage)[:, :, 3].any())


def _interactive_widget_types():
    from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QComboBox, QLineEdit,
                                   QPlainTextEdit, QSlider, QTabBar, QTextEdit)

    return (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QSlider,
            QTabBar, QTextEdit)


def _editable_widget_types():
    from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit

    return (QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox, QComboBox)


class _Builder:
    def __init__(self, include_hidden: bool, findings: bool, contrast: bool = True, as_json: bool = False) -> None:
        self.contrast_on = contrast  # False: no window grab and no measured colours (UX12.1)
        self.include_hidden = include_hidden
        self.findings_on = findings
        self.as_json = as_json
        self.findings: list[dict[str, Any]] = []
        self.unnamed_control = 0
        self.nodes = 0
        self._images: dict[int, tuple[Any, float]] = {}

    # ----------------------------------------------------------- images
    def _image(self, top):
        key = id(top)
        if key not in self._images:
            if hasattr(top, "grabWindow"):
                image = top.grabWindow()
            else:
                image = top.grab().toImage()
            self._images[key] = (image, image.devicePixelRatio() or 1.0)
        return self._images[key]

    def _contrast(self, top, rect, text: str):
        if not self.contrast_on:
            return None
        from PySide6.QtCore import QRect

        image, dpr = self._image(top)
        scaled = QRect(int(rect.x() * dpr), int(rect.y() * dpr), int(rect.width() * dpr), int(rect.height() * dpr))
        return text_contrast_from_image(image, scaled, text)

    # ----------------------------------------------------------- findings
    def _finding(self, kind: str, path: str, node: dict[str, Any], evidence: dict[str, Any]) -> None:
        if self.findings_on:
            self.findings.append({"kind": kind, "path": path, "class": node["class"], "objectName": node["objectName"],
                                  "text": node["text"], "evidence": evidence})

    def _check_findings(self, node: dict[str, Any], path: str, enabled: bool, font, clipped, colour) -> None:
        if colour is not None and enabled and node["text"]:
            ratio, bg, fg = colour
            needed = _threshold(font)
            if ratio < needed:
                self._finding("low_contrast", path, node, {"ratio": ratio, "needed": needed, "fg": fg, "bg": bg})
        if clipped is not None:
            self._finding("clipped_text", path, node, clipped)

    # ----------------------------------------------------------- widgets
    def widget_node(self, widget, top, path: str) -> dict[str, Any]:
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QFontMetrics
        from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QCheckBox, QLabel, QMenu, QTabBar,
                                       QToolButton)

        self.nodes += 1
        text = locators.widget_text(widget)
        origin = widget.mapTo(top, widget.rect().topLeft())
        rect = QRect(origin, widget.size())
        node: dict[str, Any] = {
            "class": widget.metaObject().className(), "objectName": widget.objectName(),
            "accessibleName": widget.accessibleName(), "text": text[:60], "enabled": widget.isEnabled(),
            "visible": widget.isVisible(), "geometry": [rect.x(), rect.y(), rect.width(), rect.height()],
            "toolTip": widget.toolTip(), "checked": None, "checkState": None, "icon": None, "clipped": None,
            "fg": None, "bg": None, "contrast": None, "children": [],
        }
        if isinstance(widget, _editable_widget_types()):
            # UX2.3: a multi-line editor (the Advanced Editor's M text) is longer once an import has its steps.
            node["value"] = " ".join(text.split())[: 4000 if hasattr(widget, "toPlainText") else 400]
            node["text"] = node["value"][:60]
        here = f"{path} > {node['class']}" + (f"#{widget.objectName()}" if widget.objectName() else "")
        node["path"] = here
        if isinstance(widget, QAbstractButton) and widget.isCheckable():
            node["checked"] = widget.isChecked()
        if isinstance(widget, QCheckBox):
            node["checkState"] = CHECK_STATES.get(int(widget.checkState().value), "unchecked")
        icon_width = 0
        icon_present = None
        if isinstance(widget, QAbstractButton):
            icon = widget.icon()
            icon_present = False
            if not icon.isNull():
                pixmap_image = icon.pixmap(widget.iconSize()).toImage()
                icon_present = not _fully_transparent(pixmap_image)
            node["icon"] = icon_present
            beside = not (isinstance(widget, QToolButton)
                          and widget.toolButtonStyle() in (Qt.ToolButtonStyle.ToolButtonIconOnly,
                                                           Qt.ToolButtonStyle.ToolButtonTextUnderIcon)) \
                and not widget.property("iconOverText")  # a custom-painted button (UX3.5 Close & Apply)
            if icon_present and beside:
                icon_width = widget.iconSize().width() + 4
        clipped = None
        if text and isinstance(widget, (QLabel, QAbstractButton)) and not (
                isinstance(widget, QLabel) and widget.wordWrap()):
            shown = _clean(text)
            metrics = QFontMetrics(widget.font())
            need = max(metrics.horizontalAdvance(line) for line in shown.splitlines() or [""]) + icon_width
            avail = widget.contentsRect().width()
            if need > avail + 1:
                clipped = {"needed_px": need, "available_px": avail}
        node["clipped"] = clipped
        enabled = widget.isEnabled()
        colour = None
        if text and widget.isVisible():
            colour = self._contrast(top, widget_ink(widget, rect, text), text)
            if colour is not None:
                node["contrast"], node["bg"], node["fg"] = colour[0], colour[1], colour[2]
        self._check_findings(node, here, enabled, widget.font(), clipped, colour)
        if self.findings_on:
            self._widget_findings(widget, node, here, enabled, icon_present)
        for child in self._widget_children(widget):
            node["children"].append(self.widget_node(child, top, here))
        if isinstance(widget, _interactive_widget_types()) and enabled:
            if not widget.objectName() and not widget.accessibleName():
                self.unnamed_control += 1
        if isinstance(widget, QAbstractItemView):
            node["children"].extend(self._item_rows(widget, top, here))
        if isinstance(widget, QTabBar):
            node["children"].extend(self._tab_nodes(widget, top, here))
        if isinstance(widget, QMenu) and widget.isVisible():
            node["children"].extend(self._menu_action_nodes(widget, top, here))
        return node

    def _menu_action_nodes(self, menu, top, here: str) -> list[dict[str, Any]]:
        from PySide6.QtCore import QRect

        actions: list[dict[str, Any]] = []
        for action in menu.actions():
            if action.isSeparator() or not action.isVisible():
                continue
            self.nodes += 1
            label = action.text().replace("&", "").strip()
            rect = menu.actionGeometry(action)
            origin = menu.mapTo(top, rect.topLeft())
            window_rect = QRect(origin, rect.size())
            actions.append({"class": "QAction", "objectName": f"menu_action:{label}", "accessibleName": "",
                            "text": label[:60], "enabled": action.isEnabled(), "visible": True, "checked": None,
                            "checkState": None, "toolTip": action.toolTip(), "icon": None, "clipped": None,
                            "fg": None, "bg": None, "contrast": None, "children": [], "path": f"{here} > QAction",
                            "geometry": [window_rect.x(), window_rect.y(), window_rect.width(), window_rect.height()]})
        return actions

    def _tab_nodes(self, bar, top, here: str) -> list[dict[str, Any]]:
        from PySide6.QtCore import QRect

        tabs: list[dict[str, Any]] = []
        for index in range(bar.count()):
            self.nodes += 1
            rect = bar.tabRect(index)
            origin = bar.mapTo(top, rect.topLeft())
            window_rect = QRect(origin, rect.size())
            tabs.append({"class": "tab", "objectName": "", "accessibleName": "",
                         "text": _clean(bar.tabText(index))[:60], "enabled": bar.isTabEnabled(index), "visible": True,
                         "checked": None, "checkState": None, "selected": index == bar.currentIndex(),
                         "toolTip": bar.tabToolTip(index), "icon": None, "clipped": None, "fg": None, "bg": None,
                         "contrast": None, "children": [], "path": f"{here} > tab",
                         "geometry": [window_rect.x(), window_rect.y(), window_rect.width(), window_rect.height()]})
        return tabs

    def _widget_children(self, widget):
        from PySide6.QtWidgets import QWidget

        for child in widget.children():
            if not isinstance(child, QWidget) or child.isWindow():
                continue
            if not self.include_hidden and not child.isVisible():
                continue
            yield child

    def _widget_findings(self, widget, node, here, enabled, icon_present) -> None:
        from PySide6.QtWidgets import QAbstractButton, QLabel, QToolButton

        if isinstance(widget, QToolButton) and icon_present is not True:
            self._finding("button_without_icon", here, node, {"icon": icon_present})
        if isinstance(widget, QAbstractButton) and not enabled and not widget.toolTip():
            has_label = any(isinstance(sib, QLabel) and sib.isVisible() and _clean(sib.text()).strip()
                            for sib in (widget.parentWidget().children() if widget.parentWidget() else []))
            if not has_label:
                self._finding("disabled_without_reason", here, node, {"toolTip": "", "visibleLabelInLayout": False})
        style_sheet = widget.styleSheet()
        if style_sheet and _hardcoded_colour(style_sheet):
            self._finding("hardcoded_colour", here, node, {"styleSheet": style_sheet[:120]})

    def _item_rows(self, view, top, here: str) -> list[dict[str, Any]]:
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtWidgets import QTreeView

        model = view.model()
        if model is None or not view.isVisible():
            return []
        rows: list[dict[str, Any]] = []
        stack = [(model.index(row, 0), 0) for row in reversed(range(model.rowCount()))]
        while stack and len(rows) < 50:
            index, depth = stack.pop()
            rect = view.visualRect(index)
            if rect.isEmpty():
                continue
            check = model.data(index, Qt.ItemDataRole.CheckStateRole)
            state = None if check is None else CHECK_STATES.get(int(getattr(check, "value", check)), "unchecked")
            window_rect = QRect(view.viewport().mapTo(top, rect.topLeft()), rect.size())
            rows.append({"class": "row", "objectName": "", "accessibleName": "",
                         "text": str(model.data(index, Qt.ItemDataRole.DisplayRole) or "")[:60],
                         "enabled": view.isEnabled(), "visible": True, "checked": None, "checkState": state,
                         "depth": depth, "path": f"{here} > row", "toolTip": "", "icon": None, "clipped": None,
                         "fg": None, "bg": None, "contrast": None, "children": [],
                         "geometry": [window_rect.x(), window_rect.y(), window_rect.width(), window_rect.height()]})
            expanded = not isinstance(view, QTreeView) or view.isExpanded(index)
            if expanded and model.rowCount(index) > 0:
                for row in reversed(range(model.rowCount(index))):
                    stack.append((model.index(row, 0, index), depth + 1))
        return rows

    # ----------------------------------------------------------- QML
    @staticmethod
    def _chart_geometry(item, node: dict[str, Any]) -> None:
        """UX8.2 r2: a chart canvas reports its plot rectangle and each bar's rectangle (window coordinates, the same as `geometry`).

        The numbers are the ones the chart's paint worked out and recorded (ChartCard.qml plotRect / barRects), so a test
        that clicks a bar reads them here instead of copying the paint's padding."""
        from PySide6.QtCore import QPointF, QRectF

        def window_rect(raw) -> list[int] | None:
            try:
                rect = item.mapRectToScene(QRectF(float(raw["x"]), float(raw["y"]), float(raw["w"]), float(raw["h"])))
            except (KeyError, TypeError, ValueError):
                return None
            return [round(rect.x()), round(rect.y()), round(rect.width()), round(rect.height())]

        def plain(value):  # a QML `var` property comes back as a QJSValue
            return value.toVariant() if hasattr(value, "toVariant") else value

        plot = plain(qml_prop(item, "plotRect"))
        if isinstance(plot, dict) and (shown := window_rect(plot)):
            node["plot"] = shown
        bars = []
        for raw in plain(qml_prop(item, "barRects")) or []:
            if isinstance(raw, dict) and (shown := window_rect(raw)):
                bars.append({"label": str(raw.get("label", "")), "rect": shown})
        if bars:
            node["bars"] = bars
        card = item.parentItem()  # J-D48 / J-D49: the numbers the card's paint recorded, so a journey reads them, not pixels
        while card is not None and card.property("lastComboLinePoints") is None:
            card = card.parentItem()
        if card is None:
            return

        if plates := [shown for raw in plain(card.property("lastLabelPlates")) or []
                      if isinstance(raw, dict) and (shown := window_rect(raw))]:
            node["plate_rects"] = plates  # OI-351: where each label plate is in the window, same order as label_plates

        def window_y(y) -> int:
            return round(item.mapToScene(QPointF(0.0, float(y))).y())

        drawn = [f"trend={','.join(repr(float(v)) for v in seg['fit'])}"
                 for seg in plain(card.property("analyticsDrawn")) or [] if seg.get("fit")]
        drawn += [f"rtick[{tick['text']}]@{window_y(tick['y'])}" for tick in plain(card.property("lastSecondaryTicks")) or []]
        drawn += [f"point[{str(p['label']).replace(']', ')')}]={float(p['value'])!r}@{window_y(p['y'])}"
                  for p in plain(card.property("lastComboLinePoints")) or []]
        for mark in plain(card.property("clickMarks")) or []:  # OI-130: a spot inside each drawn mark
            spot = item.mapToScene(QPointF(float(mark["x"]), float(mark["y"])))
            drawn.append(f"mark[{str(mark['label']).replace(']', ')')}]@{round(spot.x())},{round(spot.y())}")
        if drawn:
            node["drawn"] = drawn

    @staticmethod
    def _chart_readout(item) -> dict[str, Any]:
        """Read-only canvas readout from ChartCard properties (JSON snapshot only)."""
        def plain(value):
            return value.toVariant() if hasattr(value, "toVariant") else value

        return {
            "chart_type": str(qml_prop(item, "chartType", "") or ""),
            "title": str(qml_prop(item, "title", "") or ""),
            "show_title": bool(qml_prop(item, "showTitle", True)),
            "show_x_axis": bool(qml_prop(item, "showXAxis", True)),
            "show_y_axis": bool(qml_prop(item, "showYAxis", True)),
            "show_x_title": bool(qml_prop(item, "showXTitle", False)),
            "show_y_title": bool(qml_prop(item, "showYTitle", False)),
            "x_title": str(qml_prop(item, "categoryLabel", "") or ""),
            "y_title": str(qml_prop(item, "seriesLabel", "") or ""),
            "show_legend": bool(qml_prop(item, "showLegend", False)),
            "legend_position": str(qml_prop(item, "legendPosition", "top") or "top"),
            "show_data_labels": bool(qml_prop(item, "showDataLabels", False)),
            "map_labels": [dict(x) for x in (plain(qml_prop(item, "lastMapLabels")) or []) if isinstance(x, dict)],
            "grid_lines": int(qml_prop(item, "lastGridLines", 0) or 0),
            "plot_top": float(qml_prop(item, "lastPlotTop", -1)),
            "legend_bottom": float(qml_prop(item, "lastLegendBottom", -1)),
            "value_labels": [str(x) for x in (plain(qml_prop(item, "lastDrawnValueLabels")) or [])],
            "pie_labels": [str(x) for x in (plain(qml_prop(item, "lastPieLabels")) or [])],
            "funnel_labels": [str(x) for x in (plain(qml_prop(item, "lastDrawnFunnelLabels")) or [])],
            "tile_labels": [str(x.get("full", "")) for x in (plain(qml_prop(item, "lastTreemapLabels")) or [])
                            if isinstance(x, dict)],
            "label_plates": [dict(x) for x in (plain(qml_prop(item, "lastLabelPlates")) or []) if isinstance(x, dict)],
            "stack_inks": [dict(x) for x in (plain(qml_prop(item, "lastStackInks")) or []) if isinstance(x, dict)],
            "value_ticks": [str(x) for x in (plain(qml_prop(item, "valueTickTexts")) or [])],
            "axis_labels": [str(x) for x in (plain(qml_prop(item, "lastDrawnAxisLabels")) or [])],
            "tick_labels": [str(x) for x in (plain(qml_prop(item, "lastDrawnTickLabels")) or [])],
            "legend_entries": [dict(x) for x in (plain(qml_prop(item, "legendEntries")) or []) if isinstance(x, dict)],
            "click_marks": [dict(x) for x in (plain(qml_prop(item, "clickMarks")) or []) if isinstance(x, dict)],
        }

    def qml_node(self, item, top, path: str) -> dict[str, Any]:
        self.nodes += 1
        class_name = item.metaObject().className()
        text = ""
        for prop in ("text", "title"):
            value = qml_prop(item, prop)
            if isinstance(value, str) and value:
                text = value
                break
        checked = qml_prop(item, "checked")
        rect = _drawn_rect(item).toRect()
        enabled = item.isEnabled()
        icon_name = qml_prop(item, "iconName", "")
        icon_present = None
        if QML_RIBBON.match(class_name):
            icon_present = bool(icon_name)
        node: dict[str, Any] = {
            "class": class_name, "objectName": item.objectName(), "accessibleName": "",
            "text": _clean(text)[:60], "enabled": enabled, "visible": item.isVisible(),
            "geometry": [rect.x(), rect.y(), rect.width(), rect.height()],
            "toolTip": str(qml_prop(item, "disabledReason", "") or ""),
            "checked": checked if isinstance(checked, bool) else None, "checkState": None,
            "icon": icon_present, "clipped": None, "fg": None, "bg": None, "contrast": None, "children": [],
        }
        here = f"{path} > {class_name}" + (f"#{item.objectName()}" if item.objectName() else "")
        node["path"] = here
        clipped = None
        if class_name == "QQuickText" and text:
            truncated = bool(qml_prop(item, "truncated", False))
            content_w = float(qml_prop(item, "contentWidth", 0) or 0)
            content_h = float(qml_prop(item, "contentHeight", 0) or 0)
            one_line_overflow = content_w > item.width() + 1 and content_h <= item.height() + 1
            # UX5.6: a text cut with an ellipsis whose full text is the hover tooltip (it declares tooltipText) is not clipped text
            reachable = truncated and str(qml_prop(item, "tooltipText", "") or "") == text
            if (truncated or one_line_overflow) and not reachable:
                # UX3.6 NEW-7: name what is clipped (objectName and text are on the finding; the path names the
                # nearest named ancestor) and give the width the text needs against the width it is shown in.
                clipped = {"needed_px": content_w, "available_px": item.width(), "visible_px": item.width(),
                           "truncated": truncated}
        if clipped is None and class_name == "QQuickText" and text and item.isVisible():
            # UX3.6: a text cut at its side by a clipping ancestor (a ribbon label at the window edge) is clipped text too.
            full, shown = _drawn_rect(item), _visible_rect(item)
            if shown is not None and 0 < shown.width() < full.width() - 1:
                clipped = {"needed_px": full.width(), "available_px": shown.width(), "visible_px": shown.width(),
                           "truncated": False, "cut_by_ancestor": True}
        node["clipped"] = clipped
        if class_name.startswith("ChartCard"):  # UX12.1: the data marks of the last paint (tools/chart_sweep.py)
            node["marks"] = qml_prop(item, "lastMarkCount", 0)
            if self.as_json:
                node["chart_readout"] = self._chart_readout(item)
        if item.objectName().startswith("chartCanvas_"):
            self._chart_geometry(item, node)
        colour = None
        # UX21.B4 OI-433: a chart card's "title" is painted by its own chartTitleText; its crop is the whole card (title ink
        # against the chart's fill), which is no text on screen
        painted = not class_name.startswith("ChartCard")
        if painted and text and item.isVisible() and not rect.isEmpty() and not _clipped_out(item) and rect.intersects(top.contentItem().mapRectToScene(top.contentItem().boundingRect()).toRect()):
            colour = self._contrast(top, rect, _clean(text))
            if colour is not None:
                node["contrast"], node["bg"], node["fg"] = colour[0], colour[1], colour[2]
        self._check_findings(node, here, enabled, qml_prop(item, "font"), clipped, colour)
        if self.findings_on and icon_present is False:
            self._finding("button_without_icon", here, node, {"iconName": icon_name or ""})
        if self.findings_on and not enabled and item.isVisible() and QML_BUTTON.search(class_name):
            reason = _clean(str(qml_prop(item, "disabledReason", "") or "")).strip()
            if not reason:
                self._finding("disabled_without_reason", here, node, {"toolTip": "", "visibleLabelInLayout": False})
            elif not reason_reachable(item, reason):  # UX3.6: a reason nobody can see is no reason
                self._finding("disabled_without_reason", here, node,
                              {"toolTip": qml_tooltip_text(item), "visibleLabelInLayout": False, "reason": reason,
                               "unreachable": True})
        if QML_INTERACTIVE.search(class_name) and enabled and not item.objectName():
            self.unnamed_control += 1
        for child in _qml_children(item, self.include_hidden):
            node["children"].append(self.qml_node(child, top, here))
        return node


def _tops():
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickWindow
    from PySide6.QtWidgets import QApplication

    widgets = [w for w in QApplication.topLevelWidgets() if w.isVisible()]
    quick = [w for w in QGuiApplication.topLevelWindows() if isinstance(w, QQuickWindow) and w.isVisible()]
    return [*widgets, *quick]


def _drawn_rect(item):
    """Scene rect of the pixels the item paints. A Text is painted after its padding, so its box starts at the padding.
    QQuickText.boundingRect() is already the tight rect of the laid-out text, placed by the alignment, so for a Text
    this is the crop of its ink; any other item is measured on its whole box."""
    from PySide6.QtCore import QRectF

    box = item.boundingRect()
    if item.metaObject().className() == "QQuickText":
        left = float(qml_prop(item, "leftPadding", 0) or 0)
        top = float(qml_prop(item, "topPadding", 0) or 0)
        box = QRectF(box.x() + left, box.y() + top, box.width(), box.height())
    return item.mapRectToScene(box)


def _visible_rect(item):
    """The part of the item's drawn rectangle that its clipping or scrolling ancestors show (None when none is shown)."""
    from PySide6.QtCore import QRectF

    rect = _drawn_rect(item)
    node = item
    while node is not None:
        if node.opacity() <= 0:
            return None
        node = node.parentItem()
    parent = item.parentItem()
    while parent is not None:
        scroller = any(word in parent.metaObject().className() for word in ("Flickable", "ListView", "TableView", "GridView"))
        if parent.clip() or scroller:
            area = parent.mapRectToScene(parent.boundingRect())
            if not area.intersects(rect):
                return None
            rect = rect.intersected(area) if isinstance(rect, QRectF) else rect
        parent = parent.parentItem()
    return rect


def _clipped_out(item) -> bool:
    """True when the item is transparent, or less than half of its height or of its width is inside what its clipping or
    scrolling ancestors show (the rest is scrolled or clipped out of view, so the user does not see its text; UX3.6: the
    width counts too, a ribbon label cut by the window edge is not a text whose colour can be measured)."""
    full = _drawn_rect(item)
    rect = _visible_rect(item)
    if rect is None:
        return True
    return rect.height() < 0.5 * full.height() or rect.width() < 0.5 * full.width()


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(getattr(value, "value", 0) or 0)


def widget_ink(widget, rect, text: str):
    """Tight crop of the painted text of a widget (window coordinates), so its border and fill cannot be measured as text."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QGroupBox, QLabel, QLineEdit, QPlainTextEdit, QTextEdit,
                                   QToolButton)

    metrics = QFontMetrics(widget.font())
    shown = _clean(text)
    if isinstance(widget, QGroupBox):
        return QRect(rect.x() + 10, rect.y(), metrics.horizontalAdvance(shown) + 4, metrics.height() + 4).intersected(rect)
    if isinstance(widget, (QPlainTextEdit, QTextEdit)):
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap)
    elif isinstance(widget, QAbstractButton):
        flags = int(Qt.AlignmentFlag.AlignCenter)
        if not widget.icon().isNull() and (
                (isinstance(widget, QToolButton) and widget.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                or bool(widget.property("iconOverText"))):
            # Icon over text: the label is centred in the area below the icon, not in the whole button.
            inner = widget.contentsRect().translated(rect.topLeft())
            inner.setTop(inner.top() + widget.iconSize().height() + 2)
            box = metrics.boundingRect(inner, flags, shown)
            return box.intersected(rect) if not box.isEmpty() else inner.intersected(rect)
    elif isinstance(widget, (QLabel, QLineEdit, QAbstractSpinBox)):
        flags = _int(widget.alignment()) | int(Qt.AlignmentFlag.AlignVCenter)
        if isinstance(widget, QLabel) and widget.wordWrap():
            flags |= int(Qt.TextFlag.TextWordWrap)
    else:
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    inner = widget.contentsRect().translated(rect.topLeft())
    box = metrics.boundingRect(inner, flags, shown)
    return box.intersected(rect) if not box.isEmpty() else rect


def qml_tooltip_text(item) -> str:
    """The text of the item's own ToolTip (the attached ToolTip or a ToolTip child; "" when none): what a user sees on hover."""
    try:
        for child in item.children():
            if "ToolTip" in child.metaObject().className():
                text = child.property("text")
                if text:
                    return str(text)
    except (RuntimeError, TypeError):
        pass
    return ""


def _norm(text: str) -> str:
    return " ".join(_clean(text).split())


def reason_reachable(item, reason: str) -> bool:
    """UX3.6: a QML control's disabledReason counts only when the user can reach it: a ToolTip on the control or on one of
    its parents (the ribbon command and the chart tile carry the tip for the button inside them) says it as a whole text
    or as one line of it, or a visible text next to the control says it."""
    want = _norm(reason)
    if not want:
        return False
    holder = item
    for _ in range(6):
        if holder is None:
            break
        tip = qml_tooltip_text(holder)
        if tip and (_norm(tip) == want or want in {_norm(line) for line in tip.splitlines()}):
            return True
        holder = holder.parentItem()
    parent = item.parentItem()
    seen = 0
    stack = list(parent.childItems()) if parent is not None else []
    while stack and seen < 400:
        other = stack.pop()
        seen += 1
        if other is item or not other.isVisible():
            continue
        if other.metaObject().className() == "QQuickText":
            text = qml_prop(other, "text", "")
            if isinstance(text, str) and _norm(text) == want:
                return True
        stack.extend(other.childItems())
    return False


def _qml_children(item, include_hidden: bool) -> list[Any]:
    return [child for child in item.childItems() if include_hidden or child.isVisible()]


def _window_node(builder: _Builder, top) -> dict[str, Any]:
    from PySide6.QtQuick import QQuickWindow

    title, object_name = locators.window_names(top)
    here = f"window[{title}]"
    if isinstance(top, QQuickWindow):
        children = [builder.qml_node(item, top, here) for item in
                    _qml_children(top.contentItem(), builder.include_hidden)]
    else:
        children = [builder.widget_node(top, top, here)]
    size = top.size()
    return {"class": "window", "objectName": object_name, "accessibleName": "", "text": title[:60],
            "enabled": True, "visible": top.isVisible(), "geometry": [0, 0, size.width(), size.height()],
            "toolTip": "", "checked": None, "checkState": None, "icon": None, "clipped": None,
            "fg": None, "bg": None, "contrast": None, "path": here, "children": children}


def render_text(nodes: list[dict[str, Any]]) -> str:
    lines: list[str] = []

    def walk(node: dict[str, Any], depth: int) -> None:
        label = node["class"] + (f"#{node['objectName']}" if node["objectName"] else "")
        parts = [label]
        if node.get("value") is not None:
            parts.append(f'value="{node["value"]}"')
        elif node["text"]:
            parts.append(f'"{node["text"]}"')
        if not node.get("enabled", True):
            parts.append("disabled")
        if node.get("selected"):
            parts.append("selected")
        if node.get("checkState"):
            parts.append(node["checkState"])
        elif node.get("checked") is not None:
            parts.append("checked" if node["checked"] else "unchecked")
        x, y, w, h = node["geometry"]
        parts.append(f"@{x},{y} {w}x{h}")
        if node.get("contrast") is not None:
            parts.append(f"{node['contrast']}:1 fg{node['fg']} bg{node['bg']}")
        if node.get("icon") is True:
            parts.append("icon")
        elif node.get("icon") is False:
            parts.append("NO-ICON")
        if node.get("marks") is not None:
            parts.append(f"marks={node['marks']}")
        if node.get("plot"):
            parts.append("plot=@{},{} {}x{}".format(*node["plot"]))
        for bar in node.get("bars", []):
            parts.append("bar[{}]@{},{} {}x{}".format(bar["label"].replace("]", ")"), *bar["rect"]))
        parts.extend(node.get("drawn", []))
        if node.get("clipped"):
            parts.append("CLIPPED")
        if node.get("toolTip"):
            parts.append(f"tip={node['toolTip'][:40]!r}")
        lines.append("  " * depth + " ".join(parts))
        for child in node["children"]:
            walk(child, depth + 1)

    for node in nodes:
        walk(node, 0)
    return "\n".join(lines)


def snapshot(scope: str | None = None, findings: bool = True, all: bool = False, as_json: bool = False,
             contrast: bool = True) -> dict:
    """Return {"text", "findings", "counts", "nodes", "tree"?} for every visible window, or for one scope."""
    target = locators.resolve(scope) if scope else None
    builder = _Builder(include_hidden=all, findings=findings, contrast=contrast, as_json=as_json)
    if target is not None:
        tops = [target.window]
        here = f"window[{locators.window_names(target.window)[0]}]"
        if target.kind == "qml":
            roots = [builder.qml_node(target.obj, target.window, here)]
        else:
            roots = [builder.widget_node(target.obj, target.window, here)]
    else:
        tops = _tops()
        roots = [_window_node(builder, top) for top in tops]
    counts: dict[str, int] = {}
    for item in builder.findings:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    counts["unnamed_control"] = builder.unnamed_control
    result: dict[str, Any] = {"windows": len(tops), "nodes": builder.nodes, "counts": counts,
                              "findings": builder.findings, "text": render_text(roots)}
    if as_json:
        result["tree"] = roots
    return result
