"""One light theme for every Qt widget, the Power BI Desktop look, whatever the macOS appearance is (UX1.8).

Fusion draws the same on macOS and offscreen, so what the tests see is what the user sees. The palette and the colour
scheme are forced to light, and they are put back when the system changes appearance at run time.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication
from shiboken6 import getCppPointer

# Text colours pass 4.5:1 on the window and surface colours. Accent is the Power BI blue #0078D4 darkened to pass 4.5:1
# as text. The border is the Power BI divider colour; the see tool measures text only inside the text's own box.
LIGHT_TOKENS = {
    "window": "#ffffff",
    "surface": "#f3f2f1",
    "text": "#252423",
    "text_secondary": "#4f4d4b",
    "border": "#c8c6c4",
    "divider": "#c8c6c4",
    "accent": "#106ebe",
    "teal_text": "#0c5a52",
    "error": "#a4262c",
    "disabled": "#a19f9d",
    "selection": "#deecf9",
    "file_button": "#c03223",
    "file_button_hover": "#a9271c",
}

_guard: "_ThemeGuard | None" = None


def _colour(token: str) -> QColor:
    return QColor(LIGHT_TOKENS[token])


def build_light_palette() -> QPalette:
    palette = QPalette()
    active = {
        QPalette.ColorRole.Window: "window",
        QPalette.ColorRole.WindowText: "text",
        QPalette.ColorRole.Base: "window",
        QPalette.ColorRole.AlternateBase: "surface",
        QPalette.ColorRole.ToolTipBase: "window",
        QPalette.ColorRole.ToolTipText: "text",
        QPalette.ColorRole.PlaceholderText: "text_secondary",
        QPalette.ColorRole.Text: "text",
        QPalette.ColorRole.Button: "surface",
        QPalette.ColorRole.ButtonText: "text",
        QPalette.ColorRole.BrightText: "error",
        QPalette.ColorRole.Light: "window",
        QPalette.ColorRole.Midlight: "surface",
        QPalette.ColorRole.Dark: "border",
        QPalette.ColorRole.Mid: "border",
        QPalette.ColorRole.Shadow: "border",
        QPalette.ColorRole.Highlight: "selection",
        QPalette.ColorRole.HighlightedText: "text",
        QPalette.ColorRole.Link: "accent",
        QPalette.ColorRole.LinkVisited: "accent",
    }
    for role, token in active.items():
        palette.setColor(QPalette.ColorGroup.Active, role, _colour(token))
        palette.setColor(QPalette.ColorGroup.Inactive, role, _colour(token))
    for role, token in active.items():
        palette.setColor(QPalette.ColorGroup.Disabled, role, _colour(token))
    disabled = {
        QPalette.ColorRole.WindowText: "disabled",
        QPalette.ColorRole.Text: "disabled",
        QPalette.ColorRole.ButtonText: "disabled",
        QPalette.ColorRole.PlaceholderText: "disabled",
        QPalette.ColorRole.HighlightedText: "disabled",
    }
    for role, token in disabled.items():
        palette.setColor(QPalette.ColorGroup.Disabled, role, _colour(token))
    return palette


def _is_light(app: QApplication) -> bool:
    current = app.palette()
    return (current.color(QPalette.ColorRole.Window) == _colour("window")
            and current.color(QPalette.ColorRole.WindowText) == _colour("text"))


class _ThemeGuard(QObject):
    """Puts the light palette back when the system (or anything else) replaces the application palette."""

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self._app = app

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ApplicationPaletteChange and not _is_light(self._app):
            apply_app_theme(self._app)
        return False

    def on_colour_scheme_changed(self, *_args) -> None:
        if not _is_light(self._app):
            apply_app_theme(self._app)


def _is_fusion(app: QApplication) -> bool:
    """With an application style sheet, app.style() is Qt's wrapper with no name: it is known by the object we left."""
    style = app.style()
    return style.name() == "fusion" or app.property("themedStyle") == str(getCppPointer(style)[0])


def apply_app_theme(app: QApplication) -> None:
    global _guard
    if not _is_fusion(app):  # setStyle polishes every living widget again, so only when it changes something
        app.setStyle("Fusion")
    if _guard is None:
        _guard = _ThemeGuard(app)
        app.installEventFilter(_guard)
        app.styleHints().colorSchemeChanged.connect(_guard.on_colour_scheme_changed)
    if not _is_light(app):
        app.setPalette(build_light_palette())
    from analytics_studio.dialog_theme import LIGHT_DIALOG_STYLESHEET

    if app.styleSheet() != LIGHT_DIALOG_STYLESHEET:
        app.setStyleSheet(LIGHT_DIALOG_STYLESHEET)
    app.setProperty("themedStyle", str(getCppPointer(app.style())[0]))
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
