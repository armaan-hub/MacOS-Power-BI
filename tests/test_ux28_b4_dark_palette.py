"""UX28.B4 OI-737: the Merge queries dialog stays readable under a dark system palette (one light theme)."""
from pathlib import Path

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QTableView

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import MergeQueriesDialog


def _palette(dark):
    palette = QPalette()
    back, text = ("#1e1e1e", "#ffffff") if dark else ("#ffffff", "#000000")
    for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Base, QPalette.ColorRole.Button):
        palette.setColor(role, QColor(back))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(role, QColor(text))
    return palette


def _contrast(widget):
    """The widest grey difference between the background and a pixel inside the widget's text area."""
    image = widget.grab().toImage()
    ratio = image.devicePixelRatio()
    greys = [image.pixelColor(x, y).lightness()
             for x in range(int(6 * ratio), image.width() - int(30 * ratio))
             for y in range(int(5 * ratio), image.height() - int(5 * ratio))]
    background = max(set(greys), key=greys.count)
    return max(abs(grey - background) for grey in greys)


def shots(folder=None):
    app = QApplication.instance() or QApplication([])
    before = app.palette()
    table = ImportCandidate(kind="csv", headers=["num", "name"], rows=[{"num": "1", "name": "Alpha"}], options={},
                            notices=[])
    found = {}
    try:
        for name in ("dark", "light"):
            app.setPalette(_palette(name == "dark"))
            dialog = MergeQueriesDialog(
                [{"sourceId": "l", "displayName": "left"}, {"sourceId": "r", "displayName": "right"}],
                {"l": table, "r": table})
            dialog.show()
            app.processEvents()
            grid = dialog.findChild(QTableView)
            cell = grid.viewport()
            found[name] = {
                "name": _contrast(dialog.findChild(QLineEdit)),
                "combo": min(_contrast(combo) for combo in dialog.findChildren(QComboBox)),
                "grid": _contrast(cell),
            }
            if folder:
                dialog.grab().save(str(Path(folder) / f"b4_737_{name}.png"))
            dialog.close()
    finally:
        app.setPalette(before)
    return found


def test_text_and_background_differ():
    for name, found in shots().items():
        assert min(found.values()) > 90, (name, found)
