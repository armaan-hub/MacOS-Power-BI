"""UX1.11: every button on every Power Query ribbon tab has a real icon, one size per class, aligned text and arrows.

Icons are checked as pixels (>= 5 % of the icon's pixels are painted), sizes per group are equal, text sits on one
baseline per group, menu arrows sit below the text (large buttons) or right of it (small buttons), no label is clipped,
and _ribbon_icon never returns an empty icon silently (STRICT_RIBBON_ICONS makes a miss raise).
"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QColor, QIcon, QImage
from PySide6.QtWidgets import QApplication, QPushButton, QStyle, QStyleOptionToolButton, QToolButton, QWidget

from analytics_studio import local_table_dialogs
from analytics_studio.app_theme import LIGHT_TOKENS
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog

MIN_PAINTED_SHARE = 0.05
ACCENT_TOLERANCE = 2
# Thin 16 px strokes never reach alpha 200 (their maximum is about 210), so the colour check uses alpha 128 and up;
# at that alpha the premultiplied rounding error is about 1 unit per channel, inside ACCENT_TOLERANCE.
OPAQUE_ALPHA = 128
LARGE_ICON = 32
SMALL_ICON = 16
MAX_BASELINE_SPREAD = 1
DEFAULT_SIZE = QSize(1280, 800)
WINDOW_SIZE_NAMES = ("default", "1280x800")


def _source() -> ImportCandidate:
    return ImportCandidate(
        "inline",
        ["Region", "Amount", "Day"],
        [
            {"Region": "East", "Amount": "10", "Day": "2026-01-01"},
            {"Region": "West", "Amount": "20", "Day": "2026-01-02"},
            {"Region": "East", "Amount": "30", "Day": "2026-01-03"},
        ],
        {},
        [],
    )


def _is_grey_text(color) -> bool:
    red, green, blue = color.red(), color.green(), color.blue()
    return max(red, green, blue) - min(red, green, blue) <= 12 and max(red, green, blue) < 235


def _painted_share(pixmap) -> float:
    image = pixmap.toImage()
    total = image.width() * image.height()
    painted = sum(
        1
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() > 0
    )
    return painted / total if total else 0.0


def _icon_key(icon: QIcon, side: int) -> bytes:
    image = icon.pixmap(QSize(side, side)).toImage().convertToFormat(QImage.Format.Format_ARGB32)
    return bytes(image.constBits())


def _tool_buttons(page) -> list[QToolButton | QPushButton]:
    return [b for b in page.findChildren(QToolButton) if b.objectName()] + [
        b for b in page.findChildren(QPushButton)
    ]


def _grey_pixels(button: QToolButton) -> set[tuple[int, int]]:
    """Positions of the neutral (text-coloured) pixels that the button paints."""
    image: QImage = button.grab().toImage()
    return {
        (x, y)
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() > 0 and _is_grey_text(image.pixelColor(x, y))
    }


def _box(points) -> QRect | None:
    if not points:
        return None
    xs = [x for x, _y in points]
    ys = [y for _x, y in points]
    return QRect(min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)


def _text_and_arrow(button: QToolButton) -> tuple[QRect | None, QRect | None]:
    """The label's box and the menu arrow's box, from painting the button with its menu and without it."""
    menu = button.menu()
    with_menu = _grey_pixels(button)
    if menu is None:
        return _box(with_menu), None
    button.setMenu(None)
    QApplication.processEvents()
    without_menu = _grey_pixels(button)
    button.setMenu(menu)
    QApplication.processEvents()
    return _box(without_menu), _box(with_menu - without_menu)


class RibbonIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["ux1-11 ribbon icons"])

    def setUp(self) -> None:
        self._strict = local_table_dialogs.STRICT_RIBBON_ICONS
        local_table_dialogs.STRICT_RIBBON_ICONS = True

    def tearDown(self) -> None:
        local_table_dialogs.STRICT_RIBBON_ICONS = self._strict

    def make(self, size: QSize | None = None) -> TransformDataDialog:
        dialog = TransformDataDialog(_source(), query_name="Sales")
        self.addCleanup(dialog.deleteLater)
        if size is not None:
            dialog.resize(size)
        dialog.show()
        QApplication.processEvents()
        return dialog

    def pages(self, dialog: TransformDataDialog):
        return [dialog.ribbon_tabs.widget(i) for i in range(dialog.ribbon_tabs.count())]

    def test_every_ribbon_button_has_an_icon_with_paint(self) -> None:
        dialog = self.make()
        checked = 0
        for index, page in enumerate(self.pages(dialog)):
            dialog.ribbon_tabs.setCurrentIndex(index)
            QApplication.processEvents()
            for button in _tool_buttons(page):
                with self.subTest(tab=dialog.ribbon_tabs.tabText(index), button=button.objectName()):
                    icon = button.icon()
                    self.assertFalse(icon.isNull(), f"{button.objectName()} ({button.text()!r}) has no icon")
                    size = button.iconSize().width()
                    self.assertIn(size, (LARGE_ICON, SMALL_ICON))
                    share = _painted_share(icon.pixmap(QSize(size, size)))
                    self.assertGreaterEqual(share, MIN_PAINTED_SHARE, button.objectName())
                    checked += 1
        self.assertGreater(checked, 60)

    def test_large_buttons_in_a_group_share_icon_size_and_text_baseline(self) -> None:
        dialog = self.make()
        for index, page in enumerate(self.pages(dialog)):
            dialog.ribbon_tabs.setCurrentIndex(index)
            QApplication.processEvents()
            groups = page.findChildren(QWidget, "powerQueryRibbonGroup")
            tab_large: list[QToolButton] = []
            for group in groups:
                large = [
                    b for b in group.findChildren(QToolButton)
                    if b.objectName() and b.property("powerQueryRibbonSize") in ("large", "medium")
                    and b.isVisibleTo(dialog)
                ]
                if not large:
                    continue
                tab_large.extend(large)
                with self.subTest(tab=dialog.ribbon_tabs.tabText(index), group=group.objectName()):
                    self.assertEqual({b.iconSize().height() for b in large}, {LARGE_ICON})
                    self.assertEqual({b.height() for b in large}, {large[0].height()})
                    bottoms = []
                    for button in large:
                        text, _arrow = _text_and_arrow(button)
                        if text is not None:
                            bottoms.append(text.bottom())
                    if len(bottoms) > 1:
                        self.assertLessEqual(max(bottoms) - min(bottoms), MAX_BASELINE_SPREAD)
            # A group with one large button is compared with every other large button on the tab (UX1.11 r2).
            if tab_large:
                with self.subTest(tab=dialog.ribbon_tabs.tabText(index), check="heights across groups"):
                    heights = {b.height() for b in tab_large}
                    self.assertLessEqual(max(heights) - min(heights), MAX_BASELINE_SPREAD, sorted(heights))

    def test_fluent_ribbon_icons_are_one_accent_colour(self) -> None:
        # Fluent icons are the ones _fluent_ribbon_icon returns; the rest (reference PNGs) are picked in _ribbon_icon
        # from the reference_icons and operation_reference_icons tables. PNG buttons are only checked for a non-null icon.
        fluent_icons: list[QIcon] = []
        original = local_table_dialogs._fluent_ribbon_icon

        def recording(name: str):
            icon = original(name)
            if icon is not None:
                fluent_icons.append(icon)
            return icon

        local_table_dialogs._fluent_ribbon_icon = recording
        self.addCleanup(setattr, local_table_dialogs, "_fluent_ribbon_icon", original)
        dialog = self.make()
        fluent_keys = {_icon_key(icon, side) for icon in fluent_icons for side in (SMALL_ICON, LARGE_ICON)}
        accent = QColor(LIGHT_TOKENS["accent"])
        fluent = png = 0
        for index, page in enumerate(self.pages(dialog)):
            dialog.ribbon_tabs.setCurrentIndex(index)
            QApplication.processEvents()
            for button in _tool_buttons(page):
                icon = button.icon()
                if icon.isNull():
                    continue
                size = button.iconSize().width()
                with self.subTest(tab=dialog.ribbon_tabs.tabText(index), button=button.objectName()):
                    if _icon_key(icon, size) not in fluent_keys:
                        png += 1
                        continue
                    fluent += 1
                    image = icon.pixmap(QSize(size, size)).toImage().convertToFormat(QImage.Format.Format_ARGB32)
                    opaque = [
                        image.pixelColor(x, y)
                        for y in range(image.height())
                        for x in range(image.width())
                        if image.pixelColor(x, y).alpha() > OPAQUE_ALPHA
                    ]
                    self.assertTrue(opaque, "icon paints nothing")
                    off = [
                        (c.red(), c.green(), c.blue())
                        for c in opaque
                        if max(abs(c.red() - accent.red()), abs(c.green() - accent.green()), abs(c.blue() - accent.blue()))
                        > ACCENT_TOLERANCE
                    ]
                    self.assertEqual(off, [], "pixels are not the accent colour")
        self.assertGreater(fluent, 40)
        self.assertGreater(png, 0)

    def test_small_buttons_use_sixteen_pixel_icons(self) -> None:
        dialog = self.make()
        for index, page in enumerate(self.pages(dialog)):
            dialog.ribbon_tabs.setCurrentIndex(index)
            QApplication.processEvents()
            for button in _tool_buttons(page):
                if button.property("powerQueryRibbonSize") == "small":
                    with self.subTest(button=button.objectName()):
                        self.assertEqual(button.iconSize(), QSize(SMALL_ICON, SMALL_ICON))

    def test_menu_arrows_sit_below_large_text_and_right_of_small_text(self) -> None:
        dialog = self.make()
        checked = 0
        for index, page in enumerate(self.pages(dialog)):
            dialog.ribbon_tabs.setCurrentIndex(index)
            QApplication.processEvents()
            for button in _tool_buttons(page):
                if not isinstance(button, QToolButton) or button.menu() is None or not button.isVisible():
                    continue
                text, arrow = _text_and_arrow(button)
                if text is None or arrow is None:
                    continue
                checked += 1
                with self.subTest(tab=dialog.ribbon_tabs.tabText(index), button=button.objectName()):
                    self.assertTrue(QRect(0, 0, button.width(), button.height()).contains(arrow))
                    if button.property("powerQueryRibbonSize") == "small":
                        self.assertGreaterEqual(arrow.left(), text.right() + 1, "arrow overlaps text")
                    else:
                        self.assertGreaterEqual(arrow.top(), text.bottom() + 1, "arrow overlaps text")
        # 13 since UX3.5: Close & Apply is a plain QPushButton with no dropdown (Close stays in File and Esc)
        self.assertGreaterEqual(checked, 13)

    def test_no_label_is_clipped_at_default_size_or_1280x800(self) -> None:
        for name, size in (("default", None), ("1280x800", DEFAULT_SIZE)):
            with self.subTest(window=name):
                dialog = self.make(size)
                for index, page in enumerate(self.pages(dialog)):
                    dialog.ribbon_tabs.setCurrentIndex(index)
                    QApplication.processEvents()
                    QApplication.processEvents()
                    for button in _tool_buttons(page):
                        if not button.isVisible() or not button.text():
                            continue
                        with self.subTest(tab=dialog.ribbon_tabs.tabText(index), button=button.objectName()):
                            available = button.width() - 4
                            widest = max(
                                button.fontMetrics().horizontalAdvance(line)
                                for line in button.text().split("\n")
                            )
                            self.assertLessEqual(widest, available, f"{button.text()!r} clipped")
                dialog.close()

    def test_strict_mode_raises_on_unknown_entry_and_app_falls_back(self) -> None:
        dialog = self.make()
        unknown = {"label": "No Such Command", "operation": "no_such_operation", "tooltip": ""}
        with self.assertRaises(ValueError):
            dialog._ribbon_icon(unknown)
        local_table_dialogs.STRICT_RIBBON_ICONS = False
        fallback = dialog._ribbon_icon(unknown)
        self.assertFalse(fallback.isNull())

    def test_data_type_button_has_an_icon(self) -> None:
        dialog = self.make()
        button = dialog.findChild(QToolButton, "powerQueryDataTypeButton")
        self.assertIsNotNone(button)
        self.assertFalse(button.icon().isNull())


if __name__ == "__main__":
    unittest.main()
