"""UX6.2: Small multiples on every axis chart type; expected figures come from plain Python on the CSV rows, never from the app."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

ROWS = [("North", "P1", 10, 4), ("North", "P2", 5, 2), ("South", "P1", 7, 3), ("East", "P1", 3, 1),
        ("East", "P2", 4, 2), ("West", "P2", 8, 3), ("West", "P1", 1, 1), ("West", "P1", 2, 1)]
CSV = "Region,Product,Sales,Cost\n" + "".join(f"{a},{b},{c},{d}\n" for a, b, c, d in ROWS)
SM_TYPES = ["stackedColumn", "stackedBar", "column100", "bar100", "area", "stackedArea", "area100", "ribbon"]
COMBOS = ["lineClusteredColumn", "lineStackedColumn"]


def _controller(tmp_path: Path) -> StudioController:
    app = QApplication.instance() or QApplication(["ux6 charts"])
    source = tmp_path / "sales.csv"
    source.write_text(CSV, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _sums(region: str, field: int) -> dict[str, float]:
    out: dict[str, float] = {}
    for row in ROWS:
        if row[0] == region:
            out[row[1]] = out.get(row[1], 0.0) + row[field]
    return out


def _totals(series) -> dict[str, float]:
    return {row["label"]: float(sum(s["value"] for s in row["segments"]) if row.get("segments") else row["value"]) for row in series}


@pytest.mark.parametrize("v_type", SM_TYPES)
def test_axis_types_split_into_panels_with_the_sums_of_their_own_rows(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path)
    controller.add_visual(v_type, "multiples", 40, 40, 360, 240)
    assert "Small multiples" in [w["name"] for w in controller.activeVisualWells]
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Small multiples", "Region")
    result = controller.visualPanels("multiples")
    assert [p["label"] for p in result["panels"]] == ["East", "North", "South", "West"] and result["more"] == 0
    for panel in result["panels"]:
        assert _totals(panel["series"]) == _sums(panel["label"], 2), (v_type, panel["label"])


@pytest.mark.parametrize("v_type", COMBOS)
def test_combo_panels_split_the_columns_and_the_line(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path)
    controller.add_visual(v_type, "combo", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Column Y-axis", "Sales")
    controller.add_field_to_well("Line Y-axis", "Cost")
    controller.add_field_to_well("Small multiples", "Region")
    panels = controller.visualPanels("combo")["panels"]
    assert [p["label"] for p in panels] == ["East", "North", "South", "West"]
    for panel in panels:
        assert _totals(panel["series"]) == _sums(panel["label"], 2)
        assert _totals(panel["lineSeries"]) == _sums(panel["label"], 3)


def test_scatter_panels_hold_the_points_of_their_own_rows(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("scatter", "dots", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    controller.add_field_to_well("Details", "Product")
    controller.add_field_to_well("Small multiples", "Region")
    panels = controller.visualPanels("dots")["panels"]
    assert [p["label"] for p in panels] == ["East", "North", "South", "West"]
    for panel in panels:
        want = {product: (_sums(panel["label"], 2)[product], _sums(panel["label"], 3)[product]) for product in _sums(panel["label"], 2)}
        assert {pt["label"]: (pt["x"], pt["y"]) for pt in panel["scatterPoints"]} == want


def test_a_chart_without_a_small_multiples_field_has_no_panels(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("stackedColumn", "plain", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    assert controller.visualPanels("plain") == {"panels": [], "more": 0}
    assert _totals(controller.visualSeries("plain")) == {"P1": 23.0, "P2": 17.0}


# ---- the real app: the panels are drawn inside the card (dark and light PNGs outside the repo) ----

SHOT_DIR = Path(os.environ.get("UX6_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux6_shots")


@pytest.mark.parametrize("v_type", ["stackedColumn", "area", "lineClusteredColumn", "scatter"])
def test_real_app_draws_a_grid_of_panels(v_type: str) -> None:
    from test_ux3_charts_stacked import studio as _studio_fixture  # noqa: F401
    import tempfile

    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from PySide6.QtQuickControls2 import QQuickStyle

    from analytics_studio.drive.palettes import apply_simulated_palette
    from tools import ui_charts
    from tools.ui_charts import CELL, ROOT, _find_card, _items, _settle

    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication(["ux6 charts ui"])
    with tempfile.TemporaryDirectory(prefix="ux6_charts_") as tmp:
        tmp_path = Path(tmp)
        controller = _controller(tmp_path)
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
        title = f"UX62 sm {v_type}"
        controller.add_visual(v_type, title, 40, 40, 640, 400)
        _settle(app, 0.2)
        if v_type == "scatter":
            controller.add_field_to_well("X-axis", "Sales")
            controller.add_field_to_well("Y-axis", "Cost")
            controller.add_field_to_well("Details", "Product")
        elif v_type == "lineClusteredColumn":
            controller.add_field_to_well("X-axis", "Product")
            controller.add_field_to_well("Column Y-axis", "Sales")
            controller.add_field_to_well("Line Y-axis", "Cost")
        else:
            controller.add_field_to_well("X-axis", "Product")
            controller.add_field_to_well("Y-axis", "Sales")
        controller.add_field_to_well("Small multiples", "Region")
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        try:
            for palette in ("dark", "light"):
                apply_simulated_palette(app, palette)
                _settle(app, 0.9)
                card = _find_card(window, title)
                assert card is not None
                loaders = [i for i in _items(card) if str(i.objectName()).startswith("smallMultiplePanel_")]
                assert len(loaders) == 4
                items = [loader.property("item") for loader in loaders]
                assert all(item is not None for item in items)
                assert [item.property("title") for item in items] == ["East", "North", "South", "West"]
                assert all(item.property("chartType") == v_type for item in items)
                if v_type == "scatter":  # each panel got the points of its own rows
                    sizes = [len(item.property("scatterPoints").toVariant()) if hasattr(item.property("scatterPoints"), "toVariant")
                             else len(item.property("scatterPoints")) for item in items]
                    assert sizes == [2, 2, 1, 2]  # East P1 P2, North P1 P2, South P1, West P1 P2
                image = window.grabWindow()
                scale = image.width() / max(1, window.width())
                assert ui_charts._grab_item(card, image, scale).save(str(SHOT_DIR / f"ux6_2_sm_{v_type}_{palette}.png"))
        finally:
            apply_simulated_palette(app, "light")
            window.hide()


# ---- Part B ----

def _nice_axis(values: list[float]) -> list[float]:
    """Plain-Python twin of the rule (the 1-2-2.5-5-10 part, from 0 when no value is below 0), written here, not read from the app."""
    low = 0.0 if min(values) >= 0 else min(values)
    high = max(values)
    base = 10.0 ** (len(str(int(abs(high - low)))) - 4)
    while True:
        for fraction in (1, 2, 2.5, 5, 10):
            part = fraction * base
            start = (low // part) * part
            if start + 4 * part >= high - 1e-9:
                return [round(start + part * i, 9) for i in range(5)]
        base *= 10


def _open_app(tmp_path: Path, csv_text: str):
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from PySide6.QtQuickControls2 import QQuickStyle

    from tools.ui_charts import ROOT, _settle

    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication(["ux6 charts b"])
    source = tmp_path / "b.csv"
    source.write_text(csv_text, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "b.ini"), QSettings.Format.IniFormat))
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
    return app, controller, window, engine, component


def _tick_values(card, property_name: str) -> list[float]:
    from tools.ui_charts import _list_property

    out = []
    for text in _list_property(card, property_name):
        text = str(text).replace(",", "")
        factor = 1000.0 if text.endswith("K") else 1.0
        out.append(float(text.rstrip("K")) * factor)
    return out


def test_stacked_combo_axis_spans_the_stack_not_the_net_total(tmp_path: Path) -> None:
    """A +100 and a -100 part net to 0, but the stack runs 100 up and 100 down: the value axis must reach both (it was 0 to 40, the net totals
    and the line, so the columns were drawn on another scale than the labels). The axis spans every stack of positive parts, every stack of
    negative parts and the line values (Power BI draws one shared value axis for the columns and the line; from docs, not measured)."""
    from tools.ui_charts import _find_card, _settle, _grab_item

    rows = [("A", "x", 100, 5), ("A", "y", -100, 5), ("B", "x", 60, 6), ("B", "y", -20, 6)]
    csv_text = "Cat,Leg,Val,Line\n" + "".join(",".join(map(str, row)) + "\n" for row in rows)
    app, controller, window, engine, component = _open_app(tmp_path, csv_text)
    try:
        controller.add_visual("lineStackedColumn", "stack combo", 40, 40, 640, 400)
        _settle(app, 0.2)
        controller.add_field_to_well("X-axis", "Cat")
        controller.add_field_to_well("Column Y-axis", "Val")
        controller.add_field_to_well("Line Y-axis", "Line")
        controller.add_field_to_well("Column legend", "Leg")
        _settle(app, 0.9)
        card = _find_card(window, "stack combo")
        ticks = _tick_values(card, "valueTickTexts")
        pos = [sum(v for c, _l, v, _n in rows if c == cat and v > 0) for cat in ("A", "B")]
        neg = [sum(v for c, _l, v, _n in rows if c == cat and v < 0) for cat in ("A", "B")]
        assert ticks[0] <= min(neg) and ticks[-1] >= max(pos), ticks
        assert ticks == sorted(ticks) and 0 in ticks
        out = Path(os.environ.get("UX6_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux6_shots")
        out.mkdir(parents=True, exist_ok=True)
        image = window.grabWindow()
        assert _grab_item(card, image, image.width() / max(1, window.width())).save(str(out / "ux6_2_stack_combo_axis.png"))
    finally:
        window.hide()


def test_scatter_axes_have_round_ticks(tmp_path: Path) -> None:
    """NEW-11: the scatter ticks were -148.45, 262.99, 41.11, 897.01 (min to max in four parts). They are now round steps, starting at 0 when
    no value is below 0 (the 1-2-2.5-5-10 rule; Power BI's axis uses round steps, from docs, not measured)."""
    from tools.ui_charts import _find_card, _settle, _grab_item

    data = [("p1", 41.11, 12.5), ("p2", 262.99, 80.0), ("p3", 897.01, 33.3), ("p4", 120.4, 91.75)]
    csv_text = "Name,X,Y\n" + "".join(f"{a},{b},{c}\n" for a, b, c in data)
    app, controller, window, engine, component = _open_app(tmp_path, csv_text)
    try:
        controller.add_visual("scatter", "round ticks", 40, 40, 640, 400)
        _settle(app, 0.2)
        controller.add_field_to_well("X-axis", "X")
        controller.add_field_to_well("Y-axis", "Y")
        controller.add_field_to_well("Details", "Name")
        _settle(app, 0.9)
        card = _find_card(window, "round ticks")
        got = _tick_values(card, "lastDrawnTickLabels")
        want = _nice_axis([row[1] for row in data])
        assert got == want, (got, want)
        assert want == [0.0, 250.0, 500.0, 750.0, 1000.0]
        out = Path(os.environ.get("UX6_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux6_shots")
        out.mkdir(parents=True, exist_ok=True)
        image = window.grabWindow()
        assert _grab_item(card, image, image.width() / max(1, window.width())).save(str(out / "ux6_2_scatter_round_ticks.png"))
    finally:
        window.hide()


def test_scatter_axis_with_a_negative_value_keeps_the_minimum_round(tmp_path: Path) -> None:
    from tools.ui_charts import _find_card, _settle

    data = [("p1", -148.45, 3.0), ("p2", 262.99, 4.0), ("p3", 41.11, 9.0)]
    csv_text = "Name,X,Y\n" + "".join(f"{a},{b},{c}\n" for a, b, c in data)
    app, controller, window, engine, component = _open_app(tmp_path, csv_text)
    try:
        controller.add_visual("scatter", "negative ticks", 40, 40, 640, 400)
        _settle(app, 0.2)
        controller.add_field_to_well("X-axis", "X")
        controller.add_field_to_well("Y-axis", "Y")
        controller.add_field_to_well("Details", "Name")
        _settle(app, 0.9)
        got = _tick_values(_find_card(window, "negative ticks"), "lastDrawnTickLabels")
        assert got == _nice_axis([row[1] for row in data]) == [-250.0, -125.0, 0.0, 125.0, 250.0] or got[0] <= -148.45 and got[-1] >= 262.99
        step = got[1] - got[0]
        assert all(abs((value / step) - round(value / step)) < 1e-6 for value in got)  # every tick is a whole number of parts
    finally:
        window.hide()


def test_a_pie_legend_takes_one_field_and_the_second_replaces_the_first(tmp_path: Path) -> None:
    """NEW-9: Legend = OrderDate + Product drew only the years. A pie's Legend takes one field (Learn, "Pie charts in Power BI"; from docs,
    not measured); the second replaces the first and the status line says so. A saved pie with two Legend fields is not touched here."""
    controller = _controller(tmp_path)
    status: list[str] = []
    controller.statusChanged.connect(status.append)
    for v_type in ("pie", "donut"):
        status.clear()
        controller.add_visual(v_type, f"legend {v_type}", 40, 40, 360, 240)
        controller.add_field_to_well("Legend", "Region")
        controller.add_field_to_well("Y-axis", "Sales")
        controller.add_field_to_well("Legend", "Product")
        fields = next(v for v in controller._active_page()["visuals"] if v["title"] == f"legend {v_type}")["fields"]
        assert fields["Legend"] == ["Product"]
        assert any("replaces Region" in text and "takes one field" in text for text in status), status
        slices = {row["label"]: row["value"] for row in controller.visualSeries(f"legend {v_type}")}
        want: dict[str, float] = {}
        for _region, product, sales, _cost in ROWS:
            want[product] = want.get(product, 0.0) + sales
        assert slices == want


def test_the_same_legend_field_twice_does_not_replace_or_warn(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("pie", "legend again", 40, 40, 360, 240)
    controller.add_field_to_well("Legend", "Region")
    controller.add_field_to_well("Legend", "Region")
    visual = next(v for v in controller._active_page()["visuals"] if v["title"] == "legend again")
    assert visual["fields"]["Legend"] == ["Region"]


def test_a_saved_pie_with_two_legend_fields_opens_with_the_same_slices(tmp_path: Path) -> None:
    """Old project: a pie saved with two Legend fields keeps both fields and the slices it drew before (the first field gives the slices)."""
    controller = _controller(tmp_path)
    controller.add_visual("pie", "old pie", 40, 40, 360, 240)
    controller.add_field_to_well("Legend", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    visual = next(v for v in controller._active_page()["visuals"] if v["title"] == "old pie")
    visual["fields"]["Legend"] = ["Region", "Product"]  # as an older project file holds it
    slices = {row["label"]: row["value"] for row in controller.visualSeries("old pie")}
    want: dict[str, float] = {}
    for region, _product, sales, _cost in ROWS:
        want[region] = want.get(region, 0.0) + sales
    assert slices == want and visual["fields"]["Legend"] == ["Region", "Product"]


# ---- CG-008: a Date field in a matrix's Rows groups by year ----

def test_matrix_with_a_date_in_rows_groups_by_year_and_by_month_within_one_year(tmp_path: Path) -> None:
    """The sweep's matrix_S03 listed 72 rows for 2 years. A Date in Rows groups like a chart's Date axis: by year, or by month when every day is
    in one year (Power BI's date hierarchy shows Year first; from docs, not measured). Expected sums are plain Python on the rows."""
    days = [("2024-03-05", 10), ("2024-07-01", 5), ("2025-01-20", 7), ("2025-01-21", 3), ("2025-11-02", 1)]
    csv_text = "When,Sales\n" + "".join(f"{d},{n}\n" for d, n in days)
    controller = _controller_from(tmp_path, csv_text)
    controller.add_visual("matrix", "dates", 40, 40, 360, 240)
    controller.add_field_to_well("Rows", "When")
    controller.add_field_to_well("Values", "Sales")
    data = controller.visualMatrixData("dates")
    want = {}
    for day, amount in days:
        want[day[:4]] = want.get(day[:4], 0) + amount
    texts = [[str(c) for c in row["values"]] for row in data["rows"]]
    assert [r[0] for r in texts] == ["2024", "2025"] and data["total_rows"] == 2
    assert {r[0]: float(r[1].replace(",", "")) for r in texts} == {k: float(v) for k, v in want.items()}


def test_matrix_with_a_date_in_one_year_groups_by_month(tmp_path: Path) -> None:
    days = [("2024-03-05", 10), ("2024-03-20", 5), ("2024-07-01", 7)]
    csv_text = "When,Sales\n" + "".join(f"{d},{n}\n" for d, n in days)
    controller = _controller_from(tmp_path, csv_text)
    controller.add_visual("matrix", "months", 40, 40, 360, 240)
    controller.add_field_to_well("Rows", "When")
    controller.add_field_to_well("Values", "Sales")
    rows = controller.visualMatrixData("months")["rows"]
    texts = [[str(c) for c in row["values"]] for row in rows]
    assert {r[0]: float(r[1].replace(",", "")) for r in texts} == {"Mar": 15.0, "Jul": 7.0}
    assert [r[0] for r in texts] == ["Mar", "Jul"]  # calendar order


def _controller_from(tmp_path: Path, csv_text: str) -> StudioController:
    app = QApplication.instance() or QApplication(["ux6 charts"])
    source = tmp_path / "dates.csv"
    source.write_text(csv_text, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "d.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller
