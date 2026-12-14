"""VIEW2: column category labels keep their own name, cut with an ellipsis to the slot, and never overlap.

Invented data only. Offscreen QQuickView on the real ChartCard.qml. The base layout (layoutBottomAxisLabels, unchanged
from before VIEW2) runs in the same paint, so every count is compared with base on the same measurements. Labels are
checked through lastCategoryLabels (index, text, centre x) and measured widths; no history from earlier commits is used.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QUrl
from PySide6.QtGui import QFont, QFontMetricsF, QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtWidgets import QApplication

REPO = Path(__file__).resolve().parents[1]
CHART_QML = REPO / "analytics_studio" / "qml" / "ChartCard.qml"
ELLIPSIS = "\u2026"
GAP = 6
NAMES = ["Abu Dhabi", "Dubai", "Ras Al Khaimah", "Sharjah", "Ajman", "Fujairah", "Umm Al Quwain", "Al Ain"]
VALUES = [40.0, 25.0, 18.0, 12.0, 9.0, 7.0, 5.0, 3.0]
ONE_LETTER_AND_LONG = [chr(ord("A") + i % 26) + str(i // 26) for i in range(30)] + ["Ras Al Khaimah Industrial Zone"]
NAME_SETS = {
    "emirates": NAMES,
    "one_letter_and_long": ONE_LETTER_AND_LONG,
    "iso_dates": [f"2026-08-{day:02d}" for day in range(1, 9)],
    "months_2025_2026": [f"{year}-{month:02d}" for year in (2025, 2026) for month in range(1, 13)],
    "product_categories": [f"Product Category {i:03d}" for i in range(8)],
    "fy_quarters": [f"FY{year} Quarter {q}" for year in (2025, 2026) for q in range(1, 5)],
    "twelve_years": [str(year) for year in range(2015, 2027)],
    "numbered_100": [f"Category name {i}" for i in range(100)],
    "five_emirates": NAMES[:5],
    "seventeen_fy_quarters": [f"FY{2022 + i // 4} Quarter {i % 4 + 1}" for i in range(17)],
}


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["view2 labels"])


def _measure(text: str) -> float:
    font = QFont("sans-serif")
    font.setPixelSize(10)
    return QFontMetricsF(font).horizontalAdvance(text)


def _settle(root: QObject, seconds: float = 0.15) -> None:
    """Pumps events until the chart's own record of what it painted (lastDrawnAxisLabels /
    lastCategoryLabels) stops changing, instead of a fixed sleep: requestPaint is asynchronous and, under
    CPU load from neighbouring tests, can need more real time than any fixed budget covers. The exit
    condition is a real change from the state before this repaint, held stable for a few more pumps;
    `seconds` only scales a generous outer safety cap against a genuine hang, never the pass/fail check.
    """
    def snapshot() -> tuple:
        return (tuple(_plain(root.property("lastDrawnAxisLabels"))), tuple(_plain(root.property("lastCategoryLabels"))))

    before = snapshot()
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            QMetaObject.invokeMethod(child, "requestPaint")
    previous = before
    changed = False
    stable = 0
    deadline = time.time() + max(seconds * 40, 5.0)
    while time.time() < deadline and stable < 3:
        QGuiApplication.processEvents()
        time.sleep(0.01)
        current = snapshot()
        changed = changed or current != before
        stable = stable + 1 if (current == previous and changed) else 0
        previous = current


def _plain(value) -> list:
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    return list(value or [])


def _drawn(root: QObject) -> list[str]:
    return [str(text) for text in _plain(root.property("lastDrawnAxisLabels"))]


def _labels(root: QObject) -> list[dict]:
    return [{"index": int(item["index"]), "text": str(item["text"]), "x": float(item["x"]), "w": float(item["w"])}
            for item in (dict(raw) for raw in _plain(root.property("lastCategoryLabels")))]


def _render(app, chart_type: str, names: list[str], values: list[float], width: int, height: int = 300):
    view = QQuickView(QUrl.fromLocalFile(str(CHART_QML)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(width, height)
    root = view.rootObject()
    assert root is not None, [str(e.toString()) for e in view.errors()]
    _set_series(view, root, chart_type, names, values, width, height)
    return view, root


def _set_series(view, root, chart_type, names, values, width, height=300, settle=0.15):
    series = [{"label": name, "value": value} for name, value in zip(names, values)]
    props = {
        "width": float(width), "height": float(height), "chartType": chart_type, "series": series,
        "visualName": "View2Chart", "filterOnCategory": True, "showLegend": False,
        "showDataLabels": False, "showXAxis": True, "showYAxis": True,
        "categoryLabel": "Emirate", "seriesLabel": "Value",
    }
    for key, value in props.items():
        root.setProperty(key, value)
    view.show()
    _settle(root, settle)


def _fitted_to(drawn_text: str, name: str) -> bool:
    if drawn_text == name:
        return True
    return drawn_text.endswith(ELLIPSIS) and name.startswith(drawn_text[:-1]) and drawn_text != ELLIPSIS


def _base_labels(root: QObject) -> list[tuple[int, str]]:
    return [(int(item["index"]), str(item["text"]))
            for item in (dict(raw) for raw in _plain(root.property("lastCategoryBaseLabels")))]


def _check_labels(names: list[str], root: QObject, width: int) -> None:
    labels = _labels(root)
    drawn = _drawn(root)
    where = (len(names), names[0], width)
    assert [item["text"] for item in labels] == drawn, where
    assert [item["index"] for item in labels] == sorted({item["index"] for item in labels}), where
    base_count = int(root.property("lastCategoryBaseCount"))
    # Base may draw as many labels only when its own cut texts tell the names apart. When they repeat (base's bug, e.g. two
    # quarter names cut to "FY2025 Qua..."), distinct texts win and the count may be lower.
    if bool(root.property("lastCategoryBaseDistinct")):
        assert len(labels) >= base_count, ("fewer labels than base", len(labels), base_count, where)
    # A name base shows whole stays whole, unless the result labels every category and more of them than base.
    if not (len(labels) == len(names) and len(labels) > base_count):
        texts = {item["index"]: item["text"] for item in labels}
        base = _base_labels(root)
        lost = [names[i] for i, text in base if text == names[i] and texts.get(i) != names[i]]
        assert lost == [], ("base shows these names whole", lost, [item["text"] for item in labels], where)
        if bool(root.property("lastCategoryBaseDistinct")):
            # Every base label keeps its category with at least as much text.
            shorter = [(text, texts.get(i)) for i, text in base if len(texts.get(i, "")) < len(text)]
            assert shorter == [], ("less text than base", shorter, where)
    texts_by_name: dict[str, str] = {}
    for item in labels:
        name = names[item["index"]]
        assert _fitted_to(item["text"], name), (item["text"], name, where)
        assert texts_by_name.setdefault(item["text"], name) == name, ("two names share one text", item["text"], name, where)
    for left, right in zip(labels, labels[1:]):
        # Widths are the canvas measures the layout used. A label may not start before the previous one ends plus the gap.
        assert right["x"] - right["w"] / 2 >= left["x"] + left["w"] / 2 + GAP - 0.5, (left, right, where)
    for item in labels:
        assert item["x"] - item["w"] / 2 >= -0.5 and item["x"] + item["w"] / 2 <= width + 0.5, (item, where)


def test_eight_emirates_at_420_all_labelled(app):
    view, root = _render(app, "column", NAMES, VALUES, width=420)
    try:
        drawn = _drawn(root)
        assert len(drawn) == len(NAMES), drawn
        for text, name in zip(drawn, NAMES):
            assert _fitted_to(text, name), (text, name)
        _check_labels(NAMES, root, 420)
    finally:
        view.close()


def test_eight_emirates_at_520_labels_each_bar_and_keeps_short_names_whole(app):
    view, root = _render(app, "column", NAMES, VALUES, width=520)
    try:
        drawn = _drawn(root)
        assert len(drawn) == len(NAMES), drawn
        for text, name in zip(drawn, NAMES):
            assert _fitted_to(text, name), (text, name)
            if _measure(name) <= 40:
                assert text == name, (text, name)  # a name that fits its slot is never cut
        _check_labels(NAMES, root, 520)
    finally:
        view.close()


LONG_NAME = "An extremely long customer name"


@pytest.mark.parametrize("names, width", [
    (["A", "B", "C", "D", "E", LONG_NAME, "F", "G", "H", "I", "J", "K"], 900),
    (["Oman", LONG_NAME, "Qatar", "Iraq"], 420),
], ids=["twelve_at_900", "four_at_420"])
def test_a_cut_label_is_never_shorter_than_base_for_nothing(app, names, width):
    view, root = _render(app, "column", names, [float(i + 1) for i in range(len(names))], width=width)
    try:
        index = names.index(LONG_NAME)
        base_text = dict(_base_labels(root))[index]
        drawn_text = {item["index"]: item["text"] for item in _labels(root)}[index]
        assert base_text.endswith(ELLIPSIS), base_text
        assert len(drawn_text) >= len(base_text), (drawn_text, base_text)
        _check_labels(names, root, width)
    finally:
        view.close()


def test_eight_emirates_at_200_never_fewer_than_base(app):
    view, root = _render(app, "column", NAMES, VALUES, width=200)
    try:
        _check_labels(NAMES, root, 200)
        assert len(_drawn(root)) >= int(root.property("lastCategoryBaseCount")) >= 1
    finally:
        view.close()


def test_narrow_chart_thins_labels_evenly_and_keeps_their_names(app):
    names = [f"Emirate {i:02d} name" for i in range(12)]
    values = [10.0 + i for i in range(12)]
    view, root = _render(app, "column", names, values, width=190)
    try:
        _check_labels(names, root, 190)
        indexes = [item["index"] for item in _labels(root)]
        assert 1 <= len(indexes) < len(names), indexes
        diffs = [b - a for a, b in zip(indexes, indexes[1:])]
        # Thinned evenly: the gaps differ by at most 1. The last gap is left out because the last category is kept.
        assert not diffs[:-1] or max(diffs[:-1]) - min(diffs[:-1]) <= 1, indexes
    finally:
        view.close()


def test_line_chart_date_axis_is_unchanged_by_the_category_rule(app):
    dates = [f"2026-01-{day:02d}" for day in range(1, 13)]
    view, root = _render(app, "line", dates, [float(i) for i in range(12)], width=420)
    try:
        drawn = _drawn(root)
        assert len(drawn) >= 1
        assert all(text for text in drawn)
    finally:
        view.close()


@pytest.mark.parametrize("set_name", sorted(NAME_SETS))
def test_name_sets_at_three_widths_match_base_count_and_never_clash(app, set_name):
    full = NAME_SETS[set_name]
    counts = sorted({c for c in (1, 2, 3, 5, 8, 13, len(full)) if 1 <= c <= len(full)})
    for width in (200, 420, 900):
        view, root = _render(app, "column", full, [float(i + 1) for i in range(len(full))], width=width)
        try:
            for count in counts:
                names = full[:count]
                _set_series(view, root, "column", names, [float(i + 1) for i in range(count)], width)
                _check_labels(names, root, width)
        finally:
            view.close()


def test_sweep_one_to_one_hundred_categories_at_three_widths(app):
    # Names of mixed length with shared prefixes, so a cut can make two names alike.
    def sweep_names(count):
        return [f"{NAMES[i % len(NAMES)]} {i:03d}" for i in range(count)]

    counts_by_width = {
        200: [1, 2, 3, 5, 8, 13, 21, 34, 55, 100],
        420: list(range(1, 101)),
        900: [1, 2, 3, 5, 8, 13, 21, 34, 55, 100],
    }
    for width, counts in counts_by_width.items():
        view, root = _render(app, "column", sweep_names(1), [1.0], width=width)
        try:
            for count in counts:
                names = sweep_names(count)
                _set_series(view, root, "column", names, [float(i + 1) for i in range(count)], width, settle=0.05)
                _check_labels(names, root, width)
        finally:
            view.close()


def test_one_long_name_among_one_letter_names_shows_as_many_as_base(app):
    names = ONE_LETTER_AND_LONG
    view, root = _render(app, "column", names, [float(i + 1) for i in range(len(names))], width=900)
    try:
        _check_labels(names, root, 900)
        assert len(_labels(root)) >= int(root.property("lastCategoryBaseCount"))
        assert len(_labels(root)) >= len(names) - 1, len(_labels(root))
    finally:
        view.close()


# ---- VIEW2 part 1: filter pane text stays inside its controls and the pane --------------------------------------------

WIDE_CSV = (
    "Order Date,Sales Region Name With A Very Long Column Header,Revenue,Product\n"
    "2026-08-01,East Coast Metropolitan Region,10,Widget Alpha\n"
    "2026-08-02,East Coast Metropolitan Region,20,Widget Beta\n"
    "2026-08-03,West,5,Gadget Gamma\n"
)


def _named(root: QObject, name: str):
    def walk(item):
        if item.property("objectName") == name:
            return item
        for child in item.childItems():
            found = walk(child)
            if found is not None:
                return found
        return None
    return walk(root.contentItem())


def _span(item, window) -> tuple[float, float]:
    from PySide6.QtCore import QPointF
    pos = item.mapToItem(window.contentItem(), QPointF(0, 0))
    return float(pos.x()), float(pos.x()) + float(item.property("width"))


def _texts(item, out):
    if item.isVisible() and item.metaObject().className().startswith(("QQuickText", "QQuickTextInput")):
        if str(item.property("text") or ""):
            out.append(item)
    for child in item.childItems():
        _texts(child, out)
    return out


def _assert_painted_inside_box(text) -> None:
    """A Text paints its elided or wrapped content; a longer text overprints its neighbours, so it must fit its box.
    A TextInput has no paintedWidth, so it must clip (the box shows what fits and nothing outside it)."""
    if text.metaObject().className().startswith("QQuickTextInput"):
        assert bool(text.property("clip")), ("TextInput without clip", str(text.property("text")))
        return
    painted = float(text.property("paintedWidth"))
    assert painted <= float(text.property("width")) + 0.5, (str(text.property("text")), painted, text.property("width"))


def _combo_texts(window, pane, pane_left, pane_right):
    """Every visible text in the filter pane must lie inside the pane and inside the combo or box that holds it."""
    problems = []
    for text in _texts(pane, []):
        left, right = _span(text, window)
        if left < pane_left - 0.5 or right > pane_right + 0.5:
            problems.append(("outside pane", str(text.property("text")), left, right))
    for name in ("pageFilterFieldCombo", "pageFilterOperatorCombo", "pageFilterValueCombo", "filterScopeCombo"):
        combo = _named(window, name)
        if combo is None or not combo.isVisible():
            continue
        combo_left, combo_right = _span(combo, window)
        for text in _texts(combo, []):
            left, right = _span(text, window)
            if left < combo_left - 0.5 or right > combo_right + 0.5:
                problems.append(("outside " + name, str(text.property("text")), left, right))
            _assert_painted_inside_box(text)
            if not text.metaObject().className().startswith("QQuickTextInput"):
                # A cut combo text must show a real part of its text, not only an ellipsis.
                if bool(text.property("truncated")):
                    shown, room = float(text.property("paintedWidth")), float(text.property("width"))
                    assert shown >= 0.3 * room, (name, str(text.property("text")), shown, room)
    return problems


def _text_starts_at_left(text_input) -> bool:
    """The cursor sits at position 0 and its rectangle is at the text's left padding, so no text is scrolled out."""
    rect = text_input.property("cursorRectangle")
    return abs(float(rect.x()) - float(text_input.property("leftPadding"))) <= 1.5


def test_filter_pane_text_and_combos_stay_inside_their_controls(app, tmp_path, monkeypatch):
    from PySide6.QtCore import Q_ARG, QSettings
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file

    QQuickStyle.setStyle("Basic")  # the style the app runs with (analytics_studio/main.py)
    source = tmp_path / "wide.csv"
    source.write_text(WIDE_CSV, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(controller, "_confirm_replace_project", lambda *args, **kwargs: True)  # no modal dialog
    assert controller._commit_import(source, parse_file(source))
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(REPO / "analytics_studio" / "qml" / "Main.qml")))
    assert not component.isError(), [e.toString() for e in component.errors()]
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None
    try:
        window.resize(1600, 900)
        window.show()
        controller.setCurrentView("Report")
        app.processEvents()
        QTest.qWait(100)
        window.setProperty("filtersExpanded", True)
        app.processEvents()
        QTest.qWait(200)
        _named(window, "filterScopeCombo").setProperty("currentIndex", 1)
        index = next(i for i, f in enumerate(controller.pageFilterFields) if "Order Date" in str(f.get("column")))
        _named(window, "pageFilterFieldCombo").setProperty("currentIndex", index)
        app.processEvents()
        QTest.qWait(50)
        value_combo = _named(window, "pageFilterValueCombo")
        value_combo.setProperty("currentIndex", 0)  # a date value such as 2026-08-01
        app.processEvents()
        QTest.qWait(100)
        pane = _named(window, "reportFiltersPane")
        pane_left, pane_right = _span(pane, window)
        texts = _texts(pane, [])
        assert len(texts) > 5
        assert _combo_texts(window, pane, pane_left, pane_right) == []
        assert str(value_combo.property("editText")) == "2026-08-01"

        # Picking a value while the box has focus: the value shows from its start, not scrolled to its end.
        value_combo.forceActiveFocus()
        app.processEvents()
        value_combo.setProperty("currentIndex", 1)
        QMetaObject.invokeMethod(value_combo, "activated", Q_ARG(int, 1))  # what a user pick from the popup emits
        app.processEvents()
        QTest.qWait(50)
        value_input = value_combo.property("contentItem")
        assert int(value_input.property("cursorPosition")) == 0
        assert _text_starts_at_left(value_input), "value box is scrolled"

        # A long typed value scrolls only while the box has focus, and starts at its beginning once focus leaves it.
        value_input.setProperty("text", "Long value that does not fit in the value box at all " * 3)
        value_combo.setProperty("editText", str(value_input.property("text")))
        app.processEvents()
        QTest.qWait(50)
        value_input.forceActiveFocus()
        app.processEvents()
        value_input.setProperty("cursorPosition", len(str(value_input.property("text"))))
        app.processEvents()
        QTest.qWait(50)
        other = _named(window, "filterScopeCombo")
        other.forceActiveFocus()
        app.processEvents()
        QTest.qWait(50)
        assert int(value_input.property("cursorPosition")) == 0
        assert _text_starts_at_left(value_input), "value box is scrolled"

        # Relative date widens nothing: the controls and help text stay inside the pane.
        operator = _named(window, "pageFilterOperatorCombo")
        for position in range(operator.property("count")):
            operator.setProperty("currentIndex", position)
            if str(operator.property("currentValue")) == "relative_date":
                break
        app.processEvents()
        QTest.qWait(150)
        pane_left, pane_right = _span(pane, window)
        assert _combo_texts(window, pane, pane_left, pane_right) == []

        # A long visual title is cut in the filter card title; it never makes the card wider than the pane.
        title = "Revenue by Sales Region Name With A Very Long Column Header"
        controller.add_visual("bar", title, 100, 100, 300, 200)
        controller.selectVisual(title)
        _named(window, "filterScopeCombo").setProperty("currentIndex", 2)
        app.processEvents()
        QTest.qWait(200)
        card_title = _named(window, "filterCardTitle")
        assert str(card_title.property("text")) == title + " filters"
        assert bool(card_title.property("truncated"))
        pane_left, pane_right = _span(pane, window)
        for text in [card_title, _named(window, "filterScopeCombo")]:
            left, right = _span(text, window)
            assert left >= pane_left - 0.5 and right <= pane_right + 0.5, (left, right, pane_left, pane_right)
        assert _combo_texts(window, pane, pane_left, pane_right) == []
    finally:
        window.hide()  # close() would ask about unsaved changes in a modal dialog
