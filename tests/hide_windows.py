"""Import `hide_new_windows` into a test module: what a test shows is hidden when that test ends (UX18.4).

hide(), not close(): a "Discard changes?" box would wait for ever.  Windows of module and class fixtures are up before
this fixture starts, so they stay.
"""
import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication


def _visible() -> list:
    app = QCoreApplication.instance()
    if not isinstance(app, QGuiApplication):  # a plain QCoreApplication has no windows
        return []
    widgets = app.topLevelWidgets() if isinstance(app, QApplication) else []
    return [thing for thing in [*widgets, *app.topLevelWindows()] if thing.isVisible()]


@pytest.fixture(autouse=True)
def hide_new_windows():
    before = _visible()
    yield
    for thing in _visible():
        if thing not in before:
            thing.hide()


@pytest.fixture(autouse=True)
def restore_style_sheet():
    """The app's style sheet is one per process; a test that builds a themed window puts it back."""
    app = QCoreApplication.instance()
    before = app.styleSheet() if isinstance(app, QApplication) else ""
    yield
    app = QCoreApplication.instance()
    if isinstance(app, QApplication) and app.styleSheet() != before:
        app.setStyleSheet(before)
