"""Light, high-contrast styling for native authoring dialogs (one light theme, see app_theme.py)."""

from pathlib import Path

from analytics_studio.app_theme import LIGHT_TOKENS as T

# UX7.2 C2: the tick of a checked box (white on the accent fill); a checked box was a solid square with no tick
_CHECK_ICON = (Path(__file__).resolve().parent / "qml" / "icons" / "check_white.svg").as_posix()

LIGHT_DIALOG_STYLESHEET = f"""
QDialog {{
    background-color: {T["window"]};
    color: {T["text"]};
}}
QLabel, QCheckBox, QRadioButton, QGroupBox {{
    color: {T["text"]};
}}
QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{
    background-color: {T["window"]};
    border: 0;
}}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QListWidget,
QTableView, QTableWidget, QTreeView {{
    background-color: {T["window"]};
    color: {T["text"]};
    placeholder-text-color: {T["text_secondary"]};
    border: 1px solid {T["border"]};
    selection-background-color: {T["selection"]};
    selection-color: {T["text"]};
}}
QCheckBox::indicator, QTreeWidget::indicator, QListWidget::indicator {{
    width: 13px;
    height: 13px;
    border: 1px solid {T["border"]};
    background-color: {T["window"]};
}}
QTreeWidget::indicator {{
    border: 1px solid {T["text_secondary"]};
}}
QCheckBox::indicator:checked, QTreeWidget::indicator:checked, QListWidget::indicator:checked {{
    background-color: {T["accent"]};
    border-color: {T["accent"]};
    image: url("{_CHECK_ICON}");
}}
QHeaderView, QTableCornerButton::section {{
    background-color: {T["surface"]};
}}
QComboBox QAbstractItemView {{
    background-color: {T["window"]};
    color: {T["text"]};
}}
QHeaderView::section {{
    background-color: {T["surface"]};
    color: {T["text"]};
    border: 0;
    border-right: 1px solid {T["border"]};
    border-bottom: 1px solid {T["border"]};
    padding: 5px 7px;
}}
QTabWidget::pane {{
    background-color: {T["window"]};
    border: 1px solid {T["border"]};
}}
QTabBar::tab {{
    background-color: {T["surface"]};
    color: {T["text"]};
    border: 1px solid {T["border"]};
    padding: 6px 10px;
}}
QTabBar::tab:selected {{
    background-color: {T["window"]};
    color: {T["text"]};
}}
QPushButton, QToolButton {{
    background-color: {T["window"]};
    color: {T["text"]};
    border: 1px solid {T["border"]};
    border-radius: 4px;
    padding: 5px 8px;
}}
QPushButton:hover, QToolButton:hover {{
    background-color: {T["selection"]};
    border-color: {T["accent"]};
}}
QPushButton:disabled, QToolButton:disabled {{
    background-color: {T["surface"]};
    color: {T["text_secondary"]};
    border-color: {T["border"]};
}}
QGroupBox {{
    border: 1px solid {T["border"]};
    border-radius: 5px;
    margin-top: 8px;
    padding-top: 5px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 3px;
}}
QMenu {{
    background-color: {T["window"]};
    color: {T["text"]};
    border: 1px solid {T["border"]};
}}
QMenu::item:selected {{
    background-color: {T["selection"]};
    color: {T["text"]};
}}
QMenu::item:disabled {{
    background-color: transparent;
    color: {T["disabled"]};
}}
QToolTip {{
    background-color: {T["window"]};
    color: {T["text"]};
    border: 1px solid {T["border"]};
}}
"""


# A light scroll bar for lists inside a light dialog (the platform draws a dark one under a dark system palette).
LIGHT_SCROLLBAR_STYLE = f"""
QScrollBar:vertical {{ background: {T["surface"]}; width: 12px; margin: 0; border: 0; }}
QScrollBar::handle:vertical {{ background: {T["border"]}; min-height: 24px; border-radius: 4px; margin: 2px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; width: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
"""


def apply_light_dialog_theme(dialog: object) -> None:
    """Keep authoring controls readable whatever the macOS appearance is."""
    set_style_sheet = getattr(dialog, "setStyleSheet", None)
    if callable(set_style_sheet):
        set_style_sheet(LIGHT_DIALOG_STYLESHEET)


def make_reason_label(object_name: str) -> object:
    """A small word-wrapped label that says why a dialog button is disabled (UX2.6, UI-027). Hidden until needed."""
    from PySide6.QtWidgets import QLabel

    label = QLabel()
    label.setObjectName(object_name)
    label.setWordWrap(True)
    label.setStyleSheet(f"color: {T['text_secondary']};")
    label.setVisible(False)
    return label


def set_disabled_reason(button: object, reason: str | None, label: object | None = None) -> None:
    """Enable `button` when `reason` is empty or None; otherwise disable it and say why: tooltip on the button and,
    when `label` is given, the same text in the visible label. One call per enable rule."""
    text = reason or ""
    button.setEnabled(not text)
    button.setToolTip(text)
    if label is not None:
        label.setText(text)
        label.setVisible(bool(text))
