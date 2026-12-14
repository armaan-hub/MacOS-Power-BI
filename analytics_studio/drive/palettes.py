"""Simulated dark and light palettes for offscreen rendering (moved from tools/ui_screenshots.py in UX1.3)."""

from __future__ import annotations

DARK_PALETTE = {
    "Window": "#1e1e1e",
    "WindowText": "#e6e6e6",
    "Base": "#1e1e1e",
    "AlternateBase": "#2a2a2a",
    "Text": "#e6e6e6",
    "Button": "#3a3a3a",
    "ButtonText": "#e6e6e6",
    "Highlight": "#0a64d6",
    "HighlightedText": "#ffffff",
    "PlaceholderText": "#8c8c8c",
    "ToolTipBase": "#3a3a3a",
    "ToolTipText": "#e6e6e6",
}


def apply_simulated_palette(app, palette: str) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPalette

    if palette == "dark":
        dark = QPalette()
        for role, value in DARK_PALETTE.items():
            dark.setColor(getattr(QPalette.ColorRole, role), QColor(value))
        app.setPalette(dark)
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark if palette == "dark" else Qt.ColorScheme.Light)
    except Exception:
        pass
    if palette == "dark":
        app.setPalette(dark)
