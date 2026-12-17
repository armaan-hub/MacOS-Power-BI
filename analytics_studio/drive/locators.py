"""Locator strings for the Studio driver: resolve one target in the running app, or say which candidates were closest.

Grammar: key=value parts separated by spaces, all of which must match. A value runs up to the next key, so
text=Get data needs no quotes; a value may also be quoted.
    name=<objectName>   text=<visible text, exact>   text~=<substring, case-insensitive>
    class=<QPushButton or QML type name>   window=<window title or objectName>
    name=menu_action:<text>   (an action of an open QMenu, e.g. a collapsed ribbon group's list)
    index=<n>   (0-based: pick the n-th of several matches)
    item=<a/b/c>   (a row of an item view found by display text; part=check or part=expand)
Search order: the active modal dialog, then the other visible widget windows, then the visible QML windows.
The first of these that has a match decides; several matches in that tier are an error unless index= is given.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Any, Iterator

KEYS = ("name", "text", "text~", "class", "window", "index", "item", "part")
PARTS = ("check", "expand")


class LocatorError(Exception):
    def __init__(self, message: str, candidates: list[str] | None = None) -> None:
        super().__init__(message)
        self.candidates = candidates or []


@dataclass
class Locator:
    source: str
    name: str | None = None
    text: str | None = None
    contains: str | None = None
    cls: str | None = None
    window: str | None = None
    index: int | None = None
    item: list[str] | None = None
    part: str | None = None


@dataclass
class Target:
    kind: str            # "widget", "item" (a row of an item view) or "qml"
    obj: Any             # QWidget, the item view, or QQuickItem
    window: Any          # top-level QWidget or QQuickWindow that holds the target
    send_to: Any         # object that receives real input: widget, viewport or QQuickWindow
    send_point: Any      # QPoint in send_to coordinates
    rect: Any            # QRect in window coordinates
    label: str
    view: Any = None
    index: Any = None
    part: str | None = None


KEY_PATTERN = re.compile(r"(?:^|\s)(name|text~|text|class|window|index|item|part)=")


def parse(source: str) -> Locator:
    """Split the locator at its known keys. A value runs until the next key, so spaces need no quotes."""
    found = list(KEY_PATTERN.finditer(source))
    if not found or source[:found[0].start()].strip():
        raise LocatorError(f"locator {source!r} must start with a key=value part; keys: {', '.join(KEYS)}")
    loc = Locator(source=source)
    seen: set[str] = set()
    for position, match in enumerate(found):
        key = match.group(1)
        end = found[position + 1].start() if position + 1 < len(found) else len(source)
        value = source[match.end():end].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key in seen:
            raise LocatorError(f"locator key {key!r} is given twice")
        seen.add(key)
        if key == "name":
            loc.name = value
        elif key == "text":
            loc.text = value
        elif key == "text~":
            loc.contains = value
        elif key == "class":
            loc.cls = value
        elif key == "window":
            loc.window = value
        elif key == "index":
            if not value.isdigit():
                raise LocatorError(f"index must be a whole number, not {value!r}")
            loc.index = int(value)
        elif key == "item":
            loc.item = value.split("/")
        else:
            if value not in PARTS:
                raise LocatorError(f"part must be one of {', '.join(PARTS)}, not {value!r}")
            loc.part = value
    if loc.part is not None and loc.item is None:
        raise LocatorError("part= needs item=")
    if not seen - {"index"}:
        raise LocatorError("a locator needs at least one of name, text, text~, class, window or item")
    return loc


def _clean(text: str) -> str:
    return str(text or "").replace("&&", "\0").replace("&", "").replace("\0", "&")


def widget_text(widget) -> str:
    """The text a person sees. Only buttons, labels and group titles carry `&` mnemonics; typed text keeps its `&`."""
    from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QComboBox, QGroupBox, QLabel, QLineEdit,
                                   QPlainTextEdit, QTextEdit)

    if isinstance(widget, (QPlainTextEdit, QTextEdit)):
        return str(widget.toPlainText() or "")
    if isinstance(widget, QLineEdit):
        return str(widget.text() or "")
    if isinstance(widget, (QAbstractButton, QLabel)):
        return _clean(widget.text())
    if isinstance(widget, QAbstractSpinBox):
        return str(widget.lineEdit().text() or "") if widget.lineEdit() is not None else ""
    if isinstance(widget, QComboBox):
        return str(widget.currentText() or "")
    if isinstance(widget, QGroupBox):
        return _clean(widget.title())
    return ""


def qml_text(item) -> str:
    for prop in ("text", "title"):
        try:
            value = item.property(prop)
        except (RuntimeError, TypeError):
            value = None
        if isinstance(value, str) and value:
            return value
    return qml_accessible_name(item)


def qml_accessible_name(item) -> str:
    try:
        from PySide6.QtGui import QAccessible

        interface = QAccessible.queryAccessibleInterface(item)
        if interface is not None:
            return str(interface.text(QAccessible.Text.Name) or "")
    except Exception:
        return ""
    return ""


def qml_items(root, visible_only: bool = True) -> Iterator[Any]:
    """Yield the QQuickItem tree below root, depth first. Invisible subtrees are skipped unless visible_only is False."""
    stack = list(reversed(root.childItems()))
    while stack:
        item = stack.pop()
        if visible_only and not item.isVisible():
            continue
        yield item
        stack.extend(reversed(item.childItems()))


def window_names(top) -> tuple[str, str]:
    if hasattr(top, "windowTitle"):
        return top.windowTitle(), top.objectName()
    return top.title(), top.objectName()


def _class_matches(actual: str, wanted: str) -> bool:
    """QML types appear as Button_QMLTYPE_27 and QQuickText; both 'Button' and 'QQuickText' name them."""
    short = actual.split("_QMLTYPE")[0]
    return wanted in (actual, short, short.removeprefix("QQuick"))


def _window_matches(top, wanted: str) -> bool:
    title, object_name = window_names(top)
    return wanted in (title, object_name)


def _nodes(top) -> Iterator[tuple[str, Any]]:
    """Yield (kind, object) for every visible node of one top-level window."""
    from PySide6.QtWidgets import QWidget

    if isinstance(top, QWidget):
        for widget in [top, *top.findChildren(QWidget)]:
            if widget.isVisible():
                yield "widget", widget
        return
    content = top.contentItem()
    if content is None:
        return
    overlay = [item for item in content.childItems() if item.metaObject().className() == "QQuickOverlay"]
    popups = [item for root in overlay for item in qml_items(root)]
    popup_ids = {id(item) for item in popups}
    for item in popups:
        yield "qml", item
    for item in qml_items(content):
        if id(item) not in popup_ids and item not in overlay:
            yield "qml", item


def _top_levels() -> list[list[Any]]:
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickWindow
    from PySide6.QtWidgets import QApplication

    modal = QApplication.activeModalWidget()
    tiers: list[list[Any]] = []
    if modal is not None:
        tiers.append([modal])
    widgets = [w for w in QApplication.topLevelWidgets() if w.isVisible() and w is not modal]
    tiers.append(widgets)
    tiers.append([w for w in QGuiApplication.topLevelWindows()
                  if isinstance(w, QQuickWindow) and w.isVisible()])
    return tiers


def _text_of(kind: str, obj) -> str:
    return widget_text(obj) if kind == "widget" else qml_text(obj)


def _node_matches(loc: Locator, kind: str, obj, top) -> bool:
    class_name = obj.metaObject().className()
    objname = obj.objectName()
    if loc.name is not None and objname != loc.name:
        return False
    if loc.cls is not None and not _class_matches(class_name, loc.cls):
        return False
    if loc.window is not None and not _window_matches(top, loc.window):
        return False
    if loc.text is None and loc.contains is None:
        return True
    if kind == "qml" and obj.property("driverDecorative") is True:
        return False  # a visual duplicate of a control's name; the control itself is the match
    text = _text_of(kind, obj).strip()
    if loc.text is not None and text != loc.text.strip():
        return False
    if loc.contains is not None and loc.contains.casefold() not in text.casefold():
        return False
    return True


def _describe(kind: str, obj, top) -> str:
    text = _text_of(kind, obj)
    parts = [obj.metaObject().className()]
    if obj.objectName():
        parts.append(f"name={obj.objectName()}")
    if text:
        parts.append(f"text={text[:40]!r}")
    title, _ = window_names(top)
    if title:
        parts.append(f"window={title!r}")
    return " ".join(parts)


def _closest(source: str, tiers: list[list[Any]], limit: int = 5) -> list[str]:
    from PySide6.QtWidgets import QTabBar, QWidget

    seen: dict[str, float] = {}
    needle = source.casefold()
    for tier in tiers:
        for top in tier:
            for kind, obj in _nodes(top):
                if not (obj.objectName() or _text_of(kind, obj)):
                    continue
                description = _describe(kind, obj, top)
                seen.setdefault(description, difflib.SequenceMatcher(None, needle, description.casefold()).ratio())
            if isinstance(top, QWidget):
                for bar in top.findChildren(QTabBar):
                    for index in range(bar.count()) if bar.isVisible() else []:
                        description = f"QTabBar tab text={_clean(bar.tabText(index))!r}"
                        seen.setdefault(description, difflib.SequenceMatcher(None, needle, description.casefold()).ratio())
    return [name for name, _ in sorted(seen.items(), key=lambda pair: -pair[1])[:limit]]


def _find_row(model, path: list[str]):
    from PySide6.QtCore import QModelIndex, Qt

    parent = QModelIndex()
    found = QModelIndex()
    for segment in path:
        match = QModelIndex()
        for row in range(model.rowCount(parent)):
            candidate = model.index(row, 0, parent)
            if str(model.data(candidate, Qt.ItemDataRole.DisplayRole) or "").strip() == segment.strip():
                match = candidate
                break
        if not match.isValid():
            return None
        found = match
        parent = match
    return found


def check_indicator_rect(view, rect):
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

    option = QStyleOptionViewItem()
    option.rect = rect
    option.features = QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
    option.widget = view
    return view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, view.viewport())


def _item_targets(loc: Locator, tier: list[Any], notes: list[str]) -> list[Target]:
    from PySide6.QtWidgets import QAbstractItemView

    targets: list[Target] = []
    for top in tier:
        for kind, obj in _nodes(top):
            if kind != "widget" or not isinstance(obj, QAbstractItemView):
                continue
            if loc.name is not None and obj.objectName() != loc.name:
                continue
            if loc.cls is not None and not _class_matches(obj.metaObject().className(), loc.cls):
                continue
            if loc.window is not None and not _window_matches(top, loc.window):
                continue
            model = obj.model()
            index = _find_row(model, loc.item) if model is not None else None
            if index is None or not index.isValid():
                continue
            rect = obj.visualRect(index)
            if rect.isEmpty():
                notes.append(f"row {'/'.join(loc.item)} exists but is not visible (expand its parent)")
                continue
            targets.append(_item_target(loc, obj, index, rect, top))
    return targets


def _item_target(loc: Locator, view, index, rect, top) -> Target:
    from PySide6.QtCore import QPoint, QRect

    if loc.part == "check":
        check = check_indicator_rect(view, rect)
        point = check.center()
    elif loc.part == "expand":
        point = QPoint(rect.left() - view.indentation() // 2, rect.center().y())
    else:
        point = rect.center()
    viewport = view.viewport()
    origin = viewport.mapTo(top, QPoint(0, 0))
    window_rect = QRect(origin + rect.topLeft(), rect.size())
    label = f"{view.metaObject().className()} row {'/'.join(loc.item)}" + (f" ({loc.part})" if loc.part else "")
    return Target("item", view, top, viewport, point, window_rect, label, view=view, index=index, part=loc.part)


def _widget_target(widget, top) -> Target:
    from PySide6.QtCore import QPoint, QRect

    origin = widget.mapTo(top, QPoint(0, 0))
    label = f"{widget.metaObject().className()}" + (f" name={widget.objectName()}" if widget.objectName() else "")
    return Target("widget", widget, top, widget, widget.rect().center(), QRect(origin, widget.size()), label)


def _qml_target(item, window) -> Target | None:
    from PySide6.QtCore import QPointF

    rect = item.mapRectToScene(item.boundingRect()).toRect()
    if rect.isEmpty():
        return None
    centre = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    label = f"{item.metaObject().className()}" + (f" name={item.objectName()}" if item.objectName() else "")
    return Target("qml", item, window, window, centre, rect, label)


def _window_only(loc: Locator) -> bool:
    return loc.window is not None and all(value is None for value in (loc.name, loc.cls, loc.text, loc.contains))


def _window_target(top) -> Target:
    from PySide6.QtCore import QPoint, QRect

    size = top.size()
    label = f"window {window_names(top)[0]!r}"
    return Target("window", top, top, top, QPoint(size.width() // 2, size.height() // 2),
                  QRect(QPoint(0, 0), size), label)


def _tab_targets(loc: Locator, tier: list[Any]) -> list[Target]:
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QTabBar, QWidget

    if loc.name is not None or loc.cls is not None or (loc.text is None and loc.contains is None):
        return []
    targets: list[Target] = []
    for top in tier:
        if not isinstance(top, QWidget) or (loc.window is not None and not _window_matches(top, loc.window)):
            continue
        for bar in top.findChildren(QTabBar):
            if not bar.isVisible():
                continue
            for index in range(bar.count()):
                text = _clean(bar.tabText(index)).strip()
                if loc.text is not None and text != loc.text.strip():
                    continue
                if loc.contains is not None and loc.contains.casefold() not in text.casefold():
                    continue
                rect = bar.tabRect(index)
                if rect.isEmpty():
                    continue
                origin = bar.mapTo(top, rect.topLeft())
                label = f"QTabBar tab {text!r}"
                targets.append(Target("tab", bar, top, bar, rect.center(), QRect(origin, rect.size()), label,
                                      index=index))
    return targets


def _menu_targets(loc: Locator, tier: list[Any]) -> list[Target]:
    """Actions of the open QMenus named name=menu_action:<text>, as the snapshot lists them."""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication, QMenu, QWidget

    wanted = loc.name[len("menu_action:"):].strip()
    active = QApplication.activePopupWidget()
    menus: list[tuple[Any, QMenu]] = []
    for top in tier:
        if isinstance(top, QWidget):
            menus += [(top, w) for w in [top, *top.findChildren(QMenu)] if isinstance(w, QMenu) and w.isVisible()]
    menus.sort(key=lambda pair: pair[1] is not active)
    for top, menu in menus:
        if loc.window is not None and not _window_matches(top, loc.window):
            continue
        targets: list[Target] = []
        for action in menu.actions():
            if action.isSeparator() or not action.isVisible():
                continue
            if action.text().replace("&", "").strip() != wanted:
                continue
            rect = menu.actionGeometry(action)
            if rect.isEmpty():
                continue
            origin = menu.mapTo(top, QPoint(0, 0))
            label = f"QMenu action {wanted!r}"
            targets.append(Target("menu", menu, top, menu, rect.center(), QRect(origin + rect.topLeft(), rect.size()),
                                  label, index=action))
        if targets:
            return targets
    return []


def is_enabled(target: Target) -> bool:
    if target.kind == "menu":
        return bool(target.index.isEnabled())
    if target.kind == "tab":
        return bool(target.obj.isEnabled() and target.obj.isTabEnabled(target.index))
    check = getattr(target.obj, "isEnabled", None)
    return True if check is None else bool(check())


def matches(source: str, loc: Locator | None = None) -> list[Target]:
    """Return every match in the first search tier that has any, in tier order."""
    loc = loc or parse(source)
    for tier in _top_levels():
        found: list[Target] = []
        if loc.name is not None and loc.name.startswith("menu_action:"):
            found = _menu_targets(loc, tier)
        elif loc.item is not None:
            found = _item_targets(loc, tier, [])
        elif _window_only(loc):
            found = [_window_target(top) for top in tier if _window_matches(top, loc.window)]
        else:
            for top in tier:
                for kind, obj in _nodes(top):
                    if not _node_matches(loc, kind, obj, top):
                        continue
                    if kind == "widget":
                        found.append(_widget_target(obj, top))
                    else:
                        target = _qml_target(obj, top)
                        if target is not None:
                            found.append(target)
            found.extend(_tab_targets(loc, tier))
        if found:
            return found
    return []


def resolve(source: str) -> Target:
    """Return the one target a locator names. Raise LocatorError with the 5 closest candidates when none or several match."""
    loc = parse(source)
    found = matches(source, loc)
    if loc.index is not None and found:
        if loc.index >= len(found):
            raise LocatorError(f"index={loc.index} but only {len(found)} match {source!r}",
                               _closest(source, _top_levels()))
        return found[loc.index]
    if len(found) == 1:
        return found[0]
    if not found:
        raise LocatorError(f"no visible match for {source!r}", _closest(source, _top_levels()))
    names = [target.label for target in found[:5]]
    raise LocatorError(f"{len(found)} matches for {source!r}; add index=n (0-based): {names}",
                       _closest(source, _top_levels()))
