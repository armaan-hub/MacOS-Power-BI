#!/usr/bin/env python3
"""UX17.2: drive every chart type x option group (Part O) and x data shape (Part S) through tools/studio_drive.py.

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/chart_option_hunt.py \\
        --checklist F --part O|S --data DIR --out DIR [--shard i/n] [--only id,id] [--palette light|dark] [--shots-only]
    PYTHONPATH=. python3 tools/chart_option_hunt.py --report --results DIR... --out DIR

A TEST TOOL: it changes no app behaviour. One app session per CSV file per process; per cell it opens a new page,
clicks the visual's gallery tile, drags fields from the Fields pane into the wells (never calling add_field_to_well,
set_visual_type or add_blank_visual), exercises the option with real clicks/keys, reads back shown numbers (data labels,
axis ticks, hover tooltip, table/card text, export CSV), compares with TWO references (plain Python on CSV rows and a
separate in-process StudioController evaluating EVALUATE SUMMARIZECOLUMNS(...)), and runs pixel checks on the PNG.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import re
import sys
import tempfile
import time
import traceback
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

SLOW_S = 15.0
NOISE = ("This plugin does not support",)
INK_MIN = 0.02
INK_TEXT_MIN = 0.003
THIN_TYPES = {"line"}
TEXT_TYPES = {"card", "multiRowCard", "kpi", "gauge", "slicer", "map", "filledMap", "shapeMap"}
NO_CANVAS_TYPES = {"card", "multiRowCard", "slicer", "table", "matrix", "map", "filledMap", "shapeMap"}
CARD_PREFIXES = ("chartCard_", "tableCard_", "matrixCard_", "cardVisual_", "slicerBody_")
RANK = {"CRASH": 0, "FINDING": 1, "NOT-DRIVEN": 2, "NO VALUE SHOWN": 3, "NOT-OFFERED": 4, "THINNED": 5, "PASS": 6}
PERCENT_TYPES = {"pie", "donut", "bar100", "column100", "area100"}
# OI-434: the types whose drawn points add up to the sum of the rows (all hunt values are sums). Card, gauge, KPI, table, matrix,
# waterfall and donut have their own total check; slicer draws no number.
DRAWN_TOTAL_TYPES = {"bar", "column", "stackedBar", "stackedColumn", "line", "area", "stackedArea", "ribbon", "funnel", "treemap",
                     "pie", "lineStackedColumn", "lineClusteredColumn", "map", "filledMap", "shapeMap", "multiRowCard"}
NO_DRAWN_TOTAL = {"scatter": "a scatter point is one category's X and Y, their sum is nothing the chart shows",
                  "bar100": "a 100% chart draws shares", "column100": "a 100% chart draws shares",
                  "area100": "a 100% chart draws shares"}
EMPTY_MESSAGES = ("No data is available yet", "Add fields to display rows", "The visual data could not be read.")
WINDOW_SIZE = (1800, 900)


def ink_floor(type_id: str) -> float:
    if type_id in THIN_TYPES:
        return INK_TEXT_MIN
    if type_id == "slicer":
        return 0.001
    return INK_TEXT_MIN if type_id in TEXT_TYPES else INK_MIN


# ----------------------------------------------------------------------------------------------------------- checklist


def read_checklist(path: str | Path) -> tuple[int, list[dict[str, Any]]]:
    """Parse `# N = ...` / `id | type (Name) | option_or_shape` into `(N, cells)`."""
    lines_raw = Path(path).read_text(encoding="utf-8").splitlines()
    n_total = None
    cells: list[dict[str, Any]] = []
    for raw in lines_raw:
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            match = re.search(r"N\s*=\s*(\d+)", stripped)
            if match:
                n_total = int(match.group(1))
            continue
        parts = [p.strip() for p in stripped.split("|", 2)]
        if len(parts) != 3 or not parts[0]:
            continue
        cell_id, type_col, option_col = parts
        m_type = re.match(r"^(\S+)\s*\((.+)\)$", type_col)
        type_id = m_type.group(1) if m_type else type_col.split()[0]
        type_name = m_type.group(2) if m_type else type_id
        part = "O" if cell_id.startswith("O") else "S"
        m_shape = re.match(r"^(H\d+)\b", option_col)
        cells.append({
            "id": cell_id,
            "part": part,
            "type": type_id,
            "type_name": type_name,
            "option_or_shape": option_col,
            "shape": m_shape.group(1) if m_shape else None,
        })
    return (n_total if n_total is not None else len(cells)), cells


def shard_of(items: list[dict[str, Any]], spec: str | None) -> list[dict[str, Any]]:
    """`i/n` (1-based): items at positions `pos % n == i - 1`."""
    if not spec:
        return list(items)
    parts = spec.split("/")
    if len(parts) != 2:
        raise ValueError(f"shard {spec!r}: expected i/n")
    i, n = int(parts[0]), int(parts[1])
    if not 1 <= i <= n:
        raise ValueError(f"shard {spec!r}: need 1 <= i <= n")
    return [item for pos, item in enumerate(items) if pos % n == i - 1]


def csv_for_cell(cell: dict[str, Any], data_dir: Path | None = None) -> str:
    shape = cell.get("shape")
    if shape == "H1" and data_dir is not None and (Path(data_dir) / "neg.csv").exists():
        return "neg.csv"
    if shape == "H3":
        return "one_cat.csv"
    if shape == "H4":
        return "many_500.csv"
    if shape == "H5":
        return "dates.csv"
    return "charts.csv"


def well_locator(well_name: str) -> str:
    return "visualFieldDrop_" + re.sub(r"[^A-Za-z0-9]", "_", well_name)


def well_recipe(type_id: str, cell: dict[str, Any], csv_headers: list[str]) -> list[tuple[str, str]]:
    """Ordered `(well_name, field_name)` drops from the Fields pane for a visual type, shape and option."""
    shape = cell.get("shape")
    option = cell["option_or_shape"] if cell["part"] == "O" else ""
    cat = "Date" if (shape == "H5" or option == "drill") and "Date" in csv_headers else "Category"
    val = "Value2" if shape == "H1" and "Value2" in csv_headers else "Value1"
    val2 = "Value1" if shape == "H1" else "Value2"
    want_legend = option == "legend" and "Flag" in csv_headers
    want_small = option == "small multiples" and "SubCategory" in csv_headers
    want_tooltip = "Label" in csv_headers

    binds: list[tuple[str, str]] = []
    if type_id in {
        "bar", "column", "stackedBar", "stackedColumn", "bar100", "column100",
        "line", "area", "stackedArea", "area100", "ribbon", "funnel",
    }:
        binds = [("X-axis", cat), ("Y-axis", val)]
        if want_legend:
            binds.append(("Legend", "Flag"))
        if want_small:
            binds.append(("Small multiples", "SubCategory"))
    elif type_id == "waterfall":
        binds = [("X-axis", cat), ("Y-axis", val)]
        if want_legend:
            binds.append(("Breakdown", "Flag"))
    elif type_id == "treemap":
        binds = [("X-axis", cat), ("Y-axis", val)]
        if want_legend:
            binds.append(("Legend", "Flag"))
    elif type_id in {"lineStackedColumn", "lineClusteredColumn"}:
        binds = [("X-axis", cat), ("Column Y-axis", val)]
        if val2 in csv_headers:
            binds.append(("Line Y-axis", val2))
        if want_legend:
            binds.append(("Column legend", "Flag"))
        if want_small:
            binds.append(("Small multiples", "SubCategory"))
    elif type_id == "scatter":
        binds = [("X-axis", val), ("Y-axis", val2 if val2 in csv_headers else val), ("Details", cat)]
        if "Share" in csv_headers:
            binds.append(("Size", "Share"))
        if want_legend:
            binds.append(("Legend", "Flag"))
        if want_small:
            binds.append(("Small multiples", "SubCategory"))
    elif type_id in {"pie", "donut"}:
        binds = [("Legend", cat), ("Y-axis", val)]
        if want_legend:
            binds.append(("Details", "Flag"))
    elif type_id == "map":
        if "Country" in csv_headers:
            binds = [("Location", "Country")]
            if "Lat" in csv_headers:
                binds.append(("Latitude", "Lat"))
            if "Lon" in csv_headers:
                binds.append(("Longitude", "Lon"))
        else:
            binds = [("Location", cat)]
        binds.append(("Size", val))
        if want_legend:
            binds.append(("Legend", "Flag"))
    elif type_id in {"filledMap", "shapeMap"}:
        binds = [("Location", "Country" if "Country" in csv_headers else cat), ("Values", val)]
        if want_legend:
            binds.append(("Legend", "Flag"))
    elif type_id == "gauge":
        binds = [("Value", val)]
        if shape != "H1" and val2 in csv_headers:
            binds.append(("Target", val2))
    elif type_id == "kpi":
        binds = [("Indicator", val)]
        if "Date" in csv_headers:
            binds.append(("Trend axis", "Date"))
        if shape != "H1" and val2 in csv_headers:
            binds.append(("Target goals", val2))
    elif type_id == "card":
        binds = [("Fields", val)]
    elif type_id == "multiRowCard":
        binds = [("Fields", cat), ("Fields", val)]
    elif type_id == "slicer":
        binds = [("Fields", cat)]
    elif type_id == "table":
        binds = [("Fields", cat), ("Fields", val)]
    elif type_id == "matrix":
        binds = [("Rows", cat), ("Values", val)]
        if want_legend:
            binds.append(("Columns", "Flag"))
    if want_tooltip and type_id != "slicer":
        binds.append(("Tooltips", "Label"))
    return binds


# ----------------------------------------------------------------------------------------------------------- number comparison


_NUM_RE = re.compile(r"^\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*([KMB%])?\s*$")


def parse_display_number(text: str) -> dict[str, Any] | None:
    """Parse a displayed number (`1,430,248.48`, `229.1K`, `1.43M`, `16.0%`) and its rounding step."""
    cleaned = str(text or "").replace("\u2212", "-").strip()
    if not cleaned or cleaned in ("—", "-", "(Blank)", "nan", "NaN"):
        return None
    m = _NUM_RE.match(cleaned)
    if not m:
        return None
    num_str = m.group(1).replace(",", "")
    suffix = m.group(2) or ""
    scale = {"": 1.0, "K": 1e3, "M": 1e6, "B": 1e9, "%": 1.0}[suffix]
    raw_val = float(num_str)
    if not math.isfinite(raw_val):
        return None
    decimals = len(num_str.split(".", 1)[1]) if "." in num_str else 0
    step = (10.0 ** (-decimals)) * scale
    kind = "percent" if suffix == "%" else ("compact" if suffix in ("K", "M", "B") else "fixed")
    return {
        "value": raw_val * scale,
        "raw": raw_val,
        "suffix": suffix,
        "decimals": decimals,
        "step": step,
        "kind": kind,
        "text": cleaned,
    }


def compare_number(shown_text: str, ref_value: float, *, exact_expected: bool = False) -> tuple[bool, str, str]:
    """Compare a displayed number with `ref_value` within 1e-9 relative or the visual's stated rounding.

    Returns `(ok, detail, rounding_note)`.
    """
    parsed = parse_display_number(shown_text)
    if parsed is None:
        return False, f"unparseable number {shown_text!r} (expected {ref_value:g})", ""
    val = parsed["value"]
    rel_tol = 1e-9 * max(1.0, abs(ref_value), abs(val))
    if abs(val - ref_value) <= rel_tol:
        return True, "", ""
    if parsed["kind"] in ("compact", "percent") or (not exact_expected and parsed["decimals"] <= 2):
        half_step = 0.500001 * parsed["step"]
        if abs(val - ref_value) <= half_step + rel_tol:
            unit = f"{10.0 ** (-parsed['decimals']):g}{parsed['suffix']}"
            note = f"rounded to {unit} (±{half_step:g})"
            return True, "", note
    return False, f"shown {shown_text!r} ({val:g}) != ref {ref_value:g}", ""


def zero_compare_gate(status: str, reason: str, compared: int) -> tuple[str, str]:
    """A number check that compared no value at all is NOT-DRIVEN, never PASS (shared by every read path)."""
    if status == "PASS" and compared <= 0:
        return "NOT-DRIVEN", "nothing compared"
    return status, reason


def tooltip_value(tooltip: dict[str, str], col: str) -> str:
    """Tooltip value of a field; stacked and 100% types name the row `Value1 (Value1)`."""
    for key in (col, f"{col} ({col})"):
        if tooltip.get(key):
            return tooltip[key]
    return ""


MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December")


def drill_mark_refs(levels: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    """Reference values keyed like the drill marks: `drill next level` sums `Qtr 1` / `January` over all years."""
    quarters: dict[str, float] = defaultdict(float)
    months: dict[str, float] = defaultdict(float)
    for key, val in levels["quarter"].items():
        quarters[f"Qtr {key[-1]}"] += val
    for key, val in levels["month"].items():
        months[MONTH_NAMES[int(key[-2:]) - 1]] += val
    return {"year": dict(levels["year"]), "quarter": dict(quarters), "month": dict(months)}


def check_data_labels(type_id: str, labels: list[str], py_map: dict[str, float], py_map2: dict[str, float] | None,
                      total: float, single_total: float) -> dict[str, Any]:
    """Compare drawn data labels with plain-Python sums.

    `compared` counts data labels checked; `unmatched` are wrong numbers; `not_compared` are percent labels that
    match no percent-of-total, or labels whose series cannot be told apart.
    """
    out: dict[str, Any] = {"compared": 0, "unmatched": [], "not_compared": [], "notes": [], "missing": []}

    def match(label: str, targets: list[float]) -> bool:
        for tgt in targets:
            ok, _, note = compare_number(label, tgt)
            if ok:
                if note:
                    out["notes"].append(note)
                return True
        return False

    def plain(subset: list[str], targets: list[float]) -> None:
        for label in subset:
            if parse_display_number(label) is not None:
                out["compared"] += 1
            if not match(label, targets):
                out["unmatched"].append(label)

    if type_id in {"gauge", "kpi"}:
        plain(labels[:1], [single_total])  # the rest are min / max / target labels, not the value
    elif type_id in {"lineStackedColumn", "lineClusteredColumn"} and py_map2 is not None:
        n = len(py_map)
        if 0 < len(labels) < n + len(py_map2):  # OI-434: the app leaves out a combo label that has no room
            plain(labels, [*py_map.values(), *py_map2.values()])
            out["thinned"] = f"{len(labels)} of {n + len(py_map2)} data labels drawn"
            floor = math.ceil((n + len(py_map2)) / 2)  # from the data alone: thinning must leave at least half
            if len(labels) < floor:
                out["missing"].append(f"only {len(labels)} of {n + len(py_map2)} data labels drawn, at least {floor} expected")
        elif len(labels) != n + len(py_map2):
            out["not_compared"] = list(labels)  # column labels are drawn first, then line labels
        else:
            plain(labels[:n], list(py_map.values()))
            plain(labels[n:], list(py_map2.values()))
    elif type_id in PERCENT_TYPES:
        # one series: each 100% bar is 100 % of its category; pie / donut slices are shares of the grand total
        shares = [100.0 * v / total for v in py_map.values()] if type_id in {"pie", "donut"} else [100.0]
        if type_id in {"pie", "donut"}:  # every slice of 6 % or more has its own percent label
            left = [x for x in labels if str(x).strip().endswith("%")]
            for share in sorted((v for v in shares if v >= 6.0), reverse=True):
                found = next((x for x in left if compare_number(x, share)[0]), None)
                if found is None:
                    out["missing"].append(f"no label for the {share:.0f}% slice")
                else:
                    left.remove(found)
        for label in labels:
            parsed = parse_display_number(label)
            if parsed is not None and parsed["kind"] == "percent":
                if match(label, shares):
                    out["compared"] += 1
                else:
                    out["not_compared"].append(label)
            elif type_id in {"pie", "donut"} and match(label, [total]):
                continue  # the donut centre total is not a slice data label
            else:
                plain([label], list(py_map.values()))
    else:
        plain(labels, list(py_map.values()))
    return out


def scatter_panel_points(rows: list[dict[str, str]], panel_col: str, detail_col: str, x_col: str, y_col: str) -> dict[str, int]:
    """Points per small-multiple panel of a scatter: one per detail value that has both an X and a Y value."""
    have: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in rows:
        key = (str(row.get(panel_col, "")), str(row.get(detail_col, "")))
        have[key].update(col for col in (x_col, y_col) if str(row.get(col, "")) != "")
    counts: dict[str, int] = defaultdict(int)
    for (panel, _detail), cols in have.items():
        if cols >= {x_col, y_col}:
            counts[panel] += 1
    return dict(counts)


def check_panel_points(drawn: dict[str, int], want: dict[str, int], more: int = 0) -> list[str]:
    """Each drawn panel has its own points; drawn panels plus the card's "+N more" cover every panel of the rows."""
    expected = {normalize_cat(k): v for k, v in want.items()}
    wrong = [f"panel {title!r} draws {n} points, expected {expected.get(normalize_cat(title), 0)}"
             for title, n in drawn.items() if n != expected.get(normalize_cat(title), 0)]
    if len(drawn) + more != len(want):  # OI-742: a "+N more" count that is too high is as wrong as one too low
        fault = "a panel is missing" if len(drawn) + more < len(want) else "a panel count is wrong"
        wrong.append(f"{fault}: {len(drawn)} drawn and +{more} more, expected {len(want)} panels")
    return wrong


def shows_years(shown: list[Any]) -> bool:
    """A date field is read by year only where the visual shows years; full dates are compared date by date."""
    texts = [str(x).strip() for x in shown if str(x).strip()]
    return bool(texts) and all(len(x) == 4 and x.isdigit() for x in texts)


def blank_free_items(items: list[dict[str, str]], rows: list[dict[str, str]], cat_col: str, want: dict[str, float]) -> list[dict[str, str]]:
    """Without the tiles that rightly show no number: a category of the rows with no value at all (a date whose value is blank)."""
    cats = {normalize_cat(str(row.get(cat_col, ""))) for row in rows}
    return [item for item in items if parse_display_number(item.get("value", "")) is not None
            or (key := normalize_cat(item.get("title", ""))) in want or key not in cats]


def check_picked_rows(table_rows: list[list[str]], rows: list[dict[str, str]], pick_col: str, picks: list[str]) -> list[str]:
    """The helper Table(Category, Value1) after a pick on another column: every category of the picked rows, with their sum."""
    sums: dict[str, float] = defaultdict(float)
    for row in rows:
        if str(row.get(pick_col, "")) in picks and str(row.get("Value1", "")) != "":
            sums[normalize_cat(str(row.get("Category", "")))] += float(row["Value1"])
    shown = {normalize_cat(r[0]): (parse_display_number(r[1]) or {}).get("value") for r in table_rows if len(r) > 1}
    if set(shown) != set(sums):
        return [f"rows {sorted(shown)}, expected {sorted(sums)} for {', '.join(picks)}"]
    return [f"{cat!r} is {got}, plain Python {round(sums[cat], 2)} for {', '.join(picks)}"
            for cat, got in shown.items() if got is None or abs(got - sums[cat]) > 0.011]


def _cut_label_matches(label: str, category: str) -> bool:
    for dots in ("\u2026", "..."):
        if label.endswith(dots):
            return (category or "(Blank)").startswith(label[:-len(dots)])
    return normalize_cat(label) == category


def check_axis(readout: dict[str, Any], py_map: dict[str, float], cat_col: str, val_col: str) -> tuple[int, list[str]]:
    """Axis titles are on and name the two fields; tick texts fit the category names and the value range."""
    diffs: list[str] = []
    compared = 0
    titles = []
    for axis in ("x", "y"):
        if readout.get(f"show_{axis}_title"):
            titles.append(str(readout.get(f"{axis}_title") or ""))
    if not titles:
        diffs.append("axis titles not on after the toggle")
    for title in titles:
        if cat_col not in title and val_col not in title:
            diffs.append(f"axis title {title!r} names neither {cat_col} nor {val_col}")
    if len(titles) == 2 and not (any(cat_col in t for t in titles) and any(val_col in t for t in titles)):
        diffs.append(f"axis titles {titles} do not name both {cat_col} and {val_col}")

    ticks = [p["value"] for p in map(parse_display_number, readout.get("value_ticks") or []) if p]
    if ticks and py_map:
        lo, hi = min(0.0, min(py_map.values())), max(py_map.values())
        compared += len(ticks)
        if min(ticks) > lo or not hi <= max(ticks) <= 2 * hi:
            diffs.append(f"value ticks {min(ticks):g}..{max(ticks):g} do not fit values {lo:g}..{hi:g}")

    labels = [str(x) for x in (readout.get("axis_labels") or []) if x != ""]
    if labels:
        for label in labels:
            compared += 1
            found = sum(_cut_label_matches(label, c) for c in py_map)
            if not found:
                diffs.append(f"axis label {label!r} is no category")
            elif found > 1 and label.endswith(("\u2026", "...")):
                diffs.append(f"axis label {label!r} is the start of {found} categories")
        absent = [c for c in py_map if c and not any(_cut_label_matches(x, c) for x in labels)]
        if absent:
            diffs.append(f"categories without an axis label: {absent}")
    return compared, diffs


def iso_date_key(text: str) -> str:
    """The DAX query writes a date key as m/d/yyyy, the CSV as yyyy-mm-dd: the same day is the same key."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})(?: 12:00:00 AM)?", text)
    return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else text


def normalize_cat(label: Any) -> str:
    text = str(label or "")
    return iso_date_key("" if text in ("", "(Blank)") else text)


# ----------------------------------------------------------------------------------------------------------- references (Python + DAX)


class RefModel:
    """Plain-Python CSV reference AND separate windowless StudioController DAX engine reference for one CSV."""

    def __init__(self, csv_path: Path, expected_json: dict[str, Any] | None = None, *, with_dax: bool = True) -> None:
        self.csv_path = csv_path
        with csv_path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            self.headers = list(reader.fieldnames or [])
            self.rows = list(reader)
        self.expected_entry = (expected_json or {}).get(csv_path.name)
        self.py_cache: dict[tuple[str, ...], Any] = {}
        self.dax_cache: dict[tuple[str, ...], Any] = {}
        self.dax_errors: dict[tuple[str, ...], str] = {}
        self._ctrl = None
        self._tmp = None
        self._table_name = ""
        self._table_id = ""
        if with_dax:
            self._init_dax()

    def _init_dax(self) -> None:
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication

        from analytics_studio.controller import StudioController
        from analytics_studio.file_import import parse_file

        app = QApplication.instance() or QApplication(["chart_option_hunt_ref"])
        self._tmp = tempfile.TemporaryDirectory(prefix="chart_hunt_dax_")
        settings = QSettings(str(Path(self._tmp.name) / "ref.ini"), QSettings.Format.IniFormat)
        self._ctrl = StudioController(app, settings)
        if not self._ctrl._commit_import(self.csv_path, parse_file(self.csv_path)):
            raise RuntimeError(f"RefModel failed to import {self.csv_path}")
        self._table_name = self._ctrl._active_model_table_name()
        self._table_id = self._ctrl._active_model_table_id()
        self._table_ctx = self._ctrl._measure_table_context()

    def close(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None
        self._ctrl = None

    def _eval_dax(self, expr: str) -> Any:
        from analytics_studio.measures import evaluate_measures

        ctx = self._table_ctx
        res = evaluate_measures(
            [{"name": "RefQ", "expression": expr}],
            ctx[0]["rows"],
            ctx[0]["headers"],
            self._table_name,
            measure_names=["RefQ"],
            table_context=ctx,
            active_table_id=self._table_id,
        )
        return res["RefQ"]

    def py_total(self, val_col: str) -> float:
        key = ("total", val_col)
        if key not in self.py_cache:
            total = 0.0
            for row in self.rows:
                raw = row.get(val_col, "")
                if raw != "":
                    total += float(raw)
            self.py_cache[key] = total
        return self.py_cache[key]

    def dax_total(self, val_col: str) -> float | None:
        key = ("total", val_col)
        if key in self.dax_cache:
            return self.dax_cache[key]
        if self._ctrl is None:
            return None
        try:
            raw = self._eval_dax(f"SUM({self._table_name}[{val_col}])")
            val = 0.0 if raw is None else float(raw)
            self.dax_cache[key] = val
            return val
        except Exception as exc:  # noqa: BLE001
            self.dax_errors[key] = f"{type(exc).__name__}: {exc}"
            return None

    def py_grouped(self, cat_col: str, val_col: str) -> dict[str, float]:
        key = ("grouped", cat_col, val_col)
        if key not in self.py_cache:
            sums: dict[str, float] = defaultdict(float)
            has_val: dict[str, bool] = defaultdict(bool)
            for row in self.rows:
                k = str(row.get(cat_col, ""))
                raw = row.get(val_col, "")
                if raw != "":
                    sums[k] += float(raw)
                    has_val[k] = True
                else:
                    sums.setdefault(k, 0.0)
            self.py_cache[key] = {k: sums[k] for k in sorted(sums) if has_val[k]}
        return self.py_cache[key]

    def dax_grouped(self, cat_col: str, val_col: str) -> dict[str, float] | None:
        key = ("grouped", cat_col, val_col)
        if key in self.dax_cache:
            return self.dax_cache[key]
        if self._ctrl is None:
            return None
        try:
            expr = f'TOCSV(SUMMARIZECOLUMNS({self._table_name}[{cat_col}], "v", SUM({self._table_name}[{val_col}])), 10000)'
            csv_text = str(self._eval_dax(expr))
            rows = list(csv.reader(csv_text.splitlines()))
            out: dict[str, float] = {}
            for r in rows[1:]:
                if len(r) < 2 or r[1] == "":
                    continue
                out[iso_date_key(r[0])] = float(r[1])
            self.dax_cache[key] = out
            return out
        except Exception as exc:  # noqa: BLE001
            self.dax_errors[key] = f"{type(exc).__name__}: {exc}"
            return None

    def py_grouped2(self, col1: str, col2: str, val_col: str) -> dict[tuple[str, str], float]:
        key = ("grouped2", col1, col2, val_col)
        if key not in self.py_cache:
            sums: dict[tuple[str, str], float] = defaultdict(float)
            has_val: dict[tuple[str, str], bool] = defaultdict(bool)
            for row in self.rows:
                k = (str(row.get(col1, "")), str(row.get(col2, "")))
                raw = row.get(val_col, "")
                if raw != "":
                    sums[k] += float(raw)
                    has_val[k] = True
            self.py_cache[key] = {k: sums[k] for k in sorted(sums) if has_val[k]}
        return self.py_cache[key]

    def dax_grouped2(self, col1: str, col2: str, val_col: str) -> dict[tuple[str, str], float] | None:
        key = ("grouped2", col1, col2, val_col)
        if key in self.dax_cache:
            return self.dax_cache[key]
        if self._ctrl is None:
            return None
        try:
            expr = (f'TOCSV(SUMMARIZECOLUMNS({self._table_name}[{col1}], {self._table_name}[{col2}], '
                    f'"v", SUM({self._table_name}[{val_col}])), 10000)')
            csv_text = str(self._eval_dax(expr))
            rows = list(csv.reader(csv_text.splitlines()))
            out: dict[tuple[str, str], float] = {}
            for r in rows[1:]:
                if len(r) < 3 or r[2] == "":
                    continue
                k2 = r[1].lower() if r[1] in ("TRUE", "FALSE") else r[1]
                out[(r[0], k2)] = float(r[2])
            self.dax_cache[key] = out
            return out
        except Exception as exc:  # noqa: BLE001
            self.dax_errors[key] = f"{type(exc).__name__}: {exc}"
            return None

    def py_date_levels(self, val_col: str) -> dict[str, dict[str, float]]:
        key = ("dates", val_col)
        if key not in self.py_cache:
            years: dict[str, float] = defaultdict(float)
            quarters: dict[str, float] = defaultdict(float)
            months: dict[str, float] = defaultdict(float)
            for row in self.rows:
                raw = row.get(val_col, "")
                d_str = row.get("Date", "")
                if raw == "" or len(d_str) < 7:
                    continue
                v = float(raw)
                y = d_str[:4]
                m = int(d_str[5:7])
                q = (m - 1) // 3 + 1
                years[y] += v
                quarters[f"{y} Q{q}"] += v
                months[d_str[:7]] += v
            self.py_cache[key] = {"year": dict(years), "quarter": dict(quarters), "month": dict(months)}
        return self.py_cache[key]

    def dax_date_levels(self, val_col: str) -> dict[str, dict[str, float]] | None:
        key = ("dates", val_col)
        if key in self.dax_cache:
            return self.dax_cache[key]
        raw_dates = self.dax_grouped("Date", val_col)
        if raw_dates is None:
            return None
        years: dict[str, float] = defaultdict(float)
        quarters: dict[str, float] = defaultdict(float)
        months: dict[str, float] = defaultdict(float)
        for d_str, v in raw_dates.items():
            # TOCSV prints dates as M/D/YYYY or YYYY-MM-DD
            if "/" in d_str:
                mm, _dd, yyyy = d_str.split("/")
                y, m = yyyy, int(mm)
            else:
                y, m = d_str[:4], int(d_str[5:7])
            q = (m - 1) // 3 + 1
            years[y] += v
            quarters[f"{y} Q{q}"] += v
            months[f"{y}-{m:02d}"] += v
        self.dax_cache[key] = {"year": dict(years), "quarter": dict(quarters), "month": dict(months)}
        return self.dax_cache[key]

    def compare_refs(self, py_map: dict[Any, float], dax_map: dict[Any, float] | None) -> list[str]:
        """Return any differences between plain Python `(a)` and DAX engine `(b)`."""
        if dax_map is None:
            return ["dax-ref: DAX engine evaluation failed"]
        diffs: list[str] = []
        all_keys = set(py_map) | set(dax_map)
        for k in sorted(all_keys, key=str):
            if k not in py_map:
                diffs.append(f"dax-ref: extra key {k!r} in DAX ({dax_map[k]:g})")
            elif k not in dax_map:
                diffs.append(f"dax-ref: missing key {k!r} in DAX (py={py_map[k]:g})")
            else:
                a, b = py_map[k], dax_map[k]
                if abs(a - b) > 1e-9 * max(1.0, abs(a), abs(b)):
                    diffs.append(f"dax-ref: key {k!r} py={a:g} != dax={b:g}")
        return diffs


# ----------------------------------------------------------------------------------------------------------- tree & snapshot helpers


def walk_tree(nodes: list[dict[str, Any]]):
    for node in nodes:
        yield node
        yield from walk_tree(node.get("children") or [])


def find_card_node(tree: list[dict[str, Any]]) -> dict[str, Any] | None:
    for node in walk_tree(tree):
        name = node.get("objectName") or ""
        if name.startswith(CARD_PREFIXES) and node.get("visible", True):
            return node
    return None


def find_visual_cards(tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        node for node in walk_tree(tree)
        if (node.get("objectName") or "").startswith(CARD_PREFIXES) and node.get("visible", True)
        and "::" not in (node.get("objectName") or "")
    ]


def find_canvas_node(card_node: dict[str, Any]) -> dict[str, Any] | None:
    for node in walk_tree([card_node]):
        if (node.get("objectName") or "").startswith("chartCanvas_"):
            return node
    return None


def parse_canvas_marks(canvas_node: dict[str, Any] | None) -> list[tuple[str, int, int]]:
    if not canvas_node:
        return []
    out: list[tuple[str, int, int]] = []
    for raw in canvas_node.get("drawn") or []:
        m = re.match(r"^mark\[(.*)\]@(-?\d+),(-?\d+)$", str(raw))
        if m:
            out.append((m.group(1), int(m.group(2)), int(m.group(3))))
    if not out:
        for bar in canvas_node.get("bars") or []:
            r = bar.get("rect") or []
            if len(r) == 4 and r[2] > 0 and r[3] > 0:
                out.append((str(bar.get("label", "")), r[0] + r[2] // 2, r[1] + r[3] // 2))
    return out


def table_texts(card_node: dict[str, Any]) -> dict[str, Any]:
    """Read visible header, row cell, and total texts from a TableCard / MatrixCard node."""
    headers: list[str] = []
    cells_by_row: dict[int, list[tuple[int, str]]] = defaultdict(list)
    totals: list[str] = []
    for node in walk_tree([card_node]):
        name = node.get("objectName") or ""
        if name.startswith("tableHeaderCell_"):
            txt = next((c.get("text", "") for c in walk_tree([node])
                        if str(c.get("class", "")).startswith("QQuickText") and c.get("text")), node.get("text", ""))
            headers.append(txt)
        elif name.startswith("tableCell_"):
            m = re.search(r"_(\d+)_(\d+)$", name)
            if m:
                r_idx, c_idx = int(m.group(1)), int(m.group(2))
                txt = next((c.get("text", "") for c in walk_tree([node])
                            if str(c.get("class", "")).startswith("QQuickText")), "")
                cells_by_row[r_idx].append((c_idx, txt))
        elif name.startswith("tableTotal_"):
            for c in walk_tree([node]):
                if str(c.get("class", "")).startswith("QQuickText"):
                    totals.append(c.get("text", ""))
    rows = [[txt for _, txt in sorted(cells_by_row[r])] for r in sorted(cells_by_row)]
    return {"headers": headers, "rows": rows, "totals": totals}


def card_visual_texts(card_node: dict[str, Any]) -> list[dict[str, str]]:
    """Read tile or multi-row values & labels from a CardVisual node."""
    items: list[dict[str, str]] = []
    by_tile: dict[str, dict[str, str]] = defaultdict(dict)
    titles: dict[str, str] = {}
    for node in walk_tree([card_node]):
        name = node.get("objectName") or ""
        txt = node.get("text", "")
        if name.startswith("cardTileValue_"):
            idx = name.rsplit("_", 1)[-1]
            by_tile[idx]["value"] = txt
        elif name.startswith("cardTileLabel_"):
            idx = name.rsplit("_", 1)[-1]
            by_tile[idx]["label"] = txt
        elif name.startswith("multiRowTitle_"):
            idx = name.rsplit("_", 1)[-1]
            titles[idx] = txt
        elif name.startswith("multiRowValue_"):
            parts = name.rsplit("_", 2)
            by_tile[f"row_{parts[-2]}_{parts[-1]}"]["value"] = txt
        elif name.startswith("multiRowLabel_"):
            parts = name.rsplit("_", 2)
            by_tile[f"row_{parts[-2]}_{parts[-1]}"]["label"] = txt
    for k in sorted(by_tile):
        item = by_tile[k]
        if k.startswith("row_") and k.split("_")[1] in titles:
            item["title"] = titles[k.split("_")[1]]
        items.append(item)
    return items


def shown_texts(card_node: dict[str, Any]) -> list[str]:
    """Every text on screen inside the card, in tree order."""
    return [str(n["text"]) for n in walk_tree([card_node])
            if str(n.get("class", "")).startswith("QQuickText") and n.get("text") and n.get("visible", True)]


def slicer_items_from_tree(card_node: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for node in walk_tree([card_node]):
        if str(node.get("class", "")).startswith("QQuickText") and node.get("text"):
            out.append(str(node["text"]))
    return out


def check_slicer_items(tree: list[dict[str, Any]], values: list[str]) -> tuple[list[str], list[str]]:
    """The item texts of the slicer list against the distinct values of its column; (items shown, differences).

    The list is not inside the chart card, so it is looked up in the whole tree. A blank value is "" or "(Blank)".
    Rows scrolled out of the list are not required."""
    want = {v.strip() for v in values}
    box = next((n for n in walk_tree(tree) if str(n.get("objectName") or "").startswith("slicerList_")
                and n.get("visible", True)), None)
    rows = [n for n in walk_tree([box] if box else []) if str(n.get("class", "")).startswith("QQuickText")
            and n.get("visible", True) and n.get("text") != "Select all"]
    rows.sort(key=lambda n: n["geometry"][1])
    items = [str(n.get("text") or "") for n in rows]
    got = ["" if i.strip() == "(Blank)" else i.strip() for i in items]
    if not got:
        return items, [f"slicer lists no items, the column has {len(want)}"]
    diffs = [f"slicer item {g!r} is no value of the column" for g in got if g not in want]
    if len(set(got)) != len(got):
        diffs.append(f"slicer lists an item twice: {items}")
    pitch = rows[1]["geometry"][1] - rows[0]["geometry"][1] if len(rows) > 1 else 22
    room = rows[-1]["geometry"][1] + 2 * pitch <= box["geometry"][1] + box["geometry"][3]
    if len(set(got) & want) < len(want) and room:
        diffs.append(f"slicer misses {sorted(want - set(got))}")
    return items, diffs


# ----------------------------------------------------------------------------------------------------------- pixel checks


def run_pixel_checks(driver, png_path: Path, card_name: str, type_id: str, card_snap_text: str) -> dict[str, Any]:
    """Run pixel checks: ink fraction (not empty), no clipped title/text, contrast in this palette."""
    from PySide6.QtGui import QImage
    from analytics_studio.drive import pixels

    driver.shot(png_path, target=f"name={card_name}")
    rgb = pixels.to_rgb(QImage(str(png_path)))
    ink = pixels.ink_fraction(rgb)
    empty_msg = next((msg for msg in EMPTY_MESSAGES if msg in card_snap_text), None)
    snap_full = driver.snapshot(scope=f"name={card_name}", contrast=True)
    findings = snap_full.get("findings") or []
    clipped = [f for f in findings if f.get("kind") == "clipped_text"]
    clipped_title = [f for f in clipped if f.get("objectName") == "chartTitleText"]
    low_contrast = [f for f in findings if f.get("kind") == "low_contrast"]
    marks = sum(int(n) for n in re.findall(r" marks=(\d+)", card_snap_text))
    not_empty = (ink > ink_floor(type_id)) and (empty_msg is None) and (type_id in NO_CANVAS_TYPES or marks > 0)
    return {
        "png": str(png_path),
        "ink": round(ink, 4),
        "ink_floor": ink_floor(type_id),
        "marks": marks,
        "empty_msg": empty_msg,
        "not_empty": not_empty,
        "clipped_count": len(clipped),
        "clipped_title": len(clipped_title) > 0,
        "low_contrast_count": len(low_contrast),
        "low_contrast_sample": [
            f"{f.get('objectName') or f.get('text')}: {f.get('evidence', {}).get('ratio')}:1"
            for f in low_contrast[:3]
        ],
    }


# ----------------------------------------------------------------------------------------------------------- driver session


class ChartHunt:
    def __init__(self, data_dir: Path, out_dir: Path, palette: str, shots_only: bool = False) -> None:
        self.data_dir = data_dir
        self.out_dir = out_dir
        self.palette = palette
        self.shots_only = shots_only
        self.driver = None
        self.csv_name: str | None = None
        self.enabled_types: set[str] = set()
        self.ref_cache: dict[str, RefModel] = {}
        self.page_counter = 1
        self.compared = 0  # numbers compared in the current cell

    def get_ref(self, csv_name: str) -> RefModel:
        if csv_name not in self.ref_cache:
            exp_path = self.data_dir / "expected.json"
            exp_json = json.loads(exp_path.read_text(encoding="utf-8")) if exp_path.exists() else None
            self.ref_cache[csv_name] = RefModel(self.data_dir / csv_name, exp_json, with_dax=not self.shots_only)
        return self.ref_cache[csv_name]

    def close_refs(self) -> None:
        for ref in self.ref_cache.values():
            ref.close()
        self.ref_cache.clear()

    def start_session(self, csv_name: str) -> None:
        from journeys import common, j06_chart_types_legend as j06
        from studio_drive import StudioDriver

        self.stop_session()
        app_out = self.out_dir / "_app" / f"{Path(csv_name).stem}_{self.palette}"
        d = StudioDriver(palette=self.palette, out=app_out)
        d.start()
        d.resize(*WINDOW_SIZE)
        common.open_csv(d, self.data_dir / csv_name)
        d.click("name=navigatorLoadButton")
        d.wait("idle", timeout=60)
        d.click("name=workspaceNavigationButton_Report")
        d.wait("idle")
        self.enabled_types = set(j06.enabled_types(common.text_of(d)))
        self.driver = d
        self.csv_name = csv_name
        self.page_counter = 1

    def stop_session(self) -> None:
        if self.driver is not None:
            try:
                self.driver.stop()
            except Exception:  # noqa: BLE001
                pass
            self.driver = None
            self.csv_name = None

    def new_clean_page(self, clicks: list[str]) -> None:
        """Open a fresh report page and remove the old page so tabs never pile up."""
        from studio_drive import DriveError

        d = self.driver
        assert d is not None
        tree = d.snapshot(json=True)["tree"]
        old_tabs = [n["objectName"] for n in walk_tree(tree) if (n.get("objectName") or "").startswith("reportPageTab_")]
        d.click("name=addReportPageButton")
        d.wait("idle")
        clicks.append("click addReportPageButton")
        self.page_counter += 1
        if len(old_tabs) >= 1:
            old_tab = old_tabs[0]
            try:
                d.click(f"name={old_tab} index=0", button="right")
                d.wait("idle")
                d.click("text=Delete index=0")
                d.wait("idle")
            except DriveError:
                try:
                    d.key("Escape")
                    d.wait("idle")
                except DriveError:
                    pass

    def build_visual(self, cell: dict[str, Any], ref: RefModel, clicks: list[str]) -> tuple[str | None, list[str], float]:
        """Click the gallery tile and drag fields from the Fields pane into the wells."""
        from journeys import common

        d = self.driver
        assert d is not None
        type_id = cell["type"]
        # Ensure Build tab is open
        d.click("name=visualTab_build")
        d.wait("idle")
        d.click(f"name=visualTypeButton_{type_id}")
        d.wait("idle")
        clicks.append(f"click visualTypeButton_{type_id}")

        snap_text = common.text_of(d)
        offered_wells = set(re.findall(r"#(visualFieldDrop_\w+)", snap_text))
        recipe = well_recipe(type_id, cell, ref.headers)
        missing_wells: list[str] = []
        t0 = time.monotonic()
        for well_name, field_name in recipe:
            w_loc = well_locator(well_name)
            if w_loc not in offered_wells:
                missing_wells.append(well_name)
                continue
            d.drag(f"name=reportFieldName_{field_name}", f"name={w_loc}")
            clicks.append(f"drag {field_name} -> {well_name}")
        wres = d.wait("idle", timeout=30)
        elapsed = time.monotonic() - t0
        if isinstance(wres, dict) and wres.get("seconds") is not None:
            elapsed = max(elapsed, float(wres["seconds"]))
        return None if missing_wells else "ok", missing_wells, elapsed

    def choose_boundary(self, clicks: list[str]) -> None:
        """regions.geojson from --data through the real button and dialogs, location key `name`."""
        d = self.driver
        assert d is not None
        self.regions = None
        path = self.data_dir / "regions.geojson"
        if not path.exists():
            return
        d.click("name=visualTab_build")
        d.wait("idle")
        d.files(path)
        d.click("name=shapeMapChooseBoundary")
        d.wait("idle")
        d.key("Return")  # the location key question offers `name` first
        d.wait("idle")
        loaded = re.search(r"Loaded (\d+) map boundary region", d.snapshot()["text"])
        self.regions = int(loaded.group(1)) if loaded else None  # None: the app did not say it loaded them
        clicks.append("choose boundary file regions.geojson, key name")

    def read_hover_tooltip(self, canvas_node: dict[str, Any], mark: tuple[str, int, int]) -> dict[str, str] | None:
        """Hover over a mark `(label, x, y)` and read `defaultTooltipName_*` / `defaultTooltipValue_*`."""
        d = self.driver
        assert d is not None
        cname = canvas_node["objectName"]
        cx, cy = canvas_node["geometry"][0], canvas_node["geometry"][1]
        _, mx, my = mark
        d.hover(f"name={cname}", offset=(mx - cx, my - cy))
        time.sleep(0.45)  # tooltipDelay is 300 ms
        d.wait("idle", timeout=10)
        tree = d.snapshot(json=True)["tree"]
        names: dict[int, str] = {}
        values: dict[int, str] = {}
        for n in walk_tree(tree):
            if not n.get("visible", True):
                continue
            oname = n.get("objectName") or ""
            if oname.startswith("defaultTooltipName_"):
                names[int(oname.rsplit("_", 1)[-1])] = str(n.get("text", ""))
            elif oname.startswith("defaultTooltipValue_"):
                values[int(oname.rsplit("_", 1)[-1])] = str(n.get("text", ""))
        if not names:
            return None
        return {names[i]: values.get(i, "") for i in sorted(names)}

    def _compare_cat_value(self, label: str, shown_text: str, py_map: dict[str, float], dax_map: dict[str, float] | None,
                           diffs: list[str], rounding_notes: list[str], *, total: float | None = None,
                           is_percent: bool = False, exact: bool = False) -> None:
        key = normalize_cat(label)
        if key not in py_map:
            diffs.append(f"category {label!r} not in plain Python reference")
            return
        ref_val = py_map[key]
        if parse_display_number(shown_text) is not None:
            self.compared += 1
        if is_percent and total:
            ref_val = 100.0 * ref_val / total
        ok, err, rnote = compare_number(shown_text, ref_val, exact_expected=exact)
        self.eq_py += int(ok and parse_display_number(shown_text) is not None)
        if rnote:
            rounding_notes.append(rnote)
        if not ok:
            diffs.append(f"py[{label!r}]: {err}")
        if dax_map is not None:
            if key not in dax_map:
                diffs.append(f"dax[{label!r}]: missing from DAX reference")
            else:
                d_val = (100.0 * dax_map[key] / total) if (is_percent and total) else dax_map[key]
                ok_d, err_d, _ = compare_number(shown_text, d_val, exact_expected=exact)
                self.eq_dax += int(ok_d and parse_display_number(shown_text) is not None)
                if not ok_d:
                    diffs.append(f"dax[{label!r}]: {err_d}")

    def _check_total(self, shown_text: str, ref_value: float, **kwargs: Any) -> tuple[bool, str, str]:
        if parse_display_number(shown_text) is not None:
            self.compared += 1
        result = compare_number(shown_text, ref_value, **kwargs)
        self.eq_py += int(result[0] and parse_display_number(shown_text) is not None)
        return result

    def _compare_export(self, exported: list[list[str]], cat_col: str, ref: RefModel, diffs: list[str],
                        rounding_notes: list[str]) -> None:
        """Compare every exported Value1 / Value2 cell, found by header name, with the sums per category or year."""
        header = exported[0]
        for col in ("Value1", "Value2"):
            if col not in header:
                continue
            v_idx = header.index(col)
            if cat_col not in header:  # a single-value visual: one row, the grand total
                if len(exported) == 2:
                    ok, err, _ = self._check_total(exported[1][v_idx], ref.py_total(col), exact_expected=True)
                    if not ok:
                        diffs.append(f"export {col}: {err}")
                continue
            c_idx = header.index(cat_col)
            if cat_col == "Date" and shows_years([r[c_idx] for r in exported[1:] if len(r) > c_idx]):
                dax_all = ref.dax_date_levels(col)
                py_map, dax_map = ref.py_date_levels(col)["year"], dax_all["year"] if dax_all else None
            else:
                py_map, dax_map = ref.py_grouped(cat_col, col), ref.dax_grouped(cat_col, col)
            diffs.extend(ref.compare_refs(py_map, dax_map))
            for row in exported[1:30]:
                if len(row) > max(c_idx, v_idx) and row[v_idx] != "":
                    self._compare_cat_value(row[c_idx], row[v_idx], py_map, dax_map, diffs, rounding_notes,
                                            exact=True)

    def _read_and_check_default(self, cell: dict[str, Any], card_node: dict[str, Any], ref: RefModel,
                                clicks: list[str], numbers_shown: dict[str, Any],
                                references: dict[str, Any], diffs: list[str],
                                rounding_notes: list[str]) -> tuple[bool, str]:
        """Read numbers shown by the visual (labels, tooltip, table, card) and compare with Python + DAX."""
        type_id = cell["type"]
        shape = cell.get("shape")
        cat_col = "Country" if type_id in {"map", "filledMap", "shapeMap"} and "Country" in ref.headers else (
            "Date" if shape == "H5" else "Category"
        )
        val_col = "Value2" if shape == "H1" else "Value1"

        py_total = ref.py_total(val_col)
        dax_total = ref.dax_total(val_col)
        references["py_total"] = py_total
        references["dax_total"] = dax_total

        if type_id in {"table", "matrix"}:
            tdata = table_texts(card_node)
            numbers_shown["table"] = tdata
            if not tdata["rows"]:
                return False, "table/matrix shows 0 visible rows in snapshot"
            if cat_col == "Date":
                # Date rows are aggregated by Year by default on charts/matrix or raw dates on table
                py_years = ref.py_date_levels(val_col)["year"]
                dax_years = ref.dax_date_levels(val_col)
                py_map = py_years if any(r[0] in py_years for r in tdata["rows"] if r) else ref.py_grouped(cat_col, val_col)
                dax_map = (dax_years["year"] if dax_years and any(r[0] in py_years for r in tdata["rows"] if r)
                           else ref.dax_grouped(cat_col, val_col))
            else:
                py_map = ref.py_grouped(cat_col, val_col)
                dax_map = ref.dax_grouped(cat_col, val_col)
            diffs.extend(ref.compare_refs(py_map, dax_map))
            for row in tdata["rows"][:20]:
                if len(row) >= 2:
                    self._compare_cat_value(row[0], row[1], py_map, dax_map, diffs, rounding_notes, exact=True)
            if tdata["totals"] and len(tdata["totals"]) >= 2:
                ok_t, err_t, rnote_t = self._check_total(tdata["totals"][-1], py_total, exact_expected=True)
                if rnote_t:
                    rounding_notes.append(rnote_t)
                if not ok_t:
                    diffs.append(f"total py: {err_t}")
            return True, ""

        if type_id in {"card", "multiRowCard"}:
            citems = card_visual_texts(card_node)
            if not citems and type_id == "card":  # no named tile: the first number written on the card
                citems = [{"value": t} for t in shown_texts(card_node) if parse_display_number(t) is not None][:1]
            numbers_shown["card"] = citems
            if not citems:
                return False, f"{type_id} shows no tile/row values in snapshot"
            if type_id == "card":
                shown_val = citems[0].get("value", "")
                ok, err, rnote = self._check_total(shown_val, py_total)
                if rnote:
                    rounding_notes.append(rnote)
                if not ok:
                    diffs.append(f"card py: {err}")
                if dax_total is not None:
                    ok_d, err_d, _ = compare_number(shown_val, dax_total)
                    self.eq_dax += int(ok_d)
                    if not ok_d:
                        diffs.append(f"card dax: {err_d}")
                    elif abs(py_total - dax_total) > 1e-9 * max(1.0, abs(py_total)):
                        diffs.append(f"dax-ref: total py={py_total:g} != dax={dax_total:g}")
            else:
                by_year = cat_col == "Date" and shows_years([item.get("title", "") for item in citems])
                py_map = ref.py_date_levels(val_col)["year"] if by_year else ref.py_grouped(cat_col, val_col)
                dax_map = (ref.dax_date_levels(val_col)["year"] if by_year and ref.dax_date_levels(val_col)
                           else ref.dax_grouped(cat_col, val_col))
                diffs.extend(ref.compare_refs(py_map, dax_map))
                for item in blank_free_items(citems, ref.rows, cat_col, py_map):
                    if "title" in item and "value" in item and val_col in item.get("label", val_col):
                        self._compare_cat_value(item["title"], item["value"], py_map, dax_map, diffs, rounding_notes)
            return True, ""

        if type_id == "slicer":
            s_items, found = check_slicer_items(self.driver.snapshot(json=True)["tree"],
                                                [str(r.get(cat_col) or "") for r in ref.rows])
            numbers_shown["slicer_items"] = s_items
            self.compared += len(s_items)
            self.eq_py += len(s_items) - sum(1 for d in found if d.startswith("slicer item "))
            diffs.extend(found)
            return True, ""

        readout = card_node.get("chart_readout") or {}
        canvas = find_canvas_node(card_node)
        marks = parse_canvas_marks(canvas)
        numbers_shown["value_labels"] = readout.get("value_labels") or []
        numbers_shown["axis_labels"] = readout.get("axis_labels") or []
        numbers_shown["value_ticks"] = readout.get("value_ticks") or []

        if type_id in {"gauge", "kpi"}:
            vlabels = readout.get("value_labels") or []
            if not vlabels:
                return False, f"{type_id} has no value_labels in chart_readout"
            if type_id == "kpi" and "Date" in ref.headers:
                py_years = ref.py_date_levels(val_col)["year"]
                dax_years_all = ref.dax_date_levels(val_col)
                dax_years = dax_years_all["year"] if dax_years_all else None
                diffs.extend(ref.compare_refs(py_years, dax_years))
                latest_y = max(py_years)
                kpi_py = py_years[latest_y]
                kpi_dax = dax_years[latest_y] if dax_years and latest_y in dax_years else None
                references["py_kpi_latest"] = {latest_y: kpi_py}
            else:
                kpi_py, kpi_dax = py_total, dax_total
            ok, err, rnote = self._check_total(vlabels[0], kpi_py)
            if rnote:
                rounding_notes.append(rnote)
            if not ok:
                diffs.append(f"{type_id} py: {err}")
            if kpi_dax is not None:
                ok_d, err_d, _ = compare_number(vlabels[0], kpi_dax)
                self.eq_dax += int(ok_d)
                if not ok_d:
                    diffs.append(f"{type_id} dax: {err_d}")
            return True, ""

        # Hover tooltip on up to 3 marks for charts that support defaultTooltip
        if canvas and marks:
            py_map = ref.py_date_levels(val_col)["year"] if cat_col == "Date" else ref.py_grouped(cat_col, val_col)
            dax_map = (ref.dax_date_levels(val_col)["year"] if cat_col == "Date" and ref.dax_date_levels(val_col)
                       else ref.dax_grouped(cat_col, val_col))
            diffs.extend(ref.compare_refs(py_map, dax_map))
            tooltips: list[dict[str, str]] = []
            for mark in marks[:3]:
                tt = self.read_hover_tooltip(canvas, mark)
                if tt:
                    clicks.append(f"hover {mark[0]}")
                    tooltips.append(tt)
                    cat_shown = tt.get(cat_col, mark[0])
                    val_shown = tooltip_value(tt, val_col)
                    if val_shown:
                        self._compare_cat_value(cat_shown, val_shown, py_map, dax_map, diffs, rounding_notes, exact=True)
            numbers_shown["tooltips"] = tooltips
            if tooltips:
                return True, ""

        # Fallback: Export data if supported when hover tooltip is not offered (e.g., combo, ribbon, waterfall, funnel, treemap, scatter, map)
        if type_id in {"lineStackedColumn", "lineClusteredColumn", "ribbon", "waterfall", "funnel", "treemap", "scatter", "map",
                       "stackedArea", "area100"}:
            exported = self._try_export(cell["id"], clicks)
            if exported is not None:
                numbers_shown["export_rows"] = len(exported) - 1
                if exported:
                    if type_id == "scatter":
                        header = exported[0]  # Value1 and Value2 are both plotted: compare both per category
                        if "Value1" not in header or "Value2" not in header:
                            diffs.append(f"scatter export lacks Value1/Value2: {header}")
                    # a 100 % chart exports the underlying sums, not the shares
                    self._compare_export(exported, cat_col, ref, diffs, rounding_notes)
                return True, ""

        # If data labels were drawn (e.g. pie/donut/etc.), check them
        if readout.get("value_labels"):
            return True, ""
        return False, f"{type_id}: no hover tooltip, readable labels or export data available to verify values"

    def _check_drawn_total(self, cell: dict[str, Any], ref: RefModel, clicks: list[str], references: dict[str, Any],
                           diffs: list[str]) -> None:
        """OI-434: the points of the visual (its Export data) add up to the plain-Python sum of the rows. It only adds
        differences: `compared` is left alone, so a cell that showed no value cannot pass because of this."""
        type_id = cell["type"]
        if type_id not in DRAWN_TOTAL_TYPES:
            if type_id in NO_DRAWN_TOTAL:
                references["drawn_total"] = f"not totalled: {NO_DRAWN_TOTAL[type_id]}"
            return
        exported = self._try_export(cell["id"], clicks)
        if not exported:
            references["drawn_total"] = "not totalled: Export data gave no file"
            return
        header, totals = exported[0], {}
        for col in ("Value1", "Value2"):
            if col not in header:
                continue
            i = header.index(col)
            cells = [row[i] for row in exported[1:] if len(row) > i and row[i] != ""]
            try:
                totals[col] = sum(float(text.replace(",", "")) for text in cells)
            except ValueError:
                diffs.append(f"export {col} holds a cell that is not a number")
                continue
            want = ref.py_total(col)
            if abs(totals[col] - want) > max(0.005, 1e-9 * abs(want)):  # half a cent: values have two decimals
                diffs.append(f"total of the drawn {col} points is {totals[col]:.10g}, the rows add up to {want:.10g}")
        references["drawn_total"] = totals or f"not totalled: no value column in the export {header}"

    def _try_export(self, cell_id: str, clicks: list[str]) -> list[list[str]] | None:
        from studio_drive import DriveError

        d = self.driver
        assert d is not None
        export_dir = self.out_dir / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        export_path = export_dir / f"{cell_id}.csv"
        export_path.unlink(missing_ok=True)  # never judge the file of an earlier run
        try:
            d.click("name=visualHeader_more")
            d.wait("idle")
            snap = d.snapshot()["text"]
            line = next((ln for ln in snap.splitlines() if "visualHeader_exportData" in ln), "")
            if not line or " disabled" in line:
                d.key("Escape")
                d.wait("idle")
                return None
            d.files(export_path)
            d.click("name=visualHeader_exportData")
            d.wait("idle", timeout=15)
            clicks.append("export data")
            if export_path.exists():
                return list(csv.reader(export_path.read_text(encoding="utf-8-sig").splitlines()))
        except DriveError:
            try:
                d.key("Escape")
            except DriveError:
                pass
        return None

    def _drive_part_o_option(self, cell: dict[str, Any], card_name: str, ref: RefModel, clicks: list[str],
                             numbers_shown: dict[str, Any], references: dict[str, Any], diffs: list[str],
                             rounding_notes: list[str], *, verify_numbers: bool = True) -> tuple[str, str, str | None]:
        """Execute one Part O option group; return `(status, reason, snapshot_path)`."""
        from studio_drive import DriveError

        d = self.driver
        assert d is not None
        option = cell["option_or_shape"]
        type_id = cell["type"]

        def save_snap(tag: str) -> str:
            sdir = self.out_dir / "snapshots"
            sdir.mkdir(parents=True, exist_ok=True)
            spath = sdir / f"{cell['id']}_{tag}.txt"
            spath.write_text(d.snapshot()["text"], encoding="utf-8")
            return str(spath)

        def open_format_subtab(subtab: str) -> str:
            d.click("name=visualTab_format")
            d.wait("idle")
            fs = d.snapshot(scope="name=formatSection")["text"]
            btn = "formatTabVisual" if subtab == "Visual" else "formatTabGeneral"
            if btn in fs:
                d.click(f"name={btn}")
                d.wait("idle")
                fs = d.snapshot(scope="name=formatSection")["text"]
            return fs

        if option == "axis":
            fsnap = open_format_subtab("Visual")
            has_x = "formatCard_X-axis" in fsnap
            has_y = "formatCard_Y-axis" in fsnap
            if not has_x and not has_y:
                return "NOT-OFFERED", "no X-axis or Y-axis format card in Format pane", save_snap("no_axis")
            if has_x and "visualPropertyToggle_show_x_title" in fsnap:
                if "visualPropertyToggle_show_x_title checked" not in fsnap:
                    d.click("name=visualPropertyToggle_show_x_title")
                    clicks.append("toggle show_x_title")
            if has_y and "visualPropertyToggle_show_y_title" in fsnap:
                if "visualPropertyToggle_show_y_title checked" not in fsnap:
                    d.click("name=visualPropertyToggle_show_y_title")
                    clicks.append("toggle show_y_title")
            d.wait("idle")
            tree = d.snapshot(json=True)["tree"]
            cnode = find_card_node(tree)
            ro = (cnode or {}).get("chart_readout") or {}
            ticks = ro.get("value_ticks") or []
            ax_labels = ro.get("axis_labels") or []
            tick_labels = ro.get("tick_labels") or []
            numbers_shown["value_ticks"] = ticks
            numbers_shown["axis_labels"] = ax_labels
            numbers_shown["tick_labels"] = tick_labels
            if not (ticks or ax_labels or tick_labels):
                return "NOT-DRIVEN", "axis titles toggled on, but no tick texts or axis labels readable", save_snap("no_ticks")
            py_map = ref.py_grouped("Category", "Value1")
            numbers_shown["titles"] = [ro.get("x_title"), ro.get("y_title")]
            axis_compared, axis_diffs = check_axis(ro, py_map, "Category", "Value1")
            self.compared += axis_compared
            diffs.extend(axis_diffs)
            if diffs:
                return "FINDING", "; ".join(diffs[:3]), save_snap("axis")
            if not axis_compared:
                return "NOT-DRIVEN", "nothing compared: no tick or category text readable", save_snap("no_ticks")
            return "PASS", f"titles {numbers_shown['titles']}; {axis_compared} tick/category texts fit the data", None

        if option == "legend":
            fsnap = open_format_subtab("Visual")
            if "formatCard_Legend" not in fsnap:
                return "NOT-OFFERED", "no Legend format card in Format pane", save_snap("no_legend")
            if "visualPropertyToggle_show_legend checked" not in fsnap:
                d.click("name=visualPropertyToggle_show_legend")
                d.wait("idle")
                clicks.append("toggle show_legend on")
            # Try position Right
            pos_note = ""
            if "formatProp_legend_position" in fsnap:
                d.click("name=formatProp_legend_position")
                d.wait("idle")
                psnap = d.snapshot()["text"]
                if re.search(r'"Right"', psnap, re.IGNORECASE):
                    d.click("text=Right index=0")
                    d.wait("idle")
                    clicks.append("legend position Right")
                else:
                    pos_note = "position 'Right' not offered in formatProp_legend_position"
                    d.key("Escape")
                    d.wait("idle")
            def legend_drawn() -> list[str]:
                cnode = find_card_node(d.snapshot(json=True)["tree"])
                ro = (cnode or {}).get("chart_readout") or {}
                shown = [str(e.get("text", "")) for e in ro.get("legend_entries") or []] if ro.get("show_legend") else []
                shown += [n["objectName"] for n in walk_tree([cnode] if cnode else [])
                          if (n.get("objectName") or "").startswith(("chartLegendTop", "chartLegendBottom"))
                          and n.get("visible", True)]
                return shown

            numbers_shown["legend_on"] = legend_drawn()
            d.click("name=visualPropertyToggle_show_legend")
            d.wait("idle")
            clicks.append("toggle show_legend off")
            numbers_shown["legend_off"] = legend_drawn()
            if not numbers_shown["legend_on"]:
                return "NOT-DRIVEN", f"legend toggled on, but no legend readable {pos_note}".strip(), save_snap("legend")
            if numbers_shown["legend_off"]:
                return "FINDING", f"legend still drawn after toggle off: {numbers_shown['legend_off'][:3]}", None
            if pos_note:
                return "FINDING", f"Legend toggled on/off; {pos_note}", None
            return "PASS", "Legend appeared, position Right, then hid", None

        if option == "data labels":
            fsnap = open_format_subtab("Visual")
            if "visualPropertyToggle_show_data_labels" not in fsnap:
                fsnap = open_format_subtab("General")
            if "visualPropertyToggle_show_data_labels" not in fsnap:
                return "NOT-OFFERED", "no Data labels toggle in Format pane", save_snap("no_datalabels")
            if "visualPropertyToggle_show_data_labels checked" not in fsnap:
                d.click("name=visualPropertyToggle_show_data_labels")
                d.wait("idle")
                clicks.append("toggle show_data_labels on")
            tree = d.snapshot(json=True)["tree"]
            cnode = find_card_node(tree)
            ro = (cnode or {}).get("chart_readout") or {}
            vlabels = ro.get("value_labels") or []
            slice_labels = (ro.get("pie_labels") or []) if type_id in {"pie", "donut"} else []  # OI-335
            vlabels = slice_labels + vlabels
            numbers_shown["value_labels"] = vlabels
            if not vlabels or (type_id in {"pie", "donut"} and not slice_labels):
                return "NOT-DRIVEN", "Data labels toggled on, but 0 value_labels readable in chart_readout", save_snap("empty_labels")
            if not verify_numbers:
                return "PASS", f"data labels on ({len(vlabels)} drawn)", None
            py_map = ref.py_grouped("Country" if type_id in {"map", "filledMap", "shapeMap"} else "Category", "Value1")
            dax_map = ref.dax_grouped("Country" if type_id in {"map", "filledMap", "shapeMap"} else "Category", "Value1")
            py_total = ref.py_total("Value1")
            references["py_total"] = py_total
            diffs.extend(ref.compare_refs(py_map, dax_map))
            cat_col = "Country" if type_id in {"map", "filledMap", "shapeMap"} else "Category"
            py_map2 = None
            if type_id in {"lineStackedColumn", "lineClusteredColumn"}:
                py_map2 = ref.py_grouped(cat_col, "Value2")
                diffs.extend(ref.compare_refs(py_map2, ref.dax_grouped(cat_col, "Value2")))
            single_total = py_total
            if type_id == "kpi" and "Date" in ref.headers:
                py_years = ref.py_date_levels("Value1")["year"]
                single_total = py_years[max(py_years)]
            checked = check_data_labels(type_id, vlabels, py_map, py_map2, py_total, single_total)
            self.compared += checked["compared"]
            equal = max(0, checked["compared"] - len(checked["unmatched"]))
            self.eq_py += equal
            if dax_map is not None and not ref.compare_refs(py_map, dax_map):
                self.eq_dax += equal
            rounding_notes.extend(checked["notes"])
            if checked["unmatched"]:
                diffs.append(f"unmatched data labels: {checked['unmatched'][:4]}")
            diffs.extend(checked["missing"])
            if diffs:
                return "FINDING", "; ".join(diffs[:3]), None
            if checked["not_compared"]:
                return ("NOT-DRIVEN", f"{len(checked['not_compared'])} of {len(vlabels)} data labels not compared: "
                        f"{checked['not_compared'][:4]}", None)
            if checked.get("thinned"):
                return "THINNED", f"{checked['thinned']}, the drawn ones match", None
            how = " against percent-of-total (within half a shown step)" if type_id in PERCENT_TYPES else ""
            return ("PASS", f"compared {checked['compared']} data labels{how}"
                    + (f" ({rounding_notes[0]})" if rounding_notes else ""), None)

        if option == "title":
            fsnap = open_format_subtab("General")
            if "visualProperty_title" not in fsnap:
                return "NOT-OFFERED", "no Title text field in Format pane", save_snap("no_title")
            new_title = f"Title {cell['id']}"
            d.type("name=visualProperty_title", new_title, clear=True)
            d.key("Return", on="name=visualProperty_title")
            d.wait("idle")
            clicks.append(f"type title {new_title!r}")
            tree = d.snapshot(json=True)["tree"]
            cnode = find_card_node(tree)
            texts = [n.get("text", "") for n in walk_tree([cnode] if cnode else [])
                     if str(n.get("class", "")).startswith("QQuickText")]
            numbers_shown["title_readback"] = texts[:4]
            if new_title not in texts:
                return "FINDING", f"typed title {new_title!r} not read back in card texts {texts[:4]}", save_snap("title_mismatch")
            return "PASS", f"title updated and read back as {new_title!r}", None

        if option == "sort":
            d.click("name=visualHeader_more")
            d.wait("idle")
            msnap = d.snapshot()["text"]
            line_v = next((ln for ln in msnap.splitlines() if "visualHeader_sortByValue" in ln), "")
            if not line_v or " disabled" in line_v:
                d.key("Escape")
                d.wait("idle")
                return "NOT-OFFERED", "Sort by value disabled or absent in More options menu", save_snap("no_sort")
            d.click("name=visualHeader_sortByValue")
            d.wait("idle")
            clicks.append("Sort by value")
            d.click("name=visualHeader_more")
            d.wait("idle")
            d.click("name=visualHeader_sortDesc")
            d.wait("idle")
            clicks.append("Sort descending")
            tree_desc = d.snapshot(json=True)["tree"]
            cnode_desc = find_card_node(tree_desc)
            marks_desc = [m[0] for m in parse_canvas_marks(find_canvas_node(cnode_desc))]
            py_map = ref.py_grouped("Category", "Value1")
            dax_map = ref.dax_grouped("Category", "Value1")
            diffs.extend(ref.compare_refs(py_map, dax_map))
            want_desc = [k for k, _ in sorted(py_map.items(), key=lambda kv: (-kv[1], kv[0]))]
            d.click("name=visualHeader_more")
            d.wait("idle")
            d.click("name=visualHeader_sortByCategory")
            d.wait("idle")
            clicks.append("Sort by category")
            d.click("name=visualHeader_more")
            d.wait("idle")
            d.click("name=visualHeader_sortAsc")
            d.wait("idle")
            clicks.append("Sort ascending")
            tree_asc = d.snapshot(json=True)["tree"]
            cnode_asc = find_card_node(tree_asc)
            marks_asc = [m[0] for m in parse_canvas_marks(find_canvas_node(cnode_asc))]
            want_asc = sorted(py_map.keys())
            numbers_shown["order_desc"] = marks_desc
            numbers_shown["order_asc"] = marks_asc
            if not marks_desc or not marks_asc:
                return "NOT-DRIVEN", "sort clicks ran, but mark order not readable from canvas", save_snap("no_sort_marks")
            norm_desc = [normalize_cat(x) for x in marks_desc]
            norm_asc = [normalize_cat(x) for x in marks_asc]
            if norm_desc != want_desc:
                diffs.append(f"value desc order {norm_desc} != {want_desc}")
            if norm_asc != want_asc:
                diffs.append(f"category asc order {norm_asc} != {want_asc}")
            if diffs:
                return "FINDING", "; ".join(diffs), None
            return "PASS", "sorted by Value1 desc and Category asc", None

        if option == "Top N":
            d.click("name=filterScopeCombo")
            d.wait("idle")
            d.click("text=Selected visual index=0")
            d.wait("idle")
            d.click("name=pageFilterFieldCombo")
            d.wait("idle")
            cat_field = "Country" if type_id in {"map", "filledMap", "shapeMap"} else "Category"
            d.click(f"text~={cat_field} index=0")
            d.wait("idle")
            d.click("name=pageFilterOperatorCombo")
            d.wait("idle")
            op_snap = d.snapshot()["text"]
            if "Top N" not in op_snap:
                d.key("Escape")
                d.wait("idle")
                return "NOT-OFFERED", "Top N operator not offered in Filters pane for this visual", save_snap("no_topn")
            d.click("text=Top N index=0")
            d.wait("idle")
            d.type("name=topNCountText", "3", clear=True)
            d.key("Return", on="name=topNCountText")
            d.click("name=topNOrderByCombo")
            d.wait("idle")
            d.click("text~=Value1 index=0")
            d.wait("idle")
            d.click("name=applyFieldFilterButton")
            d.wait("idle")
            clicks.append("Top N 3 by Value1")
            tree = d.snapshot(json=True)["tree"]
            cnode = find_card_node(tree)
            if type_id in {"table", "matrix"}:
                got_cats = [normalize_cat(r[0]) for r in table_texts(cnode)["rows"] if r]
            else:
                got_cats = [normalize_cat(m[0]) for m in parse_canvas_marks(find_canvas_node(cnode))]
            py_map = ref.py_grouped(cat_field, "Value1")
            dax_map = ref.dax_grouped(cat_field, "Value1")
            diffs.extend(ref.compare_refs(py_map, dax_map))
            want_top3 = sorted(py_map.keys(), key=lambda k: (-py_map[k], k))[:3]
            numbers_shown["top3_shown"] = got_cats
            references["want_top3"] = want_top3
            if not got_cats:
                return "NOT-DRIVEN", "Top N applied, but categories left not readable", save_snap("topn_unreadable")
            if set(got_cats) != set(want_top3) or len(got_cats) != 3:
                diffs.append(f"Top N 3 left {got_cats} != expected {want_top3}")
                return "FINDING", "; ".join(diffs), None
            return "PASS", f"Top N 3 kept {got_cats}", None

        if option == "small multiples":
            d.click("name=visualTab_build")
            d.wait("idle")
            if "visualFieldDrop_Small_multiples" not in d.snapshot()["text"]:
                return "NOT-OFFERED", "no Small multiples well for this type", save_snap("no_sm")
            # Turn on data labels so each panel draws its values for readback
            fsnap = open_format_subtab("Visual")
            if "visualPropertyToggle_show_data_labels" in fsnap:
                if "visualPropertyToggle_show_data_labels checked" not in fsnap:
                    d.click("name=visualPropertyToggle_show_data_labels")
                    d.wait("idle")
                    clicks.append("toggle show_data_labels on")
            tree = d.snapshot(json=True)["tree"]
            panels = [n for n in walk_tree(tree) if (n.get("objectName") or "").startswith("smallMultiplePanel_")]
            titles = []
            panel_vals = {}
            panel_marks = {}
            for p in panels:
                child_card = next((c for c in walk_tree([p]) if c.get("chart_readout") is not None), p)
                ro = child_card.get("chart_readout") or {}
                t = ro.get("title") or str(child_card.get("text", ""))
                titles.append(t)
                # OI-335: a panel's drawn values: its labels, else the count of the marks it drew (a scatter has no labels)
                marks_drawn = int(child_card.get("marks") or 0)
                panel_marks[t] = marks_drawn
                panel_vals[t] = (ro.get("value_labels") or ro.get("pie_labels")
                                 or ([f"{marks_drawn} marks"] if marks_drawn else []))
            numbers_shown["panel_titles"] = titles
            numbers_shown["panel_values"] = panel_vals
            if not panels:
                return "NOT-DRIVEN", "Small multiples well filled, but no panels in snapshot", save_snap("no_sm_panels")
            if not all(panel_vals.values()):
                return "FINDING", f"panels {titles[:4]} drawn at default size, but 0 values drawn", save_snap("no_sm_vals")
            if type_id == "scatter":
                want = scatter_panel_points(ref.rows, "SubCategory", "Category", "Value1",
                                            "Value2" if "Value2" in ref.headers else "Value1")
                references["panel_points"] = want
                note = next((str(n.get("text", "")) for n in walk_tree(tree) if n.get("objectName") == "smallMultiplesMore"), "")
                more = int("".join(c for c in note if c.isdigit()) or 0)
                numbers_shown["panels_more"] = more
                wrong = check_panel_points(panel_marks, want, more)
                if wrong:
                    return "FINDING", "; ".join(wrong[:3]), save_snap("sm_points")
            return "PASS", f"{len(panels)} small multiple panels read ({titles[:3]})", None

        if option == "drill":
            snap = d.snapshot()["text"]
            if "visualHeader_drillMode" not in snap:
                return "NOT-OFFERED", "drill buttons not offered in visual header", save_snap("no_drill")
            levels = ref.py_date_levels("Value1")
            dax_levels = ref.dax_date_levels("Value1")
            if dax_levels is None:
                diffs.append("dax-ref: Date hierarchy query failed")
            d.click("name=visualHeader_drillMode")
            d.wait("idle")
            clicks.append("drill mode on")
            # Year -> Quarter -> Month via drillNext, then back up via drillUp
            level_reads: dict[str, Any] = {}
            level_compared: dict[str, int] = {}
            refs = drill_mark_refs(levels)
            if dax_levels is not None:
                dax_refs = drill_mark_refs(dax_levels)
                for lvl in ("year", "quarter", "month"):
                    diffs.extend(ref.compare_refs(refs[lvl], dax_refs[lvl]))
            for lvl in ("year", "quarter", "month"):
                tree = d.snapshot(json=True)["tree"]
                cnode = find_card_node(tree)
                canvas = find_canvas_node(cnode)
                marks = parse_canvas_marks(canvas)
                level_reads[lvl] = [m[0] for m in marks]
                level_compared[lvl] = 0
                for mark in marks[:12] if canvas else []:
                    tt = self.read_hover_tooltip(canvas, mark)
                    val_str = tooltip_value(tt or {}, "Value1")
                    k = mark[0]
                    if k in refs[lvl] and val_str and parse_display_number(val_str) is not None:
                        level_compared[lvl] += 1
                        self.compared += 1
                        ok, err, _ = compare_number(val_str, refs[lvl][k], exact_expected=True)
                        self.eq_py += int(ok)
                        if dax_levels is not None and k in dax_refs[lvl]:
                            self.eq_dax += int(compare_number(val_str, dax_refs[lvl][k], exact_expected=True)[0])
                        if not ok:
                            diffs.append(f"drill {lvl} {k}: {err}")
                if not level_compared[lvl]:  # no popup on this chart: More options > Export data at this level
                    exported = self._try_export(f"{cell['id']}_{lvl}", clicks)
                    header = exported[0] if exported else []
                    if "Value1" in header:
                        v_idx = header.index("Value1")
                        for row in exported[1:]:
                            k = next((c for i, c in enumerate(row) if i != v_idx and c in refs[lvl]), None)
                            if k is None or row[v_idx] == "":
                                continue
                            level_compared[lvl] += 1
                            self._compare_cat_value(k, row[v_idx], refs[lvl],
                                                    dax_refs[lvl] if dax_levels is not None else None,
                                                    diffs, rounding_notes, exact=True)
                        level_reads[lvl] = level_reads[lvl] or [row[0] for row in exported[1:]]
                if lvl != "month":
                    d.click("name=visualHeader_drillNext")
                    d.wait("idle")
                    clicks.append("drill next level")
            numbers_shown["drill_compared"] = level_compared
            for _ in range(2):
                d.click("name=visualHeader_drillUp")
                d.wait("idle")
                clicks.append("drill up")
            numbers_shown["drill_levels"] = level_reads
            if not any(level_reads.values()):
                return "NOT-DRIVEN", "drill buttons clicked, but marks not readable per level", save_snap("drill_unreadable")
            if diffs:
                return "FINDING", "; ".join(diffs[:3]), None
            if not all(level_compared.values()):
                return "NOT-DRIVEN", f"nothing compared at a drill level: {level_compared}", save_snap("drill_uncompared")
            return "PASS", f"drilled year->quarter->month and back up; values compared {level_compared}", None

        if option == "cross-filter click":
            # Add a Table visual with Category and Value1 on the same page
            d.click("name=ribbonCommand_insert.newVisual")
            d.wait("idle")
            d.click("name=visualTypeButton_table")
            d.wait("idle")
            d.drag("name=reportFieldName_Category", "name=visualFieldDrop_Fields")
            d.drag("name=reportFieldName_Value1", "name=visualFieldDrop_Fields")
            d.wait("idle")
            clicks.append("add helper Table(Category, Value1)")
            tree = d.snapshot(json=True)["tree"]
            cards = find_visual_cards(tree)
            table_node = next((c for c in cards if (c.get("objectName") or "").startswith("tableCard_")), None)
            src_node = next((c for c in cards if c is not table_node), None)
            if src_node is None or table_node is None:
                return "NOT-DRIVEN", "missing source visual or helper table on page", save_snap("no_xfilter_nodes")
            canvas = find_canvas_node(src_node)
            marks = parse_canvas_marks(canvas)
            if len(marks) < 2 or canvas is None:
                return "NOT-OFFERED", f"{type_id} has {len(marks)} clickable marks reported in snapshot", save_snap("no_marks")
            py_map = ref.py_grouped("Category", "Value1")
            dax_map = ref.dax_grouped("Category", "Value1")
            diffs.extend(ref.compare_refs(py_map, dax_map))
            cx, cy = canvas["geometry"][0], canvas["geometry"][1]
            # 1. Click mark 0
            d.click(f"name={canvas['objectName']}", offset=(marks[0][1] - cx, marks[0][2] - cy))
            d.wait("idle")
            clicks.append(f"click mark {marks[0][0]}")
            t1 = table_texts(next(c for c in find_visual_cards(d.snapshot(json=True)["tree"]) if (c.get("objectName") or "").startswith("tableCard_")))
            # 2. Click mark 0 again to clear
            d.click(f"name={canvas['objectName']}", offset=(marks[0][1] - cx, marks[0][2] - cy))
            d.wait("idle")
            clicks.append(f"click mark {marks[0][0]} again (clear)")
            t_clr = table_texts(next(c for c in find_visual_cards(d.snapshot(json=True)["tree"]) if (c.get("objectName") or "").startswith("tableCard_")))
            # 3. Click mark 0, then Ctrl+click mark 1
            d.click(f"name={canvas['objectName']}", offset=(marks[0][1] - cx, marks[0][2] - cy))
            d.wait("idle")
            d.click(f"name={canvas['objectName']}", modifiers=["ctrl"], offset=(marks[1][1] - cx, marks[1][2] - cy))
            d.wait("idle")
            clicks.append(f"ctrl+click {marks[1][0]}")
            t2 = table_texts(next(c for c in find_visual_cards(d.snapshot(json=True)["tree"]) if (c.get("objectName") or "").startswith("tableCard_")))
            numbers_shown["xfilter_1"] = t1
            numbers_shown["xfilter_clear"] = t_clr
            numbers_shown["xfilter_2"] = t2
            cats_1 = [normalize_cat(r[0]) for r in t1["rows"] if r]
            cats_clr = [normalize_cat(r[0]) for r in t_clr["rows"] if r]
            cats_2 = [normalize_cat(r[0]) for r in t2["rows"] if r]
            by_column = type_id in {"map", "filledMap", "shapeMap"} and "Country" in ref.headers
            if by_column:
                diffs.extend(check_picked_rows(t1["rows"], ref.rows, "Country", [marks[0][0]]))
                diffs.extend(check_picked_rows(t2["rows"], ref.rows, "Country", [marks[0][0], marks[1][0]]))
            elif len(cats_1) != 1 or cats_1[0] != normalize_cat(marks[0][0]):
                diffs.append(f"single click left rows {cats_1}, expected {[marks[0][0]]}")
            if by_column:
                every = sorted({str(r.get("Country", "")) for r in ref.rows})
                diffs.extend("after clear: " + msg for msg in check_picked_rows(t_clr["rows"], ref.rows, "Country", every))
            if len(cats_clr) < len(py_map):
                diffs.append(f"second click did not clear table ({len(cats_clr)} < {len(py_map)})")
            want2 = {normalize_cat(marks[0][0]), normalize_cat(marks[1][0])}
            if not by_column and set(cats_2) != want2:
                diffs.append(f"ctrl+click left rows {cats_2}, expected {sorted(want2)}")
            if diffs:
                return "FINDING", "; ".join(diffs), None
            return "PASS", f"click filtered {marks[0][0]}, cleared, ctrl+click selected {sorted(want2)}", None

        if option == "export data":
            exported = self._try_export(cell["id"], clicks)
            if exported is None:
                return "NOT-OFFERED", "Export data disabled or absent in More options menu", save_snap("no_export")
            numbers_shown["export_rows"] = len(exported) - 1
            numbers_shown["export_headers"] = exported[0] if exported else []
            if len(exported) < 2:
                return "FINDING", "exported CSV has no data rows", None
            cat_col = "Country" if type_id in {"map", "filledMap", "shapeMap"} else "Category"
            if type_id in {"gauge", "kpi"}:
                cat_col = "Date"  # kpi exports one row per date level; gauge has no Date column, so one total row
            self._compare_export(exported, cat_col, ref, diffs, rounding_notes)
            if diffs:
                return "FINDING", "; ".join(diffs[:3]), None
            return "PASS", f"exported {len(exported) - 1} rows, {self.compared} values matching Python & DAX", None

        return "NOT-DRIVEN", f"unknown option {option!r}", None

    def run_cell(self, cell: dict[str, Any]) -> dict[str, Any]:
        from journeys import common
        from studio_drive import DriveError

        csv_name = csv_for_cell(cell, self.data_dir)
        res: dict[str, Any] = {
            "id": cell["id"],
            "part": cell["part"],
            "type": cell["type"],
            "option_or_shape": cell["option_or_shape"],
            "csv": csv_name,
            "palette": self.palette,
            "wells": [],
            "clicks": [],
            "numbers_shown": {},
            "references": {},
            "differences": [],
            "rounding": [],
            "seconds": 0.0,
            "warnings": [],
            "shots_only": self.shots_only,
            "png_light": str(self.out_dir / "png" / f"{cell['id']}.png") if self.palette == "light" else None,
            "png_dark": str(self.out_dir / "png" / f"{cell['id']}.png") if self.palette == "dark" else None,
            "pixel_checks": {},
            "dax_ref_mismatch": False,
            "snapshot_path": None,
            "status": "NOT-DRIVEN",
            "reason": "",
        }
        ref = self.get_ref(csv_name)
        self.compared = self.eq_py = self.eq_dax = 0
        self.regions = None
        t_start = time.monotonic()
        stamp = time.time()
        try:
            if self.driver is None or self.csv_name != csv_name:
                self.start_session(csv_name)
            t_start = time.monotonic()
            stamp = time.time()
            assert self.driver is not None
            if cell["type"] not in self.enabled_types:
                res["status"] = "NOT-OFFERED"
                res["reason"] = f"visualTypeButton_{cell['type']} disabled or absent in gallery"
                return res

            self.new_clean_page(res["clicks"])
            ok_build, missing_wells, build_s = self.build_visual(cell, ref, res["clicks"])
            res["wells"] = well_recipe(cell["type"], cell, ref.headers)
            res["seconds"] = round(time.monotonic() - t_start, 2)
            if missing_wells:
                spath = self.out_dir / "snapshots" / f"{cell['id']}_missing_well.txt"
                spath.parent.mkdir(parents=True, exist_ok=True)
                spath.write_text(self.driver.snapshot()["text"], encoding="utf-8")
                res["snapshot_path"] = str(spath)
                res["status"] = "NOT-OFFERED"
                res["reason"] = f"missing well(s) {missing_wells} for {cell['type']}"
                return res

            if cell["type"] in ("filledMap", "shapeMap"):
                self.choose_boundary(res["clicks"])

            tree = self.driver.snapshot(json=True)["tree"]
            card_node = find_card_node(tree)
            if card_node is None:
                res["status"] = "FINDING"
                res["reason"] = "no visible card on page after field drops"
                return res
            card_name = card_node["objectName"]

            if cell["part"] == "O" and not self.shots_only:
                st, reason, spath = self._drive_part_o_option(
                    cell, card_name, ref, res["clicks"], res["numbers_shown"],
                    res["references"], res["differences"], res["rounding"],
                )
                res["status"] = st
                res["reason"] = reason
                res["snapshot_path"] = spath
                if cell["option_or_shape"] in ("data labels", "export data", "drill"):
                    res["status"], res["reason"] = zero_compare_gate(st, reason, self.compared)
                # Refresh card name in case Title renamed it
                card_node = find_card_node(self.driver.snapshot(json=True)["tree"]) or card_node
                card_name = card_node["objectName"]
            elif cell["part"] == "O" and self.shots_only:
                # In shots-only (dark pass), drive the visual change for Format/Sort/Small multiples/Drill, then shoot
                if cell["option_or_shape"] in ("data labels", "legend", "axis", "title"):
                    st, reason, spath = self._drive_part_o_option(
                        cell, card_name, ref, res["clicks"], res["numbers_shown"],
                        res["references"], res["differences"], res["rounding"],
                        verify_numbers=False,
                    )
                    res["status"] = st if st in ("NOT-OFFERED", "FINDING", "CRASH") else "PASS"
                    res["reason"] = reason or "shots-only pixel pass"
                    res["snapshot_path"] = spath
                    card_node = find_card_node(self.driver.snapshot(json=True)["tree"]) or card_node
                    card_name = card_node["objectName"]
                else:
                    res["status"] = "PASS"
                    res["reason"] = "shots-only pixel pass"
            else:
                # Part S
                if not self.shots_only:
                    ok_read, read_msg = self._read_and_check_default(
                        cell, card_node, ref, res["clicks"], res["numbers_shown"],
                        res["references"], res["differences"], res["rounding"],
                    )
                    if ok_read:
                        self._check_drawn_total(cell, ref, res["clicks"], res["references"], res["differences"])
                    if not ok_read:
                        res["status"] = "NOT-DRIVEN"
                        res["reason"] = read_msg
                    elif res["differences"]:
                        res["status"] = "FINDING"
                        res["reason"] = "; ".join(res["differences"][:3])
                    else:
                        res["status"] = "PASS"
                        rnote = f" ({res['rounding'][0]})" if res["rounding"] else ""
                        res["reason"] = f"{self.compared} shown numbers match Python & DAX{rnote}"
                    res["status"], res["reason"] = zero_compare_gate(res["status"], res["reason"], self.compared)
                else:
                    res["status"] = "PASS"
                    res["reason"] = "shots-only pixel pass"

            res["compared"] = self.compared
            res["equal_python"], res["equal_dax"] = self.eq_py, self.eq_dax
            if (not self.shots_only and not self.compared and not res["differences"]
                    and (cell["part"] == "S" or cell["option_or_shape"] in ("data labels", "export data", "drill"))
                    and res["status"] in ("PASS", "NOT-DRIVEN")):
                texts = shown_texts(card_node)
                seen = (f"{self.regions} regions drawn; "
                        if cell["type"] in ("filledMap", "shapeMap") and self.regions is not None else "")
                res["status"] = "NO VALUE SHOWN"
                res["reason"] = f"{seen}on screen: {texts[:8]} ({res['reason']})"
            # Pixel checks on every shot
            png_dir = self.out_dir / "png"
            png_dir.mkdir(parents=True, exist_ok=True)
            png_path = png_dir / f"{cell['id']}.png"
            card_snap_text = common.text_of(self.driver, f"name={card_name}")
            pix = run_pixel_checks(self.driver, png_path, card_name, cell["type"], card_snap_text)
            res["pixel_checks"] = pix
            if not pix["not_empty"] and res["status"] in ("PASS", "THINNED"):
                res["status"] = "FINDING"
                res["reason"] = f"empty visual: marks={pix['marks']} ink={pix['ink']} msg={pix['empty_msg']}"
            if pix["clipped_title"] and res["status"] in ("PASS", "THINNED"):
                res["status"] = "FINDING"
                res["reason"] = "clipped chart title"
            if pix["low_contrast_count"] > 0 and res["status"] in ("PASS", "THINNED"):
                res["status"] = "FINDING"
                res["reason"] = f"low contrast in {self.palette}: {pix['low_contrast_sample']}"

            res["seconds"] = round(time.monotonic() - t_start, 2)
            if build_s > SLOW_S and res["status"] in ("PASS", "THINNED"):
                res["status"] = "FINDING"
                res["reason"] = f"hang: {build_s:.1f}s to idle (> {SLOW_S:g}s)"

            logs = self.driver.logs(since=stamp, level="warning")
            warns = [f"{e.get('level')}: {e.get('text')}"[:200] for e in logs
                     if not any(n in str(e.get("text")) for n in NOISE) and e.get("via") != "drive file queue"]
            errs = [e for e in logs if e.get("level") in ("error", "critical") or "TypeError" in str(e.get("text"))]
            res["warnings"] = warns
            if errs:
                res["status"] = "CRASH"
                res["reason"] = f"app error/QML TypeError: {errs[0].get('text', '')[:160]}"
            if any(str(d).startswith("dax-ref:") for d in res["differences"]):
                res["dax_ref_mismatch"] = True
        except (DriveError, Exception) as exc:  # noqa: BLE001
            res["status"] = "CRASH"
            res["reason"] = f"{type(exc).__name__}: {exc}"
            res["seconds"] = round(time.monotonic() - t_start, 2)
            self.stop_session()
        return res


# ----------------------------------------------------------------------------------------------------------- reporting


def is_dark_shot(row: dict[str, Any]) -> bool:
    """A shots-only row performs no number check (rows written before the flag: every dark row was shots-only)."""
    return bool(row.get("shots_only", row.get("palette") == "dark"))


def count_line(results: list[dict[str, Any]], n: int) -> str:
    dark_shots = sum(1 for r in results if is_dark_shot(r))
    results = [r for r in results if not is_dark_shot(r)]
    driven = sum(1 for r in results if r["status"] in ("PASS", "FINDING", "THINNED"))
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    dax_ref_cnt = sum(1 for r in results if r.get("dax_ref_mismatch"))
    parts = [f"driven {driven} of {n}"]
    parts.append(", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "empty 0")
    if dark_shots:
        parts.append(f"dark shots {dark_shots}")
    if dax_ref_cnt:
        parts.append(f"dax-ref {dax_ref_cnt}")
    return "; ".join(parts)


def type_lines(results: list[dict[str, Any]]) -> list[str]:
    """Per chart type: shown values checked, equal to plain Python, equal to the DAX query."""
    totals: dict[str, list[int]] = {}
    for r in results:
        if is_dark_shot(r):
            continue
        row = totals.setdefault(r["type"], [0, 0, 0])
        if r.get("compared"):
            row[0] += r["compared"]
            row[1] += r.get("equal_python", 0)
            row[2] += r.get("equal_dax", 0)
    return ["type | values checked | equal plain Python | equal DAX",
            *[f"{t} | {c} | {p} | {d}" for t, (c, p, d) in sorted(totals.items())]]


def write_report(out_dir: Path, results: list[dict[str, Any]], n: int) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cline = count_line(results, n)
    lines = ["# Chart option hunt report", "", cline, "", *type_lines(results), ""]
    for r in results:
        tag = " [dax-ref]" if r.get("dax_ref_mismatch") else ""
        lines.append(f"{r['id']} | {r['status']}{tag} | {r['type']} | {r['option_or_shape']} | {r.get('reason', '')}")
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / "report.json").write_text(json.dumps({
        "count": cline,
        "driven": sum(1 for r in results if r["status"] in ("PASS", "FINDING", "THINNED") and not is_dark_shot(r)),
        "total": n,
        "results": results,
    }, indent=1, default=str), encoding="utf-8")


def merge_results(result_dirs: list[Path], out_dir: Path, n: int | None = None) -> list[dict[str, Any]]:
    """Merge `results.jsonl` across shards and light/dark runs by cell `id`."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in result_dirs:
        jsonl = d / "results.jsonl"
        if not jsonl.exists():
            continue
        for raw in jsonl.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            row = json.loads(raw)
            grouped[row["id"]].append(row)
    merged: list[dict[str, Any]] = []
    for cid, group in grouped.items():
        best_worst = min(group, key=lambda r: RANK.get(r["status"], 9))
        entry = dict(best_worst)
        entry["shots_only"] = all(is_dark_shot(g) for g in group)
        for g in group:
            if g.get("png_light"):
                entry["png_light"] = g["png_light"]
            if g.get("png_dark"):
                entry["png_dark"] = g["png_dark"]
            if g.get("dax_ref_mismatch"):
                entry["dax_ref_mismatch"] = True
        if len(group) > 1:
            entry["palettes"] = {g.get("palette", "?"): g["status"] for g in group}
        merged.append(entry)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "results.jsonl").open("w", encoding="utf-8") as handle:
        for row in merged:
            handle.write(json.dumps(row, default=str) + "\n")
    write_report(out_dir, merged, n if n is not None else len(merged))
    return merged


# ----------------------------------------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--checklist")
    ap.add_argument("--part", choices=["O", "S"])
    ap.add_argument("--data", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--shard")
    ap.add_argument("--only")
    ap.add_argument("--palette", choices=["light", "dark"], default="light")
    ap.add_argument("--shots-only", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--results", nargs="+", type=Path)
    ns = ap.parse_args(argv)

    for forbidden in (ROOT, Path.home() / "Desktop", Path.home() / "Downloads"):
        targets = [ns.out.resolve()] + ([ns.data.resolve()] if ns.data else [])
        for t in targets:
            if t == forbidden.resolve() or forbidden.resolve() in t.parents:
                print(f"refusing {t}: must be outside repo, Desktop and Downloads", file=sys.stderr)
                return 2

    if ns.report:
        n_total = read_checklist(ns.checklist)[0] if ns.checklist else None
        merged = merge_results(ns.results or [ns.out], ns.out, n_total)
        print(count_line(merged, n_total if n_total is not None else len(merged)))
        return 0

    if not ns.checklist or not ns.data:
        ap.error("--checklist and --data are required unless --report is set")
    n_total, cells = read_checklist(ns.checklist)
    if ns.part:
        cells = [c for c in cells if c["part"] == ns.part]
    cells = shard_of(cells, ns.shard)
    if ns.only:
        keep = {x.strip() for x in ns.only.split(",") if x.strip()}
        cells = [c for c in cells if c["id"] in keep]

    ns.out.mkdir(parents=True, exist_ok=True)
    jsonl = ns.out / "results.jsonl"
    jsonl.write_text("", encoding="utf-8")

    hunt = ChartHunt(ns.data, ns.out, ns.palette, shots_only=ns.shots_only)
    results: list[dict[str, Any]] = []
    try:
        for cell in cells:
            row = hunt.run_cell(cell)
            results.append(row)
            with jsonl.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, default=str) + "\n")
            print(f"{cell['id']} {row['status']} {row['seconds']:.1f}s {row['reason'][:100]}", flush=True)
    finally:
        hunt.stop_session()
        hunt.close_refs()
        write_report(ns.out, results, n_total)
    print(count_line(results, n_total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
