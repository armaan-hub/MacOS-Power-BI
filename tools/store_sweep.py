"""Store sweep (UX11.1): the same visual on the same rows through both table paths, in process, offscreen, no window.

    PYTHONPATH=. python3 tools/store_sweep.py --out <dir> [--only id,id]

One seeded table of 5,000 rows is loaded twice through the real import paths: in memory, and into the large-table store (the
row limit of file_import is lowered inside this process for that one import). Each case sets the same visual in both
controllers, waits until storeCalculating is 0 and reads the getter QML reads. Verdict per case:
SAME (labels, order, numbers to 1e-9 relative, formatted text), REFUSED (empty plus a sentence; or the action itself refused
with a sentence, no state saved, and the visual drawn as without it), DIFFERS (first
difference; an empty result with no sentence is "silent"), CRASH. For some cases the numbers are also computed in plain Python:
an in-memory answer that disagrees gets its own REFERENCE-WRONG row (plain Python decides).
Last line: `STORE SWEEP: SAME a, REFUSED r, DIFFERS s, CRASH k of n, out <dir>`; <out>/report.json; exit 1 on a CRASH and also on a REFUSED case that
is not in EXPECTED_REFUSED (a case that is newly refused, printed as NEWLY REFUSED), else 0."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import sys
import tempfile
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ROWS = 5_000
HEADERS = ["Date", "Region", "Product", "Channel", "City", "Lat", "Long", "Qty", "Price", "Amount", "Flag", "Id", "When", "Clock", "Wait"]
_START = datetime(2026, 1, 1)


def _when(i: int) -> str:
    return (_START + timedelta(seconds=37 * i)).strftime("%Y-%m-%dT%H:%M:%S")


def _clock(i: int) -> str:
    seconds = 37 * i % 86400
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def _wait(i: int) -> str:  # a Duration form the engine converts but the store does not read directly (fractions of a second)
    return f"{i % 86400 // 3600:02d}:{i // 60 % 60:02d}:{i % 60:02d}.{i // 86400 + 1}5"


WHEN_CUT = _when(ROWS // 2)  # half of the 5,000 different date/times lie at or after it
REGIONS = ["North", "South", "East", "West", "Central"]
PRODUCTS = [f"Item {chr(65 + i)}" for i in range(12)]
CHANNELS = ["Online", "Retail", "Partner"]
CITIES = [("Ashport", "51.50", "-0.12"), ("Brookmere", "48.85", "2.35"), ("Cliffden", "40.42", "-3.70"), ("Dunmore", "41.90", "12.50"),
          ("Elmcross", "52.52", "13.40"), ("Fairholt", "59.33", "18.07"), ("Glenrock", "55.75", "37.62"), ("Hillford", "30.04", "31.24")]
MEASURE = "__dax_measure__:Total"
LIMIT_S = 120.0
# The cases the large table still refuses with a sentence after UX12.4. A REFUSED case outside this set fails the run.
EXPECTED_REFUSED: frozenset[str] = frozenset()


def rows() -> list[list[str]]:
    rng = random.Random(1101)
    days = [(date(2023, 1, 1) + timedelta(days=i)).isoformat() for i in range(731)]
    out = []
    for i in range(ROWS):
        city, lat, long = rng.choice(CITIES)
        region = "" if rng.random() < 0.03 else rng.choice(REGIONS)
        qty = "" if rng.random() < 0.04 else str(rng.randint(1, 9))
        price = rng.randint(100, 99_900)
        amount = price * (int(qty) if qty else 1)
        out.append([rng.choice(days), region, rng.choice(PRODUCTS), rng.choice(CHANNELS), city, lat, long, qty,
                    f"{price / 100:.2f}", f"{amount / 100:.2f}", rng.choice(["TRUE", "FALSE"]),
                    f"ID{i:05d}", _when(i), _clock(i), _wait(i)])
    return out


# ------------------------------------------------------------------ the two controllers
def build_controllers(work: Path, data: list[list[str]], with_memory: bool = True):
    from unittest.mock import patch

    from PySide6.QtWidgets import QApplication, QMessageBox

    from analytics_studio import file_import
    from analytics_studio.controller import StudioController

    app = QApplication.instance() or QApplication(["store sweep"])
    path = work / "sales.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADERS)
        writer.writerows(data)

    def fresh(name: str):
        controller = StudioController()
        folder = work / name
        folder.mkdir()
        controller._effective_app_data_dir = lambda: str(folder)  # type: ignore[method-assign]
        return controller

    memory = fresh("memory") if with_memory else None  # UX15.2: a table over the import limit has no in-memory twin
    errors: list[str] = []
    if memory is not None:
        with patch.object(QMessageBox, "critical", lambda *args: errors.append(str(args[2]))):
            assert memory._commit_import(path, file_import.parse_file(path)), errors

    class LargeDialog:  # the Load button of the large-file preview
        def __init__(self, source, **_kwargs: Any) -> None:
            self.candidate = None
            self.selected_action = "load"
            self.large_request = {"path": str(Path(source).resolve()), "kind": "csv",
                                  "options": {"delimiter": ",", "has_header": True}, "limit_kind": "rows"}

        def exec(self) -> int:
            return 1

    store = fresh("store")
    with patch.object(file_import, "MAX_DATA_ROWS", 500), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(StudioController, "_run_store_summary_dialog", lambda self, candidate: None):
        assert store._import_file_path(path) is True
        deadline = time.monotonic() + LIMIT_S
        while store._large_import_job is not None:
            assert time.monotonic() < deadline, "the large import did not end"
            app.processEvents()
            time.sleep(0.01)
    assert store._store_tables_loaded() and not (memory is not None and memory._store_tables_loaded())
    for controller in (c for c in (memory, store) if c is not None):
        controller.setActivePage(0)
        controller.create_measure("Total", "SUM(sales[Amount])")
        controller.create_measure("Quantities", "DISTINCTCOUNT(sales[Qty])")
        made = {m["name"] for m in controller._project["model"].get("measures", [])}
        assert {"Total", "Quantities"} <= made, controller.statusMessage  # OI-258: both, on both engines
    return app, memory, store


def boundary_file() -> str:
    """A square per city, written once into the temporary folder."""
    path = Path(tempfile.gettempdir()) / "store_sweep_cities.geojson"
    features = [
        {"type": "Feature", "properties": {"name": city},
         "geometry": {"type": "Polygon", "coordinates": [[[i, 0], [i + 1, 0], [i + 1, 1], [i, 1], [i, 0]]]}}
        for i, (city, _lat, _long) in enumerate(CITIES)
    ]
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
    return str(path)


# ------------------------------------------------------------------ one visual, one getter
def add(c, vtype: str, wells: list[tuple[str, str]], title: str = "v", agg: dict | None = None,
        props: dict | None = None) -> None:
    c.add_visual(vtype, title, 20, 20, 600, 400)
    for well, field in wells:
        c.selectVisual(title)
        c.add_field_to_well(well, field)
    for (well, field), how in (agg or {}).items():
        c.selectVisual(title)
        c.set_field_aggregation(well, field, how)
    for key, value in (props or {}).items():
        c.selectVisual(title)
        c.set_visual_property(key, value)
    c.selectVisual(title)


def reset(c) -> None:
    pages = c._project["report"]["pages"]
    del pages[1:]
    c.setActivePage(0)
    page = c._active_page()
    for key in ("visuals", "filters", "visual_filters"):
        page[key] = []
    c._cross_filters.clear()
    c._cross_filter_sources.clear()
    c.selectVisual("")
    c._refresh_report()
    # after the refresh: a sentence it says belongs to the empty page, not to the next case (only new ones count)
    c._reset_silent_refusal_notice()
    c._set_status("")


def settle(app, c, read: Callable[[Any], Any]) -> Any:
    """Read the getter as QML does: again each time the large-table requests end, until nothing is running."""
    deadline = time.monotonic() + LIMIT_S
    while True:
        result = read(c)
        app.processEvents()
        if not c.storeCalculating:
            app.processEvents()
            result = read(c)
            if not c.storeCalculating:
                return result
        while c.storeCalculating:
            assert time.monotonic() < deadline, "storeCalculating did not reach 0"
            app.processEvents()
            time.sleep(0.01)


def is_empty(result: Any) -> bool:
    if isinstance(result, list):
        return all(is_empty(item) for item in result) if result and isinstance(result[0], (list, dict)) and not result[0] else not result
    if isinstance(result, dict):
        if result.get("has_value") is False:
            return True
        if result.get("has_value") is True:
            return False
        if "ok" in result:
            return not result["ok"]
        for key in ("rows", "panels", "points", "series", "tiles"):
            if result.get(key):
                return False
        return result.get("value") in (None, "", "Add a field", "No data") and not result.get("has_data")
    return result in (None, "")


def sentence(c, title: str, result: Any, said: str) -> str:
    """The words the app says for an empty result: in the data, in the visual, or on the status line. `said` is the status
    line after the case's own action and read (reset() cleared it): visualErrorMessage() below writes a status of its own, so
    the live status line would answer with the sweep's question, not with the case's."""
    found: list[str] = []
    if isinstance(result, dict):
        found += [str(result.get(key) or "") for key in ("message", "error")]
    if isinstance(result, list):
        found += [str(item.get("message") or "") for item in result if isinstance(item, dict)]
    found += [c.visualErrorMessage(title), c._store_visual_message(title), said]
    words = ("large", "cannot", "not available", "not supported", "yet", "could not", "not possible")
    return next((text for text in found if text and any(word in text.casefold() for word in words)), "")


def first_difference(want: Any, got: Any, where: str = "") -> str:
    if isinstance(want, bool) or isinstance(got, bool):
        return "" if want == got else f"{where}: memory {want!r}, store {got!r}"
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        same = math.isclose(want, got, rel_tol=1e-9, abs_tol=1e-9) or (math.isnan(want) and math.isnan(got))
        return "" if same else f"{where}: memory {want!r}, store {got!r}"
    if isinstance(want, dict) and isinstance(got, dict):
        for key in sorted(set(want) | set(got), key=str):
            if key not in want or key not in got:
                return f"{where}.{key}: only in {'memory' if key in want else 'store'} ({want.get(key, got.get(key))!r})"
            found = first_difference(want[key], got[key], f"{where}.{key}")
            if found:
                return found
        return ""
    if isinstance(want, (list, tuple)) and isinstance(got, (list, tuple)):
        for index, (a, b) in enumerate(zip(want, got)):
            found = first_difference(a, b, f"{where}[{index}]")
            if found:
                return found
        return "" if len(want) == len(got) else f"{where}: memory {len(want)} items, store {len(got)}"
    return "" if want == got else f"{where}: memory {want!r}, store {got!r}"


# ------------------------------------------------------------------ cases
def series(title: str = "v") -> Callable:
    return lambda c: c.visualSeries(title)


GETTERS = {"card": "visualCardData", "multiRowCard": "visualCardData", "table": "visualTableData", "matrix": "visualMatrixData",
           "scatter": "visualScatterData", "map": "visualMapData", "filledMap": "visualShapeMapData",
           "shapeMap": "visualShapeMapData", "kpi": "visualKpiData", "gauge": "visualGaugeData"}


def getter(vtype: str, title: str = "v") -> Callable:
    name = GETTERS.get(vtype, "visualSeries")

    def read(c):
        result = getattr(c, name)(title)
        if vtype == "table":
            return {"data": result, "rows": result.get("rows"), "totals": c.visualTableTotals(title),
                    "message": result.get("error", "")}
        if vtype.startswith("line") and vtype != "line":
            return {"rows": result, "line": c.visualLineSeries(title)}
        return result

    return read


def toggle(title: str, label: str) -> Callable:
    return lambda c: c.toggle_cross_filter(title, label)


def page_rule(column: str, operator: str, value: str = "", second: str = "", second_value: str = "", logic: str = "and") -> Callable:
    return lambda c: c.addPageFilterRule(c._active_model_table_id(), column, operator, value, second, second_value, logic)


def drill(*actions: str, click: str = "") -> Callable:
    def run(c):
        c.selectVisual("v")
        if click:
            c.setDrillMode(True)
            c.toggle_cross_filter("v", click)
        for action in actions:
            c.selectVisual("v")
            getattr(c, action)()

    return run


def cases() -> list[tuple[str, Callable, Callable, str]]:
    """(id, set up, read, title of the visual whose sentence explains an empty result)."""
    out: list[tuple[str, Callable, Callable, str]] = []

    def case(cid: str, vtype: str, wells, *, agg=None, props=None, then: Callable | None = None, read=None, title="v") -> None:
        def setup(c):
            add(c, vtype, wells, agg=agg, props=props)
            if then:
                then(c)

        out.append((cid, setup, read or getter(vtype), title))

    xy = [("X-axis", "Region"), ("Y-axis", "Amount")]
    combo = [("X-axis", "Region"), ("Column Y-axis", "Amount"), ("Line Y-axis", "Qty")]
    for vtype in ("column", "bar", "line", "area", "funnel", "stackedBar", "stackedColumn", "bar100", "column100", "stackedArea",
                  "area100", "ribbon", "waterfall", "treemap"):
        case(f"type_{vtype}", vtype, xy)
    for vtype in ("pie", "donut"):
        case(f"type_{vtype}", vtype, [("Legend", "Region"), ("Y-axis", "Amount")])
    case("type_lineClusteredColumn", "lineClusteredColumn", combo)
    case("type_slicer", "slicer", [("Fields", "Region")], read=lambda c: c.slicerItems("v", ""))
    for how in ("sum", "count", "average"):
        case(f"card_{how}", "card", [("Fields", "Amount")], agg={("Fields", "Amount"): how})
        case(f"column_{how}", "column", xy, agg={("Y-axis", "Amount"): how})
    case("card_measure", "card", [("Fields", MEASURE)])
    case("column_measure", "column", [("X-axis", "Region"), ("Y-axis", MEASURE)])
    case("card_several", "card", [("Fields", "Amount"), ("Fields", "Qty")])
    case("multiRowCard", "multiRowCard", [("Fields", "Region"), ("Fields", "Amount"), ("Fields", "Qty")])
    case("table", "table", [("Fields", "Region"), ("Fields", "Product"), ("Fields", "Amount")])
    case("table_totals", "table", [("Fields", "Region"), ("Fields", "Amount"), ("Fields", "Qty")], props={"table_totals": True})
    matrix = [("Rows", "Region"), ("Columns", "Channel"), ("Values", "Amount")]
    subtotals = {"matrix_row_subtotals": True, "matrix_column_subtotals": True}
    case("matrix", "matrix", matrix)
    case("matrix_totals", "matrix", matrix, props=subtotals)
    for how in ("min", "max", "distinct count"):
        case(f"matrix_{how.split()[0]}", "matrix", matrix, agg={("Values", "Amount"): how}, props=subtotals)
    case("scatter_details", "scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product")])
    case("map", "map", [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Amount")])
    case("kpi", "kpi", [("Indicator", "Amount"), ("Trend axis", "Date")])
    case("gauge", "gauge", [("Value", "Amount")])
    case("two_values_column", "column", xy + [("Y-axis", "Qty")])
    case("two_values_line", "line", xy + [("Y-axis", "Qty")])
    for vtype in ("column", "stackedColumn", "bar100", "area"):
        case(f"legend_{vtype}", vtype, xy + [("Legend", "Channel")])
    for vtype in ("column", "line"):
        case(f"multiples_{vtype}", vtype, xy + [("Small multiples", "Channel")], read=lambda c: c.visualPanels("v"))
    case("multiples_number_column", "column", [("X-axis", "Region"), ("Y-axis", "Amount"), ("Small multiples", "Lat")],
         read=lambda c: c.visualPanels("v"))
    case("breakdown_waterfall", "waterfall", xy + [("Breakdown", "Channel")])
    case("legend_treemap", "treemap", xy + [("Legend", "Channel")])
    case("details_pie", "pie", [("Legend", "Region"), ("Details", "Channel"), ("Y-axis", "Amount")])
    dates = [("X-axis", "Date"), ("Y-axis", "Amount")]
    case("date_two_years", "column", dates)
    case("date_one_year", "column", dates, then=page_rule("Date", "greater_than_or_equal", "2024-01-01"))
    case("date_line", "line", dates)
    case("drill_up", "column", dates, then=drill("drillUp"))
    case("drill_up_twice", "column", dates, then=drill("drillUp", "drillUp"))
    case("drill_next", "column", dates, then=drill("drillToNextLevel"))
    case("drill_expand", "column", dates, then=drill("drillExpandAll"))
    case("drill_click_2024", "column", dates, then=drill(click="2024"))
    case("popup_column", "column", xy, read=lambda c: c.defaultTooltipContent("v", "East"))
    case("popup_line", "line", xy, read=lambda c: c.defaultTooltipContent("v", "East"))
    case("popup_pie", "pie", [("Legend", "Region"), ("Y-axis", "Amount")], read=lambda c: c.defaultTooltipContent("v", "East"))

    def tooltip_page(c):
        c.add_page()
        add(c, "card", [("Fields", "Amount")], title="tip card")
        c.setPageTooltip(True)
        name = c._active_page()["name"]
        c.setActivePage(0)
        c.selectVisual("v")
        c.set_visual_property("tooltip_type", "Report page")
        c.set_visual_property("tooltip_page", name)

    case("popup_report_page", "column", xy, then=tooltip_page, read=lambda c: c.tooltipPageContent("v", "East"))
    for cid, rule in (("filter_text_is", page_rule("Region", "equals", "East")),
                      ("filter_text_is_not", page_rule("Region", "not_equals", "East")),
                      ("filter_text_contains", page_rule("Region", "contains", "th")),
                      ("filter_whole_number", page_rule("Qty", "equals", "3")),
                      ("filter_decimal_over", page_rule("Amount", "greater_than", "500")),
                      ("filter_date_range", page_rule("Date", "greater_than_or_equal", "2023-07-01", "less_than", "2024-07-01")),
                      ("filter_blank_number", page_rule("Qty", "is_blank")),
                      ("filter_blank_text", page_rule("Region", "is_blank")),
                      ("filter_or", page_rule("Region", "equals", "East", "equals", "West", "or"))):
        case(cid, "column", [("X-axis", "Product"), ("Y-axis", "Amount")], then=rule)
    case("filter_top_n", "column", [("X-axis", "Product"), ("Y-axis", "Amount")],
         then=lambda c: c.addVisualTopNFilter("v", c._active_model_table_id(), "Product", "top", 3, "Amount"))

    def own_slicer(c):
        add(c, "slicer", [("Fields", "Region")], title="s")
        c.toggle_cross_filter("s", "East")

    case("slicer_own_field", "column", xy, then=own_slicer)

    def clicked(c):
        add(c, "column", xy, title="bars")
        c.toggle_cross_filter("bars", "East")

    case("click_bar_card", "card", [("Fields", "Amount")], then=clicked)
    case("click_bar_chart", "column", [("X-axis", "Product"), ("Y-axis", "Amount")], then=clicked)

    # UX12.4: what the sweep never asked before
    def boundaries(c):
        visual = c._active_page()["visuals"][-1]
        visual["shape_map_file"], visual["shape_map_key"] = boundary_file(), "name"
        c._report_filter_context_cache.clear()
        c._refresh_report()

    for vtype in ("filledMap", "shapeMap"):
        case(f"{vtype}_sum", vtype, [("Location", "City"), ("Values", "Amount")], then=boundaries)
    regions = [("Location", "City"), ("Values", "Amount")]
    case("filledMap_average_legend", "filledMap", regions + [("Legend", "Channel")], agg={("Values", "Amount"): "average"},
         then=boundaries)
    case("shapeMap_measure", "shapeMap", [("Location", "City"), ("Values", MEASURE)], then=boundaries)
    case("filledMap_count_text", "filledMap", [("Location", "City"), ("Values", "Product")], then=boundaries)
    case("card_distinct_measure", "card", [("Fields", "__dax_measure__:Quantities")])
    scatter = [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product")]
    where = [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long")]
    case("map_size_text_count", "map", where + [("Size", "Product")], agg={("Size", "Product"): "count"})
    case("map_size_measure", "map", where + [("Size", MEASURE)])
    case("scatter_size_text_count", "scatter", scatter + [("Size", "Region")], agg={("Size", "Region"): "count"})
    case("scatter_size_measure", "scatter", scatter + [("Size", MEASURE)])
    case("table_number_group", "table", [("Fields", "Qty"), ("Fields", MEASURE)])
    case("matrix_number_rows", "matrix", [("Rows", "Qty"), ("Values", "Amount")])
    case("scatter_number_details", "scatter", [("X-axis", "Price"), ("Y-axis", "Amount"), ("Details", "Qty")])

    def tooltip_dates(c):
        tooltip_page(c)

    case("popup_report_page_date", "column", [("X-axis", "Date"), ("Y-axis", "Amount")], then=tooltip_dates,
         read=lambda c: c.tooltipPageContent("v", "2024"))

    def between(c):
        from PySide6.QtWidgets import QApplication

        add(c, "slicer", [("Fields", "Qty")], title="s", props={"slicerStyle": "Between"})
        settle(QApplication.instance(), c, lambda c: c.slicerItems("s", ""))  # as a user: the range is set on a filled slicer
        c.set_slicer_range("s", "3", "6")

    case("slicer_between_number", "column", xy, then=between)
    # UX15.2: one case for each large-table refusal lifted in that task
    def top(column):
        return lambda c: c.addVisualTopNFilter("v", c._active_model_table_id(), column, "top", 3, "Amount")

    case("top_n_date_time", "column", xy, then=top("When"))  # OI-262
    case("top_n_time", "column", xy, then=top("Clock"))  # OI-262
    case("top_n_many_values", "column", xy, then=top("Id"))  # OI-266: 5,000 different values
    case("filter_date_time_many_cells", "column", xy, then=page_rule("When", "greater_than_or_equal", WHEN_CUT))  # OI-202: 2,500 kept cells
    case("flag_axis", "column", [("X-axis", "Flag"), ("Y-axis", "Amount")])  # OI-264
    case("number_axis", "column", [("X-axis", "Qty"), ("Y-axis", "Amount")])  # OI-265
    case("scatter_text_size_many", "scatter", scatter + [("Size", "Id")])  # OI-180: 5,000 different Size texts
    case("filter_relative_date", "column", xy,
         then=lambda c: c.addPageRelativeDateFilter(c._active_model_table_id(), "Date", "last", 3, "years", True))

    def click_on(vtype, wells, label):
        def run(c):
            add(c, vtype, wells, title="source")
            c.toggle_cross_filter("source", label)

        return run

    for cid, vtype, wells, label in (
            ("click_matrix_row", "matrix", [("Rows", "Region"), ("Values", "Amount")], "East"),
            ("click_map_bubble", "map", where + [("Size", "Amount")], "Ashport"),
            ("click_year_bar", "column", [("X-axis", "Date"), ("Y-axis", "Amount")], "2024"),
            ("click_day_under_region", "column", [("X-axis", "Date"), ("X-axis", "Region"), ("Y-axis", "Amount")], "2024-03-05")):
        case(cid, "card", [("Fields", "Amount")], then=click_on(vtype, wells, label))

    def convert_wait(c):  # OI-221: 5,000 different fractional-second cells
        from PySide6.QtWidgets import QApplication

        c.setColumnType("Wait", "duration")
        deadline = time.monotonic() + 120
        while getattr(c, "_large_import_job", None) is not None and time.monotonic() < deadline:
            QApplication.instance().processEvents()
            time.sleep(0.01)

    def wait_cells(c):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        QApplication.instance().processEvents()
        if not c._store_tables_loaded():  # in memory the model holds days: the cells are read as the convert made them
            from analytics_studio.power_query_values import duration_cell_text

            found = c._query_candidates[c._active_source_id].rows[:20]
            return [duration_cell_text(r["Wait"]) if isinstance(r.get("Wait"), timedelta) else None for r in found]
        model = c.dataModel
        names = [str(model.headerData(i, Qt.Orientation.Horizontal)).split("\n")[0] for i in range(model.columnCount())]
        if "Wait" not in names:
            return []
        return [model.data(model.index(row, names.index("Wait"))) for row in range(20)]

    case("convert_duration_fractions", "table", [("Fields", "Region"), ("Fields", "Amount")], then=convert_wait, read=wait_cells)
    return out


# ------------------------------------------------------------------ plain Python for twelve cases
def references(data: list[list[str]]) -> dict[str, tuple[Callable[[Any], Any], Any]]:
    """case id -> (the numbers read from the in-memory answer, the same numbers in plain Python)."""
    col = {name: i for i, name in enumerate(HEADERS)}

    def grouped(key: str, how: str = "sum", keep: Callable = lambda r: True) -> dict[str, float]:
        parts: dict[str, list[float]] = {}
        for r in data:
            if keep(r):
                parts.setdefault(r[col[key]], []).append(float(r[col["Amount"]]))
        if how == "count":
            return {k: float(len(v)) for k, v in parts.items()}
        return {k: math.fsum(v) / (len(v) if how == "average" else 1) for k, v in parts.items()}

    amounts = [float(r[col["Amount"]]) for r in data]

    def bars(result) -> dict[str, float]:
        return {str(item["label"]): float(item["value"]) for item in result}

    def card(result) -> float:
        return float(str(result["value"]).replace(",", ""))

    def pieces(result) -> dict[tuple[str, str], float]:
        return {(str(i["label"]), str(s["label"])): float(s["value"]) for i in result for s in i.get("segments", [])}

    legend: dict[tuple[str, str], float] = {}
    for r in data:
        key = (r[col["Region"]], r[col["Channel"]])
        legend[key] = legend.get(key, 0.0) + float(r[col["Amount"]])
    years: dict[str, float] = {}
    for r in data:
        years[r[col["Date"]][:4]] = years.get(r[col["Date"]][:4], 0.0) + float(r[col["Amount"]])
    def top3_regions(column: str) -> dict[str, float]:  # the Top 3 labels of `column` by Amount (ties by name), summed by Region
        totals: dict[str, float] = {}
        for r in data:
            totals[r[col[column]]] = totals.get(r[col[column]], 0.0) + float(r[col["Amount"]])
        chosen = set(sorted(totals, key=lambda name: (-totals[name], name.casefold(), name))[:3])
        return grouped("Region", keep=lambda r: r[col[column]] in chosen)

    def by_flag() -> dict[str, float]:
        out: dict[str, float] = {}
        spelling: dict[str, str] = {}  # a yes/no group shows its first cell's own text
        for r in data:
            name = spelling.setdefault(r[col["Flag"]].lower(), r[col["Flag"]])
            out[name] = out.get(name, 0.0) + float(r[col["Amount"]])
        return out

    return {
        "top_n_date_time": (bars, top3_regions("When")),
        "top_n_time": (bars, top3_regions("Clock")),
        "top_n_many_values": (bars, top3_regions("Id")),
        "filter_date_time_many_cells": (bars, grouped("Region", keep=lambda r: r[col["When"]] >= WHEN_CUT)),
        "flag_axis": (bars, by_flag()),
        "number_axis": (bars, {key or "(Blank)": value for key, value in grouped("Qty").items()}),  # OI-423
        "type_column": (bars, grouped("Region")),
        "column_count": (bars, grouped("Region", "count")),
        "column_average": (bars, grouped("Region", "average")),
        "legend_stackedColumn": (pieces, legend),
        "card_sum": (card, math.fsum(amounts)),
        "card_count": (card, float(len(amounts))),
        "card_average": (card, math.fsum(amounts) / len(amounts)),
        "filter_text_is": (bars, grouped("Product", keep=lambda r: r[col["Region"]] == "East")),
        "filter_text_contains": (bars, grouped("Product", keep=lambda r: "th" in r[col["Region"]])),
        "filter_decimal_over": (bars, grouped("Product", keep=lambda r: float(r[col["Amount"]]) > 500)),
        "filter_blank_number": (bars, grouped("Product", keep=lambda r: r[col["Qty"]] == "")),
        "date_two_years": (bars, years),
    }


def close(a: Any, b: Any) -> bool:
    """A shown number against plain Python: a card shows two decimals."""
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(close(a[k], b[k]) for k in a)
    return abs(a - b) <= 0.005 + 1e-9 * abs(b)


# ------------------------------------------------------------------ run
_DRILL_KEYS = ("drillMode", "drillLevel", "drillPath", "drillExpanded")


def action_state(c) -> dict[str, bool]:
    """Which parts of the report state a case's action left behind (ids differ between the two controllers: presence only)."""
    page = c._active_page()
    return {
        "report filter": bool(c._project["report"].get("filters")),
        "page filter": bool(page.get("filters")),
        "visual filter": bool(page.get("visual_filters")),
        "selection": bool(c._cross_filters),
        "drill": any(v.get(key) for v in page.get("visuals", []) for key in _DRILL_KEYS),
    }


def without_action(app, c, read: Callable[[Any], Any]) -> Any:
    """The same visual with the action's state taken away again."""
    page = c._active_page()
    c._project["report"]["filters"] = []
    page["filters"], page["visual_filters"] = [], []
    for visual in page.get("visuals", []):
        for key in _DRILL_KEYS:
            visual.pop(key, None)
    c._cross_filters.clear()
    c._cross_filter_sources.clear()
    c._refresh_report()
    return settle(app, c, read)


def run_case(app, memory, store, setup: Callable, read: Callable, title: str) -> tuple[str, str, Any]:
    """(verdict, detail, the in-memory answer)."""
    reset(memory)
    setup(memory)
    want = settle(app, memory, read)
    reset(store)
    setup(store)
    got = settle(app, store, read)
    said = store.statusMessage
    if is_empty(want):  # the case itself shows nothing on a small table: never count it as a match or a refusal
        return "DIFFERS", f"the in-memory path shows nothing for this case (store {str(got)[:120]})", want
    if is_empty(got):
        words = sentence(store, title, got, said)
        return ("REFUSED", words, want) if words else ("DIFFERS", f"silent: empty with no sentence (memory {str(want)[:120]})", want)
    difference = first_difference(want, got)
    if not difference:
        return "SAME", "", want
    # The store refused the action itself (filter, Top N, drill, slicer click): memory saved its state, the store saved none,
    # said why, and draws exactly what the visual shows without the action. Anything else stays DIFFERS.
    state = action_state(memory)
    words = sentence(store, title, got, said)
    if words and any(state.values()) and not any(action_state(store).values()) \
            and not first_difference(without_action(app, memory, read), got):
        return "REFUSED", f"action not applied: {words}", want
    return "DIFFERS", difference[:300], want


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="folder of report.json (never inside the repository)")
    parser.add_argument("--only", help="comma separated case ids")
    ns = parser.parse_args(argv)
    out = Path(ns.out).resolve()
    if out.is_relative_to(ROOT):
        print("the run folder may not be inside the repository", file=sys.stderr)
        return 2
    selected = cases()
    if ns.only:
        wanted = [part.strip() for part in ns.only.split(",") if part.strip()]
        unknown = [w for w in wanted if w not in {c[0] for c in selected}]
        if unknown:
            print(f"unknown case id {unknown}", file=sys.stderr)
            return 2
        selected = [c for c in selected if c[0] in wanted]
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    out.mkdir(parents=True, exist_ok=True)
    data = rows()
    plain = references(data)
    report: list[dict[str, str]] = []
    with tempfile.TemporaryDirectory(prefix="store_sweep_") as work:
        app, memory, store = build_controllers(Path(work), data)
        try:
            for cid, setup, read, title in selected:
                wrong = ""
                try:
                    verdict, detail, want = run_case(app, memory, store, setup, read, title)
                    if cid in plain:
                        pick, truth = plain[cid]
                        shown = pick(want)
                        if not close(shown, truth):
                            wrong = f"memory {str(shown)[:150]}, plain Python {str(truth)[:150]}"
                except Exception as exc:  # the sweep measures: one broken case never ends it
                    verdict, detail = "CRASH", f"{type(exc).__name__}: {exc} | {traceback.format_exc().splitlines()[-3].strip()}"
                report.append({"id": cid, "verdict": verdict, "detail": detail})
                print(f"{cid}: {verdict} {detail}".rstrip(), flush=True)
                if wrong:
                    report.append({"id": f"{cid}:reference", "verdict": "REFERENCE-WRONG", "detail": wrong})
                    print(f"{cid}: REFERENCE-WRONG {wrong}", flush=True)
        finally:
            store._close_project_store()
    counts = {v: sum(1 for r in report if r["verdict"] == v) for v in ("SAME", "REFUSED", "DIFFERS", "CRASH", "REFERENCE-WRONG")}
    line = (f"STORE SWEEP: SAME {counts['SAME']}, REFUSED {counts['REFUSED']}, DIFFERS {counts['DIFFERS']}, "
            f"CRASH {counts['CRASH']} of {len(selected)}, out {out}")
    (out / "report.json").write_text(json.dumps({"counts": counts, "cases": len(selected), "rows": report}, indent=2), encoding="utf-8")
    print(f"REFERENCE-WRONG rows: {counts['REFERENCE-WRONG']}")
    print(line)
    newly = [r["id"] for r in report if r["verdict"] == "REFUSED" and r["id"] not in EXPECTED_REFUSED]
    if newly:
        print(f"NEWLY REFUSED (not in EXPECTED_REFUSED): {', '.join(newly)}")
    return 1 if counts["CRASH"] or newly else 0


if __name__ == "__main__":
    raise SystemExit(main())
