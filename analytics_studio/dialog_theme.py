"""Light, high-contrast styling for native authoring dialogs (one light theme, see app_theme.py)."""

from analytics_studio.app_theme import LIGHT_TOKENS as T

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
    border: 1px solid {T["border"]};
    selection-background-color: {T["selection"]};
    selection-color: {T["text"]};
}}
QComboBox::drop-down {{
    border-left: 1px solid {T["border"]};
    width: 22px;
}}
QComboBox::down-arrow {{
    width: 0;
    height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {T["text"]};
}}
QCheckBox::indicator, QTreeWidget::indicator, QListWidget::indicator {{
    width: 13px;
    height: 13px;
    border: 1px solid {T["border"]};
    background-color: {T["window"]};
}}
QCheckBox::indicator:checked, QTreeWidget::indicator:checked, QListWidget::indicator:checked {{
    background-color: {T["accent"]};
    border-color: {T["accent"]};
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
QToolTip {{
    background-color: {T["window"]};
    color: {T["text"]};
    border: 1px solid {T["border"]};
}}
"""


def apply_light_dialog_theme(dialog: object) -> None:
    """Keep authoring controls readable whatever the macOS appearance is."""
    set_style_sheet = getattr(dialog, "setStyleSheet", None)
    if callable(set_style_sheet):
        set_style_sheet(LIGHT_DIALOG_STYLESHEET)
