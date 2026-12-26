"""UX20.B3 OI-324: in Visual interactions every visual can be told apart by its name."""
import os
from pathlib import Path

from PySide6.QtCore import QPointF
from PySide6.QtQml import QQmlEngine, QQmlExpression

from tests import test_view3_panes as panes

LONG = "Stacked column chart of net sales by region and product category for the whole year"


def _open(tmp_path, titles):
    controller = panes._controller(tmp_path)
    controller._active_page()["visuals"] = []
    for index, title in enumerate(["Source", *titles]):
        controller.add_visual("column", title, 40 + 100 * index, 40, 300, 200)
    controller.selectVisual("Source")
    controller.setCurrentView("Report")
    engine, component, window = panes._load_main(controller)
    panes._app().processEvents()
    root = window.contentItem()
    return (controller, engine, component, window,
            panes._all_named(root, "visualInteractionTitle"), panes._all_named(root, "visualInteractionMode"))


def _close(controller, component, window):
    controller._dirty = False
    component.deleteLater()
    window.close()


def _accessible(item):
    value, _ = QQmlExpression(QQmlEngine.contextForObject(item), item, "Accessible.name").evaluate()
    return value


def test_names_are_on_their_own_line_and_differ(tmp_path: Path):
    names = ["Stacked column chart", "Stacked area chart", "100% stacked column chart",
             "100% stacked area chart", LONG + " A", LONG + " B"]
    controller, _e, component, window, titles, modes = _open(tmp_path, names)
    shown = [t.property("text") for t in titles]
    assert shown[:4] == names[:4], shown
    assert shown[4] != shown[5] and "\u2026" in shown[4] and shown[4].endswith(" A"), shown
    for title, mode in zip(titles, modes):
        assert title.property("lineCount") <= 2 and not title.property("truncated"), title.property("text")
        assert title.mapToScene(QPointF(0, title.height())).y() <= mode.mapToScene(QPointF(0, 0)).y()
    assert [_accessible(t) for t in titles] == names
    out = os.environ.get("UX20_SHOTS")
    if out:
        window.grabWindow().save(out + "/ux20_b3_interactions.png")
    _close(controller, component, window)


def test_same_full_title_is_numbered_in_page_order(tmp_path: Path):
    controller, _e, component, window, titles, modes = _open(tmp_path, ["Line chart", "Card", "Line chart"])
    want = ["Line chart (1)", "Card", "Line chart (2)"]
    assert [t.property("text") for t in titles] == want
    assert [_accessible(t) for t in titles] == want
    assert [_accessible(m) for m in modes] == [n + " interaction mode" for n in want]
    _close(controller, component, window)


def test_a_title_that_looks_like_a_number_suffix_stays_distinct(tmp_path: Path):
    controller, _e, component, window, titles, _modes = _open(tmp_path, ["Line chart", "Line chart", "Line chart (1)"])
    shown = [t.property("text") for t in titles]
    assert shown == ["Line chart (2)", "Line chart (3)", "Line chart (1)"], shown
    assert [_accessible(t) for t in titles] == shown
    _close(controller, component, window)
