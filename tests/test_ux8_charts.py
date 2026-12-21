"""UX8.4: saved Small multiples, exact tick labels, table / matrix resize, card labels; expected figures come from plain Python, never from the app."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from test_ux6_charts import CSV, ROWS, _open_app, _tick_values  # noqa: F401

PNG_DIR = Path(os.environ.get("UX8_4_PNG_DIR", str(Path(tempfile.gettempdir()) / "ux8_4_png")))


def _save_png(card, name: str, window) -> None:
    from tools import ui_charts

    PNG_DIR.mkdir(parents=True, exist_ok=True)
    image = window.grabWindow()
    scale = image.width() / max(1, window.width())
    assert ui_charts._grab_item(card, image, scale).save(str(PNG_DIR / name))


def _panel_titles(card) -> list[str]:
    from tools.ui_charts import _items

    loaders = [i for i in _items(card) if str(i.objectName()).startswith("smallMultiplePanel_")]
    return [str(loader.property("item").property("title")) for loader in loaders if loader.property("item") is not None]


def _panel_values(card, prop: str = "series") -> dict[str, dict[str, float]]:
    """UX9.4 B5 (OI-103): the values each Small multiples panel draws, {panel title: {category label: value}} (series or lineSeries)."""
    from tools.ui_charts import _items, _list_property

    out: dict[str, dict[str, float]] = {}
    for loader in (i for i in _items(card) if str(i.objectName()).startswith("smallMultiplePanel_")):
        item = loader.property("item")
        if item is not None:
            out[str(item.property("title"))] = {str(row["label"]): float(row["value"]) for row in _list_property(item, prop) if isinstance(row, dict)}
    return out


def _expected_panels(column: int) -> dict[str, dict[str, float]]:
    """Plain Python on ROWS: per Region (panel) the sum of the ROWS column (2 = Sales, 3 = Cost) per Product."""
    out: dict[str, dict[str, float]] = {}
    for row in ROWS:
        panel = out.setdefault(row[0], {})
        panel[row[1]] = panel.get(row[1], 0.0) + float(row[column])
    return out


def _fresh_app(tmp_path: Path):
    """A newly started app with no project loaded (what a user sees on launch)."""
    from PySide6.QtCore import QSettings, QUrl
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtWidgets import QApplication

    from analytics_studio.controller import StudioController
    from tools.ui_charts import ROOT, _settle

    tmp_path.mkdir(parents=True, exist_ok=True)
    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication(["ux8 charts"])
    controller = StudioController(app, QSettings(str(tmp_path / "f.ini"), QSettings.Format.IniFormat))
    engine = QQmlApplicationEngine(app)
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(ROOT / "analytics_studio/qml/Main.qml")))
    assert not component.isError(), component.errors()
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None
    window.resize(1600, 900)
    window.show()
    _settle(app, 0.5)
    return app, controller, window, engine, component


# ---- Part A: a saved Small multiples visual reopens as the same panels ----

@pytest.mark.parametrize("v_type", ["column", "lineClusteredColumn"])
def test_saved_small_multiples_reopen_with_the_same_panels(tmp_path: Path, v_type: str) -> None:
    from tools.ui_charts import _find_card, _settle

    app, controller, window, engine, component = _open_app(tmp_path, CSV)
    title = f"ux84 sm {v_type}"
    controller.add_visual(v_type, title, 40, 40, 640, 400)
    _settle(app, 0.2)
    controller.add_field_to_well("X-axis", "Product")
    if v_type == "lineClusteredColumn":
        controller.add_field_to_well("Column Y-axis", "Sales")
        controller.add_field_to_well("Line Y-axis", "Cost")
    else:
        controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Small multiples", "Region")
    _settle(app, 0.8)
    card = _find_card(window, title)
    want = sorted({r[0] for r in ROWS})
    before = _panel_titles(card)
    assert before == want, before
    values_before = _panel_values(card)
    assert values_before == _expected_panels(2), values_before  # UX9.4 B5: the panels hold the right numbers, not only the right titles
    lines_before = _panel_values(card, "lineSeries") if v_type == "lineClusteredColumn" else {}
    if lines_before:
        assert lines_before == _expected_panels(3), lines_before
    _save_png(card, f"a_sm_{v_type}_before.png", window)
    project = tmp_path / "sm.npa"
    assert controller._save_to(project)
    window.hide()
    app2, controller2, window2, engine2, component2 = _fresh_app(tmp_path / "second")  # a freshly started app opens the saved file
    assert controller2.open_project_path(project), controller2.statusMessage
    _settle(app2, 1.5)
    window = window2
    card = _find_card(window, title)
    assert card is not None
    after = _panel_titles(card)
    _save_png(card, f"a_sm_{v_type}_after.png", window)
    assert after == want, (before, after)
    assert _panel_values(card) == values_before == _expected_panels(2), (values_before, _panel_values(card))
    if lines_before:
        assert _panel_values(card, "lineSeries") == lines_before
    window.hide()


# ---- OI-061: save and reopen keep the new wells and the secondary-axis switch (values equal before / after) ----

def _reopen(controller, tmp_path: Path):
    from analytics_studio.controller import StudioController
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    project = tmp_path / "round.npa"
    assert controller._save_to(project)
    app = QApplication.instance() or QApplication(["ux8 charts"])
    reopened = StudioController(app, QSettings(str(tmp_path / "r.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(project), reopened.statusMessage
    return reopened


def _plain_cat_leg(rows):
    cat: dict[str, float] = {}
    cl: dict[tuple[str, str], float] = {}
    for c, leg, v in rows:
        cat[c] = cat.get(c, 0.0) + v
        cl[(c, leg)] = cl.get((c, leg), 0.0) + v
    return cat, cl


def _same_after_reopen(tmp_path: Path, controller, title: str, rows, label_order: list[str]) -> None:
    cat, cl = _plain_cat_leg(rows)
    before = controller.visualSeries(title)
    reopened = _reopen(controller, tmp_path)
    after = reopened.visualSeries(title)
    assert after == before
    assert [r["label"] for r in after] == label_order
    legs = sorted({leg for _c, leg, _v in rows})
    for row in after:
        assert row["value"] == pytest.approx(cat[row["label"]])  # plain Python on the synthetic rows
        got = {s["label"]: s["value"] for s in row["segments"]}
        assert got == {leg: cl.get((row["label"], leg), 0.0) for leg in legs}


def test_waterfall_breakdown_survives_save_and_reopen(tmp_path: Path) -> None:
    from test_ux7_charts import WF_ROWS, _wf

    controller = _wf(tmp_path)
    _same_after_reopen(tmp_path, controller, "lines", WF_ROWS, ["Q1", "Q2", "Q3"])


def test_treemap_legend_survives_save_and_reopen(tmp_path: Path) -> None:
    from test_ux7_charts import TM_ROWS, _tm

    controller = _tm(tmp_path)
    cat, _cl = _plain_cat_leg(TM_ROWS)
    before = {r["label"] for r in controller.visualSeries("lines")}
    assert before == set(cat)
    _same_after_reopen(tmp_path, controller, "lines", TM_ROWS, [r["label"] for r in controller.visualSeries("lines")])


def test_combo_secondary_axis_survives_save_and_reopen(tmp_path: Path) -> None:
    from test_ux7_charts import COMBO_ROWS, _combo

    controller = _combo(tmp_path)
    controller.set_visual_property("show_secondary_axis", True)
    col_before = controller.visualSeries("lines")
    line_before = controller.visualLineSeries("lines")
    reopened = _reopen(controller, tmp_path)
    visual = next(v for v in reopened._active_page()["visuals"] if v["title"] == "lines")
    assert visual["show_secondary_axis"] is True
    assert reopened.visualSeries("lines") == col_before and reopened.visualLineSeries("lines") == line_before
    sales: dict[str, float] = {}
    units: dict[str, float] = {}
    for region, s, u in COMBO_ROWS:
        sales[region] = sales.get(region, 0.0) + s
        units[region] = units.get(region, 0.0) + u
    assert {r["label"]: r["value"] for r in reopened.visualSeries("lines")} == sales
    assert {r["label"]: r["value"] for r in reopened.visualLineSeries("lines")} == units


# ---- Part B (OI-020): value-axis tick labels state every tick exactly in the chosen unit ----

def _invoke_label(card, value: float, unit: str, step: float) -> str:
    from PySide6.QtCore import Q_ARG, Q_RETURN_ARG, QMetaObject, Qt

    return str(QMetaObject.invokeMethod(card, "axisValueLabel", Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"),
                                        Q_ARG("QVariant", value), Q_ARG("QVariant", unit), Q_ARG("QVariant", step)))


def test_axis_value_label_function_is_exact_for_the_brief_ticks(tmp_path: Path) -> None:
    from tools.ui_charts import _find_card, _settle

    app, controller, window, engine, component = _open_app(tmp_path, CSV)
    controller.add_visual("column", "ticks", 40, 40, 640, 400)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    _settle(app, 0.6)
    card = _find_card(window, "ticks")
    got = [_invoke_label(card, v, "K", 250) for v in (0, 250, 500, 750, 1000, 1250)]
    assert got == ["0", "0.25K", "0.5K", "0.75K", "1K", "1.25K"], got
    assert [_invoke_label(card, v, "", 0.5) for v in (0, 0.5, 1, 1.5)] == ["0", "0.5", "1", "1.5"]
    assert [_invoke_label(card, v, "M", 1e5) for v in (0, 100000, 200000, 1500000)] == ["0", "0.1M", "0.2M", "1.5M"]
    window.hide()


def test_painted_ticks_of_a_real_chart_are_evenly_spaced_and_unrounded(tmp_path: Path) -> None:
    from tools.ui_charts import _find_card, _list_property, _settle

    rows = [("A", 1250.0), ("B", 600.0), ("C", 100.0)]
    csv_text = "Name,Amount\n" + "".join(f"{n},{v}\n" for n, v in rows)
    app, controller, window, engine, component = _open_app(tmp_path, csv_text)
    controller.add_visual("column", "ticks", 40, 40, 640, 400)
    controller.add_field_to_well("X-axis", "Name")
    controller.add_field_to_well("Y-axis", "Amount")
    _settle(app, 0.8)
    card = _find_card(window, "ticks")
    texts = [str(t) for t in _list_property(card, "valueTickTexts")]
    values = _tick_values(card, "valueTickTexts")
    steps = {round(b - a, 6) for a, b in zip(values, values[1:])}
    assert len(texts) >= 4 and len(steps) == 1, (texts, steps)  # an even step: nothing was rounded to one decimal
    assert max(values) >= max(v for _n, v in rows)
    _save_png(card, "b_ticks.png", window)
    window.hide()


# ---- Part C (CG-016): a table / matrix of a few columns is not cut by the card edge after a resize ----

@pytest.mark.parametrize("v_type", ["table", "matrix"])
def test_table_and_matrix_cells_are_not_clipped_after_a_resize(tmp_path: Path, v_type: str) -> None:
    from tools.ui_charts import _clipped_text, _find_card, _settle

    regions = ["North", "South", "East", "West"]
    channels = ["Web", "Shop", "Phone"]
    csv_text = "Region,Channel,Sales\n" + "".join(f"{r},{c},{i * 10 + j}\n" for i, r in enumerate(regions) for j, c in enumerate(channels))
    app, controller, window, engine, component = _open_app(tmp_path, csv_text)
    controller.add_visual(v_type, "T", 20, 20, 640, 400)
    if v_type == "table":
        for field in ("Region", "Channel", "Sales"):
            controller.add_field_to_well("Fields", field)
    else:
        controller.add_field_to_well("Rows", "Region")
        controller.add_field_to_well("Columns", "Channel")
        controller.add_field_to_well("Values", "Sales")
    _settle(app, 0.6)
    vid = next(str(v["id"]) for v in controller.activeVisualObjects if v["title"] == "T")
    for name, size in (("small", (320, 220)), ("large", (900, 560)), ("back", (640, 400))):
        controller.resize_visual(vid, *size)
        _settle(app, 0.6)
        card = _find_card(window, "T")
        assert abs(card.width() - size[0]) < 1.0
        assert _clipped_text(card) == [], (v_type, name, _clipped_text(card))
        _save_png(card, f"c_{v_type}_{name}.png", window)
    window.hide()


# ---- Part D (OI-091 / OI-079): Fields-well aggregation combo and card tile label; a text column of numeric strings stays text ----

def test_text_column_of_numeric_strings_is_the_title_of_a_multi_row_card_not_summed(tmp_path: Path) -> None:
    from test_ux6_charts import _controller_from

    rows = [("101", "North", 10), ("102", "South", 20), ("101", "North", 5)]
    controller = _controller_from(tmp_path, "Code,Region,Sales\n" + "".join(f"{a},{b},{c}\n" for a, b, c in rows))
    table_id = controller._active_model_table_id()
    assert controller._model_column_type(table_id, "Code") == "text" and controller._model_column_type(table_id, "Sales") != "text"
    controller.add_visual("multiRowCard", "M", 20, 20, 300, 300)
    controller.add_field_to_well("Fields", "Code")
    controller.add_field_to_well("Fields", "Sales")
    data = controller.visualCardData("M")
    want: dict[str, int] = {}
    for code, _region, sales in rows:
        want[code] = want.get(code, 0) + sales
    assert data["category"] == "Code"
    assert {row["title"]: row["cells"][0]["value"] for row in data["rows"]} == {k: f"{v:,}" for k, v in want.items()}


def test_card_tile_label_reads_aggregation_of_field_and_the_combo_text_is_whole(tmp_path: Path) -> None:
    from tools.ui_charts import _find_card, _items, _settle

    csv_text = "Region,Sales\n" + "".join(f"{r},{v}\n" for r, v in (("North", 10), ("South", 20), ("East", 5)))
    app, controller, window, engine, component = _open_app(tmp_path, csv_text)
    controller.add_visual("card", "tiles", 20, 20, 520, 200)
    controller.add_field_to_well("Fields", "Sales")
    controller.add_field_to_well("Fields", "Region")
    controller.selectVisual("tiles")
    _settle(app, 0.8)
    card = _find_card(window, "tiles")
    labels = {str(i.objectName()): str(i.property("text")) for i in _items(card) if str(i.objectName()).startswith("cardTileLabel_")}
    assert sorted(labels.values()) == ["Count of Region", "Sum of Sales"], labels  # as the one-value card writes it
    combos = [i for i in _items(window.contentItem()) if str(i.objectName()) == "visualFieldAggregation" and i.isVisible()]
    assert len(combos) == 2
    label_items = [i for i in _items(window.contentItem()) if str(i.objectName()) == "visualWellField" and i.isVisible()]
    assert label_items
    label_size = label_items[0].property("font").pixelSize()
    for combo in combos:
        assert combo.property("font").pixelSize() == label_size  # the same size as the field label
        text = str(combo.property("text"))
        assert text in {"Sum", "Count", "Average"}
        content = combo.property("contentItem")
        assert not content.property("truncated"), text  # "Co…" is gone
    image = window.grabWindow()
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    assert image.save(str(PNG_DIR / "d_card_fields_well.png"))
    window.hide()


# ---- Part E (OI-062 / OI-021): treemap labels elide inside the tile; a Between slicer draws both handles ----

def test_treemap_labels_are_cut_inside_their_tiles_and_tiny_tiles_have_none(tmp_path: Path) -> None:
    from tools.ui_charts import _find_card, _list_property, _settle

    rows = [("Very long region name alpha", 900.0), ("Very long region name beta", 500.0), ("Gamma regional office", 300.0),
            ("Delta", 120.0), ("Epsilon extended", 60.0), ("Zeta", 30.0), ("Eta", 12.0), ("Theta long name", 6.0)]
    csv_text = "Name,Amount\n" + "".join(f"{n},{v}\n" for n, v in rows)
    app, controller, window, engine, component = _open_app(tmp_path, csv_text)
    controller.add_visual("treemap", "tm", 20, 20, 420, 300)
    controller.add_field_to_well("X-axis", "Name")
    controller.add_field_to_well("Y-axis", "Amount")
    _settle(app, 0.8)
    card = _find_card(window, "tm")
    window.grabWindow()
    _settle(app, 0.3)
    labels = [dict(x.toVariant()) if hasattr(x, "toVariant") else dict(x) for x in _list_property(card, "lastTreemapLabels")]
    assert labels, "no treemap label drawn"
    names = {n for n, _v in rows}
    for label in labels:
        text, full = str(label["text"]), str(label["full"])
        assert text == full or (text.endswith("\u2026") and len(text) >= 4 and full.startswith(text[:-1])), (text, full)
        assert full in names
    assert any(str(l["text"]).endswith("\u2026") for l in labels), "the long names were expected to be cut"
    assert len(labels) < len(rows)  # the smallest tiles (3 characters do not fit) carry no label
    _save_png(card, "e_treemap_labels.png", window)
    window.hide()


def test_between_slicer_draws_both_handles_after_a_project_is_reopened(tmp_path: Path) -> None:
    from PySide6.QtQml import QQmlProperty

    from tools.ui_charts import _items, _settle

    csv_text = "OrderDate,Sales\n" + "".join(f"2023-0{i}-1{i},{i * 10}\n" for i in range(1, 9))
    app, controller, window, engine, component = _open_app(tmp_path, csv_text)
    controller.add_visual("slicer", "SliceDate", 20, 20, 300, 200)
    controller.add_field_to_well("Fields", "OrderDate")
    controller.selectVisual("SliceDate")
    controller.set_visual_property("slicerStyle", "Between")
    project = tmp_path / "between.npa"
    assert controller._save_to(project)
    window.hide()
    app2, controller2, window2, engine2, component2 = _fresh_app(tmp_path / "second")
    assert controller2.open_project_path(project), controller2.statusMessage
    _settle(app2, 1.5)
    sliders = [i for i in _items(window2.contentItem()) if str(i.objectName()).startswith("slicerRange_")]
    assert len(sliders) == 1
    low, high = float(QQmlProperty.read(sliders[0], "first.value")), float(QQmlProperty.read(sliders[0], "second.value"))
    bound_low, bound_high = float(sliders[0].property("from")), float(sliders[0].property("to"))
    assert (low, high) == (bound_low, bound_high) and bound_high > bound_low  # no range typed: the handles sit at the two ends
    from tools.ui_charts import _find_card

    _save_png(_find_card(window2, "SliceDate"), "e_between_reopened.png", window2)
    window2.hide()


# ---- Part F: chart_sweep UNCHECKED status and the pie percent-label check ----

def test_sweep_counts_unchecked_apart_from_pass_and_na() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import chart_sweep

    report = chart_sweep.Report()
    report.add("a", "PASS", "x")
    report.na("b", "not applicable")
    report.unchecked("order", "not measured", chart_sweep.ORDER_QUESTION)
    counts = report.counts()
    assert counts["PASS"] == 1 and counts["N/A"] == 1 and counts["UNCHECKED"] == 1
    assert "NEEDS-PBI-CHECK" in report.rows[-1]["app"] and report.rows[-1]["status"] == "UNCHECKED"
    assert list(counts)[:6] == ["PASS", "GAP", "CRASH", "N/A", "UNCHECKED", "MISSING"]


def test_pie_draws_the_percent_labels_of_the_slices_at_or_above_the_threshold(tmp_path: Path) -> None:
    from tools.ui_charts import _find_card, _list_property, _settle

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import chart_sweep

    rows = [("A", 500.0), ("B", 300.0), ("C", 150.0), ("D", 40.0), ("E", 10.0)]  # D = 4 %, E = 1 %: below the 6 % threshold
    csv_text = "Name,Amount\n" + "".join(f"{n},{v}\n" for n, v in rows)
    app, controller, window, engine, component = _open_app(tmp_path, csv_text)
    controller.add_visual("pie", "p", 20, 20, 420, 300)
    controller.add_field_to_well("Legend", "Name")
    controller.add_field_to_well("Y-axis", "Amount")
    controller.selectVisual("p")
    controller.set_visual_property("show_data_labels", True)
    _settle(app, 0.8)
    card = _find_card(window, "p")
    window.grabWindow()
    _settle(app, 0.3)
    total = sum(v for _n, v in rows)
    want = sorted(f"{int(100 * v / total + 0.5)}%" for _n, v in rows if v / total >= chart_sweep.PIE_LABEL_MIN_SHARE)
    got = sorted(str(x) for x in _list_property(card, "lastPieLabels"))
    assert got == want == ["15%", "30%", "50%"], (got, want)
    window.hide()
