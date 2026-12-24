"""UX14.4: the gate's re-run claims, the quit tool, Duration cells, the Power Query editor and the Model view."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PySide6.QtCore import QMetaObject, QObject, QSettings, Qt, QUrl
from PySide6.QtGui import QKeySequence
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickWindow  # noqa: F401  (gives createWithInitialProperties its QQuickWindow type)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QTabBar

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import ux13_quit_table as quit_table  # noqa: E402

from analytics_studio.controller import StudioController  # noqa: E402
from tools import parity_check  # noqa: E402

SHOTS = Path(os.environ.get("UX14_SHOTS", str(Path(tempfile.gettempdir()) / "ux14_shots"))) / "ux14_4_png"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux14 editor"])


def pause(app, ms: int = 40) -> None:
    for _ in range(4):
        app.processEvents()
        QTest.qWait(ms // 4)


def open_window(app, folder: Path, width: int = 1500, height: int = 900):
    """The real Main.qml with a fresh controller; returns (window, controller, close)."""
    controller = StudioController(app, QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat))
    controller._effective_app_data_dir = lambda: str(folder)  # type: ignore[method-assign]
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(ROOT / "analytics_studio/qml/Main.qml")))
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None, "\n".join(e.toString() for e in component.errors())
    window.resize(width, height)
    window.show()
    window.requestActivate()
    QTest.qWaitForWindowExposed(window)
    pause(app)

    def close() -> None:
        controller._dirty = False
        window.close()
        window.deleteLater()
        component.deleteLater()
        engine.deleteLater()
        pause(app)

    return window, controller, close

# ----------------------------------------------------------------------------------------------------------- OI-237

SPACED = 'tests/test_demo.py::test_name[["__rn" + 0]]'
OTHER = "tests/test_demo.py::test_other[a - b]"


class _Suite:
    def __init__(self, text: str) -> None:
        import io

        self.log, self.returncode = io.StringIO(text), 1

    def wait(self) -> int:
        return self.returncode


def test_a_failed_id_is_kept_whole_up_to_the_dash() -> None:
    output = f"FAILED {SPACED} - AssertionError: x - y\nFAILED {OTHER} - boom\nERROR tests/test_demo.py::test_plain\n"
    assert parity_check._failed_test_ids(output) == [SPACED, OTHER, "tests/test_demo.py::test_plain"]


@pytest.mark.parametrize("returncode, rerun", [(4, "no tests ran in 0.01s\n"), (0, "1 skipped in 0.01s\n")],
                         ids=["not_collected", "skipped"])
def test_a_rerun_that_did_not_run_the_test_claims_nothing(monkeypatch, tmp_path, capsys, returncode, rerun) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(parity_check.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=returncode, stdout=rerun))
    failures = parity_check._finish_pytest(_Suite(f"FAILED {SPACED} - boom\n1 failed\n"), {})
    assert "passed when re-run alone" not in capsys.readouterr().out
    assert failures, "a test nobody re-ran is still a failure"


def test_only_the_ids_whose_rerun_passed_are_called_flaky(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    rerun = f"PASSED {SPACED}\nFAILED {OTHER} - boom\n1 failed, 1 passed\n"
    monkeypatch.setattr(parity_check.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout=rerun))
    failures = parity_check._finish_pytest(_Suite(f"FAILED {SPACED} - a\nFAILED {OTHER} - b\n"), {})
    assert failures == [f"pytest failed: {OTHER}"]
    assert f"passed when re-run alone: {SPACED}\n" in capsys.readouterr().out


# ----------------------------------------------------------------------------------------------------------- OI-243

def test_the_quit_table_keeps_each_runs_log_beside_the_table(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(sys, "argv", ["ux13_quit_table.py", "--runs", "1", "--only", "a_close", "--out", str(tmp_path)])
    assert quit_table.main() == 0
    assert "QUIT-AT" in (tmp_path / "logs" / "a_close_0.log").read_text(encoding="utf-8")


def test_quit_with_the_power_query_editor_open_goes_through_the_quit_command(tmp_path) -> None:
    run = quit_table.run_path("e_power_query", tmp_path)
    log = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert "PowerQueryMEditorDialog" in log, log[-2000:]
    assert "answered the unsaved-changes question" in log, "the Quit command asks about the loaded table: " + log[-2000:]
    assert run["ok"], run


def test_the_quit_key_shortcut_object_runs_the_quit_command(app, tmp_path) -> None:
    window, controller, close = open_window(app, tmp_path)
    try:
        shortcut = window.findChild(QObject, "quitShortcut")
        assert shortcut is not None
        # offscreen has no key for StandardKey.Quit, so `sequences` reads empty there; `keys` is what it is bound to
        keys = shortcut.property("keys")
        keys = keys.toVariant() if hasattr(keys, "toVariant") else keys
        assert [int(getattr(key, "value", key)) for key in keys] == [QKeySequence.StandardKey.Quit.value]
        assert shortcut.property("enabled") is True
        with patch.object(QApplication, "quit") as quit_call:
            QMetaObject.invokeMethod(shortcut, "activated")
            app.processEvents()
        quit_call.assert_called_once_with()
    finally:
        close()


# ----------------------------------------------------------------------------------------------------------- OI-030

def editor_of(folder: Path, text: str, name: str = "t.csv"):
    from analytics_studio import file_import, local_table_dialogs

    path = folder / name
    path.write_text(text, encoding="utf-8")
    return local_table_dialogs.TransformDataDialog(file_import.parse_file(path))


def shape(icon) -> bytes:
    """The glyph without its colour: the alpha channel of the 20 px picture."""
    image = icon.pixmap(20, 20).toImage()
    return bytes(image.pixelColor(x, y).alpha() > 96 for x in range(image.width()) for y in range(image.height()))


def test_no_two_power_query_commands_share_a_glyph(app, tmp_path, monkeypatch) -> None:
    from analytics_studio import local_table_dialogs

    seen: list[tuple[str, bytes]] = []
    real = local_table_dialogs.TransformDataDialog._ribbon_icon

    def spy(self, entry):
        icon = real(self, entry)
        label = " ".join(str(entry.get("label", "")).split()).casefold()
        seen.append((label or str(entry.get("object_name")), shape(icon)))
        return icon

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "_ribbon_icon", spy)
    editor = editor_of(tmp_path, "Region,Amount\nA,1\nB,2\n")
    by_glyph: dict[bytes, set[str]] = {}
    for label, glyph in seen:
        by_glyph.setdefault(glyph, set()).add(label)
    shared = sorted(sorted(labels) for labels in by_glyph.values() if len(labels) > 1)
    assert len({label for label, _ in seen}) > 50
    assert not shared, shared
    SHOTS.mkdir(parents=True, exist_ok=True)
    editor.resize(1500, 800)
    editor.show()
    tabs = editor.findChildren(QTabBar)
    ribbon = next(bar for bar in tabs if any(bar.tabText(i) == "Transform" for i in range(bar.count())))
    # the editor is drawn light in both schemes since UX1.8; both names are saved
    for scheme, word in ((Qt.ColorScheme.Light, "light"), (Qt.ColorScheme.Dark, "dark")):
        app.styleHints().setColorScheme(scheme)
        for i in range(ribbon.count()):
            ribbon.setCurrentIndex(i)
            pause(app)
            editor.grab().save(str(SHOTS / f"ribbon_{word}_{ribbon.tabText(i).replace(' ', '_')}.png"))
    app.styleHints().unsetColorScheme()
    editor.close()
    editor.deleteLater()


# ----------------------------------------------------------------------------------------------------------- OI-024

RECORDS = '[{"name":"a","address":{"city":"x"}},{"name":"b","address":{"city":"y"}}]'
WHY = "holds records. Expand it, then sort or filter the new columns."


def menu_states(editor, column: int) -> dict:
    info = editor._build_preview_column_menu(column)
    states = {a.text(): (a.isEnabled(), a.toolTip()) for a in info.menu.actions() if a.text()}
    states["panel"] = (info.panel.value_list.isEnabled(), info.panel.error_label.text())
    return states


def click_cell(app, editor, column: int) -> None:
    index = editor.preview.model().index(0, column)
    QTest.mouseClick(editor.preview.viewport(), Qt.MouseButton.LeftButton, pos=editor.preview.visualRect(index).center())
    pause(app)


def test_sort_and_filter_are_greyed_with_the_reason_on_a_record_column(app, tmp_path) -> None:
    editor = editor_of(tmp_path, RECORDS, "r.json")
    editor.resize(1500, 800)
    editor.show()
    pause(app)
    record, text = menu_states(editor, 1), menu_states(editor, 0)
    for name in ("Sort Ascending", "Sort Descending", "Remove Empty", "Text Filters", "panel"):
        assert record[name][0] is False and WHY in record[name][1], (name, record[name])
        assert text[name][0] is True, (name, text[name])
    buttons = [editor.findChild(QAbstractButton, f"powerQuerySort{word}Button") for word in ("Ascending", "Descending")]
    click_cell(app, editor, 1)
    assert [b.isEnabled() for b in buttons] == [False, False]
    assert all(WHY in b.toolTip() for b in buttons), [b.toolTip() for b in buttons]
    SHOTS.mkdir(parents=True, exist_ok=True)
    editor.grab().save(str(SHOTS / "record_column_sort_greyed.png"))
    click_cell(app, editor, 0)
    assert [b.isEnabled() for b in buttons] == [True, True]
    assert not any(WHY in b.toolTip() for b in buttons)
    editor.close()
    editor.deleteLater()


XML = '<orders source="web" id="7">\n  <o><id>1</id></o><o><id>2</id></o>\n</orders>\n'


def test_xml_root_attributes_are_columns_of_each_row_for_a_new_import(app, tmp_path) -> None:
    from analytics_studio.file_import import parse_file
    from analytics_studio.import_preview_dialog import FileImportPreviewDialog

    path = tmp_path / "o.xml"
    path.write_text(XML, encoding="utf-8")
    old = parse_file(path)  # a saved project has no option: it reads as before
    assert old.headers == ["id"]
    dialog = FileImportPreviewDialog(path, replacing=False)
    deadline = 200
    while dialog._preview_candidate is None and deadline:
        pause(app)
        deadline -= 1
    new = dialog._preview_candidate
    assert new.headers == ["id", "Attribute:source", "Attribute:id"]
    assert [(r["id"], r["Attribute:source"], r["Attribute:id"]) for r in new.rows] == [("1", "web", "7"), ("2", "web", "7")]
    again = parse_file(path, options=new.options)  # Refresh reads the saved options
    assert again.headers == new.headers
    plain = tmp_path / "p.xml"
    plain.write_text("<r>\n<o><a>1</a></o>\n</r>\n", encoding="utf-8")
    assert "root_attributes" not in parse_file(plain, options={"root_attributes": True}).options
    dialog.close()
    dialog.deleteLater()


# ----------------------------------------------------------------------------------------------------------- OI-251

def items(window, prefix: str) -> list:
    found = []

    def walk(parent) -> None:
        for child in parent.childItems():
            if child.objectName().startswith(prefix):
                found.append(child)
            walk(child)

    walk(window.contentItem())
    return found


@pytest.mark.parametrize("width", [1500, 1250, 1100])
def test_a_focused_model_card_field_keeps_focus_when_the_column_inspector_opens(app, tmp_path, width) -> None:
    from analytics_studio import file_import

    window, controller, close = open_window(app, tmp_path, width=width)
    try:
        for name in ("orders", "regions"):
            path = tmp_path / f"{name}.csv"
            path.write_text("Region,Amount\nA,1\nB,2\n", encoding="utf-8")
            assert controller._commit_import(path, file_import.parse_file(path))
        controller.setCurrentView("Model")
        pause(app, 200)
        fields = items(window, "modelDiagramFieldSelect_")
        assert len(fields) == 4, [f.objectName() for f in fields]
        field = fields[0]
        name = field.objectName()
        before = field.mapToScene(field.boundingRect().center()).toPoint()
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=before)
        field.forceActiveFocus()
        pause(app, 200)
        QTest.keyClick(window, Qt.Key.Key_Space)
        pause(app, 300)
        focused = window.activeFocusItem()
        SHOTS.mkdir(parents=True, exist_ok=True)
        window.grabWindow().save(str(SHOTS / f"model_focus_{width}.png"))
        assert focused is not None and focused.objectName() == name, (name, focused and focused.objectName())
        # a narrower window changes the card width, and the focus stays on the same field
        window.resize(width - 260, 900)
        pause(app, 300)
        focused = window.activeFocusItem()
        assert focused is not None and focused.objectName() == name, (name, focused and focused.objectName())
    finally:
        close()


# ----------------------------------------------------------------------------------------------------------- J-D06b

def test_a_right_click_through_the_driver_opens_the_column_header_menu(app, tmp_path) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMenu

    from analytics_studio.drive import actions

    editor = editor_of(tmp_path, "Region,Amount\nA,1\nB,2\n")
    editor.setObjectName("ux14Editor")
    editor.resize(1500, 800)
    editor.show()
    pause(app)
    opened: list[list[str]] = []

    def watch() -> None:
        menu = app.activePopupWidget()
        if isinstance(menu, QMenu) and menu.objectName() == "powerQueryHeaderContextMenu":
            opened.append([a.text() for a in menu.actions() if a.text() and a.isEnabled()])
            SHOTS.mkdir(parents=True, exist_ok=True)
            menu.grab().save(str(SHOTS / "header_menu_by_right_click.png"))
            menu.close()

    watcher = QTimer()
    watcher.timeout.connect(watch)
    watcher.start(30)

    class Context:
        def __init__(self) -> None:
            self.app = app
            self._last_busy = 0.0  # OI-214: a driver context records its last activity

        def window_ids(self, popups: bool = True) -> dict:
            return {}

        def touch(self) -> None:
            pass

        def is_idle(self, quiet_ms: int) -> bool:
            return True

        def quick_windows(self) -> list:
            return []

    results: list = []
    try:
        actions.cmd_click(Context(), {"locator": "class=_PowerQueryProfileHeader", "button": "right", "offset": [100, 20]},
                          lambda result=None, error=None, ok=None, candidates=None: results.append(error))
        for _ in range(100):
            pause(app)
            if results and opened:
                break
        assert results == [None]
        assert opened and {"Change Type", "Unpivot Columns", "Unpivot Other Columns"} <= set(opened[0]), opened
    finally:
        watcher.stop()
        editor.close()
        editor.deleteLater()
