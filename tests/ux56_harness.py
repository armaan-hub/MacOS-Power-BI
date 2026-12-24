"""UX5.6 helper: the real StudioController and Main.qml (offscreen) on a synthetic CSV written by the caller, one card at a time."""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from PySide6.QtCore import QSettings, QUrl
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tools.ui_charts import ROOT, _find_card, _items, _list_property, _settle


class Studio:
    def __init__(self, app, window, controller) -> None:
        self.app, self.window, self.controller = app, window, controller

    def card(self, title: str):
        return _find_card(self.window, title)

    def settle(self, seconds: float = 0.6) -> None:
        _settle(self.app, seconds)

    def add(self, v_type: str, title: str, binds: list[tuple[str, str]], size: tuple[int, int] = (420, 300)) -> object:
        self.controller.add_visual(v_type, title, 40, 40, size[0], size[1])
        self.settle(0.2)
        for well, field in binds:
            self.controller.add_field_to_well(well, field)
        self.settle(0.8)
        return self.card(title)

    def resize(self, title: str, width: int, height: int):
        """Resize through the controller (what a user's drag does); returns the card, found again."""
        visual_id = next(str(v["id"]) for v in self.controller.activeVisualObjects if v.get("title") == title)
        self.controller.resize_visual(visual_id, width, height)
        self.settle(0.8)
        return self.card(title)


@contextlib.contextmanager
def open_studio(csv_text: str, name: str = "ux56", file_name: str = "Orders.csv"):
    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication([name])
    with tempfile.TemporaryDirectory(prefix="ux56_") as tmp:
        tmp_path = Path(tmp)
        source = tmp_path / file_name
        source.write_text(csv_text, encoding="utf-8", newline="")
        controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
        assert controller._commit_import(source, parse_file(source))
        engine = QQmlApplicationEngine(app)
        component = QQmlComponent(engine)
        component.loadUrl(QUrl.fromLocalFile(str(ROOT / "analytics_studio/qml/Main.qml")))
        assert not component.isError(), component.errors()
        window = component.createWithInitialProperties({"studioController": controller})
        assert window is not None
        window.resize(1600, 900)
        window.show()
        controller.setCurrentView("Report")
        _settle(app, 0.4)
        try:
            yield Studio(app, window, controller)
        finally:
            window.hide()
            engine.deleteLater()


def many_categories_csv(n: int = 600) -> str:
    rows = ["Product,Sales"] + [f"PRD-{i:04d},{10 + (i * 53) % 997}" for i in range(n)]
    return "\n".join(rows) + "\n"


def long_labels_csv() -> str:
    names = [f"{r} region of the synthetic territory with a very long descriptive label" for r in ("North", "South", "East", "West")]
    return "Region,Sales\n" + "\n".join(f"{n},{v}" for n, v in zip(names, (50, 87, 124, 161))) + "\n"
