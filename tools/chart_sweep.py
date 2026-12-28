"""UX5.2 chart sweep: every chart type x synthetic data shape through the field wells, one report row per case x check.

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/chart_sweep.py [--data DIR] [--out DIR] [--only id,id] [--no-ui]
                                                                      [--types a,b] [--shapes S01,S02] [--palettes dark,light]
                                                                      [--shard i/n]

Two engines, both the real app code (offscreen), like tools/transfer_sweep.py:
  * in-process: a real StudioController plus the real Main.qml window (the same way tools/ui_charts.py drives it). The wells are bound
    through controller.add_field_to_well (the call the drop handlers make); the series, categories, totals and tick texts the card gets are read
    back, and the card is grabbed for the pixel checks (ink fraction, empty state).
  * UI pass: one app session per data file and palette through tools/studio_drive.py (Get data CSV -> Load -> click the gallery tile -> drag every
    field from the Fields pane into its well -> wait idle -> snapshot + shot).
Expected values are computed here in plain Python on the synthetic rows, never by asking the app. Power BI behaviour in the report is
"from docs, not measured" (the Power BI answer check on the VM is parked). Synthetic data only, written into --data (never into the repo).
Status per row: PASS, GAP (the app differs from the Power BI behaviour written in the row), CRASH (an exception, a QML TypeError or an error
log line), N/A (the check does not apply to the type or shape), MISSING (Power BI has the well or visual, the app has not).
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

DEFAULT_DATA = Path("/Users/armaan/pbi_scratch/ux5_data/charts")
DEFAULT_OUT = Path("/Users/armaan/pbi_scratch/ux5_shots/ux5_2_sweep")
DOCS = "from docs, not measured"
INK_MIN = 0.02  # the same floor as tools/journeys/j06_chart_types_legend.py; never loosened
INK_TEXT_MIN = 0.003  # tools/ui_charts.py empty_plot floor, used for the visuals that are mostly text (card, KPI, gauge, slicer, maps)
PNG_DIR: Path | None = None  # set by main: where a failing case keeps its card picture (outside the repo)
THIN_TYPES = {"line"}  # a line is a thin stroke (tools/ui_charts.py uses a smaller floor for it too)
TEXT_TYPES = {"card", "multiRowCard", "kpi", "gauge", "slicer", "map", "filledMap", "shapeMap"}
# UX12.1 (OI-166): these draw no canvas marks, so their checks stay on ink. Every other type also needs lastMarkCount > 0.
# The maps are here too: without coordinates or a boundary file they show a message and paint no mark.
NO_CANVAS_TYPES = {"card", "multiRowCard", "slicer", "table", "matrix", "map", "filledMap", "shapeMap"}


def marks_of(card) -> int:
    """The data marks ChartCard painted last (its own canvas and any Small multiples panels)."""
    import ui_charts

    return sum(int(item.property("lastMarkCount") or 0) for item in [card, *ui_charts._items(card)])


def drew_marks(card, type_id: str) -> bool:
    return type_id in NO_CANVAS_TYPES or marks_of(card) > 0


def ink_floor(type_id: str) -> float:
    if type_id in THIN_TYPES:
        return INK_TEXT_MIN
    return (0.001 if type_id == "slicer" else INK_TEXT_MIN) if type_id in TEXT_TYPES else INK_MIN
TITLE_BAND = 40
LEGEND_BAND = 40
CARD_SIZE = (640, 400)
SMALL_SIZE = (320, 220)
LARGE_SIZE = (900, 560)

# ------------------------------------------------------------------ types, wells, data shapes

CAT_TYPES = ["bar", "column", "stackedBar", "stackedColumn", "bar100", "column100", "line", "area", "stackedArea", "area100",
             "ribbon", "waterfall", "funnel", "treemap"]
PIE_TYPES = ["pie", "donut"]
# UX8.4 (OI-088): the one open question behind every UNCHECKED "order" row
ORDER_QUESTION = "which default order does Power BI give the marks of this chart type on a text axis (axis order, or sorted by the value descending)?"
# UX8.4 (CG-015): the share below which the app draws no percent label on a pie / donut slice (the app's own threshold, not a Power BI rule)
PIE_LABEL_MIN_SHARE = 0.06
PIE_LABEL_QUESTION = "which slices does Power BI label with its default Data labels (a minimum share, the label text: percent, value or both)?"
# UX13.1 (OI-087): the open question behind the map S13 rows
MAP_LEGEND_QUESTION = "how many marks does a Power BI map draw per location when a Legend field splits them (one pie bubble per location, or one bubble per location and legend value)?"
COMBO_TYPES = ["lineStackedColumn", "lineClusteredColumn"]
MAP_TYPES = ["map", "filledMap", "shapeMap"]
ALL_TYPES = CAT_TYPES + PIE_TYPES + COMBO_TYPES + ["scatter", "card", "kpi", "gauge"] + MAP_TYPES + ["slicer", "table", "matrix"]
S11_TYPES = ["column", "bar", "line", "pie", "donut", "treemap", "funnel", "table", "matrix", "slicer"]
PERCENT_TYPES = {"column100", "bar100", "area100"}
SORTED_TYPES = {"bar", "column", "stackedBar", "stackedColumn", "bar100", "column100", "line", "area", "stackedArea", "area100",
                "funnel", "treemap", "pie", "donut"}  # a date axis is checked ascending on every one of these
# Power BI sorts a TEXT axis by the first value field, descending, on these (from docs, not measured; ms learn "Change how a chart is sorted");
# line and area charts keep the axis order (a planner decision, (guess): the docs do not say) so they are not checked on a text axis
TEXT_SORT_TYPES = {"bar", "column", "stackedBar", "stackedColumn", "bar100", "column100", "funnel", "treemap", "pie", "donut"}
# value fields per type (from docs, not measured): one series per field on clustered, line and area charts; one stack part per field on
# stacked ones; a single value well on the rest (ribbon, waterfall, funnel, treemap: (guess), the extra fields would be refused or ignored)
SERIES_PER_FIELD_TYPES = {"bar", "column", "line", "area"}
STACK_PER_FIELD_TYPES = {"stackedBar", "stackedColumn", "bar100", "column100", "stackedArea", "area100"}
VALUE_AXIS_TYPES = {"column", "stackedColumn", "column100", "bar", "stackedBar", "bar100", "waterfall", "line", "area", "stackedArea", "area100", "ribbon",
                    "lineClusteredColumn", "lineStackedColumn"}  # Power BI draws a value axis on every one of these by default (from docs, not measured)
AXIS_TYPES = set(CAT_TYPES) - {"funnel", "treemap"} | set(COMBO_TYPES) | {"scatter"}
CLICK_TYPES = set(CAT_TYPES) | set(PIE_TYPES) | set(COMBO_TYPES) | {"scatter", "slicer", "map", "filledMap", "shapeMap"}  # OI-086
# the type, then the legend-like role, has a Power BI well (from docs, not measured); the app lacks it when the type has no such well
PBI_LEGEND_WELL = {"treemap": "Legend (Group)", "waterfall": "Breakdown"}
# UX9.4 B2: the well a type's legend-like field goes into in the app (S13 binds it; the sweep used "Legend" for every type before)
LEGEND_WELL_OF = {"waterfall": "Breakdown"}
LEGEND_WELLS = ("Legend", "Column legend", "Breakdown")

REGIONS = ["North", "South", "East", "West"]
CHANNELS = ["Online", "Store", "Partner"]
COUNTRY_OF = {"North": ("Germany", 51.2, 10.4), "South": ("Spain", 40.4, -3.7), "East": ("Italy", 41.9, 12.6), "West": ("France", 46.2, 2.2)}
COLUMNS = ["Region", "Product", "Channel", "OrderDate", "Country", "Latitude", "Longitude", "Sales", "Cost", "Units"]

SHAPES = {
    "S01": "text category + one number", "S02": "two or more numbers", "S03": "date axis over 2 years", "S04": "negative and zero values",
    "S05": "blank category and blank value rows", "S06": "one row", "S07": "600 distinct categories", "S08": "labels of 60+ characters",
    "S09": "a DAX measure instead of a column", "S10": "with a slicer and a visual-level filter", "S11": "after a cleaning step (Trim, Replace Values)",
    "S12": "type switch from a clustered column", "S13": "with a Legend field (Channel, 3 values)",
}
FILE_OF = {"S01": "base", "S02": "base", "S03": "dates", "S04": "negatives", "S05": "blanks", "S06": "one_row", "S07": "many", "S08": "long",
           "S09": "base", "S10": "base", "S12": "base", "S13": "base", "S11": "messy", "S14": "base", "S15": "base", "S16": "base", "S17": "dates", "S18": "base", "S19": "base", "S20": "base", "S21": "base"}
# UX6.2 S14: a Small multiples field (Region) on every type that has the well; one row per type, not part of the 13-shape grid (SHAPES), no UI pass
SM_SHAPE = "S14"
SS_SHAPE = "S16"  # UX6.5: one row per slicer style (tile, dropdown, single select, select all, search, between number, between date); in-process only
DR_SHAPE = "S17"  # UX6.6: drill down / up on a date axis (2 years) and on two X-axis fields; in-process only
AL_SHAPE = "S18"  # UX6.7: Analytics pane lines (constant, average, min, max, median, percentile, trend); in-process only
UX74_SHAPE = "S19"  # UX7.4: trend line on column / bar, combo secondary axis, waterfall Breakdown, treemap Legend, drill on pie / treemap; in-process only
UX77_SHAPE = "S21"  # UX7.7: drill through from a data point to a detail page (values, Keep all filters on / off, Back); in-process only
UX76_SHAPE = "S20"  # UX7.6: Multi-row card and a card with several fields (one callout tile per field); in-process only
PB_SHAPE = "S15"  # UX6.2 Part B rows: stacked combo axis, pie legend with two fields (NEW-9), scatter round ticks (NEW-11)
SM_TYPES = ["column", "bar", "line", "stackedColumn", "stackedBar", "column100", "bar100", "area", "stackedArea", "area100",
            "lineClusteredColumn", "lineStackedColumn", "ribbon", "scatter"]
TABLE = "Orders"  # every file is Orders.csv in its own folder, so the table is Orders and DAX reads Orders[Sales]
MEASURE = "Total Sales"


def _row(i: int, region: str | None = None, product: str | None = None, date: datetime.date | None = None, sales: Any = None) -> dict[str, Any]:
    region = REGIONS[i % 4] if region is None else region
    country, lat, lon = COUNTRY_OF.get(region, ("", "", ""))
    return {
        "Region": region, "Product": product if product is not None else f"P{i % 6 + 1}", "Channel": CHANNELS[i % 3],
        "OrderDate": (date or datetime.date(2024, 1, 15) + datetime.timedelta(days=30 * i)).isoformat(),
        "Country": country, "Latitude": lat, "Longitude": lon,
        "Sales": 50 + (i * 37) % 211 if sales is None else sales, "Cost": 20 + (i * 19) % 97, "Units": 1 + (i * 7) % 23,
    }


def file_rows(file_id: str) -> list[dict[str, Any]]:
    if file_id == "base":
        return [_row(i) for i in range(24)]
    if file_id == "dates":  # S03: 2 years, 3 rows a month
        return [_row(i, date=datetime.date(2024 + (i // 3) // 12, (i // 3) % 12 + 1, 5 + (i % 3) * 7)) for i in range(72)]
    if file_id == "negatives":  # S04: negatives and zeros in Sales (the totals of North and East stay positive, South goes negative)
        rows = [_row(i) for i in range(24)]
        for i, row in enumerate(rows):
            row["Sales"] = [120, -90, 0, 75][i % 4] + (i // 4) * 5
        rows[1]["Sales"] = -250
        return rows
    if file_id == "blanks":  # S05: two blank Region rows, two blank Sales rows
        rows = [_row(i) for i in range(24)]
        rows[3]["Region"] = ""
        rows[9]["Region"] = ""
        rows[5]["Sales"] = ""
        rows[14]["Sales"] = ""
        for i in (3, 9):
            rows[i].update(Country="", Latitude="", Longitude="")
        return rows
    if file_id == "one_row":
        return [_row(0)]
    if file_id == "many":  # S07: 600 distinct Product codes
        return [_row(i, product=f"PRD-{i:04d}", sales=10 + (i * 53) % 997 + i / 1000) for i in range(600)]
    if file_id == "long":  # S08: Region names of 60+ characters
        longs = {"North": "North region of the synthetic company, northern trading area and its warehouses",
                 "South": "South region of the synthetic company, southern trading area and its warehouses",
                 "East": "East region of the synthetic company, eastern trading area and its warehouses",
                 "West": "West region of the synthetic company, western trading area and its warehouses"}
        rows = [_row(i) for i in range(24)]
        for row in rows:
            row["Region"] = longs[row["Region"]]
            row["Country"] = ""
        return rows
    if file_id == "messy":  # S11: padded and misspelled Region values; Trim then Replace Values "Nrth" -> "North" cleans them
        variants = ["North", "  North", "South ", "East", "Nrth", " West", "West", "South"]
        return [_row(i, region=variants[i % 8]) for i in range(24)]
    raise KeyError(file_id)


def write_files(data: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for file_id in sorted(set(FILE_OF.values())):
        folder = data / file_id
        folder.mkdir(parents=True, exist_ok=True)
        path = files[file_id] = folder / f"{TABLE}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(file_rows(file_id))
    return files


class Case:
    """One type x shape: the wells to fill, in order, and the expectation computed from the rows."""

    def __init__(self, type_id: str, shape: str, binds: list[tuple[str, str]], variant: str = "", **expect: Any) -> None:
        self.type_id, self.shape, self.binds, self.variant, self.expect = type_id, shape, binds, variant, expect
        self.id = f"{type_id}_{shape}" + (f"_{variant}" if variant else "")

    @property
    def file_id(self) -> str:
        return self.expect.get("file") or FILE_OF[self.shape]


def _cat_for(shape: str) -> str:
    return {"S03": "OrderDate", "S07": "Product"}.get(shape, "Region")


def build_cases() -> list[Case]:
    cases: list[Case] = []
    plain = ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S09", "S10", "S11", "S13"]

    def values(shape: str) -> list[str]:
        return {"S02": ["Sales", "Cost", "Units"], "S09": [MEASURE]}.get(shape, ["Sales"])

    def applies(t: str, shape: str) -> bool:
        return shape != "S11" or t in S11_TYPES

    for t in CAT_TYPES:
        for shape in [p for p in plain if applies(t, p)]:
            binds = [("X-axis", _cat_for(shape))] + [("Y-axis", v) for v in values(shape)]
            if shape == "S13":
                binds.append((LEGEND_WELL_OF.get(t, "Legend"), "Channel"))  # UX9.4 B2: the type's own well (a waterfall's is Breakdown)
            cases.append(Case(t, shape, binds, cat=_cat_for(shape), vals=values(shape), legend="Channel" if shape == "S13" else None))
    for t in PIE_TYPES:
        for shape in [p for p in plain if applies(t, p)]:
            if shape == "S02":
                continue  # a pie takes one value; Power BI refuses more
            binds = [("Legend", _cat_for(shape)), ("Y-axis", values(shape)[0])]
            if shape == "S13":
                binds.append(("Details", "Channel"))
            cases.append(Case(t, shape, binds, cat=_cat_for(shape), vals=values(shape)[:1], legend=None))
    for t in COMBO_TYPES:
        for shape in [p for p in plain if applies(t, p)]:
            col = values(shape)[0]
            line = "Cost" if shape != "S02" else "Cost"
            binds = [("X-axis", _cat_for(shape)), ("Column Y-axis", col), ("Line Y-axis", line)]
            if shape == "S13":
                binds.append(("Column legend", "Channel"))
            cases.append(Case(t, shape, binds, cat=_cat_for(shape), vals=[col], line=line, legend="Channel" if shape == "S13" else None))
    for shape in ["S02", "S04", "S05", "S06", "S07", "S13"]:
        binds = [("X-axis", "Sales"), ("Y-axis", "Cost")]
        if shape == "S02":
            binds.append(("Size", "Units"))
        if shape == "S07":
            binds.append(("Details", "Product"))
        if shape == "S13":
            binds.append(("Legend", "Channel"))
        cases.append(Case("scatter", shape, binds, details="Product" if shape == "S07" else None, legend="Channel" if shape == "S13" else None))
    for shape in ["S01", "S04", "S05", "S06", "S09", "S10"]:
        cases.append(Case("card", shape, [("Fields", MEASURE if shape == "S09" else "Sales")], vals=[MEASURE if shape == "S09" else "Sales"]))
    for shape in ["S03", "S06", "S09"]:
        cases.append(Case("kpi", shape, [("Indicator", MEASURE if shape == "S09" else "Sales"), ("Trend axis", "OrderDate")],
                          vals=[MEASURE if shape == "S09" else "Sales"]))
    cases.append(Case("kpi", "S03", [("Indicator", "Sales"), ("Trend axis", "OrderDate"), ("Target goals", "Cost")], variant="target",
                      vals=["Sales"], target="Cost"))
    for shape in ["S01", "S04", "S06", "S09"]:
        cases.append(Case("gauge", shape, [("Value", MEASURE if shape == "S09" else "Sales"), ("Target", "Cost")],
                          vals=[MEASURE if shape == "S09" else "Sales"], target="Cost"))
    for shape in ["S01", "S05", "S06", "S13"]:
        # UX13.1 (OI-087): S13 gives the three map types their Legend well (Channel, 3 values); the app has it (controller well lists)
        legend = [("Legend", "Channel")] if shape == "S13" else []
        legend_of = "Channel" if shape == "S13" else None
        cases.append(Case("map", shape, [("Location", "Country"), ("Size", "Sales")] + legend, variant="location", geo="location", legend=legend_of))
        cases.append(Case("map", shape, [("Location", "Country"), ("Latitude", "Latitude"), ("Longitude", "Longitude"), ("Size", "Sales")] + legend,
                          variant="latlong", geo="latlong", legend=legend_of))
        cases.append(Case("filledMap", shape, [("Location", "Country"), ("Values", "Sales")] + legend, geo="location", legend=legend_of))
        cases.append(Case("shapeMap", shape, [("Location", "Country"), ("Values", "Sales")] + legend, geo="location", legend=legend_of))
    for shape in ["S01", "S03", "S05", "S07", "S08", "S11"]:
        cases.append(Case("slicer", shape, [("Fields", _cat_for(shape))], cat=_cat_for(shape)))
    for shape in [p for p in plain if applies("table", p)]:
        fields = {"S02": ["Region", "Sales", "Cost", "Units"], "S03": ["OrderDate", "Sales"], "S07": ["Product", "Sales"],
                  "S09": ["Region", MEASURE], "S13": ["Region", "Channel", "Sales"]}.get(shape, ["Region", "Sales"])
        cases.append(Case("table", shape, [("Fields", f) for f in fields], fields=fields))
    for shape in [p for p in ["S01", "S02", "S03", "S05", "S06", "S07", "S08", "S09", "S11", "S13"] if applies("matrix", p)]:
        binds = [("Rows", _cat_for(shape))] + [("Values", v) for v in values(shape)]
        if shape in ("S13", "S11"):
            binds.append(("Columns", "Channel"))
        cases.append(Case("matrix", shape, binds, cat=_cat_for(shape), vals=values(shape), legend="Channel" if shape == "S13" else None))
    for t in SM_TYPES:  # S14 (UX6.2): the same chart split by Region
        if t == "scatter":
            binds = [("X-axis", "Sales"), ("Y-axis", "Cost"), ("Details", "Product")]
        elif t in COMBO_TYPES:
            binds = [("X-axis", "Product"), ("Column Y-axis", "Sales"), ("Line Y-axis", "Cost")]
        else:
            binds = [("X-axis", "Product"), ("Y-axis", "Sales")]
        cases.append(Case(t, SM_SHAPE, binds + [("Small multiples", "Region")], variant="", small="Region"))
    cases.append(Case("lineStackedColumn", PB_SHAPE, [("X-axis", "Region"), ("Column Y-axis", "Sales"), ("Line Y-axis", "Cost"), ("Column legend", "Channel")],
                      variant="stack_axis", file="negatives"))
    for t in PIE_TYPES:
        cases.append(Case(t, PB_SHAPE, [("Legend", "Region"), ("Y-axis", "Sales"), ("Legend", "Channel")], variant="legend_two"))
    cases.append(Case("scatter", PB_SHAPE, [("X-axis", "Sales"), ("Y-axis", "Cost"), ("Details", "Product")], variant="round_ticks"))
    for variant, field, extra in [("tile", "Region", {}), ("dropdown", "Region", {}), ("single", "Region", {}), ("selectall", "Region", {}),
                                  ("search", "Region", {}), ("between_number", "Units", {}), ("between_date", "OrderDate", {"file": "dates"})]:
        cases.append(Case("slicer", SS_SHAPE, [("Fields", field)], variant=variant, cat=field, **extra))
    for variant in ("next", "up", "expand", "mode_click", "mode_last_level", "walk_to_day"):  # S17 (UX6.6): drill on a Date axis
        cases.append(Case("column", DR_SHAPE, [("X-axis", "OrderDate"), ("Y-axis", "Sales")], variant=variant))
    cases.append(Case("bar", DR_SHAPE, [("X-axis", "OrderDate"), ("Y-axis", "Sales")], variant="bar_next"))
    cases.append(Case("column", DR_SHAPE, [("X-axis", "Region"), ("X-axis", "Product"), ("Y-axis", "Sales")], variant="two_fields", file="base"))
    for t in ("column", "bar", "line"):  # S18 (UX6.7): value lines on the plotted Region totals
        cases.append(Case(t, AL_SHAPE, [("X-axis", "Region"), ("Y-axis", "Sales")], variant="value_lines"))
    cases.append(Case("line", AL_SHAPE, [("X-axis", "Region"), ("Y-axis", "Sales")], variant="trend"))
    cases.append(Case("scatter", AL_SHAPE, [("X-axis", "Sales"), ("Y-axis", "Cost"), ("Details", "Product")], variant="trend"))
    cases.append(Case("column", AL_SHAPE, [("X-axis", "Region"), ("Y-axis", "Sales")], variant="follows_slicer"))
    cases.append(Case("column", AL_SHAPE, [("X-axis", "Region"), ("Y-axis", "Sales")], variant="format_and_label"))
    for t in ("pie", "treemap"):
        cases.append(Case(t, AL_SHAPE, [("Legend" if t == "pie" else "X-axis", "Region"), ("Y-axis", "Sales")], variant="no_lines"))
    for t in ("column", "bar"):  # S19 (UX7.4)
        cases.append(Case(t, UX74_SHAPE, [("X-axis", "Region"), ("Y-axis", "Sales")], variant="trend"))
    cases.append(Case("lineClusteredColumn", UX74_SHAPE, [("X-axis", "Region"), ("Column Y-axis", "Sales"), ("Line Y-axis", "Units")], variant="secondary"))
    cases.append(Case("waterfall", UX74_SHAPE, [("X-axis", "Region"), ("Y-axis", "Sales"), ("Breakdown", "Channel")], variant="breakdown"))
    cases.append(Case("treemap", UX74_SHAPE, [("X-axis", "Region"), ("Y-axis", "Sales"), ("Legend", "Channel")], variant="legend"))
    for t in ("pie", "donut"):
        cases.append(Case(t, UX74_SHAPE, [("Legend", "OrderDate"), ("Y-axis", "Sales")], variant="drill", file="dates"))
    cases.append(Case("treemap", UX74_SHAPE, [("X-axis", "OrderDate"), ("Y-axis", "Sales")], variant="drill", file="dates"))
    cases.append(Case("multiRowCard", UX76_SHAPE, [("Fields", "Region"), ("Fields", "Sales"), ("Fields", "Units")], variant="rows"))
    cases.append(Case("multiRowCard", UX76_SHAPE, [("Fields", "Sales"), ("Fields", "Units")], variant="numbers"))
    cases.append(Case("multiRowCard", UX76_SHAPE, [("Fields", "Region"), ("Fields", "Sales")], variant="follows_slicer"))
    cases.append(Case("multiRowCard", UX76_SHAPE, [("Fields", "Region"), ("Fields", "Sales"), ("Fields", "Units")], variant="switch_keeps_fields"))
    cases.append(Case("card", UX76_SHAPE, [("Fields", "Sales"), ("Fields", "Cost"), ("Fields", "Units")], variant="tiles"))
    cases.append(Case("card", UX76_SHAPE, [("Fields", "Sales"), ("Fields", "Units")], variant="follows_slicer"))
    for t in ("column", "bar", "pie", "donut"):  # S21 (UX7.7)
        cases.append(Case(t, UX77_SHAPE, [("Legend" if t in ("pie", "donut") else "X-axis", "Region"), ("Y-axis", "Sales")], variant="values"))
    cases.append(Case("column", UX77_SHAPE, [("X-axis", "Region"), ("Y-axis", "Sales")], variant="keep_on"))
    cases.append(Case("column", UX77_SHAPE, [("X-axis", "Region"), ("Y-axis", "Sales")], variant="keep_off"))
    cases.append(Case("table", UX77_SHAPE, [("Fields", "Region"), ("Fields", "Sales")], variant="values"))
    cases.append(Case("matrix", UX77_SHAPE, [("Rows", "Region"), ("Values", "Sales")], variant="values"))
    for t in ALL_TYPES:  # S12: type switch from a clustered column of S01
        cases.append(Case(t, "S12", [], variant="switch"))
    return cases


# ------------------------------------------------------------------ expected values (plain Python on the rows)

def num(value: Any) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def group_totals(rows: list[dict[str, Any]], cat: str, value: str, where=None) -> dict[str, float]:
    """label -> sum of value; a blank category is labelled (Blank); a date category groups by year (the date hierarchy's first level)."""
    out: dict[str, float] = defaultdict(float)
    for row in rows:
        if where and not where(row):
            continue
        label = str(row[cat]).strip() if cat != "Region" or not str(row[cat]).strip() else str(row[cat])
        if cat == "OrderDate":
            label = str(row[cat])[:4]
        if cat == "Region" and label != "":
            label = str(row[cat])
        if label == "":
            label = "(Blank)"
        number = num(row.get(value))
        out[label] += number if number is not None else 0.0
    return dict(out)


def measure_total(rows, where=None) -> float:
    return sum(num(r["Sales"]) or 0.0 for r in rows if not where or where(r))


def value_field(name: str) -> str:
    return "Sales" if name == MEASURE else name


def fmt_pairs(pairs: dict[str, float], limit: int = 6) -> str:
    items = list(pairs.items())
    text = ", ".join(f"{k or '(blank)'}={v:g}" for k, v in items[:limit])
    return text + (f", ... ({len(items)} labels)" if len(items) > limit else "")


# ------------------------------------------------------------------ report

class Report:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.case: Case | None = None
        self.engine = "in-process"
        self.palette = ""

    def add(self, check: str, status: str, app: Any, pbi: str = "") -> None:
        c = self.case
        self.rows.append({"case": c.id if c else "", "type": c.type_id if c else "", "shape": c.shape if c else "", "engine": self.engine,
                          "palette": self.palette, "check": check, "status": status, "app": str(app)[:420], "power_bi": pbi})

    def check(self, check: str, ok: bool, app: Any, pbi: str) -> None:
        self.add(check, "PASS" if ok else "GAP", app, f"{pbi} ({DOCS})")

    def na(self, check: str, why: str) -> None:
        self.add(check, "N/A", why)

    def unchecked(self, check: str, why: str, question: str) -> None:
        """UX8.4: the expected value is not measured (no Power BI answer, not a plain-Python fact): nothing is compared; the one open question is in the row."""
        self.add(check, "UNCHECKED", f"{why}. NEEDS-PBI-CHECK: {question}")

    def docs_check(self, check: str, ok: bool, app: Any, rule: str, question: str) -> None:
        """UX13.1 (OI-104, OI-115): one rule for a row whose expected value rests on docs or on the app's own constant, not on a measured
        Power BI answer. The app agreeing with that rule is UNCHECKED (never PASS, never counted as a Power BI match); the app breaking the
        rule it keeps itself is a GAP."""
        if ok:
            self.unchecked(check, f"{app}; the app follows the rule '{rule}', which is from docs or the app's own constant, not a measured Power BI answer", question)
        else:
            self.add(check, "GAP", app, f"{rule} (from docs, not measured; {DOCS}). NEEDS-PBI-CHECK: {question}")

    def missing(self, check: str, app: Any, pbi: str) -> None:
        self.add(check, "MISSING", app, f"{pbi} ({DOCS})")

    def crash(self, check: str, exc: BaseException | str) -> None:
        if isinstance(exc, BaseException):
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            text = f"{type(exc).__name__}: {exc} at {Path(frame.filename).name}:{frame.lineno}"
        else:
            text = exc
        self.add(check, "CRASH", text, "no exception")

    def counts(self, key: str | None = None) -> dict[str, Any]:
        order = ["PASS", "GAP", "CRASH", "N/A", "UNCHECKED", "MISSING"]
        if key is None:
            out = {s: 0 for s in order}
            for row in self.rows:
                out[row["status"]] = out.get(row["status"], 0) + 1
            return out
        out: dict[str, dict[str, int]] = {}
        for row in self.rows:
            bucket = out.setdefault(row[key], {s: 0 for s in order})
            bucket[row["status"]] = bucket.get(row["status"], 0) + 1
        return out


# ------------------------------------------------------------------ in-process engine

QML_ERROR = re.compile(r"TypeError|ReferenceError|is not a function|Cannot read|Cannot call method|is not defined")


class Env:
    """A real controller with one data file loaded and the real Main.qml window."""

    def __init__(self, qt, tmp: Path, path: Path) -> None:
        from PySide6.QtCore import QSettings, QUrl
        from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

        from analytics_studio.controller import StudioController
        from analytics_studio.file_import import parse_file

        self.qt = qt
        self.status: list[str] = []
        self.controller = StudioController(qt, QSettings(str(tmp / f"{path.parent.name}.ini"), QSettings.Format.IniFormat))
        if not self.controller._commit_import(path, parse_file(path)):
            raise RuntimeError(f"{path} could not be committed")
        self.controller.statusChanged.connect(self.status.append)
        self.engine = QQmlApplicationEngine(qt)
        component = self.component = QQmlComponent(self.engine)  # the window dies with its component, so keep it
        component.loadUrl(QUrl.fromLocalFile(str(ROOT / "analytics_studio/qml/Main.qml")))
        if component.isError():
            raise RuntimeError("; ".join(e.toString() for e in component.errors()))
        self.window = component.createWithInitialProperties({"studioController": self.controller})
        if self.window is None:
            raise RuntimeError("Main.qml did not create a window")
        self.window.resize(1600, 900)
        self.window.show()
        self.controller.setCurrentView("Report")
        self.settle(0.4)
        self.rows = list(csv.DictReader(path.open(encoding="utf-8")))
        self.table_id = self.controller._active_model_table_id()
        self.controller.create_measure(MEASURE, f"SUM({TABLE}[Sales])")

    def settle(self, seconds: float = 0.35) -> None:
        import ui_charts

        ui_charts._settle(self.qt, seconds)

    last_crop = None

    def save_crop(self, name: str) -> str:
        if self.last_crop is None or PNG_DIR is None:
            return ""
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        path = PNG_DIR / f"{name}.png"
        self.last_crop.save(str(path))
        return str(path)

    def clear(self) -> None:
        for visual in list(self.controller.activeVisualObjects):
            self.controller.remove_visual(str(visual.get("id", "")))
        self.settle(0.15)

    def close(self) -> None:
        self.clear()
        self.window.hide()
        self.settle(0.1)
        # Destroy the window while the application is whole (as main.py does); left to interpreter exit, its bindings run
        # inside ~QGuiApplication and the process dies with SIGSEGV.
        from PySide6.QtCore import QCoreApplication, QEvent

        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(self.window, QEvent.Type.DeferredDelete)

    def field(self, name: str) -> str:
        from analytics_studio.controller import _visual_measure_binding

        return _visual_measure_binding(name) if name == MEASURE else name

    def add(self, case: Case, title: str | None = None, size: tuple[int, int] = CARD_SIZE) -> tuple[str, list[str], list[str]]:
        """Add the visual and fill the wells. Returns (title, wells the type offers, wells that did not take their field)."""
        c = self.controller
        title = title or case.id
        c.add_visual(case.type_id, title, 40, 40, size[0], size[1])
        self.settle(0.15)
        offered = [str(w["name"]) for w in c.activeVisualWells]
        refused: list[str] = []
        for well, name in case.binds:
            if well not in offered:
                refused.append(f"{well}: not offered")
                continue
            self.status.clear()
            c.add_field_to_well(well, self.field(name))
            held = [str(f) for w in c.activeVisualWells if w["name"] == well for f in w.get("fields") or []]
            if not any(name in f for f in held):
                refused.append(f"{well}: {name} refused ({' | '.join(self.status)[:100]})")
        self.settle(0.5)
        return title, offered, refused

    def card(self, title: str):
        import ui_charts

        card = ui_charts._find_card(self.window, title)
        if card is None:
            self.settle(0.5)
            card = ui_charts._find_card(self.window, title)
        return card

    def measure(self, card) -> dict[str, Any]:
        """The pixel facts of a card: ink fraction of the plot, empty state, clipped text."""
        import ui_charts
        from analytics_studio.drive import pixels

        image = self.window.grabWindow()
        scale = image.width() / max(1, self.window.width())
        crop = self.last_crop = ui_charts._trim_white(ui_charts._grab_item(card, image, scale))
        rgb = pixels.to_rgb(crop)
        height, width = rgb.shape[:2]
        plot = rgb[TITLE_BAND:max(TITLE_BAND + 1, height - LEGEND_BAND), 6:max(7, width - 6)]
        return {"ink": pixels.ink_fraction(plot), "size": (width, height), "clipped": ui_charts._clipped_text(card)}


def series_totals(series: list[dict[str, Any]]) -> dict[str, float]:
    """The label -> total of a controller series; an item with segments totals its segments."""
    out: dict[str, float] = {}
    for item in series or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label", ""))
        if item.get("segments"):
            total = sum(float(s.get("value", 0) or 0) for s in item["segments"])
        else:
            total = float(item.get("value", 0) or 0)
        out[label] = out.get(label, 0.0) + total
    return out


def same_totals(app: dict[str, float], want: dict[str, float], tolerance: float = 0.01) -> bool:
    blank = {"", "(Blank)", "(blank)"}
    a = {("(Blank)" if k in blank else k): v for k, v in app.items()}
    return set(a) == set(want) and all(abs(a[k] - want[k]) <= tolerance * max(1, abs(want[k]) / 1000) + 1e-6 for k in want)


def read_data(env: Env, case: Case, title: str) -> dict[str, Any]:
    """What the card was handed, by type: series/totals/points. Keys: totals, line_totals, points, text, value."""
    c, t = env.controller, case.type_id
    out: dict[str, Any] = {}
    if t in ("card",):
        data = c.visualCardData(title)
        out["value"] = num(data.get("value"))
        out["raw"] = data
    elif t == "kpi":
        out["raw"] = c.visualKpiData(title)
    elif t == "gauge":
        out["raw"] = c.visualGaugeData(title)
    elif t == "scatter":
        out["points"] = c.visualScatterData(title)
    elif t == "map":
        out["points"] = c.visualMapData(title)
    elif t == "filledMap":
        out["points"] = c.visualMapData(title) or c.visualShapeMapData(title)
    elif t == "shapeMap":
        out["points"] = c.visualShapeMapData(title)
    elif t == "table":
        out["raw"] = c.visualTableData(title)
    elif t == "matrix":
        out["raw"] = c.visualMatrixData(title)
    elif t == "slicer":
        out["raw"] = c.visualSeries(title)
        out["totals"] = series_totals(out["raw"])
    else:
        out["raw"] = c.visualSeries(title)
        out["totals"] = series_totals(out["raw"])
        if t in COMBO_TYPES:
            out["line_totals"] = series_totals(c.visualLineSeries(title))
    return out


def expected_for(env: Env, case: Case, where=None) -> dict[str, float] | None:
    ex = case.expect
    if "cat" not in ex or not ex.get("vals"):
        return None
    if any(w == "Details" for w, _f in case.binds):  # a pie with Details: one slice per category and detail value
        detail = next(f for w, f in case.binds if w == "Details")
        out: dict[str, float] = defaultdict(float)
        for row in env.rows:
            if where and not where(row):
                continue
            label = group_totals([row], ex["cat"], "Sales").popitem()[0]
            out[f"{label} / {row[detail]}"] += sum(num(row.get(value_field(v))) or 0.0 for v in ex["vals"])
        return dict(out)
    total: dict[str, float] = defaultdict(float)
    for name in ex["vals"]:
        for label, value in group_totals(env.rows, ex["cat"], value_field(name), where).items():
            total[label] += value
    return dict(total)


def first_field_totals(case: Case, raw: list[dict[str, Any]], totals: dict[str, float]) -> dict[str, float]:
    """With several value fields the default sort uses the first one: read its segment (else the item total) per category."""
    vals = case.expect.get("vals") or []
    if len(vals) < 2:
        return totals
    out: dict[str, float] = {}
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        segs = [x for x in (item.get("segments") or []) if str(x.get("label")) == vals[0]]
        out[str(item.get("label", ""))] = float(segs[0].get("value", 0) or 0) if segs else float(item.get("value", 0) or 0)
    return out or totals


def sorted_ok(case: Case, labels: list[str], totals: dict[str, float]) -> tuple[bool, str]:
    """Power BI default order: a date axis ascending, a text axis by the first value field descending (from docs, not measured)."""
    if case.expect.get("cat") == "OrderDate":
        return labels == sorted(labels), f"labels {labels[:6]}"
    values = [totals[label] for label in labels]
    return all(values[i] >= values[i + 1] for i in range(len(values) - 1)), f"order {', '.join(labels[:5])} values {[round(v, 1) for v in values[:5]]}"


def check_case_inprocess(env: Env, case: Case, r: Report, messages: list[str], cross: bool = True) -> None:
    from analytics_studio.controller import _visual_measure_binding  # noqa: F401  (import check: the binding helper exists)
    import ui_charts

    c, t, ex = env.controller, case.type_id, case.expect
    messages.clear()
    env.clear()
    title, offered, refused = env.add(case)
    legend_role = next((w for w, _ in case.binds if w in LEGEND_WELLS), None)
    problems = [p for p in refused if not p.startswith("Legend: not offered")]
    for p in refused:
        well = p.split(":")[0]
        if p.endswith("not offered") and well in LEGEND_WELLS:
            if t in PBI_LEGEND_WELL:
                r.missing("legend_well", f"the {t} type offers no {well} well", f"Power BI has the {PBI_LEGEND_WELL[t]} well on this visual")
            else:
                r.na("legend_well", f"neither the app nor Power BI offers a {well} well on {t}")
        elif p.endswith("not offered"):
            r.missing("wells", f"the {t} type offers no {well} well", f"Power BI offers the {well} well")
        else:
            r.add("wells", "GAP", p, f"the field is accepted by the {well} well ({DOCS})")
    card = env.card(title)
    if card is None:
        r.add("not_empty", "GAP", "no visible card object for this visual", f"the visual is drawn ({DOCS})")
        return
    try:
        data = read_data(env, case, title)
    except Exception as exc:  # noqa: BLE001
        r.crash("no_exception", exc)
        return
    r.add("no_exception", "CRASH" if any(QML_ERROR.search(m) for m in messages) else "PASS",
          "; ".join(m[:160] for m in messages if QML_ERROR.search(m))[:400] or "no exception, no QML TypeError", "no exception")
    pix = env.measure(card)
    shown_empty = ui_charts._empty_state(card, t)
    skip_wells = bool(refused) and not [p for p in refused if not p.endswith("not offered")]
    drawn_ok = shown_empty is None and pix["ink"] > ink_floor(t) and drew_marks(card, t)
    picture = "" if drawn_ok else env.save_crop(case.id)
    r.check("not_empty", drawn_ok,
            f"marks {marks_of(card)}; ink {pix['ink'] * 100:.2f} % (need more than {ink_floor(t) * 100:g} %)" + (f"; empty state shown: {shown_empty!r}" if shown_empty else "")
            + (f"; picture {picture}" if picture else ""), "the visual draws its marks, no empty message")

    # ---- axis labels, data labels, legend
    labels_drawn = [str(x) for x in ui_charts._list_property(card, "lastDrawnAxisLabels")] or \
                   [str(x.get("text", "")) for x in ui_charts._list_property(card, "lastCategoryLabels") if isinstance(x, dict)]
    ticks = [str(x) for x in ui_charts._list_property(card, "valueTickTexts")]
    if t == "scatter":
        scatter_ticks = ui_charts._list_property(card, "lastDrawnTickLabels")
        r.check("axis_labels", bool(scatter_ticks) or bool(ticks), f"x tick labels drawn {len(scatter_ticks)}; value tick texts {ticks[:5]}",
                "both scatter axes show numeric tick labels by default")
    elif t in AXIS_TYPES:
        need_ticks = t in VALUE_AXIS_TYPES
        ok = bool(labels_drawn) and (bool(ticks) or not need_ticks)
        r.check("axis_labels", ok, f"category labels drawn {len(labels_drawn)}; value tick texts {ticks[:5]}",
                "the category axis and the value axis show labels by default")
    elif t == "funnel":
        funnel = ui_charts._list_property(card, "lastDrawnFunnelLabels")
        r.check("axis_labels", bool(funnel), f"funnel labels drawn {len(funnel)}", "a funnel shows its category labels")
    else:
        r.na("axis_labels", f"{t} has no axes")
    r.check("data_labels_default", not bool(card.property("showDataLabels")), f"showDataLabels={card.property('showDataLabels')}",
            "data labels are off by default")
    legend_fields = ex.get("legend")
    legend_missing = any(p.endswith("not offered") and p.split(":")[0] in LEGEND_WELLS for p in refused)
    wants_legend = (bool(legend_fields) or t in PIE_TYPES) and not legend_missing
    if t in MAP_TYPES and legend_fields and not data.get("points"):
        # UX13.1 (OI-087): the legend lists the colours of the marks that are drawn; offline a location column is not placed (no network) and a
        # filled / shape map has no boundary file, so no mark and no legend entry exist to be compared
        r.na("legend", f"no mark is drawn for the {t} here (locations are not placed offline, or no boundary file is chosen), so there are no legend entries to compare; the Legend well itself was filled")
    elif wants_legend and t not in ("matrix",):
        entries = [dict(e) for e in ui_charts._list_property(card, "legendEntries") if isinstance(e, dict)]
        shown = bool(card.property("showLegend")) and bool(entries)
        want = sorted({str(row["Channel"]) for row in env.rows}) if legend_fields else sorted(group_totals(env.rows, ex["cat"], "Sales"))
        want = want if t not in PIE_TYPES or len(want) <= 12 else want[:12]
        got = sorted(str(e.get("text")) for e in entries)
        r.check("legend", shown and (not legend_fields or got == want or set(want) <= set(got)),
                f"showLegend={card.property('showLegend')}; entries {got[:6]}", f"a legend field turns the legend on by default and lists {want[:4]}")
    else:
        r.na("legend", "no Legend field bound" if not legend_missing else "the type has no Legend well (see legend_well)")

    # ---- values and order
    check_values(env, case, r, data, title)
    if t in SORTED_TYPES and ex.get("cat") and data.get("totals") and not legend_fields \
            and (ex.get("cat") == "OrderDate" or t in TEXT_SORT_TYPES):
        labels = list(data["totals"])
        ok, text = sorted_ok(case, labels, first_field_totals(case, data.get("raw"), data["totals"]))
        if ex.get("cat") == "OrderDate":  # chronological order is a fact, not a docs rule: checked as before
            r.check("order", ok, text, "a date axis ascending")
        else:  # UX13.1 (OI-104, OI-115): the text-axis rule rests on docs (ORDER_QUESTION), so it is UNCHECKED, never PASS
            r.docs_check("order", ok, text, "a text axis is sorted by the first value field descending", ORDER_QUESTION)
    elif t in SORTED_TYPES and ex.get("cat") and not legend_fields:
        r.unchecked("order", f"the order of a {t} chart on a text axis is not measured", ORDER_QUESTION)
    elif t in COMBO_TYPES or t in ("waterfall", "ribbon", "scatter", "slicer") or not ex.get("cat"):
        r.unchecked("order", f"no default value sort is measured for {t}", ORDER_QUESTION)
    # percent types: the axis shows 100%
    if t in PERCENT_TYPES:
        r.check("percent_axis", any("100" in x for x in ticks), f"value tick texts {ticks[:6]}", "a 100% chart's axis ends at 100%")

    # ---- interactions and rendering
    if cross:
        check_click(env, case, r, title, data)
        check_data_labels_on(env, case, r, title)
        check_resize(env, case, r, title)
        check_theme(env, case, r, title)
    # ---- the S10 slicer and filter
    if case.shape == "S10":
        check_slicer_filter(env, case, r, title)


def drawn_category_names(env: Env, title: str, type_id: str) -> list[str]:
    """The category names the card draws (the chart_readout properties of tests/test_ux21_b4_chart_text.py)."""
    card = env.card(title)
    if card is None:
        return []
    env.measure(card)  # grabbing the window paints the card

    def plain(name: str) -> list[Any]:
        value = card.property(name)
        return list((value.toVariant() if hasattr(value, "toVariant") else value) or [])

    if type_id in PIE_TYPES:
        return [str(x["text"]) for x in plain("legendEntries")]
    if type_id == "funnel":
        return [str(x).split("  ")[0] for x in plain("lastDrawnFunnelLabels")]
    if type_id == "treemap":
        return [str(x.get("full", "")) for x in plain("lastTreemapLabels")]
    return [str(x) for x in plain("lastDrawnAxisLabels")]


def check_values(env: Env, case: Case, r: Report, data: dict[str, Any], title: str) -> None:
    t, ex, rows = case.type_id, case.expect, env.rows
    if t in CAT_TYPES or t in PIE_TYPES or t in COMBO_TYPES:
        want = expected_for(env, case)
        if want is None:
            return r.na("values", "no expectation")
        app = data.get("totals", {})
        if t in COMBO_TYPES:
            want_line = group_totals(rows, ex["cat"], ex["line"])
            ok_line = same_totals(data.get("line_totals", {}), want_line)
            r.check("values_line", ok_line, f"line {fmt_pairs(data.get('line_totals', {}))} vs expected {fmt_pairs(want_line)}",
                    "the line plots the sum of the line field per category")
        vals = ex.get("vals") or []
        if len(vals) >= 2 and not ex.get("legend") and t in SERIES_PER_FIELD_TYPES | STACK_PER_FIELD_TYPES:
            # one series (clustered, line, area) or one stack part (stacked) per value field, each field with its own plain-Python total
            want_f = {f"{label} / {name}": v for name in vals for label, v in group_totals(rows, ex["cat"], value_field(name)).items()}
            app_f: dict[str, float] = {}
            for item in data.get("raw") or []:
                if not isinstance(item, dict):
                    continue
                label = str(item.get("label", ""))
                label = "(Blank)" if label in ("", "(blank)") else label
                segs = item.get("segments") or []
                for seg in segs:
                    app_f[f"{label} / {seg.get('label')}"] = app_f.get(f"{label} / {seg.get('label')}", 0.0) + float(seg.get("value", 0) or 0)
                if not segs:  # one series, the first value field (the app draws no other series)
                    app_f[f"{label} / {vals[0]}"] = float(item.get("value", 0) or 0)
            ok_f = same_totals(app_f, want_f)
            missing = [name for name in vals if not any(k.endswith(f" / {name}") for k in app_f)]
            r.check("values", ok_f, f"series per field: {fmt_pairs(app_f, 4)}" + (f"; no series for {missing}" if missing else "") + f"; expected {fmt_pairs(want_f, 4)}",
                    f"one {'series' if t in SERIES_PER_FIELD_TYPES else 'stack part'} per value field, each plots its own sum per category ({DOCS})")
            if t in STACK_PER_FIELD_TYPES:
                r.check("values_stack", same_totals(app, want), f"stack totals {fmt_pairs(app)} vs expected {fmt_pairs(want)}",
                        "the stack of a category adds up the value fields")
        elif len(vals) >= 2 and not ex.get("legend") and t not in COMBO_TYPES:
            # ribbon, waterfall, funnel, treemap: a single value well (guess); only the first field is expected
            first = group_totals(rows, ex["cat"], value_field(vals[0]))
            r.check("values", same_totals(app, first), f"plotted {fmt_pairs(app)} vs expected first field {fmt_pairs(first)}",
                    f"the {t} value well takes one field, the first is plotted ((guess), {DOCS})")
        else:
            r.check("values", same_totals(app, want), f"plotted {fmt_pairs(app)} vs expected {fmt_pairs(want)}",
                    "each category plots the sum of its value field")
        if "(Blank)" in want and case.shape == "S05":
            # the raw value stays '' (a click filters by it); what counts is the name the card draws
            names = drawn_category_names(env, title, t)
            r.check("blank_label", "(Blank)" in names and not any(not n.strip() for n in names), f"drawn names {names[:6]}",
                    "a blank category is labelled (Blank)")
        if t in PERCENT_TYPES and ex.get("legend"):
            segs = [sum(s["value"] for s in item.get("segments", [])) for item in data["raw"] if isinstance(item, dict)]
            r.check("shares", bool(segs) and all(abs(s - a) < 0.01 for s, a in zip(segs, app.values())), f"segment sums {segs[:4]}",
                    "the segments of a 100% category add up to the category total")
        if t in PIE_TYPES:
            r.check("slices_share", abs(sum(app.values()) - sum(want.values())) < 0.01 * max(1, len(app)),
                    f"slices add to {sum(app.values()):g}, expected {sum(want.values()):g}", "pie slices are the shares of the total")
        if ex.get("legend") and t == "waterfall":
            # UX9.4 B2: each step is split into one piece per Breakdown value; each piece is the plain-Python sum of its rows
            want_p = {f"{label} / {ch}": v for ch in sorted({str(row["Channel"]) for row in rows})
                      for label, v in group_totals(rows, ex["cat"], value_field("Sales"), lambda row, ch=ch: str(row["Channel"]) == ch).items()}
            got_p = {f"{item.get('label')} / {seg.get('label')}": float(seg.get("value", 0) or 0)
                     for item in data["raw"] if isinstance(item, dict) for seg in (item.get("segments") or [])}
            r.check("values_pieces", bool(got_p) and same_totals(got_p, want_p), f"pieces {fmt_pairs(got_p, 4)}; expected {fmt_pairs(want_p, 4)}",
                    "each waterfall step is split into one piece per Breakdown value, each the sum of its rows")
        if ex.get("legend") and t not in ("treemap", "waterfall"):
            labels = {str(s.get("label")) for item in data["raw"] for s in (item.get("segments") or []) if isinstance(item, dict)}
            want_labels = {str(row["Channel"]) for row in rows}
            r.check("legend_split", want_labels <= labels or bool(data.get("totals")) and len(data["totals"]) >= len(want_labels) * 0 + 1 and want_labels <= labels,
                    f"series split by Channel: {sorted(labels)[:5]}", "a Legend field splits every category into one series per legend value")
    elif t == "card":
        want = measure_total(rows)
        r.check("values", data["value"] is not None and abs(data["value"] - want) < 0.01 * max(1, abs(want) / 1000) + 1e-6,
                f"card shows {data['raw'].get('value')!r}, expected {want:g}", "a card shows the sum of the field")
    elif t == "kpi":
        raw = data["raw"]
        years = group_totals(rows, "OrderDate", "Sales")
        last = years[sorted(years)[-1]] if years else None
        r.check("values", bool(raw.get("has_value")) and last is not None and abs(float(raw.get("value") or 0) - last) < 0.01 * max(1, abs(last) / 1000),
                f"value {raw.get('value')} trend {[(x.get('label'), x.get('value')) for x in raw.get('trend', [])][:4]}, last period expected {last}",
                "the indicator shows the latest period's value (the app groups the trend axis by year; Power BI's own grouping is a guess)")
        if case.variant == "target":
            r.check("target", raw.get("target") is not None and abs(float(raw["target"]) - group_totals(rows, "OrderDate", "Cost")[sorted(years)[-1]]) < 0.01 * 100,
                    f"target {raw.get('target')}", "the target goal is the latest period's value of the target field")
    elif t == "gauge":
        raw = data["raw"]
        want = measure_total(rows)
        r.check("values", bool(raw.get("has_value")) and abs(float(raw.get("value") or 0) - want) < 0.01 * max(1, abs(want) / 1000),
                f"value {raw.get('value')}, expected {want:g}", "the gauge shows the sum of the value field")
        wt = sum(num(row["Cost"]) or 0 for row in rows)
        r.check("target", raw.get("target") is not None and abs(float(raw["target"]) - wt) < 0.01 * max(1, wt / 1000),
                f"target {raw.get('target')}, expected {wt:g}", "the target is the sum of the target field")
        r.check("default_max", float(raw.get("maximum") or 0) >= 2 * want - 0.01 if want > 0 else True,
                f"minimum {raw.get('minimum')}, maximum {raw.get('maximum')}", "with no Max the gauge's maximum is twice the value")
    elif t == "scatter":
        points = data.get("points", [])
        sums = {k: sum(num(row[k]) or 0 for row in rows) for k in ("Sales", "Cost")}
        if ex.get("details"):
            want_n = len({row[ex["details"]] for row in rows})
        elif ex.get("legend"):
            want_n = len({row[ex["legend"]] for row in rows})
        else:
            want_n = 1
        r.check("values", len(points) == want_n and (want_n != 1 or abs(float(points[0]["x"]) - sums["Sales"]) < 0.01 * max(1, abs(sums["Sales"]) / 1000)),
                f"{len(points)} point(s)" + (f", first {points[0]['x']}, {points[0]['y']}" if points else ""),
                f"with sums as the default aggregation the scatter has {want_n} point(s) (one per Details/Legend value, one when neither is set)")
    elif t in MAP_TYPES:
        points = data.get("points", [])
        if ex.get("geo") == "latlong" and ex.get("legend"):
            # UX13.1 (OI-087, rule 4): how many bubbles Power BI draws per location when a Legend field splits them (one pie bubble per location,
            # or one bubble per location and legend value) is not measured, so the count is not compared
            places = len({(row["Latitude"], row["Longitude"], row["Country"]) for row in rows if row["Latitude"] != ""})
            r.unchecked("values", f"{len(points)} bubble(s) for {places} locations and {len({row[ex['legend']] for row in rows})} legend values", MAP_LEGEND_QUESTION)
        elif ex.get("geo") == "latlong":
            want_n = len({(row["Latitude"], row["Longitude"], row["Country"]) for row in rows if row["Latitude"] != ""})
            r.check("values", len(points) == want_n, f"{len(points)} bubble(s), expected {want_n}", "one bubble per location")
        else:
            r.check("values", bool(points) or bool(env.controller.visualErrorMessage(title)),
                    f"{len(points)} point(s); message {env.controller.visualErrorMessage(title)!r}; empty text {env.card(title).property('emptyMessage')!r}" if env.card(title) else f"{len(points)} point(s)",
                    "a location column is geocoded by the service; with no network the visual says it could not place the locations (no crash)")
    elif t == "slicer":
        # OI-617: group_totals groups dates by year, but a slicer lists each date
        want = {str(row["OrderDate"]) or "(Blank)" for row in rows} if ex["cat"] == "OrderDate" else set(group_totals(rows, ex["cat"], "Sales"))
        got = {("(Blank)" if k == "" else k) for k in data.get("totals", {})}
        pbi = "a slicer lists each distinct value of the field once ((Blank) for blanks)"
        r.check("values", got == want, f"slicer lists {len(got)} value(s) {sorted(got)[:5]}, expected {len(want)}", pbi)
        if ex["cat"] == "OrderDate":  # OI-617: the items are compared above; only the default style is unmeasured
            r.unchecked("default_style", "the style of a new slicer on a date column is not measured",
                        "which style does a new slicer on a date column get in Power BI?")
    elif t == "table":
        raw = data["raw"]
        table_rows = raw.get("rows", [])
        cols = raw.get("columns", [])
        r.check("columns", cols == case.expect["fields"] or [c.replace(MEASURE, MEASURE) for c in cols] == case.expect["fields"], f"columns {cols}",
                "the table shows the fields in the order they were added")
        sales = [i for i, c in enumerate(cols) if c in ("Sales", MEASURE)]
        if sales:
            total = sum(num(row["values"][sales[0]]) or 0 for row in table_rows)
            want = measure_total(rows)
            r.check("values", abs(total - want) < 0.01 * max(1, abs(want) / 1000) + 1e-6 or raw.get("total_rows", 0) > len(table_rows),
                    f"{len(table_rows)} of {raw.get('total_rows')} rows add to {total:g}, expected {want:g}", "the Sales column adds up to the sum of Sales")
        text_cols = [c for c in cols if c in ("Region", "Product", "Channel", "OrderDate")]
        if text_cols and not any(c in ("Cost", "Units") for c in cols):
            want_rows = len({tuple(str(row[c]) for c in text_cols) for row in rows})
            r.check("grouping", raw.get("total_rows", len(table_rows)) == want_rows,
                    f"{raw.get('total_rows')} rows for {len(rows)} source rows", f"a table with text columns and a summed number has one row per distinct text combination ({want_rows})")
    elif t == "matrix":
        raw = data["raw"]
        want_rows = len({str(group_totals(rows, ex["cat"], "Sales") and k) for k in group_totals(rows, ex["cat"], "Sales")})
        got_rows = raw.get("total_rows", len(raw.get("rows", [])))
        r.check("values", got_rows == want_rows, f"{got_rows} matrix rows, expected {want_rows}", "one matrix row per distinct row-field value")
        total = 0.0
        for row in raw.get("rows", []):
            for cell in row.get("values", [])[1:]:
                total += num(cell) or 0.0
        if case.expect["vals"] == ["Sales"] or case.expect["vals"] == [MEASURE]:
            want = measure_total(rows)
            r.check("totals", abs(total - want) < 0.01 * max(1, abs(want) / 1000) + 1e-6 or got_rows > len(raw.get("rows", [])),
                    f"cells add to {total:g}, expected {want:g}", "the matrix cells add up to the sum of Sales")


def click_label(case: Case, data: dict[str, Any]) -> str | None:
    if case.type_id == "scatter":
        points = data.get("points", [])
        return str(points[0].get("label")) if points else None
    totals = data.get("totals") or {}
    return next(iter(totals), None)


def check_click(env: Env, case: Case, r: Report, title: str, data: dict[str, Any]) -> None:
    c, t = env.controller, case.type_id
    if t not in CLICK_TYPES:
        return r.na("click_selects", f"a click on a {t} does not select a point")
    # OI-086: a map's data carries no totals; its first Location comes from the rows themselves
    label = next(iter(group_totals(env.rows, "Country", "Sales")), None) if t in MAP_TYPES else click_label(case, data)
    if label is None:
        return r.na("click_selects", "no point to click")
    other_cat = "Channel" if case.expect.get("cat") == "Region" else "Region"
    c.add_visual("column", "Other visual", 700, 40, 400, 300)
    env.settle(0.1)
    c.add_field_to_well("X-axis", other_cat)
    c.add_field_to_well("Y-axis", "Sales")
    env.settle(0.2)
    before = c.visualSeries("Other visual")
    c.selectVisual(title)
    c.toggle_cross_filter(title, label)
    env.settle(0.4)
    selected = c._cross_filters.get(title) == [label]
    after = c.visualSeries("Other visual")
    highlight = c.visualHighlightSeries("Other visual")
    changed = after != before or bool(highlight)
    detail = f"selection {c._cross_filters.get(title)}; second visual changed {changed} (highlight items {len(highlight)})"
    if t in MAP_TYPES:  # OI-086: the other chart holds the plain-Python sums of the clicked location
        want = group_totals(env.rows, other_cat, "Sales", where=lambda row: str(row["Country"]).strip() == label)
        got = {str(p["label"]): float(p["value"]) for p in after}
        changed = changed and set(got) == set(want) and all(abs(got[k] - want[k]) < 0.01 for k in want)
        detail += f"; {label}: {got}, plain Python {want}"
    r.check("click_selects", selected and changed, detail, "a click selects the point and the other visuals dim to it")
    c.toggle_cross_filter(title, label)
    env.settle(0.1)
    c.remove_visual(next(str(v["id"]) for v in c.activeVisualObjects if v.get("title") == "Other visual"))
    c.selectVisual(title)


def check_data_labels_on(env: Env, case: Case, r: Report, title: str) -> None:
    import ui_charts

    t = case.type_id
    if case.shape != "S01" or t not in (set(CAT_TYPES) | set(PIE_TYPES) | set(COMBO_TYPES)) - {"ribbon", "treemap"}:
        return
    env.controller.selectVisual(title)
    env.controller.set_visual_property("show_data_labels", True)
    env.settle(0.5)
    card = env.card(title)  # the delegate may be rebuilt by the property change
    env.window.grabWindow()  # force a paint, the labels are recorded by the canvas paint
    env.settle(0.3)
    if t in PIE_TYPES:
        # UX8.4 (CG-015): a pie / donut draws a percent label on every slice whose share is at least the app's own threshold (ours, PIE_LABEL_MIN_SHARE)
        shares = group_totals(env.rows, case.expect["cat"], value_field(case.expect["vals"][0]))
        total = sum(v for v in shares.values() if v > 0)
        want = sorted(f"{int(100 * v / total + 0.5)}%" for v in shares.values() if v > 0 and v / total >= PIE_LABEL_MIN_SHARE)
        got = sorted(str(x) for x in ui_charts._list_property(card, "lastPieLabels")) if card is not None else []
        r.docs_check("data_labels", got == want, f"percent labels drawn {got}; plain-Python percents of the slices >= {PIE_LABEL_MIN_SHARE:.0%} (our threshold) {want}",
                     "the Data labels toggle labels the slices that reach the app's own minimum share", PIE_LABEL_QUESTION)  # UX13.1 (OI-104): the 6 % is ours
        env.controller.set_visual_property("show_data_labels", False)
        env.settle(0.2)
        return
    drawn = ui_charts._list_property(card, "lastDrawnValueLabels") if card is not None else []
    r.check("data_labels", bool(drawn) or t in ("funnel",), f"value labels drawn {len(drawn)} after the Data labels toggle", "the Data labels toggle draws a value label on every mark")
    env.controller.set_visual_property("show_data_labels", False)
    env.settle(0.2)


def check_resize(env: Env, case: Case, r: Report, title: str) -> None:
    if case.shape not in ("S01", "S13", "S08") or case.type_id in ("slicer",):
        return
    c = env.controller
    vid = next((str(v["id"]) for v in c.activeVisualObjects if v.get("title") == title), None)
    if vid is None:
        return
    result = []
    for name, size in (("smaller", SMALL_SIZE), ("larger", LARGE_SIZE)):
        c.resize_visual(vid, *size)
        env.settle(0.5)
        card = env.card(title)
        if card is None:
            result.append(f"{name}: no card")
            continue
        pix = env.measure(card)
        result.append(f"{name}: ink {pix['ink'] * 100:.1f} %, clipped {pix['clipped'][:2]}")
        if pix["ink"] <= ink_floor(case.type_id) or pix["clipped"]:
            r.add("resize", "GAP", "; ".join(result), f"the visual stays drawn with no clipped labels after a resize ({DOCS})")
            c.resize_visual(vid, *CARD_SIZE)
            env.settle(0.2)
            return
    r.check("resize", True, "; ".join(result), "the visual stays drawn with no clipped labels after a resize")
    c.resize_visual(vid, *CARD_SIZE)
    env.settle(0.2)


def check_theme(env: Env, case: Case, r: Report, title: str) -> None:
    if case.shape not in ("S01", "S13"):
        return
    from analytics_studio.drive.palettes import apply_simulated_palette

    outcome = []
    ok = True
    for palette in ("dark", "light"):
        apply_simulated_palette(env.qt, palette)
        env.settle(0.5)
        card = env.card(title)
        if card is None:
            ok = False
            outcome.append(f"{palette}: no card")
            continue
        ink = env.measure(card)["ink"]
        ok = ok and ink > ink_floor(case.type_id)
        outcome.append(f"{palette}: ink {ink * 100:.1f} %")
    r.check("theme", ok, "; ".join(outcome), "the visual stays drawn when the theme changes from dark to light")


def check_slicer_filter(env: Env, case: Case, r: Report, title: str) -> None:
    c, t, ex = env.controller, case.type_id, case.expect
    if t in ("slicer",) or not ex.get("cat"):
        return r.na("slicer_filter", "needs a category chart")
    c.add_visual("slicer", "Region slicer", 700, 40, 300, 300)
    env.settle(0.1)
    c.add_field_to_well("Fields", "Region")
    env.settle(0.2)
    c.toggle_cross_filter("Region slicer", "North")
    env.settle(0.4)
    app = series_totals(c.visualSeries(title))
    want = expected_for(env, case, where=lambda row: row["Region"] == "North")
    r.check("slicer", same_totals(app, want or {}), f"after the slicer picks North: {fmt_pairs(app)}; expected {fmt_pairs(want or {})}",
            "a slicer filters every other visual of the page to the picked value")
    c.toggle_cross_filter("Region slicer", "North")
    c.remove_visual(next(str(v["id"]) for v in c.activeVisualObjects if v.get("title") == "Region slicer"))
    c.selectVisual(title)
    ok = c.addVisualFilter(title, env.table_id, "Channel", "Online")
    env.settle(0.4)
    app = series_totals(c.visualSeries(title))
    want = expected_for(env, case, where=lambda row: row["Channel"] == "Online")
    r.check("visual_filter", bool(ok) and same_totals(app, want or {}), f"filter accepted {ok}; with Channel = Online: {fmt_pairs(app)}; expected {fmt_pairs(want or {})}",
            "a visual-level filter limits only that visual to the matching rows")
    for index in range(len(c.activeVisualFilters or [])):
        c.removeVisualFilter(0)


def case_switch(env: Env, r: Report, case: Case, messages: list[str]) -> None:
    """S12: a clustered column of Region and Sales, then the gallery type is changed with the visual selected."""
    import ui_charts

    c, target = env.controller, case.type_id
    if target == "column":
        return r.na("type_switch", "the source type")
    messages.clear()
    env.clear()
    title = "switch"
    c.add_visual("column", title, 40, 40, *CARD_SIZE)
    env.settle(0.15)
    c.add_field_to_well("X-axis", "Region")
    c.add_field_to_well("Y-axis", "Sales")
    env.settle(0.3)
    c.set_visual_type(title, target)
    env.settle(0.6)
    new_title = next((str(v.get("title")) for v in c.activeVisualObjects if str(v.get("type")) == target), None)
    r.add("no_exception", "CRASH" if any(QML_ERROR.search(m) for m in messages) else "PASS",
          "; ".join(m[:160] for m in messages if QML_ERROR.search(m)) or "no exception, no QML TypeError", "no exception")
    if new_title is None:
        return r.add("type_switch", "GAP", f"the visual is not of type {target} after the switch", f"the gallery changes the selected visual's type ({DOCS})")
    card = env.card(new_title)
    held = {str(w["name"]): [str(f) for f in w.get("fields") or []] for w in c.activeVisualWells if w.get("fields")}
    if card is None:
        return r.add("type_switch", "GAP", f"no card after the switch; wells {held}", f"the visual is drawn ({DOCS})")
    pix = env.measure(card)
    empty = ui_charts._empty_state(card, target)
    keeps = bool(held)
    needs_fields = target not in ("slicer",)
    r.check("not_empty", empty is None and pix["ink"] > ink_floor(target) and drew_marks(card, target),
            f"marks {marks_of(card)}; ink {pix['ink'] * 100:.2f} %; empty state {empty!r}; wells {held}",
            "the switched visual draws with the fields Power BI keeps for the new type")
    r.check("fields_kept", keeps if needs_fields else True, f"wells after the switch {held}",
            "Power BI keeps the category and the value field when the type changes between related types")
    try:
        data = read_data(env, Case(target, "S12", [], variant="switch"), new_title)
        r.add("data", "PASS", f"read {', '.join(k for k in data if k != 'raw')}", "")
    except Exception as exc:  # noqa: BLE001
        r.crash("data", exc)


def run_inprocess(files: dict[str, Path], cases: list[Case], report: Report, tmp: Path) -> None:
    from PySide6.QtCore import QSettings, qInstallMessageHandler  # noqa: F401
    from PySide6.QtCore import Qt, qInstallMessageHandler
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtWidgets import QApplication

    import ui_charts
    from analytics_studio.fonts import install_bundled_fonts, prepare_fontconfig

    QQuickStyle.setStyle("Basic")
    prepare_fontconfig()
    app = QApplication.instance() or QApplication(["Analytics Studio chart sweep"])
    install_bundled_fonts()
    available = {name.casefold(): name for name in QFontDatabase.families()}
    app.setFont(QFont(next((available[n.casefold()] for n in ("Segoe UI", "Arial", "Helvetica Neue") if n.casefold() in available), "Arial")))
    app.setCursorFlashTime(0)
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    except Exception:  # noqa: BLE001
        pass
    qInstallMessageHandler(ui_charts._on_message)
    for file_id in sorted({c.file_id for c in cases}):
        file_cases = [c for c in cases if c.file_id == file_id]
        started = time.monotonic()
        try:
            env = Env(app, tmp, files[file_id])
        except Exception as exc:  # noqa: BLE001
            for case in file_cases:
                report.case = case
                report.crash("environment", exc)
            print(f"{file_id}: environment failed: {exc}", flush=True)
            continue
        for case in file_cases:
            report.case = case
            report.engine = "in-process"
            if case.shape == "S11" and case is not file_cases[0]:  # every S11 case starts from the uncleaned table
                env.close()
                env = Env(app, tmp, files[file_id])
            try:
                if case.variant == "switch":
                    case_switch(env, report, case, ui_charts.MESSAGES)
                elif case.shape == "S11":
                    case_s11(env, case, report)
                elif case.shape == SM_SHAPE:
                    case_small_multiples(env, case, report)
                elif case.shape == PB_SHAPE:
                    case_part_b(env, case, report)
                elif case.shape == SS_SHAPE:
                    case_slicer_style(env, case, report)
                elif case.shape == DR_SHAPE:
                    case_drill(env, case, report)
                elif case.shape == AL_SHAPE:
                    case_analytics_lines(env, case, report)
                elif case.shape == UX74_SHAPE:
                    case_ux74(env, case, report)
                elif case.shape == UX76_SHAPE:
                    case_ux76(env, case, report)
                elif case.shape == UX77_SHAPE:
                    case_ux77(env, case, report)
                else:
                    check_case_inprocess(env, case, report, ui_charts.MESSAGES, cross=case.shape in ("S01", "S13", "S03", "S05", "S07") or case.type_id in ("slicer", "card"))
            except Exception as exc:  # noqa: BLE001 - a sweep reports, it does not stop
                report.crash("no_exception", exc)
                print(f"  {case.id} raised: {type(exc).__name__}: {exc}", flush=True)
        report.case = None
        env.close()
        print(f"{file_id}: {len(file_cases)} cases, {time.monotonic() - started:.0f}s", flush=True)


# ------------------------------------------------------------------ S14: Small multiples (UX6.2)

def case_small_multiples(env: Env, case: Case, r: Report) -> None:
    """One panel per Region (alphabetical, no model sort order), each panel holding the sums of ITS rows (plain Python on the CSV rows), drawn
    in the card, with the panel grid inside the card. Power BI: a Small multiples field splits a chart into one panel per value (from docs, not measured)."""
    import ui_charts

    c, t = env.controller, case.type_id
    env.clear()
    title, _offered, refused = env.add(case)
    r.check("small_multiples_well", not refused, "; ".join(refused) or "the Small multiples well took Region",
            "the chart type offers a Small multiples well and takes one column")
    result = c.visualPanels(title)
    panels = result["panels"]
    want_regions = sorted({row["Region"] for row in env.rows})
    r.check("small_multiples_panels", [p["label"] for p in panels] == want_regions and result["more"] == 0,
            f"panels {[p['label'] for p in panels]}", f"one panel per Region value, {want_regions}")
    bad: list[str] = []
    for panel in panels:
        mine = [row for row in env.rows if row["Region"] == panel["label"]]
        if t == "scatter":
            want = {product: (sum(float(row["Sales"]) for row in mine if row["Product"] == product),
                              sum(float(row["Cost"]) for row in mine if row["Product"] == product)) for product in {row["Product"] for row in mine}}
            got = {pt["label"]: (pt["x"], pt["y"]) for pt in panel.get("scatterPoints", [])}
            if got != want:
                bad.append(f"{panel['label']}: points {got} want {want}")
            continue
        want_series = group_totals(mine, "Product", "Sales")
        got_series = series_totals(panel["series"])
        if not same_totals(got_series, want_series):
            bad.append(f"{panel['label']}: sums {fmt_pairs(got_series)} want {fmt_pairs(want_series)}")
        if t in COMBO_TYPES:
            want_line = group_totals(mine, "Product", "Cost")
            got_line = series_totals(panel.get("lineSeries", []))
            if not same_totals(got_line, want_line):
                bad.append(f"{panel['label']}: line {fmt_pairs(got_line)} want {fmt_pairs(want_line)}")
    r.check("small_multiples_totals", not bad and bool(panels), "; ".join(bad)[:400] or "every panel holds the sums of its own rows",
            "each panel draws only the rows of its Small multiples value")
    card = env.card(title)
    if card is None:
        r.add("small_multiples_drawn", "GAP", "no visible card object", f"the panels are drawn ({DOCS})")
        return
    loaders = [i for i in ui_charts._items(card) if str(i.objectName()).startswith("smallMultiplePanel_")]
    cards = [loader.property("item") for loader in loaders]
    pix = env.measure(card)
    picture = "" if pix["ink"] > ink_floor(t) else env.save_crop(case.id)
    r.check("small_multiples_drawn", len(loaders) == len(want_regions) and all(x is not None for x in cards) and pix["ink"] > ink_floor(t)
            and all(drew_marks(x, t) for x in cards),
            f"{len(loaders)} panels; ink {pix['ink'] * 100:.2f} %" + (f"; picture {picture}" if picture else ""),
            "a grid of panels, each drawn, inside the card")


# ------------------------------------------------------------------ S17: drill down / up (UX6.6)

_DRILL_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def _drill_totals(rows: list[dict[str, Any]], label, where=None) -> dict[str, float]:
    """label(date) -> sum of Sales, plain Python on the CSV rows (blank or non-numeric Sales skipped)."""
    out: dict[str, float] = defaultdict(float)
    for row in rows:
        value = num(row["Sales"])
        if value is None or not str(row["OrderDate"]).strip():
            continue
        day = datetime.date.fromisoformat(str(row["OrderDate"])[:10])
        if where is None or where(day):
            out[label(day)] += value
    return dict(out)


def case_drill(env: Env, case: Case, r: Report) -> None:
    """Drill up / down on a column or bar chart. Levels of a Date axis: Year, Quarter ("Qtr 1"), Month (full name), Day; the expanded
    axis joins them ("2024 Qtr 1"). Expected sums are plain Python on the CSV rows. Power BI: the date hierarchy and the drill buttons
    (from docs, not measured)."""
    c, v = env.controller, case.variant
    env.clear()
    title, _offered, refused = env.add(case)
    r.check("drill_fields", not refused, "; ".join(refused) or "the axis took its fields", "the X-axis well holds a Date field, or two fields")
    c.selectVisual(title)
    env.settle(0.2)

    def qtr(d: datetime.date) -> str:
        return f"Qtr {(d.month - 1) // 3 + 1}"

    def check_totals(check: str, label, where=None, what: str = "") -> None:
        got = series_totals(c.visualSeries(title))
        want = _drill_totals(env.rows, label, where)
        r.check(check, same_totals(got, want), f"drawn {fmt_pairs(got)}; plain-Python {fmt_pairs(want)}", what)

    year = lambda d: str(d.year)  # noqa: E731
    if v in ("next", "bar_next"):
        state = c.visualDrillState(title)
        r.check("drill_levels", state["levels"] == ["Year", "Quarter", "Month", "Day"] and state["level"] == 0,
                f"levels {state['levels']} at {state['level']}", "the automatic date hierarchy is Year, Quarter, Month, Day")
        check_totals("drill_year_first", year, what="a date axis over two years starts at the Year level")
        c.drillToNextLevel()
        check_totals("drill_next_quarter", qtr, what="Go to the next level shows the quarters of every year together")
    elif v == "up":
        c.drillToNextLevel()
        c.drillToNextLevel()
        check_totals("drill_month_names", lambda d: _DRILL_MONTHS[d.month - 1], what="the Month level shows full month names")
        c.drillUp()
        check_totals("drill_up_quarter", qtr, what="Drill up goes back one level")
        c.drillUp()
        c.drillUp()
        r.check("drill_up_stops", c.visualDrillState(title)["level"] == 0 and not c.visualDrillState(title)["canUp"],
                f"level {c.visualDrillState(title)['level']}", "Drill up is off at the first level")
    elif v == "expand":
        c.drillExpandAll()
        check_totals("drill_expand_joined", lambda d: f"{d.year} {qtr(d)}", what="Expand all down one level joins the levels in the label")
        c.drillUp()
        check_totals("drill_expand_collapses", year, what="Drill up collapses the expanded axis")
    elif v == "mode_click":
        c.setDrillMode(True)
        c.toggle_cross_filter(title, "2024")
        r.check("drill_click_not_selection", c._cross_filters == {}, f"cross filters {c._cross_filters}", "in Drill down mode a click drills, it does not cross-filter")
        check_totals("drill_click_filters", qtr, lambda d: d.year == 2024, "a click on 2024 shows only the quarters of 2024")
        c.drillUp()
        check_totals("drill_click_up", year, what="Drill up removes the filter the click made")
    elif v == "mode_last_level":
        for _ in range(3):
            c.drillToNextLevel()
        c.setDrillMode(True)
        first_day = sorted({str(row["OrderDate"]) for row in env.rows if str(row["OrderDate"]).strip()})[0]
        label = str(datetime.date.fromisoformat(first_day[:10]).day)
        c.toggle_cross_filter(title, label)
        r.check("drill_last_level_selects", title in c._cross_filters and c.visualDrillState(title)["level"] == 3,
                f"cross filters {c._cross_filters}; level {c.visualDrillState(title)['level']}", "at the last level a click selects as before")
    elif v == "walk_to_day":
        for _ in range(3):
            c.drillToNextLevel()
        check_totals("drill_day", lambda d: str(d.day), what="the Day level shows the day of the month")
        r.check("drill_next_off_at_last", not c.visualDrillState(title)["canDown"], f"{c.visualDrillState(title)}", "Go to the next level is off at the last level")
    elif v == "two_fields":
        state = c.visualDrillState(title)
        r.check("drill_fields_levels", state["levels"] == ["Region", "Product"], f"levels {state['levels']}", "each X-axis field is a level, in well order")
        c.setDrillMode(True)
        first_region = sorted({str(row["Region"]) for row in env.rows if str(row["Region"]).strip()})[0]
        c.toggle_cross_filter(title, first_region)
        want = group_totals(env.rows, "Product", "Sales", where=lambda row: row["Region"] == first_region)
        got = series_totals(c.visualSeries(title))
        r.check("drill_fields_click", same_totals(got, want), f"drawn {fmt_pairs(got)}; plain-Python {fmt_pairs(want)}",
                "a click on a Region drills to the Products of that Region")
    env.settle(0.6)
    card = env.card(title)
    if card is None:
        r.add("drill_drawn", "GAP", "no visible card object", f"the drilled chart is drawn ({DOCS})")
        return
    pix = env.measure(card)
    picture = "" if pix["ink"] > ink_floor(case.type_id) else env.save_crop(case.id)
    r.check("drill_drawn", pix["ink"] > ink_floor(case.type_id) and drew_marks(card, case.type_id), f"marks {marks_of(card)}; ink {pix['ink'] * 100:.2f} %" + (f"; picture {picture}" if picture else ""),
            "the drilled chart is drawn")


# ------------------------------------------------------------------ S19: chart wells and commands (UX7.4)

def case_ux74(env: Env, case: Case, r: Report) -> None:
    """UX7.4 rows. Expected figures: plain Python on the CSV rows. Power BI rules from docs, not measured (the Breakdown split, the Legend
    grouping and the secondary-axis default are NEEDS-PBI-CHECK; the drill levels are the UX6.6 ones)."""
    import statistics

    c, v, t = env.controller, case.variant, case.type_id
    env.clear()
    title, _offered, refused = env.add(case)
    r.check("ux74_fields", not refused, "; ".join(refused) or "the wells took their fields", "the chart is built from its wells")
    c.selectVisual(title)
    env.settle(0.3)
    totals = group_totals(env.rows, "Region", "Sales")

    def near(a: float, b: float) -> bool:
        return abs(float(a) - b) <= 1e-6 * max(1.0, abs(b))

    if v == "trend":
        labels = [str(row["label"]) for row in c.visualSeries(title)]
        ys = [totals[label] for label in labels]
        fit = statistics.linear_regression(list(range(len(ys))), ys)
        c.addAnalyticsLine("trend")
        item = {str(x["kind"]): x for x in c.visualAnalyticsLines(title)}.get("trend", {})
        ok = item.get("ok") and near(item.get("slope", 0), fit.slope) and near(item.get("intercept", 0), fit.intercept)
        r.check("trend_on_column_bar", bool(ok), f"drawn slope {item.get('slope')}; plain-Python {fit.slope:g}",
                "a trend line on a column or bar chart is the least-squares line over the plotted category index")
        env.settle(0.5)
        card = env.card(title)
        drawn = [dict(x) for x in ui_charts_list(card, "analyticsDrawn")] if card is not None else []
        r.check("trend_drawn", len(drawn) == 1 and drawn[0]["kind"] == "trend" and drew_marks(card, case.type_id), f"{len(drawn)} drawn", "the trend line is painted")
    elif v == "secondary":
        units = group_totals(env.rows, "Region", "Units")
        c.set_visual_property("show_secondary_axis", True)
        env.settle(0.6)
        card = env.card(title)
        ticks = [dict(x) for x in ui_charts_list(card, "lastSecondaryTicks")] if card is not None else []
        points = {str(p["label"]): p for p in (dict(x) for x in ui_charts_list(card, "lastComboLinePoints"))} if card is not None else {}
        top = max(ticks, key=lambda x: x["value"]) if ticks else None
        low = min(ticks, key=lambda x: x["value"]) if ticks else None
        ok = bool(ticks) and top["value"] >= max(units.values()) and low["value"] <= min(0.0, min(units.values()))
        r.check("secondary_ticks", ok, f"right ticks {[x['text'] for x in ticks]}; plain-Python line max {max(units.values()):g}",
                "the combo line has its own right-hand scale holding every line value")
        fits = bool(ticks) and all(
            abs(points[k]["y"] - (low["y"] + (top["y"] - low["y"]) * (units[k] - low["value"]) / (top["value"] - low["value"]))) < 0.75
            for k in units if k in points) and set(points) == set(units)
        r.check("secondary_points", fits, f"{len(points)} points", "each line point sits at its value on the right-hand scale")
    elif v == "breakdown":
        want: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for row in env.rows:
            sale = num(row["Sales"])
            if sale is not None and str(row["Region"]).strip():
                want[str(row["Region"])][str(row["Channel"])] += sale
        got = {str(x["label"]): {str(s["label"]): float(s["value"]) for s in x.get("segments", [])} for x in c.visualSeries(title)}
        ok = set(got) == set(want) and all(abs(got[k].get(ch, 0.0) - want[k].get(ch, 0.0)) < 0.01 for k in want for ch in set(got[k]) | set(want[k]))
        r.check("waterfall_breakdown", ok, f"{len(got)} steps; pieces {sorted({ch for g in got.values() for ch in g})}",
                "each step is split into one piece per Breakdown value, the sums are plain-Python sums of the rows (no Other bucket)")
        env.settle(0.5)
        card = env.card(title)
        pieces = [dict(x) for x in ui_charts_list(card, "lastWaterfallPieces")] if card is not None else []
        r.check("waterfall_pieces_drawn", len(pieces) > 0 and all(p["h"] >= 1 for p in pieces) and drew_marks(card, "waterfall"), f"{len(pieces)} pieces", "the pieces are painted")
    elif v == "legend":
        want2: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for row in env.rows:
            sale = num(row["Sales"])
            if sale is not None and str(row["Region"]).strip():
                want2[str(row["Region"])][str(row["Channel"])] += sale
        got2 = {str(x["label"]): {str(s["label"]): float(s["value"]) for s in x.get("segments", [])} for x in c.visualSeries(title)}
        ok = set(got2) == set(want2) and all(abs(got2[k].get(ch, 0.0) - want2[k].get(ch, 0.0)) < 0.01 for k in want2 for ch in set(got2[k]) | set(want2[k]))
        r.check("treemap_legend", ok, f"{len(got2)} groups", "each treemap rectangle is split by the Legend field, sums are plain-Python sums of the rows")
        env.settle(0.5)
        card = env.card(title)
        groups = list(ui_charts_list(card, "lastTreemapGroups")) if card is not None else []
        entries = [str(dict(e)["text"]) for e in ui_charts_list(card, "legendEntries")] if card is not None else []
        r.check("treemap_groups_legend", len(groups) == len(want2) and len(entries) > 0, f"{len(groups)} groups; legend {entries}",
                "one outlined group per category and the legend shows the Legend field's values")
    elif v == "drill":
        year = lambda d: str(d.year)  # noqa: E731
        qtr = lambda d: f"Qtr {(d.month - 1) // 3 + 1}"  # noqa: E731
        state = c.visualDrillState(title)
        r.check("pie_drill_available", state["available"] and state["levels"] == ["Year", "Quarter", "Month", "Day"], f"{state['levels']}",
                "a Date field in a pie's Legend or a treemap's X-axis has the date hierarchy")
        got_year = series_totals(c.visualSeries(title))
        r.check("pie_drill_year", same_totals(got_year, _drill_totals(env.rows, year)), f"drawn {fmt_pairs(got_year)}", "the first level shows the years")
        c.drillToNextLevel()
        got_q = series_totals(c.visualSeries(title))
        r.check("pie_drill_quarter", same_totals(got_q, _drill_totals(env.rows, qtr)), f"drawn {fmt_pairs(got_q)}", "Go to the next level shows the quarters")
        c.drillUp()
        c.setDrillMode(True)
        first_year = sorted(_drill_totals(env.rows, year))[0]
        c.toggle_cross_filter(title, first_year)
        got_c = series_totals(c.visualSeries(title))
        r.check("pie_drill_click", same_totals(got_c, _drill_totals(env.rows, qtr, lambda d: str(d.year) == first_year)) and c._cross_filters == {},
                f"drawn {fmt_pairs(got_c)}", "in Drill down mode a click drills into the member")
    env.settle(0.4)
    card = env.card(title)
    if card is None:
        r.add("ux74_drawn", "GAP", "no visible card object", f"the chart is drawn ({DOCS})")
        return
    pix = env.measure(card)
    picture = "" if pix["ink"] > ink_floor(case.type_id) else env.save_crop(case.id)
    r.check("ux74_drawn", pix["ink"] > ink_floor(case.type_id) and drew_marks(card, case.type_id), f"marks {marks_of(card)}; ink {pix['ink'] * 100:.2f} %" + (f"; picture {picture}" if picture else ""), "the chart is drawn")


# ------------------------------------------------------------------ S20: Multi-row card and a card with several fields (UX7.6)

def case_ux76(env: Env, case: Case, r: Report) -> None:
    """UX7.6 rows. Expected figures: plain Python on the CSV rows (a card text has at most two decimals, so a sum is compared within 0.011).
    NEEDS-PBI-CHECK: the order of the Multi-row card's rows (the app sorts A to Z, (Blank) last) and the default callout size."""
    c, v, t = env.controller, case.variant, case.type_id
    env.clear()
    title, _offered, refused = env.add(case)
    r.check("ux76_fields", not refused, "; ".join(refused) or "the Fields well took every field", "a card takes several fields")
    c.selectVisual(title)
    env.settle(0.4)

    def shown(text: Any) -> float | None:
        return num(str(text).replace("\u2014", ""))

    def near(text: Any, want: float) -> bool:
        got = shown(text)
        return got is not None and abs(got - want) <= 0.011

    def by_region(value: str, where=None) -> dict[str, float]:
        return group_totals(env.rows, "Region", value, where)

    def check_rows(name: str, want_regions: dict[str, dict[str, float]]) -> None:
        data = c.visualCardData(title)
        rows = data.get("rows") or []
        titles = [str(row["title"]) for row in rows]
        ok = data.get("kind") == "multiRow" and titles == sorted(want_regions, key=lambda k: (k == "(Blank)", k.casefold(), k))
        for row in rows:
            want = want_regions.get(str(row["title"]), {})
            ok = ok and all(near(cell["value"], want.get(str(cell["label"]), float("nan"))) for cell in row["cells"])
        r.check(name, ok, f"rows {titles[:6]}; first {[(x['label'], x['value']) for x in (rows[0]['cells'] if rows else [])]}",
                "one row per value of the text field, each cell the plain-Python sum over that value's rows")

    if v in ("rows", "follows_slicer", "switch_keeps_fields") and t == "multiRowCard":
        fields = [name for _w, name in case.binds if name != "Region"]
        want = {k: {f: by_region(f)[k] for f in fields} for k in by_region("Sales")}
        if v == "follows_slicer":
            c.add_visual("slicer", "Pick", 700, 40, 260, 300)
            c.add_field_to_well("Fields", "Product")
            pick = sorted({row["Product"] for row in env.rows if row["Product"]})[0]
            c.toggle_cross_filter("Pick", pick)
            kept = lambda row: row["Product"] == pick  # noqa: E731
            want = {k: {f: by_region(f, kept)[k] for f in fields} for k in by_region("Sales", kept)}
        if v == "switch_keeps_fields":
            c.set_visual_type(title, "card")
            new_title = c.selectedVisual or title
            held = [str(f) for w in c.activeVisualWells if w["name"] == "Fields" for f in w.get("fields") or []]
            r.check("ux76_switch_card", held == [name for _w, name in case.binds], f"fields after the switch to a card: {held}",
                    "a type switch between the cards keeps the fields")
            c.set_visual_type(new_title, "multiRowCard")
            title = c.selectedVisual or new_title
            held = [str(f) for w in c.activeVisualWells if w["name"] == "Fields" for f in w.get("fields") or []]
            r.check("ux76_switch_back", held == [name for _w, name in case.binds], f"fields after the switch back: {held}",
                    "a type switch between the cards keeps the fields")
        check_rows("multi_row_values", want)
    elif v == "numbers":
        data = c.visualCardData(title)
        rows = data.get("rows") or []
        want_sales, want_units = measure_total(env.rows), sum(num(row["Units"]) or 0.0 for row in env.rows)
        ok = data.get("kind") == "multiRow" and len(rows) == 1 and near(rows[0]["cells"][0]["value"], want_sales) and near(rows[0]["cells"][1]["value"], want_units)
        r.check("multi_row_numbers_one_row", ok, f"{len(rows)} row(s): {[(x['label'], x['value']) for x in (rows[0]['cells'] if rows else [])]}",
                "numbers only draw one row of totals")
    elif v == "tiles" or (v == "follows_slicer" and t == "card"):
        fields = [name for _w, name in case.binds]
        kept = None
        if v == "follows_slicer":
            c.add_visual("slicer", "Pick", 700, 40, 260, 300)
            c.add_field_to_well("Fields", "Region")
            pick = sorted({row["Region"] for row in env.rows if row["Region"]})[0]
            c.toggle_cross_filter("Pick", pick)
            kept = lambda row: row["Region"] == pick  # noqa: E731
        data = c.visualCardData(title)
        tiles = data.get("tiles") or []
        want = [sum(num(row[f]) or 0.0 for row in env.rows if not kept or kept(row)) for f in fields]
        ok = data.get("kind") == "tiles" and [str(x["label"]) for x in tiles] == fields and all(near(x["value"], w) for x, w in zip(tiles, want))
        r.check("card_tiles_values", ok, f"tiles {[(x['label'], x['value']) for x in tiles]}", "one callout tile per field, the plain-Python sum of that field")
    env.settle(0.4)
    card = env.card(title)
    if card is None:
        r.add("ux76_drawn", "GAP", "no visible card object", f"the visual is drawn ({DOCS})")
        return
    pix = env.measure(card)
    picture = "" if pix["ink"] > ink_floor(t) else env.save_crop(case.id)
    r.check("ux76_drawn", pix["ink"] > ink_floor(t) and drew_marks(card, t), f"marks {marks_of(card)}; ink {pix['ink'] * 100:.2f} %" + (f"; picture {picture}" if picture else ""), "the visual is drawn")


# ------------------------------------------------------------------ S21: drill through to a detail page (UX7.7)

def case_ux77(env: Env, case: Case, r: Report) -> None:
    """UX7.7 rows. Expected figures: plain Python on the CSV rows (the detail page's card is the Sales sum of the rows of the clicked Region,
    and, with Keep all filters on, of the source slicer's Product too). NEEDS-PBI-CHECK: whether Keep all filters is on by default, and
    what the right-click menu shows for a point that no page takes."""
    c, v = env.controller, case.variant
    env.clear()
    source_id = c._active_page_id
    title, _offered, refused = env.add(case)
    r.check("ux77_fields", not refused, "; ".join(refused) or "the wells took their fields", "the source visual is built before the page is opened")
    c.add_visual("slicer", "Pick", 700, 40, 260, 300)
    c.add_field_to_well("Fields", "Product")
    pick = sorted({row["Product"] for row in env.rows if row["Product"]})[0]
    keep_all = v != "keep_off"
    if v in ("keep_on", "keep_off"):
        c.toggle_cross_filter("Pick", pick)
    c.add_page()
    target_id = c._active_page_id
    try:
        c.add_visual("card", "Detail total", 20, 20, 240, 140)
        c.add_field_to_well("Fields", "Sales")
        c.setActivePage([p["id"] for p in c.pages].index(source_id))  # a page tab leaves no visual selected
        c.setActivePage([p["id"] for p in c.pages].index(target_id))
        r.check("ux77_setup", c.addDrillThroughField("Region"), "Region added to the Drill through well", "a page takes the fields dragged into its Drill through well")
        if not keep_all:
            c.setDrillThroughKeepAll(False)
        c.setActivePage([p["id"] for p in c.pages].index(source_id))
        if v in ("keep_on", "keep_off"):  # a page change keeps the pick: a second click would turn it off
            r.check("ux77_pick", pick in c._cross_filters.get("Pick", []), f"slicer pick {c._cross_filters.get('Pick')}", "the source slicer keeps its pick across a page change")
        if case.type_id in ("table", "matrix"):
            labels = [str(row["category"]) for row in (c.visualMatrixData(title) if case.type_id == "matrix" else c.visualTableData(title))["rows"] if row.get("category")]
        else:
            labels = [str(row["label"]) for row in c.visualSeries(title)]
        r.check("ux77_labels", bool(labels), f"{len(labels)} data points: {labels[:6]}", "the source visual has data points to right-click")
        bad: list[str] = []
        for label in labels:
            if label == "(Blank)":
                continue
            targets = c.drillThroughTargets(title, label)
            if [t["id"] for t in targets] != [target_id]:
                bad.append(f"{label}: menu pages {targets}")
                continue
            kept = (lambda row, g=label: row["Region"] == g and (not keep_all or v == "values" or row["Product"] == pick))  # noqa: E731
            want = measure_total(env.rows, kept)
            if not c.drillThrough(title, label, target_id):
                bad.append(f"{label}: refused ({c.statusMessage})")
                continue
            got = str(c.visualCardData("Detail total").get("value", ""))
            shown = num(got.replace("\u2014", ""))
            if shown is None or abs(shown - want) > 0.011:
                bad.append(f"{label}: detail card {got}, plain-Python {want:g}")
            if not c.drillThroughBack() or c._active_page_id != source_id:
                bad.append(f"{label}: Back did not return to the source page")
        r.check("ux77_values", not bad, "; ".join(bad[:4]) or f"{len(labels)} points: the detail card is the plain-Python Sales sum of the clicked value"
                + ("" if v == "values" else (", with the source slicer kept" if keep_all else ", without the source slicer")),
                "drill through filters the detail page to the clicked value; Keep all filters carries the source filters")
    finally:
        c.delete_page(target_id)
        c.setActivePage([p["id"] for p in c.pages].index(source_id))


# ------------------------------------------------------------------ S18: Analytics pane lines (UX6.7)

def case_analytics_lines(env: Env, case: Case, r: Report) -> None:
    """Analytics lines on the plotted points. Expected figures: plain Python on the CSV rows (Region totals of Sales; a scatter's points
    are the Product sums of Sales and Cost). Power BI: Min / Max / Average / Median over the plotted values, Percentile by linear
    interpolation, Trend = least squares over the plotted points (from docs, not measured)."""
    import statistics

    c, v = env.controller, case.variant
    env.clear()
    title, _offered, refused = env.add(case)
    r.check("lines_fields", not refused, "; ".join(refused) or "the wells took their fields", "the chart is built before lines are added")
    c.selectVisual(title)
    env.settle(0.2)
    totals = group_totals(env.rows, "Region", "Sales")
    values = list(totals.values())

    def percentile(vals: list[float], pct: float) -> float:
        ordered = sorted(vals)
        rank = pct / 100 * (len(ordered) - 1)
        low = int(rank)
        return ordered[low] + (ordered[min(low + 1, len(ordered) - 1)] - ordered[low]) * (rank - low)

    def got_lines() -> dict[str, dict[str, Any]]:
        return {str(item["kind"]): item for item in c.visualAnalyticsLines(title)}

    def near(a: Any, b: float) -> bool:
        return a is not None and abs(float(a) - b) <= 1e-6 * max(1.0, abs(b))

    if v == "no_lines":
        pane = c.analyticsPane()
        r.check("lines_empty_state", pane["supported"] is False and "no analytics lines" in str(pane["emptyText"]).lower(), f"pane {pane['emptyText'][:80]}",
                "a visual type without lines says so in the Analytics pane")
        c.addAnalyticsLine("average")
        r.check("lines_refused", "analyticsLines" not in c._drill_visual(title), "no line saved", "a line is not added to a visual type that cannot draw it")
        return
    if v == "value_lines":
        for kind in ("constant", "average", "min", "max", "median", "percentile"):
            c.addAnalyticsLine(kind)
        c.setAnalyticsLineProperty(0, "value", 150)
        c.setAnalyticsLineProperty(5, "value", 75)
        got = got_lines()
        want = {"constant": 150.0, "average": sum(values) / len(values), "min": min(values), "max": max(values),
                "median": statistics.median(values), "percentile": percentile(values, 75)}
        for kind, expected in want.items():
            r.check(f"line_{kind}", near(got.get(kind, {}).get("value"), expected), f"drawn {got.get(kind, {}).get('value')}; plain-Python {expected:g}",
                    f"the {kind} line is taken from the plotted Region totals ({fmt_pairs(totals)})")
    elif v == "trend" and case.type_id == "line":
        labels = [str(row["label"]) for row in c.visualSeries(title)]
        ys = [totals[label] for label in labels]
        fit = statistics.linear_regression(list(range(len(ys))), ys)
        c.addAnalyticsLine("trend")
        item = got_lines().get("trend", {})
        ok = item.get("ok") and near(item.get("slope"), fit.slope) and near(item.get("intercept"), fit.intercept)
        r.check("line_trend", bool(ok), f"drawn slope {item.get('slope')}, intercept {item.get('intercept')}; plain-Python {fit.slope:g}, {fit.intercept:g}",
                "the trend line is the least-squares line over the plotted points (category position 0, 1, 2 ... on a line chart)")
    elif case.type_id == "scatter":
        sums: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
        for row in env.rows:
            sums[row["Product"]][0] += num(row["Sales"]) or 0.0
            sums[row["Product"]][1] += num(row["Cost"]) or 0.0
        xs = [pair[0] for pair in sums.values()]
        ys = [pair[1] for pair in sums.values()]
        fit = statistics.linear_regression(xs, ys)
        c.addAnalyticsLine("trend")
        item = got_lines().get("trend", {})
        ok = item.get("ok") and near(item.get("slope"), fit.slope) and near(item.get("intercept"), fit.intercept)
        r.check("line_scatter_trend", bool(ok), f"drawn slope {item.get('slope')}; plain-Python {fit.slope:g}",
                "a scatter's trend line is the least-squares line of Y on X over the plotted points")
    elif v == "follows_slicer":
        c.addAnalyticsLine("average")
        c.addAnalyticsLine("max")
        c.add_visual("slicer", "Region slicer", 700, 40, 260, 300)
        c.add_field_to_well("Fields", "Region")
        keep = sorted(totals)[:2]
        for region in keep:
            c.toggle_cross_filter("Region slicer", region)
        c.selectVisual(title)
        env.settle(0.3)
        kept = [totals[region] for region in keep]
        plotted = sorted(float(row["value"]) for row in c.visualSeries(title))
        got = got_lines()
        r.check("line_follows_slicer", plotted == sorted(kept) and near(got.get("average", {}).get("value"), sum(kept) / len(kept))
                and near(got.get("max", {}).get("value"), max(kept)),
                f"plotted {plotted}; average {got.get('average', {}).get('value')}; max {got.get('max', {}).get('value')}; plain-Python {kept}",
                "the lines follow a slicer: they are taken from what the chart plots after the filter")
    elif v == "format_and_label":
        c.addAnalyticsLine("average")
        c.setAnalyticsLineProperty(0, "color", "#CC0000")
        c.setAnalyticsLineProperty(0, "style", "dotted")
        c.setAnalyticsLineProperty(0, "transparency", 25)
        c.setAnalyticsLineProperty(0, "label", True)
        env.settle(0.5)
        card = env.card(title)
        drawn = [dict(x) for x in ui_charts_list(card, "analyticsDrawn")] if card is not None else []
        ok = len(drawn) == 1 and drawn[0]["color"] == "#CC0000" and drawn[0]["style"] == "dotted" and abs(drawn[0]["alpha"] - 0.75) < 1e-9 \
            and drawn[0]["showLabel"] and str(drawn[0]["labelText"]).startswith("Average line: ")
        r.check("line_format_label", ok, f"drawn {drawn[:1]}", "a line keeps its colour, style, transparency and shows a data label when asked")
    env.settle(0.6)
    card = env.card(title)
    if card is None:
        r.add("lines_drawn", "GAP", "no visible card object", f"the chart with its lines is drawn ({DOCS})")
        return
    drawn = [dict(x) for x in ui_charts_list(card, "analyticsDrawn")]
    saved = len(c._drill_visual(title).get("analyticsLines") or []) if v != "follows_slicer" else 2
    pix = env.measure(card)
    picture = "" if pix["ink"] > ink_floor(case.type_id) else env.save_crop(case.id)
    inside = all(seg["plot"]["left"] - 1 <= min(seg["x1"], seg["x2"]) and max(seg["x1"], seg["x2"]) <= seg["plot"]["left"] + seg["plot"]["width"] + 1
                 or case.type_id == "bar" for seg in drawn)
    lines_on_values(env, case, card, title, drawn, v, r)
    r.check("lines_drawn", len(drawn) == saved and inside and pix["ink"] > ink_floor(case.type_id) and drew_marks(card, case.type_id),
            f"{len(drawn)} of {saved} lines drawn; ink {pix['ink'] * 100:.2f} %" + (f"; picture {picture}" if picture else ""), "every line is drawn inside the plot")


def lines_on_values(env: Env, case: Case, card: Any, title: str, drawn: list[dict[str, Any]], variant: str, r: Report) -> None:
    """UX6.7 r2: every drawn line sits on its value, not only inside the plot. Value lines: the pixel row (column / line) or column (bar) of
    the value on the painted value axis (tick texts read off the chart, the value from the saved line). Trend lines: the fitted values
    (plain-Python least squares) at the ends. Scatter: the data-to-pixel map is read from the painted markers (two of them), never from the line."""
    import statistics

    import ui_charts

    tol = 2.0  # px: ticks are read from their printed text
    off: list[str] = []
    checked = 0
    saved = {int(item["index"]): item for item in env.controller.visualAnalyticsLines(title) if item.get("ok")}
    if case.type_id == "scatter":
        canvas = _ss_find(env, "chartCanvas_" + title)
        pts = [dict(x) for x in ui_charts._list_property(card, "scatterPoints")]
        if canvas is not None and len(pts) >= 2:
            from PySide6.QtCore import QMetaObject, Q_ARG, Q_RETURN_ARG, Qt

            res = QMetaObject.invokeMethod(card, "scatterLayout", Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"),
                                           Q_ARG("QVariant", pts), Q_ARG("QVariant", canvas.width()), Q_ARG("QVariant", canvas.height()))
            painted = sorted(((float(p["valueX"]), float(p["x"]), float(p["valueY"]), float(p["y"])) for p in (res.toVariant() if hasattr(res, "toVariant") else res)["points"]))
            (xa, pxa, ya, pya), (xb, pxb, yb, pyb) = painted[0], painted[-1]
            fit = statistics.linear_regression([p[0] for p in painted], [p[2] for p in painted])
            for seg in drawn:
                if seg["kind"] != "trend":
                    continue
                checked += 1
                want = [(pxa, pya + (pyb - pya) * ((fit.slope * xa + fit.intercept) - ya) / (yb - ya)),
                        (pxb, pya + (pyb - pya) * ((fit.slope * xb + fit.intercept) - ya) / (yb - ya))]
                got = [(seg["x1"], seg["y1"]), (seg["x2"], seg["y2"])]
                # the line runs from the first to the last painted x: compare at those x values (the line is straight)
                for (wx, wy), (gx, gy) in zip(want, got):
                    along = seg["y1"] + (seg["y2"] - seg["y1"]) * (wx - seg["x1"]) / (seg["x2"] - seg["x1"])
                    if abs(along - wy) > tol:
                        off.append(f"scatter trend at x {wx:.0f}px: line {along:.1f}px, fitted value {wy:.1f}px")
    else:
        # the axis range: the printed tick texts are rounded to one decimal ("1.3K" for 1250), so the true step is the round step
        # (1, 2, 2.5 or 5 times a power of ten) whose span over the printed tick count is closest to the printed span; the first tick is exact
        printed = tick_numbers([str(x) for x in ui_charts._list_property(card, "valueTickTexts")])
        ticks = printed
        if len(printed) >= 3:
            steps = [f * 10.0 ** k for f in (1, 2, 2.5, 5) for k in range(-3, 10)]
            step = min(steps, key=lambda c: abs(c * (len(printed) - 1) - (printed[-1] - printed[0])))
            ticks = [printed[0] + step * i for i in range(len(printed))]
            if abs(ticks[-1] - printed[-1]) > 0.051 * max(1.0, abs(printed[-1])) + 1e-9:
                off.append(f"printed ticks {printed[0]:g}..{printed[-1]:g} are not on a round step ({step:g})")
        if len(ticks) >= 2 and ticks[-1] > ticks[0]:
            lo, hi = ticks[0], ticks[-1]
            for seg in drawn:
                plot = seg["plot"]
                item = saved.get(int(seg["index"]), {})
                if seg["kind"] == "trend":
                    if case.type_id != "line":
                        continue
                    checked += 1
                    wants = [(seg["y1"], float(item["y0"])), (seg["y2"], float(item["y1"]))]
                elif case.type_id == "bar":
                    checked += 1
                    got_x = seg["x1"]
                    want_x = plot["left"] + plot["width"] * (float(item["value"]) - lo) / (hi - lo)
                    if abs(got_x - want_x) > tol:
                        off.append(f"{seg['kind']} at {got_x:.1f}px, value {item['value']:g} sits at {want_x:.1f}px")
                    continue
                else:
                    checked += 1
                    wants = [(seg["y1"], float(item["value"]))]
                for got_y, value in wants:
                    want_y = plot["top"] + plot["height"] * (hi - value) / (hi - lo)
                    if abs(got_y - want_y) > tol:
                        off.append(f"{seg['kind']} at {got_y:.1f}px, value {value:g} sits at {want_y:.1f}px (axis {lo:g}-{hi:g})")
    if checked:
        r.check("lines_on_values", not off, "; ".join(off[:3]) or f"{checked} line(s) at the pixel of their value (+-{tol:g}px)",
                "each line sits at the pixel of its value on the painted axis (trend: at the plain-Python fitted values), not only inside the plot")


def ui_charts_list(card: Any, name: str) -> list[Any]:
    import ui_charts

    return list(ui_charts._list_property(card, name))


# ------------------------------------------------------------------ S15: UX6.2 Part B

def nice_axis(values: list[float]) -> list[float]:
    """Five round ticks (1-2-2.5-5-10 times a power of ten; from 0 when nothing is negative) holding every value; written here, not read from the app."""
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


def tick_numbers(texts: list[Any]) -> list[float]:
    out = []
    for text in texts:
        text = str(text).replace(",", "").replace("%", "")
        out.append(float(text.rstrip("KM")) * (1000.0 if text.endswith("K") else 1e6 if text.endswith("M") else 1.0))
    return out


def _ss_find(env: Env, name: str):
    import ui_charts

    return next((i for i in ui_charts._items(env.window.contentItem()) if i.objectName() == name and i.isVisible()), None)


def _ss_names(env: Env, prefix: str) -> list[str]:
    import ui_charts

    return sorted(i.objectName()[len(prefix):] for i in ui_charts._items(env.window.contentItem()) if i.objectName().startswith(prefix) and i.isVisible())


def _ss_click(env: Env, name: str) -> bool:
    """A real left click (QTest) on the middle of the named QML item."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest

    item = _ss_find(env, name)
    if item is None:
        return False
    point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    QTest.mouseClick(env.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(point.x(), point.y()))
    env.settle(0.35)
    return True


def _ss_type(env: Env, name: str, text: str, enter: bool = True) -> bool:
    """Click the named text box, select its text and type `text` with real key events."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    if not _ss_click(env, name):
        return False
    QTest.keyClick(env.window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    for character in text:
        QTest.keyClick(env.window, character)
    if enter:
        QTest.keyClick(env.window, Qt.Key.Key_Return)
    env.settle(0.4)
    return True


def case_slicer_style(env: Env, case: Case, r: Report) -> None:
    """UX6.5: one slicer style per case on the real window. Items are found by objectName and clicked with real mouse events; every
    expected figure is plain Python on the CSV rows (the chart beside the slicer is totalled from the rows, never asked from the app).
    Power BI: Options > Style (Vertical list, Tile, Dropdown, Between), Selection > Single select, Show Select all (from docs, not measured)."""
    from analytics_studio.drive.palettes import apply_simulated_palette

    c, v, field = env.controller, case.variant, case.expect["cat"]
    env.clear()
    env.status.clear()
    title, _offered, refused = env.add(case)
    c.add_visual("column", "Sweep chart", 700, 40, 400, 300)
    env.settle(0.1)
    c.add_field_to_well("X-axis", "Channel")
    c.add_field_to_well("Y-axis", "Sales")
    env.settle(0.2)
    r.check("slicer_field", not refused, "; ".join(refused) or f"the slicer took {field}", "a slicer takes one column")
    c.selectVisual(title)
    sid = next(str(x["id"]) for x in c.activeVisualObjects if x.get("title") == title)
    style = {"tile": "Tile", "dropdown": "Dropdown", "single": "Tile", "selectall": "Vertical list", "search": "Vertical list",
             "between_number": "Between", "between_date": "Between"}[v]
    c.set_visual_property("slicerStyle", style)
    if v == "single":
        c.set_visual_property("slicerSelection", "Single select")
    if v == "selectall":
        c.set_visual_property("slicerSelectAll", True)
    if v == "search":
        c.set_visual_property("slicerSearch", True)
    env.settle(0.5)
    r.check("style_saved", c.slicerSettings(title)["style"] == {"Vertical list": "list", "Tile": "tile", "Dropdown": "dropdown", "Between": "between"}[style],
            f"style {c.slicerSettings(title)['style']}; status {env.status[-1:]}", f"Options > Style offers {style}")

    def chart_ok(where) -> tuple[bool, str]:
        got = series_totals(c.visualSeries("Sweep chart"))
        want = group_totals(env.rows, "Channel", "Sales", where=where)
        return same_totals(got, want), f"chart {fmt_pairs(got)}; plain-Python total {fmt_pairs(want)}"

    labels = sorted({str(row[field]) for row in env.rows if str(row[field]) != ""})
    if v in ("tile", "dropdown", "single", "selectall", "search"):
        prefix = "slicerTile_" if v in ("tile", "single") else "slicerItem_"
        if v == "dropdown":
            r.check("dropdown_closed", bool(_ss_find(env, "slicerDropdown_" + sid)) and not _ss_names(env, "slicerItem_"),
                    f"header {bool(_ss_find(env, 'slicerDropdown_' + sid))}; rows shown before opening {_ss_names(env, 'slicerItem_')}", "a dropdown slicer shows its picked values, not the list, until opened")
            _ss_click(env, "slicerDropdown_" + sid)
        if v == "search":
            _ss_type(env, "slicerSearch_" + sid, "th", enter=False)
            want_labels = [x for x in labels if "th" in x.casefold()]
            r.check("search", _ss_names(env, prefix) == want_labels, f"after typing th: {_ss_names(env, prefix)}", f"Search keeps the values that contain the text: {want_labels}")
            labels = want_labels
        else:
            r.check("items", _ss_names(env, prefix) == labels, f"items {_ss_names(env, prefix)}", f"one item per distinct value: {labels}")
        first, second = labels[0], labels[-1]
        _ss_click(env, prefix + first)
        ok, text = chart_ok(lambda row: str(row[field]) == first)
        r.check("click_filters", c.selectedCrossFiltersForVisual(title) == [first] and ok, f"picks {c.selectedCrossFiltersForVisual(title)}; {text}",
                "a click on a value filters the chart to that value")
        _ss_click(env, prefix + second)
        picks = c.selectedCrossFiltersForVisual(title)
        if v == "single":
            ok, text = chart_ok(lambda row: str(row[field]) == second)
            r.check("single_select", picks == [second] and ok, f"picks {picks}; {text}", "Single select: the new value replaces the old one")
        else:
            ok, text = chart_ok(lambda row: str(row[field]) in (first, second))
            r.check("multi_select", picks == [first, second] and ok, f"picks {picks}; {text}", "a second click adds the value")
        if v == "selectall":
            _ss_click(env, "slicerSelectAllHit_" + sid)
            ok, text = chart_ok(None)
            r.check("select_all", c.selectedCrossFiltersForVisual(title) == [] and ok, f"picks {c.selectedCrossFiltersForVisual(title)}; {text}",
                    "Select all ticked: nothing is filtered out")
    else:
        numeric = v == "between_number"
        values = sorted({float(row[field]) for row in env.rows} if numeric else {str(row[field]) for row in env.rows})
        low, high = values[len(values) // 4], values[(3 * len(values)) // 4]
        low_text = str(int(low)) if numeric else str(low)
        high_text = str(int(high)) if numeric else str(high)
        r.check("between_boxes", bool(_ss_find(env, "slicerFrom_" + sid)) and bool(_ss_find(env, "slicerTo_" + sid)) and bool(_ss_find(env, "slicerRange_" + sid)),
                "two boxes and a range slider drawn", "Between shows two boxes and a slider")
        _ss_type(env, "slicerFrom_" + sid, low_text)
        _ss_type(env, "slicerTo_" + sid, high_text)
        if numeric:
            ok, text = chart_ok(lambda row: low <= float(row[field]) <= high)
        else:
            ok, text = chart_ok(lambda row: low_text <= str(row[field]) <= high_text)
        saved = c.slicerSettings(title)
        r.check("between_range", saved["rangeMin"] == low_text and saved["rangeMax"] == high_text and ok, f"range {saved['rangeMin']}..{saved['rangeMax']}; {text}",
                f"Between keeps the rows from {low_text} to {high_text}, both ends included")
    card = env.card(title)
    shots = []
    for palette in ("dark", "light"):
        apply_simulated_palette(env.qt, palette)
        env.settle(0.5)
        card = env.card(title)
        ink = env.measure(card)["ink"] if card is not None else 0.0
        env.save_crop(f"{case.id}_{palette}")
        shots.append(f"{palette}: ink {ink * 100:.2f} %")
        if ink <= ink_floor("slicer"):
            r.check("theme", False, f"{palette}: ink {ink * 100:.2f} %", "the slicer stays drawn in the dark and light palettes")
            break
    else:
        r.check("theme", True, "; ".join(shots), "the slicer stays drawn in the dark and light palettes")
    apply_simulated_palette(env.qt, "light")
    for pick in list(c.selectedCrossFiltersForVisual(title)):
        c.toggle_cross_filter(title, pick)


def case_part_b(env: Env, case: Case, r: Report) -> None:
    import ui_charts

    c, t = env.controller, case.type_id
    env.clear()
    env.status.clear()
    title, _offered, refused = env.add(case)
    if case.variant == "legend_two":
        held = [str(f) for w in c.activeVisualWells if w["name"] == "Legend" for f in w.get("fields") or []]
        r.check("legend_one_field", held == ["Channel"] and any("replaces Region" in m for m in env.status),
                f"Legend holds {held}; status {env.status[-1:] }", "a pie's Legend well takes one field; a second field replaces the first and the app says so")
        want = group_totals(env.rows, "Channel", "Sales")
        got = series_totals(c.visualSeries(title))
        r.check("legend_slices", same_totals(got, want), f"slices {fmt_pairs(got)}; expected {fmt_pairs(want)}", "one slice per Legend value, summed over its rows")
        return
    card = env.card(title)
    if card is None:
        r.add("axis", "GAP", "no visible card object", f"the visual is drawn ({DOCS})")
        return
    if case.variant == "stack_axis":
        per: dict[str, dict[str, float]] = {}
        for row in env.rows:
            per.setdefault(row["Region"], {}).setdefault(row["Channel"], 0.0)
            per[row["Region"]][row["Channel"]] += float(row["Sales"])
        top = max(sum(v for v in parts.values() if v > 0) for parts in per.values())
        bottom = min(sum(v for v in parts.values() if v < 0) for parts in per.values())
        line_totals = group_totals(env.rows, "Region", "Cost")
        ticks = tick_numbers([str(x) for x in ui_charts._list_property(card, "valueTickTexts")])
        ok = bool(ticks) and ticks[0] <= bottom and ticks[-1] >= max(top, max(line_totals.values())) and 0 in ticks
        r.check("stack_axis", ok, f"ticks {ticks}; stacks run from {bottom:g} to {top:g}; line up to {max(line_totals.values()):g}",
                "the value axis spans the stack of positive parts, the stack of negative parts and the line")
        return
    want = nice_axis(list(group_totals(env.rows, "Product", "Sales").values()))
    got = tick_numbers([str(x) for x in ui_charts._list_property(card, "lastDrawnTickLabels")])
    r.check("round_ticks", got == want, f"x ticks {got}; expected {want}", "scatter ticks are round steps, from 0 when no value is negative")


# ------------------------------------------------------------------ S11: the cleaning step changes the table



def case_s11(env: Env, case: Case, r: Report) -> None:
    """Bind the chart to the messy Region, run Transform data (Trim, then Replace Values Nrth -> North), Close & Apply, read the chart again."""
    import transfer_sweep

    c = env.controller
    env.clear()
    title, _, refused = env.add(case)
    before = read_data(env, case, title)
    keys_before = _keys(case, before)
    sid = transfer_sweep.source_id_of(c)

    from PySide6.QtWidgets import QDialog

    def editor(dialog, seen) -> int:
        ids = list(dialog._query_order)
        if sid in ids:
            dialog.query_list.setCurrentRow(ids.index(sid))
        env.settle(0.2)
        dialog._add_step({"op": "trim_text", "column": "Region"})
        dialog._add_step({"op": "replace_value", "column": "Region", "value": "Nrth", "replacement": "North", "replacer": "value"})
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted if dialog.accepted_queries is not None else QDialog.DialogCode.Rejected

    harness = transfer_sweep.Harness()
    seen = harness.open_editor(c, editor)
    result = seen.get("result")
    env.settle(0.8)
    after = read_data(env, case, title)
    keys_after = _keys(case, after)
    clean = {"North", "South", "East", "West"}
    r.add("no_exception", "PASS", f"Close & Apply returned {result}", "no exception")
    r.check("follows_cleaning", result is not False and keys_after == clean and keys_before != clean,
            f"before {sorted(keys_before)}; after {sorted(keys_after)}", "the chart follows the cleaned table: the padded and misspelled Region values merge into four")
    card = env.card(title)
    if card is not None:
        pix = env.measure(card)
        r.check("not_empty", pix["ink"] > ink_floor(case.type_id) and drew_marks(card, case.type_id),
                f"marks {marks_of(card)}; ink {pix['ink'] * 100:.2f} % after the cleaning step", "the visual is still drawn after Close & Apply")


def _keys(case: Case, data: dict[str, Any]) -> set[str]:
    t = case.type_id
    if t in ("table", "matrix"):
        return {str(row["values"][0]) for row in data["raw"].get("rows", [])}
    if t == "card":
        return {"North", "South", "East", "West"} if data.get("value") is not None else set()
    return set(data.get("totals", {}))


# ------------------------------------------------------------------ UI pass (the real app process through studio_drive)

UI_ONLY_TYPES_FOR = {"S07": ["column", "bar", "line", "pie", "table", "matrix"], "S08": ["column", "bar", "line", "pie", "table", "matrix"]}
UI_SHAPES = ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S13"]  # the shapes whose fields are plain columns (no measure, no dialog)
RESIZES = [(1100, 700), (1500, 900)]


def well_locator(well: str) -> str:
    return "visualFieldDrop_" + re.sub(r"[^A-Za-z0-9]", "_", well)


def ui_cases(cases: list[Case], types: set[str] | None, shapes: set[str] | None) -> list[Case]:
    out = []
    for c in cases:
        if c.variant == "switch" or c.shape not in UI_SHAPES or any(f == MEASURE for _w, f in c.binds):
            continue
        if c.shape in UI_ONLY_TYPES_FOR and c.type_id not in UI_ONLY_TYPES_FOR[c.shape]:
            continue
        out.append(c)
    return out


def ui_pass(files: dict[str, Path], cases: list[Case], out: Path, palettes: list[str], report: Report) -> None:
    from journeys import common, j06_chart_types_legend as j06
    from studio_drive import DriveError, StudioDriver

    for palette in palettes:
        for file_id in sorted({c.file_id for c in cases}):
            file_cases = [c for c in cases if c.file_id == file_id]
            folder = out / "ui" / palette
            folder.mkdir(parents=True, exist_ok=True)
            started = time.monotonic()
            report.engine, report.palette = "ui", palette
            try:
                d = StudioDriver(palette=palette, out=out / "_app" / f"{file_id}_{palette}")
                d.start()
            except Exception as exc:  # noqa: BLE001
                for c in file_cases:
                    report.case = c
                    report.crash("ui_session", exc)
                continue
            try:
                common.open_csv(d, files[file_id])
                d.click("name=navigatorLoadButton")
                d.wait("idle", timeout=60)
                d.click("name=workspaceNavigationButton_Report")
                d.wait("idle")
                enabled = set(j06.enabled_types(common.text_of(d)))
                for case in file_cases:
                    report.case = case
                    session = (StudioDriver, files[file_id], out / "_app" / f"click_{case.id}_{palette}")
                    ui_case(d, case, report, folder, enabled, common, j06, DriveError, palette, session)
                try:
                    d.stop()
                except Exception:  # noqa: BLE001
                    pass
            except Exception as exc:  # noqa: BLE001
                report.case = file_cases[0]
                report.crash("ui_session", exc)
                try:
                    d.stop()
                except Exception:  # noqa: BLE001
                    pass
            print(f"ui {palette} {file_id}: {len(file_cases)} cases, {time.monotonic() - started:.0f}s", flush=True)
    report.case, report.engine, report.palette = None, "in-process", ""


def ui_build(d, case: Case, common, j06) -> list[str]:
    """Pick the case's type and drag its fields into the wells; returns the wells the Build pane does not offer."""
    d.click(f"name=visualTypeButton_{case.type_id}")
    d.wait("idle")
    j06.clear_wells(d)
    wells = set(re.findall(r"#(visualFieldDrop_\w+)", common.text_of(d)))
    missing = []
    for well, name in case.binds:
        locator = well_locator(well)
        if locator not in wells:
            missing.append(well)
            continue
        d.drag(f"name=reportFieldName_{name}", f"name={locator}")
    d.wait("idle", timeout=30)
    return missing


def ui_case(d, case: Case, r: Report, folder: Path, enabled: set[str], common, j06, DriveError, palette: str, session: tuple) -> None:
    if case.type_id not in enabled:
        return r.missing("ui_type_button", f"visualTypeButton_{case.type_id} is not offered or is disabled", "the visual is offered in the gallery")
    started = time.time()
    try:
        not_offered = ui_build(d, case, common, j06)
        for well in not_offered:
            r.missing("ui_wells", f"no drop target {well_locator(well)} in the {case.type_id} Build pane", f"Power BI offers the {well} well")
        own = LEGEND_WELL_OF.get(case.type_id)  # UX13.1 (OI-131): a type's own well (Breakdown on a waterfall) gets its own PASS row, not silence
        for well, name in case.binds:
            if own and well == own and well not in not_offered:
                r.add("ui_wells", "PASS", f"the {well} drop target is in the {case.type_id} Build pane and {name} was dropped into it",
                      f"Power BI offers the {PBI_LEGEND_WELL.get(case.type_id, well)} well ({DOCS})")
        card = j06.card_name(d)
        if card is None:
            return r.add("ui_not_empty", "GAP", "no card on the page after the drops", f"the visual is drawn ({DOCS})")
        png = folder / f"{case.id}.png"
        d.shot(png, target=f"name={card}")
        card_text = d.snapshot(scope=f"name={card}")["text"]
        measured = j06._measure(png, d.snapshot()["text"], False, card)
        empty_text = "No data is available yet" in card_text or "Add fields to display rows" in card_text
        errors = [e for e in d.logs(since=started, level="error")]
        r.add("ui_no_exception", "CRASH" if errors else "PASS", "; ".join(str(e.get("text", e))[:200] for e in errors[:3]) or "no error in the log", "no exception")
        marks = sum(int(n) for n in re.findall(r" marks=(\d+)", card_text))
        r.check("ui_not_empty", measured["ink"] > ink_floor(case.type_id) and not empty_text
                and (case.type_id in NO_CANVAS_TYPES or marks > 0),
                f"marks {marks}; ink {measured['ink'] * 100:.2f} %" + ("; the card shows an empty-state message (No data is available yet / Add fields to display rows)." if empty_text else ""), "the visual draws its marks")
        clipped = common.findings(d, f"name={card}", "clipped_text")
        r.check("ui_clipped", not clipped, f"{len(clipped)} clipped text item(s)" + (f": {[str(c.get('text', c))[:80] + ' ' + str(c.get('detail', c))[-160:] for c in clipped[:2]]}" if clipped else ""), "no label is clipped at the card edge")
        if not empty_text:  # an empty card is already a ui_not_empty GAP; a second row for the same card would only repeat it
            ui_content(case, card_text, png, r)
        if case.shape == "S01" and palette == "dark":
            ui_click_and_resize(d, case, r, folder, card, png, common, j06, session, palette)
    except DriveError as exc:
        r.add("ui_drive", "GAP", f"{exc}"[:300], f"the field can be dragged into the well ({DOCS})")
    except Exception as exc:  # noqa: BLE001
        r.crash("ui_no_exception", exc)


def ocr_text(png: Path) -> str | None:
    """The text of a card PNG read by tesseract (3x, grey). The slicer paints its items on a canvas, so the snapshot has no text for it.
    None when tesseract or PIL is not installed (the caller says so in an N/A row)."""
    exe = shutil.which("tesseract")
    if not exe:
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    with tempfile.TemporaryDirectory(prefix="chart_sweep_ocr_") as tmp:
        big = Path(tmp) / "big.png"
        image = Image.open(png).convert("L")
        image.resize((image.width * 3, image.height * 3), Image.LANCZOS).save(big)
        done = subprocess.run([exe, str(big), "-", "--psm", "6"], capture_output=True, text=True, timeout=60, check=False)
    return done.stdout


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def ui_expected_names(case: Case, rows: list[dict[str, Any]]) -> list[str] | None:
    """The category names the card must show, from the synthetic rows (plain Python); None when the names have no fixed text (dates)."""
    column = (case.expect.get("fields") or [None])[0] if case.type_id == "table" else case.expect.get("cat")
    if column in (None, "OrderDate"):
        return None
    return sorted({str(row[column]) for row in rows if str(row[column]).strip() != ""})


def ui_content(case: Case, card_text: str, png: Path, r: Report) -> None:
    """A PNG with the wrong content cannot be PASS (UX5.2 r3: slicer_S01 listed 109, 120, 124... and passed on ink alone).
    slicer: the names read from the PNG by OCR; table and matrix: the cell text of the snapshot; card: the value text against the plain-Python total."""
    t = case.type_id
    if t not in ("slicer", "table", "matrix", "card"):
        return
    rows = file_rows(case.file_id)
    if t == "card":
        want = measure_total(rows)
        shown = [x for x in re.findall(r'QQuickText "(-?[\d,]+(?:\.\d+)?)([KMB]?)"', card_text)]
        values = [float(n.replace(",", "")) * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[u] for n, u in shown]
        ok = any(abs(v - want) <= 0.01 * max(1.0, abs(want)) for v in values)
        return r.check("ui_content", ok, f"the card shows {[n + u for n, u in shown]}; the sum of Sales in the rows is {want:g}", "a card shows the sum of the field")
    names = ui_expected_names(case, rows)
    if names is None:
        return r.na("ui_content", "the names are dates: the card's date text format is not fixed, so no plain-Python text to compare")
    if t == "slicer":
        text = ocr_text(png)
        if text is None:
            return r.na("ui_content", "tesseract or PIL is not installed: the slicer items are painted on a canvas and cannot be read from the snapshot")
        source = "the PNG (OCR)"
    else:
        text, source = card_text, "the card text"
    haystack = _norm(text)
    seen = [n for n in names if _norm(n)[:14] and _norm(n)[:14] in haystack]
    need = len(names) if len(names) <= 12 else min(3, len(names))  # up to 12 names must all show; of 600 the first screen shows some
    r.check("ui_content", len(seen) >= need, f"{len(seen)} of {len(names)} expected names found in {source}; expected e.g. {names[:4]}; read: {' '.join(text.split())[:90]!r}",
            "the visual lists the values of the field that was dropped in the well")



def _table_cell_texts(text: str) -> list[str]:
    """Every QQuickText inside the first table visual card of a snapshot text, in snapshot order."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "#tableCard_" in line:
            indent = len(line) - len(line.lstrip())
            out: list[str] = []
            for follow in lines[i + 1:]:
                if len(follow) - len(follow.lstrip()) <= indent:
                    break
                match = re.search(r'QQuickText[^"]*"([^"]*)" @', follow)
                if match:
                    out.append(match.group(1))
            return out
    return []


def _rect_of_item(text: str, name: str) -> tuple[int, int, int, int] | None:
    for line in text.splitlines():
        match = re.search(rf"#{re.escape(name)}(?: \"[^\"]*\")? @(-?\d+),(-?\d+) (\d+)x(\d+)", line)
        if match:
            return tuple(int(g) for g in match.groups())  # type: ignore[return-value]
    return None


def ui_click_in_own_session(case: Case, r: Report, common, j06, session: tuple, palette: str) -> None:
    """The click test adds a helper table to the page and the app is not relied on to delete it again, so it runs on the same chart built in an app
    session of its own; the sweep's page (read by the ui_resize row and every later case) is never touched."""
    t = case.type_id
    if t in ("scatter", "slicer") or not case.expect.get("cat") or case.expect.get("cat") == "OrderDate":
        return r.na("ui_click_selects", f"{t}: the snapshot reports no rectangle for a {'scatter mark' if t == 'scatter' else 'slicer item'}, so there is no point to click by offset")
    driver_class, data_file, app_out = session
    d = driver_class(palette=palette, out=app_out)
    d.start()
    try:
        common.open_csv(d, data_file)
        d.click("name=navigatorLoadButton")
        d.wait("idle", timeout=60)
        d.click("name=workspaceNavigationButton_Report")
        d.wait("idle")
        ui_build(d, case, common, j06)
        card = j06.card_name(d)
        if card is None:
            return r.add("ui_click_selects", "GAP", "no card on the page after the drops", f"the chart can be clicked ({DOCS})")
        ui_click_selects(d, case, r, card, common)
    finally:
        try:
            d.stop()
        except Exception:  # noqa: BLE001
            pass


def mark_spot(text: str, canvas_name: str, regions: dict[str, Any]) -> tuple[int, int] | None:
    """The centre (window coordinates) of the first region's mark rectangle the snapshot reports for the canvas (OI-130)."""
    for line in text.splitlines():
        if f"#{canvas_name} " not in line:
            continue
        for found in re.finditer(r"bar\[(.*?)\]@(-?\d+),(-?\d+) (\d+)x(\d+)", line):
            x, y, width, height = (int(found.group(i)) for i in range(2, 6))
            if found.group(1) in regions and width > 0 and height > 0:
                return x + width // 2, y + height // 2
        marks = [(m.group(1), int(m.group(2)), int(m.group(3))) for m in re.finditer(r"mark\[(.*?)\]@(-?\d+),(-?\d+)", line)]
        for label, x, y in [m for m in marks if m[0] in regions] or marks:  # a map's marks are countries
            return x, y
    return None


def ui_click_selects(d, case: Case, r: Report, card: str, common) -> None:
    """UX9.4 B3 (OI-114): the real click by offset (the driver click with an offset, since UX8.2). A table of Region and Sales is added next to the
    chart; one click on a data point of the chart must leave exactly one Region in the table with its plain-Python Sales sum, a second click on the same
    spot clears it. The spot is inside a mark the snapshot reports (OI-130); a chart that reports none is UNCHECKED, no spot is guessed.
    These rows are newly measured (they were N/A before UX9.4). The table stays on the page: call it only in a session of its own."""
    rows = file_rows(case.file_id)
    sums = group_totals(rows, "Region", "Sales")
    canvas_name = card.replace("chartCard_", "chartCanvas_", 1)
    common.click_named(d, "ribbonTab_Home")
    d.click("name=ribbonCommand_insert.newVisual")
    d.wait("idle")
    d.click("name=visualTypeButton_table")
    d.wait("idle")
    for field in ("Region", "Sales"):
        d.drag(f"name=reportFieldName_{field}", "name=visualFieldDrop_Fields")
        d.wait("idle")
    text = common.text_of(d)
    before = _table_cell_texts(text)
    if not all(region in before for region in sums):
        return r.add("ui_click_selects", "GAP", f"the table next to the chart does not list every region before the click: {before[:10]}", f"a click on a mark filters the other visuals ({DOCS})")
    card_rect, canvas = _rect_of_item(text, card), _rect_of_item(text, canvas_name)
    if card_rect is None or canvas is None:
        return r.add("ui_click_selects", "GAP", f"the snapshot has no rectangle for {card} / {canvas_name}", f"the chart can be clicked ({DOCS})")
    done = ""
    mark = mark_spot(text, canvas_name, sums)
    if mark is None:
        return r.add("ui_click_selects", "UNCHECKED", f"the snapshot reports no mark centre for a {case.type_id}, so no spot is clicked", f"a click on a data point filters the other visuals of the page to it ({DOCS})")
    for point in [mark]:
        d.click(f"name={card}", offset=(point[0] - card_rect[0], point[1] - card_rect[1]))
        d.wait("idle")
        shown = [region for region in sums if region in _table_cell_texts(common.text_of(d))]
        if len(shown) == 1:
            texts = _table_cell_texts(common.text_of(d))
            numbers = [parse_cell_number(x) for x in texts]
            ok_sum = any(n is not None and abs(n - sums[shown[0]]) <= 0.01 * max(1.0, abs(sums[shown[0]]) / 1000) for n in numbers)
            d.click(f"name={card}", offset=(point[0] - card_rect[0], point[1] - card_rect[1]))  # the same spot again clears the selection
            d.wait("idle")
            cleared = all(region in _table_cell_texts(common.text_of(d)) for region in sums)
            done = f"click at {point}: the table lists only {shown[0]}, Sales {'matches' if ok_sum else 'does NOT match'} the plain-Python sum {sums[shown[0]]:g}; second click {'clears' if cleared else 'did NOT clear'} it"
            r.check("ui_click_selects", ok_sum and cleared, done, "a click on a data point filters the other visuals of the page to it, a second click clears it")
            break
        if len(shown) > 1 and shown != list(sums) and len(shown) < len(sums):
            done = f"click at {point}: the table lists {shown}"  # several regions: not a single point
    else:
        r.add("ui_click_selects", "GAP", f"the click at {mark} inside the chart canvas {canvas} did not leave the table on one Region (it kept listing {shown})"
              + (f"; last: {done}" if done else ""), f"a click on a data point filters the other visuals of the page to it ({DOCS})")


def parse_cell_number(text: str) -> float | None:
    cleaned = text.replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def ui_click_and_resize(d, case: Case, r: Report, folder: Path, card: str, png: Path, common, j06, session: tuple, palette: str) -> None:
    ui_click_in_own_session(case, r, common, j06, session, palette)
    results = []
    ok = True
    for width, height in RESIZES:
        d.resize(width, height)
        d.wait("idle")
        time.sleep(1.5)  # a map card repaints after the resize; 0.0 % ink at once was a settle artefact candidate (UX5.2 r2)
        name = j06.card_name(d) or card
        shot = folder / f"{case.id}_{width}x{height}.png"
        d.shot(shot, target=f"name={name}")
        ink = j06._measure(shot, d.snapshot()["text"], False, name)["ink"]
        clipped = common.findings(d, f"name={name}", "clipped_text")
        results.append(f"{width}x{height}: ink {ink * 100:.1f} %, clipped {len(clipped)}")
        ok = ok and ink > ink_floor(case.type_id) and not clipped
    r.check("ui_resize", ok, "; ".join(results), "the visual stays drawn with no clipped labels when the window is resized")
    d.resize(1600, 900)
    d.wait("idle")


# ------------------------------------------------------------------ output

PLACEHOLDER_TILES = ["azureMaps", "rScript", "pythonScript", "keyInfluencers", "decomposition", "qa", "scorecard", "paginated", "visualFilter",
                     "quickVisual", "smartVisual"]  # gallery tiles in Main.qml with no `active: true` (Azure Maps, R, Python, Key influencers, Decomposition tree, Q&A, Scorecard, Paginated report, Visual filter, Quick visual, Smart visual)
# UX7.8: "Multi-row card" removed from this list (built in UX7.6, sweep rows S20); the Thinker found the stale MISSING row
ABSENT_VISUALS = ["Legacy card", "Text slicer style", "Button slicer style", "List slicer style", "Smart narrative", "Power Apps visual",
                  "Power Automate visual"]  # Power BI visuals the app has no tile or style for (from docs, not measured)


def add_missing_visuals(report: Report) -> None:
    """The 11 placeholder tiles and the Power BI visuals the app lacks, as MISSING rows (never GAP); checked against Main.qml so a tile made active drops out."""
    qml = (ROOT / "analytics_studio" / "qml" / "Main.qml").read_text(encoding="utf-8")
    report.case, report.engine, report.palette = None, "catalogue", ""
    for key in PLACEHOLDER_TILES:
        match = re.search(r'\{ type: "%s", name: "([^"]*)"[^}]*\}' % key, qml)
        if match and "active: true" not in match.group(0):
            report.rows.append({"case": f"placeholder_{key}", "type": "placeholders", "shape": "", "engine": "catalogue", "palette": "", "check": "tile_inactive",
                                "status": "MISSING", "app": f"the gallery tile {match.group(1)!r} has no `active: true`: it draws nothing",
                                "power_bi": f"the {match.group(1)} visual exists ({DOCS})"})
    for name in ABSENT_VISUALS:
        report.rows.append({"case": "absent_" + re.sub(r"\W+", "_", name.lower()), "type": "absent-visuals", "shape": "", "engine": "catalogue", "palette": "",
                            "check": "visual_absent", "status": "MISSING", "app": f"no {name} in the app",
                            "power_bi": f"Power BI has the {name} ({DOCS})"})
    report.engine = "in-process"


SHAPE_IDS = list(SHAPES)  # S01..S13
UI_NOT_RUN = {"S09": "the field is a DAX measure, created through the Model view measure dialog (no journey drives it, not cheap to add)",
              "S10": "the case needs a second visual (a slicer) and a visual-level filter on the page",
              "S11": "the case needs Power Query cleaning steps (Trim, Replace Values) before the visual",
              "S12": "it is a type switch on a card that already exists (set_visual_type), not a drag into wells"}


def na_reason(t: str, shape: str) -> str:
    """Why build_cases() builds no case for this type x shape (every reason follows the applies() logic and the per-type shape lists in build_cases)."""
    if shape == "S11" and t not in S11_TYPES:
        return f"S11 (after a cleaning step) is built only for the types that show a text category column ({', '.join(S11_TYPES)}); applies() skips {t}"
    if t in PIE_TYPES and shape == "S02":
        return "a pie takes one value field; Power BI refuses more (build_cases skips S02 on pie and donut)"
    if t == "scatter":
        return {"S01": "a scatter takes two numbers (X-axis, Y-axis); S01 is one text category + one number",
                "S03": "a scatter takes numbers on both axes; a date axis does not apply",
                "S08": "a scatter has no text category axis; labels of 60+ characters do not apply (only the optional Details field has text)",
                "S09": "the scatter cases bind plain columns on both axes; a measure on X and Y is not built",
                "S10": "the slicer + filter check needs a category chart (`check_slicer_filter` returns N/A without `cat`)"}.get(shape, "not built")
    if t == "card":
        return {"S02": "the card with several numbers is the S20 row (tiles)", "S03": "a card has no axis, so a date axis does not apply", "S07": "a card has no category axis, 600 categories do not apply",
                "S08": "a card has no category labels", "S13": "a card has no Legend well"}.get(shape, "not built")
    if t == "kpi":
        return {"S01": "a KPI needs a Trend axis; the sweep runs it on the date shapes (S03) and one row (S06)", "S02": "a KPI takes one Indicator field",
                "S04": "not built: the KPI list in build_cases takes the date shape S03 plus S06 and S09 (a trend axis needs dates)",
                "S05": "not built: the KPI list in build_cases takes the date shape S03 plus S06 and S09 (a trend axis needs dates)",
                "S07": "a KPI has no category axis, 600 categories do not apply", "S08": "a KPI has no category labels",
                "S10": "a KPI is not a category chart (`check_slicer_filter` returns N/A)", "S13": "a KPI has no Legend well"}.get(shape, "not built")
    if t == "gauge":
        return {"S02": "a gauge takes one Value field", "S03": "a gauge has no axis, so a date axis does not apply", "S05": "blanks are not built for the gauge (one Value + Target)",
                "S07": "a gauge has no category axis, 600 categories do not apply", "S08": "a gauge has no category labels", "S10": "a gauge is not a category chart (`check_slicer_filter` returns N/A)",
                "S13": "a gauge has no Legend well"}.get(shape, "not built")
    if t in MAP_TYPES:
        return {"S02": "a map takes a Location column; S02 two numbers does not apply", "S03": "a map takes a Location column; a date axis does not apply",
                "S04": "a map takes a Location column; negative values are not built ((guess) a bubble size needs positive numbers)",
                "S07": "the synthetic Country column has 4 values; 600 categories do not apply", "S08": "the map cases blank the Country column in the long-label file (no Location to plot)",
                "S09": "a map takes a Location column and a plain Size/Values field; a measure is not built", "S10": "a map is not a category chart (`check_slicer_filter` returns N/A)",
                }.get(shape, "not built")
    if t == "slicer":
        return {"S02": "a slicer takes one field", "S04": "a slicer lists a category column; negative values are a value shape", "S06": "one row gives a one-item slicer, not built",
                "S09": "a slicer takes a column, not a measure", "S10": "a slicer is the filter itself; the slicer + filter check does not apply to it",
                "S13": "a slicer takes one field; it has no Legend well"}.get(shape, "not built")
    if t == "matrix":
        return {"S04": "not built: the matrix list in build_cases leaves out S04; the matrix shares TableCard.qml with the table, which has S04 (a sweep gap, not an N/A of Power BI)",
                "S10": "not built: the matrix list in build_cases leaves out S10; the matrix shares TableCard.qml with the table, which has S10 (a sweep gap)"}.get(shape, "not built")
    return "not built"


def na_combinations(cases: list[Case]) -> list[dict[str, str]]:
    """Every type x shape (28 x 13) that has no case, with its reason; a pair with no reason string raises."""
    built = {(c.type_id, c.shape) for c in cases}
    out = []
    for t in ALL_TYPES:
        for shape in SHAPE_IDS:
            if (t, shape) not in built:
                reason = na_reason(t, shape)
                if reason == "not built":
                    raise AssertionError(f"no reason for the skipped pair {t} x {shape}: add it to na_reason()")
                out.append({"type": t, "shape": shape, "reason": reason})
    return out


def write_report(report: Report, out: Path, args: dict[str, Any], elapsed: float) -> None:
    out.mkdir(parents=True, exist_ok=True)
    counts = report.counts()
    na_rows = na_combinations(build_cases())
    (out / "report.json").write_text(json.dumps({"counts": counts, "by_type": report.counts("type"), "by_shape": report.counts("shape"),
                                                 "args": args, "elapsed_s": round(elapsed), "na_combinations": na_rows, "rows": report.rows}, indent=1), encoding="utf-8")
    lines = ["# chart sweep", "", f"Counts: {counts}  (run time {elapsed / 60:.1f} min)", "",
             f"Power BI column is {DOCS} (the Power BI answer check on the VM is parked). Expected values are plain Python on the synthetic rows.", ""]
    for title, key in (("Counts per type", "type"), ("Counts per shape", "shape")):
        lines += [f"## {title}", "", "| " + key + " | PASS | GAP | CRASH | N/A | UNCHECKED | MISSING |", "|---|---|---|---|---|---|---|"]
        for name, bucket in sorted(report.counts(key).items()):
            lines.append(f"| {name} | {bucket['PASS']} | {bucket['GAP']} | {bucket['CRASH']} | {bucket['N/A']} | {bucket['UNCHECKED']} | {bucket['MISSING']} |")
        lines.append("")
    lines += ["## Rows that are not PASS or N/A", "", "| case | engine | check | status | what the app shows | what Power BI does |", "|---|---|---|---|---|---|"]
    for row in report.rows:
        if row["status"] in ("GAP", "CRASH", "MISSING"):
            engine = row["engine"] + (f" {row['palette']}" if row["palette"] else "")
            cells = [row["case"], engine, row["check"], row["status"], row["app"], row["power_bi"]]
            lines.append("| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |")
    unchecked = [row for row in report.rows if row["status"] == "UNCHECKED"]
    questions = sorted({row["app"].split("NEEDS-PBI-CHECK: ", 1)[-1] for row in unchecked})
    lines += ["", "## UNCHECKED", "", f"{len(unchecked)} rows have no measured expected value, so nothing is compared (counted apart from PASS and N/A). Open question(s):", ""]
    lines += [f"- NEEDS-PBI-CHECK: {q}" for q in questions]
    lines += ["", "A row is UNCHECKED, never PASS, when its expected value rests on docs or on the app's own constant and not on a measured Power BI answer "
              "(the text-axis `order` rows, the pie / donut `data_labels` row; OI-104, OI-115). The app breaking the rule it keeps itself is a GAP."]
    lines += ["", "## MISSING", "", "Counted in the MISSING column of the totals, never as GAP: the 11 placeholder tiles, the Power BI visuals the app lacks, and the wells the app lacks.", "",
              "| case | engine | check | what the app shows | what Power BI does |", "|---|---|---|---|---|"]
    for row in report.rows:
        if row["status"] == "MISSING":
            engine = row["engine"] + (f" {row['palette']}" if row["palette"] else "")
            cells = [row["case"], engine, row["check"], row["app"], row["power_bi"]]
            lines.append("| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |")
    built = len(ALL_TYPES) * len(SHAPE_IDS) - len(na_rows)
    lines += ["", "## N/A type x shape combinations", "",
              f"{len(ALL_TYPES)} types x {len(SHAPE_IDS)} shapes = {len(ALL_TYPES) * len(SHAPE_IDS)} pairs: {built} have a case, the {len(na_rows)} below have none (reason from `applies()` and the per-type shape lists in `build_cases`).", "",
              "| type | shape | reason |", "|---|---|---|"]
    lines += [f"| {x['type']} | {x['shape']} | {x['reason'].replace('|', chr(92) + '|')} |" for x in na_rows]
    lines += ["", "## Shapes with no UI PNGs", "",
              "The UI pass (the real app through studio_drive) drags plain columns into wells, so it runs S01-S08 and S13 only (`UI_SHAPES`). In-process only:", ""]
    lines += [f"- {shape} ({SHAPES[shape]}): {UI_NOT_RUN[shape]}" for shape in ("S09", "S10", "S11", "S12")]
    lines += ["", "The UI pass also reads the content of slicer (OCR of the PNG, tesseract), table and matrix (cell text) and card (value text) against the plain-Python expectation (`ui_content`).", ""]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--only", default="", help="case ids, e.g. column_S01,pie_S13")
    parser.add_argument("--types", default="")
    parser.add_argument("--shapes", default="")
    parser.add_argument("--no-ui", action="store_true")
    parser.add_argument("--no-inprocess", action="store_true")
    parser.add_argument("--palettes", default="dark,light")
    parser.add_argument("--merge", action="store_true", help="keep the rows of the other engine from an existing report.json in --out")
    parser.add_argument("--shard", default="", help="i/n: run the i-th of n slices of the case list (1-based)")
    ns = parser.parse_args(argv)
    for forbidden in (ROOT, Path.home() / "Desktop", Path.home() / "Downloads"):
        for target in (ns.data.resolve(), ns.out.resolve()):
            if target == forbidden.resolve() or forbidden.resolve() in target.parents:
                print(f"refusing {target}: not inside the repo, Desktop or Downloads", file=sys.stderr)
                return 2
    only = {x.strip() for x in ns.only.split(",") if x.strip()}
    types = {x.strip() for x in ns.types.split(",") if x.strip()}
    shapes = {x.strip() for x in ns.shapes.split(",") if x.strip()}
    cases = [c for c in build_cases() if (not only or c.id in only) and (not types or c.type_id in types) and (not shapes or c.shape in shapes)]
    if ns.shard:
        index, total = (int(x) for x in ns.shard.split("/"))
        cases = [c for i, c in enumerate(cases) if i % total == index - 1]
    global PNG_DIR
    PNG_DIR = ns.out / "inproc"
    files = write_files(ns.data)
    report = Report()
    started = time.monotonic()
    ns.out.mkdir(parents=True, exist_ok=True)
    print(f"{len(cases)} cases", flush=True)
    if not ns.no_inprocess:
        with tempfile.TemporaryDirectory(prefix="chart_sweep_") as tmp:
            run_inprocess(files, cases, report, Path(tmp))
    if not ns.no_ui:
        ui_pass(files, ui_cases(cases, types or None, shapes or None), ns.out, [p for p in ns.palettes.split(",") if p], report)
    if ns.merge and (ns.out / "report.json").exists():
        old = json.loads((ns.out / "report.json").read_text(encoding="utf-8"))["rows"]
        ran = {"ui"} if not ns.no_ui else set()
        ran |= {"in-process"} if not ns.no_inprocess else set()
        report.rows = [row for row in old if row["engine"] not in ran and row["engine"] != "catalogue"] + report.rows
    if not only and not types and not shapes and not ns.shard:
        add_missing_visuals(report)  # after the merge, so the rows exist once
    if not only and not types and not shapes and not ns.shard:
        absent = [t for t in ALL_TYPES if not any(row["type"] == t for row in report.rows)]
        if absent:  # every gallery type must have rows; a type with none is a bug in the tool
            print(f"BUG: no rows for {absent}", file=sys.stderr)
    write_report(report, ns.out, {"only": sorted(only), "types": sorted(types), "shapes": sorted(shapes), "shard": ns.shard}, time.monotonic() - started)
    print(json.dumps(report.counts()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
