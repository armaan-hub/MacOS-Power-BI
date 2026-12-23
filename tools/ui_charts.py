"""Render every chart type and field-well combination to PNG, with a legend and value report (UX1.2).

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/ui_screenshots.py --charts --out <folder> [--only-types t1,t2]

Synthetic data only. Writes <folder>/charts/<type>__<combo>.png, contact_<nn>.png and charts/report.json.
Findings are reported, not failed. Exit 0 when the run completes, 1 when Main.qml cannot be loaded. The exit code is checked by
tests/test_ux13_quit.py (path ui_charts; a window left alive at interpreter exit once made chart_sweep.py exit 139, OI-210, OI-212 d).
"""

from __future__ import annotations

import csv
import json
import random
import re
import sys
import tempfile
import time
import traceback
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# friendly key, controller type id, kind (which combination set applies)
CHART_TYPES = [
    ("clustered_column", "column", "chart"),
    ("stacked_column", "stackedColumn", "chart"),
    ("column_100", "column100", "chart"),
    ("clustered_bar", "bar", "chart"),
    ("stacked_bar", "stackedBar", "chart"),
    ("bar_100", "bar100", "chart"),
    ("line", "line", "chart"),
    ("area", "area", "chart"),
    ("stacked_area", "stackedArea", "chart"),
    ("line_clustered_column", "lineClusteredColumn", "combo"),
    ("pie", "pie", "pie"),
    ("donut", "donut", "pie"),
    ("funnel", "funnel", "chart"),
    ("scatter", "scatter", "scatter"),
    ("table", "table", "table"),
    ("matrix", "matrix", "matrix"),
    ("card", "card", "card"),
]

_BASE_COMBOS = [
    ("A", [("category", "Region"), ("value", "Sales")]),
    ("B", [("category", "Region"), ("value", "Sales"), ("legend", "Channel")]),
    ("C", [("category", "OrderDate"), ("value", "Sales"), ("legend", "Product")]),
    ("D", [("value", "Sales"), ("value2", "Cost")]),
    ("E", [("category", "Region"), ("value", "Sales"), ("tooltip", "Units")]),
    ("F", [("category", "Region"), ("value", "Sales"), ("small", "Channel")]),
]
LINE_VALUE = ("value2", "Cost")
COMBOS = {
    "chart": _BASE_COMBOS,
    "combo": [
        ("A", [("category", "Region"), ("value", "Sales"), LINE_VALUE]),
        ("B", [("category", "Region"), ("value", "Sales"), ("legend", "Channel"), LINE_VALUE]),
        ("C", [("category", "OrderDate"), ("value", "Sales"), ("legend", "Product"), LINE_VALUE]),
        ("D", [("value", "Sales"), ("value2", "Cost")]),
        ("E", [("category", "Region"), ("value", "Sales"), ("tooltip", "Units"), LINE_VALUE]),
        ("F", [("category", "Region"), ("value", "Sales"), ("small", "Channel"), LINE_VALUE]),
        ("X_no_line", [("category", "Region"), ("value", "Sales")]),
    ],
    "pie": _BASE_COMBOS + [
        ("L", [("legend", "Region"), ("value", "Sales")]),
        ("P2", [("legend", "Region"), ("value", "Sales"), ("details", "Channel")]),
    ],
    "scatter": [
        ("S1", [("category", "Sales"), ("value", "Cost"), ("legend", "Region"), ("details", "OrderDate")]),  # UX6.1 CG-010: a scatter draws one point per Details/Legend value, so Details keeps many points and a colour per Region
        ("S2", [("category", "Sales"), ("value", "Cost"), ("size", "Units")]),
        ("S3", [("category", "Sales"), ("value", "Cost"), ("tooltip", "Units")]),
        ("S4", [("category", "Sales"), ("value", "Cost"), ("details", "Channel")]),
    ],
    "table": [("T1", [("category", "Region"), ("value", "Sales")])],
    "matrix": [("M1", [("category", "Region"), ("columns", "Channel"), ("value", "Sales")])],
    "card": [("K1", [("value", "Sales")])],
}
STACKED_TYPES = {"stackedColumn", "column100", "stackedBar", "bar100", "stackedArea", "area100"}
PERCENT_TYPES = {"column100", "bar100", "area100"}
CARD_PREFIXES = ("chartCard_", "tableCard_", "matrixCard_", "cardVisual_")
REPORT_KEYS = ("type", "type_id", "combo", "wells", "adds", "rendered", "findings", "finding_detail", "png")
FLAGS = (
    "legend_ignored", "legend_unknown", "legend_off_by_default", "legend_not_split", "well_missing", "well_refused",
    "qml_warning", "empty_plot", "empty_state_shown", "one_colour_for_many_series", "values_not_matching",
    "clipped_text", "card_missing", "date_axis_daily", "fewer_colours_than_legend_values",
    "plot_blank_vs_twin", "value_axis_missing",
)
INFO_FLAGS = ("legend_off_by_default", "fewer_colours_than_legend_values")
LEGEND_OBJECTS = ("chartLegendTop", "chartLegendBottom")
QML_LEGEND_TYPES = {"column", "bar", "line", "area", "lineClusteredColumn"}
# With a Legend field these types split by it and draw the legend on the canvas (ChartCard.hasMultiSeriesLegend),
# so the hidden QML legend item is not the drawn legend, the same as for the stacked types
SPLIT_CANVAS_TYPES = {"column", "bar", "line", "area", "lineClusteredColumn"}  # UX3.4: line and clustered column too
CANVAS_TYPES = {"column", "stackedColumn", "column100", "bar", "stackedBar", "bar100", "line", "area",
                "stackedArea", "lineClusteredColumn", "pie", "donut", "funnel", "scatter"}
PIE_TYPES = {"pie", "donut"}
# UX3.3: a stacked or 100% chart is compared with the clustered chart of the same data (same combo)
TWIN_OF = {"stackedColumn": "column", "column100": "column", "stackedBar": "bar", "bar100": "bar",
           "stackedArea": "area", "area100": "area"}
TWIN_INK_RATIO = 0.25  # (guess) a stacked plot with under a quarter of its twin's ink is blank
# UX3.3: column and bar families draw a value axis; the card records its tick texts in valueTickTexts
VALUE_AXIS_TYPES = {"column", "stackedColumn", "column100", "bar", "stackedBar", "bar100", "waterfall"}
COLOUR_MERGE_DISTANCE = 30
CELL = (640, 400)
MESSAGES: list[str] = []


def _on_message(mode, context, message) -> None:
    from PySide6.QtCore import QtMsgType

    if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        MESSAGES.append(str(message))


def _settle(app, seconds: float = 0.35) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def make_rows(seed: int = 20260) -> list[dict[str, str]]:
    """Synthetic only: Region A..D, Product P1..P6, Channel C1..C3, 240 rows over 24 months."""
    rng = random.Random(seed)
    start = date(2024, 1, 1)
    rows = []
    for _ in range(240):
        rows.append({
            "Region": f"Region {rng.choice('ABCD')}",
            "Product": f"P{rng.randint(1, 6)}",
            "Channel": f"C{rng.randint(1, 3)}",
            "OrderDate": (start + timedelta(days=rng.randrange(730))).isoformat(),
            "Units": str(rng.randint(1, 60)),
            "Sales": f"{rng.uniform(-150, 1500):.2f}",
            "Cost": f"{rng.uniform(40, 900):.2f}",
        })
    return rows


def expected_facts(rows: list[dict[str, str]]) -> dict:
    totals = {name: round(sum(float(row[name]) for row in rows), 2) for name in ("Sales", "Cost", "Units")}
    values = {name: sorted({row[name] for row in rows}) for name in ("Region", "Product", "Channel", "OrderDate")}
    distinct = {name: len(items) for name, items in values.items()}
    return {"totals": totals, "distinct": distinct, "values": values}


def well_for(v_type: str, role: str) -> str | None:
    if v_type == "matrix":
        return {"category": "Rows", "columns": "Columns", "value": "Values", "tooltip": "Tooltips"}.get(role)
    if v_type == "table":
        return {"category": "Fields", "value": "Fields", "tooltip": "Tooltips"}.get(role)
    if v_type == "card":
        return {"value": "Fields", "tooltip": "Tooltips"}.get(role)
    if v_type in {"pie", "donut"}:  # UX2.2: a pie's category is its Legend well, its value well shows as Values
        return {"category": "Legend", "value": "Y-axis", "value2": "Y-axis", "legend": "Legend", "tooltip": "Tooltips", "details": "Details"}.get(role)
    if v_type == "lineClusteredColumn":
        return {
            "category": "X-axis", "value": "Column Y-axis", "value2": "Line Y-axis", "legend": "Column legend",
            "tooltip": "Tooltips",
        }.get(role)
    return {
        "category": "X-axis", "value": "Y-axis", "value2": "Y-axis", "legend": "Legend", "tooltip": "Tooltips",
        "details": "Details", "size": "Size", "small": "Small multiples",
    }.get(role)


def date_axis_is_daily(labels) -> bool:
    """UX2.2: a Date axis is daily when its labels are whole days (yyyy-mm-dd), not years or months."""
    return any(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(label)) for label in labels)


def _field_name(item) -> str:
    if isinstance(item, dict):
        return str(item.get("column", item.get("name", "")))
    if isinstance(item, (list, tuple)):
        return str(item[1] if len(item) > 1 else (item[0] if item else ""))
    return str(item)


def well_map(controller) -> dict[str, list[str]]:
    return {
        str(well["name"]): [_field_name(item) for item in (well.get("fields") or [])]
        for well in controller.activeVisualWells
    }


def _items(item):
    yield item
    for child in item.childItems():
        yield from _items(child)


def _find_card(root, title: str):
    names = {prefix + title for prefix in CARD_PREFIXES}
    for item in _items(root.contentItem()):
        if item.objectName() in names and item.isVisible():
            return item
    return None


def _numbers(items) -> tuple[float, int, list[str]]:
    total, count, labels = 0.0, 0, []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if "segments" in item:
            sub_total, sub_count, sub_labels = _numbers(item.get("segments"))
            total += sub_total
            count += sub_count
            labels.extend(sub_labels)
            if item.get("label") is not None:
                labels.append(str(item.get("label")))
            continue
        value = item.get("value")
        if isinstance(value, (int, float)):
            total += float(value)
            count += 1
        if item.get("label") is not None:
            labels.append(str(item.get("label")))
    return total, count, labels


def _parse_card_value(text) -> float | None:
    cleaned = str(text).replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _colour_stats(image, plot, floor_share: float = 0.005) -> dict:
    import numpy as np

    from ui_contrast import image_channels

    rgb = image_channels(image)[:, :, [2, 1, 0]].astype(np.int32)
    inner = rgb[6:-6, 6:-6] if rgb.shape[0] > 12 and rgb.shape[1] > 12 else rgb
    quant = inner // 8
    keys = quant[..., 0] * 1024 + quant[..., 1] * 32 + quant[..., 2]
    values, counts = np.unique(keys, return_counts=True)
    background = values[int(np.argmax(counts))]
    ink = float(np.mean(keys != background))

    plot_rgb = image_channels(plot)[:, :, [2, 1, 0]].astype(np.int32).reshape(-1, 3)
    total = plot_rgb.shape[0]
    spread = plot_rgb.max(axis=1) - plot_rgb.min(axis=1)
    chroma = plot_rgb[(spread >= 24) & (spread * 10 >= plot_rgb.max(axis=1) * 1)]
    colours, counts = np.unique(chroma, axis=0, return_counts=True)
    clusters: list[list] = []
    for colour, count in sorted(zip(colours.tolist(), counts.tolist()), key=lambda pair: -pair[1]):
        for cluster in clusters:
            if sum((a - b) ** 2 for a, b in zip(colour, cluster[0])) < COLOUR_MERGE_DISTANCE ** 2:
                cluster[1] += count
                break
        else:
            clusters.append([colour, count])
    floor = floor_share * total
    coloured = sum(1 for _, count in clusters if count >= floor)
    return {"distinct_series_colours": coloured, "ink_fraction": round(ink, 4), "plot_pixels": total}


def _list_property(item, name: str) -> list:
    value = item.property(name)
    if value is None:
        return []
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    try:
        return list(value)
    except TypeError:
        return []


def twin_findings(renders: list[dict]) -> int:
    """UX3.3 plot_blank_vs_twin: a stacked or 100% render whose ink is under TWIN_INK_RATIO of the clustered twin's."""
    by_key = {(record["type_id"], record["combo"]): record for record in renders}
    flagged = 0
    for record in renders:
        twin_type = TWIN_OF.get(record["type_id"])
        twin = by_key.get((twin_type, record["combo"])) if twin_type else None
        if twin is None or "colours" not in record or "colours" not in twin:
            continue
        if record.get("rendered") is False or "empty_state_shown" in record["findings"]:
            continue
        ink, twin_ink = record["colours"]["ink_fraction"], twin["colours"]["ink_fraction"]
        if twin_ink > 0 and ink < TWIN_INK_RATIO * twin_ink:
            record["findings"].append("plot_blank_vs_twin")
            record["finding_detail"]["plot_blank_vs_twin"] = (
                f"ink fraction {ink} vs {twin_ink} for the clustered twin ({twin_type}, same data): "
                f"{round(100 * ink / twin_ink)}% of it, below {round(100 * TWIN_INK_RATIO)}%")
            flagged += 1
    return flagged


def _grab_item(item, window_image, scale):
    from PySide6.QtCore import QPointF, QRect

    origin = item.mapToScene(QPointF(0, 0))
    rect = QRect(round(origin.x() * scale), round(origin.y() * scale),
                 round(item.width() * scale), round(item.height() * scale))
    return window_image.copy(rect)


def _trim_white(image):
    """Crop the right and bottom padding: rows and columns that are all near-white."""
    import numpy as np
    from PySide6.QtCore import QRect

    from ui_contrast import image_channels

    rgb = image_channels(image)[:, :, [2, 1, 0]]
    ink = (rgb < 246).any(axis=2)
    rows = np.flatnonzero(ink.any(axis=1))
    cols = np.flatnonzero(ink.any(axis=0))
    if rows.size == 0 or cols.size == 0:
        return image
    right = min(image.width(), int(cols[-1]) + 5)
    bottom = min(image.height(), int(rows[-1]) + 5)
    return image.copy(QRect(0, 0, right, bottom))


def _hidden_by_clip(item, rect, card) -> bool:
    """True when an ancestor between the item and the card clips it out of view (a scrolled-away row)."""
    from PySide6.QtCore import QRectF

    parent = item.parentItem()
    while parent is not None and parent is not card:
        if parent.clip():
            area = parent.mapRectToScene(QRectF(0, 0, parent.width(), parent.height()))
            if not area.intersects(rect):
                return True
        parent = parent.parentItem()
    return False


def _clipped_text(card) -> list[str]:
    from PySide6.QtCore import QRectF

    bounds = card.mapRectToScene(QRectF(0, 0, card.width(), card.height()))
    clipped = []
    for item in _items(card):
        if item is card or not item.isVisible():
            continue
        text = item.property("text")
        if not isinstance(text, str) or not text.strip():
            continue
        rect = item.mapRectToScene(QRectF(0, 0, item.width(), item.height()))
        if _hidden_by_clip(item, rect, card):
            continue
        if (rect.right() > bounds.right() + 0.5 or rect.bottom() > bounds.bottom() + 0.5
                or rect.left() < bounds.left() - 0.5 or rect.top() < bounds.top() - 0.5):
            clipped.append(text[:40])
    return clipped


def _length(value) -> int:
    if value is None:
        return 0
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    try:
        return len(value)
    except TypeError:
        return 0


def _empty_state(card, v_type: str) -> str | None:
    """The message ChartCard paints instead of the plot, or None. Mirrors the QML test in ChartCard.qml's canvas onPaint."""
    if v_type not in CANVAS_TYPES:
        return None
    if v_type == "scatter":
        empty = _length(card.property("scatterPoints")) == 0
    elif v_type == "lineClusteredColumn":  # UX2.2: the line is optional, the columns alone draw
        empty = _length(card.property("series")) == 0
    elif v_type == "lineStackedColumn":
        empty = _length(card.property("series")) == 0 or _length(card.property("lineSeries")) == 0
    else:
        empty = _length(card.property("series")) == 0
    if not empty:
        return None
    return str(card.property("emptyMessage") or "")


class _Run:
    def __init__(self, app, window, controller, out: Path, facts: dict, rows: list[dict[str, str]]) -> None:
        self.app = app
        self.window = window
        self.controller = controller
        self.out = out
        self.facts = facts
        self.rows = rows
        self.status: list[str] = []
        self.renders: list[dict] = []
        self.not_rendered: list[dict] = []
        self.missing: list[str] = []

    def clear(self) -> None:
        for visual in list(self.controller.activeVisualObjects):
            self.controller.remove_visual(str(visual.get("id", "")))
        _settle(self.app, 0.2)

    def add_checked(self, well: str, field: str) -> dict:
        self.status.clear()
        try:
            self.controller.add_field_to_well(well, field)
        except Exception:
            return {"well": well, "field": field, "outcome": "raised", "message": traceback.format_exc(limit=2)}
        return {"well": well, "field": field, "outcome": "pending", "message": " | ".join(self.status)}

    def render(self, key: str, v_type: str, kind: str, label: str, combo: str, roles, charts_dir: Path,
               legend_on: bool = False) -> bool:
        self.clear()
        MESSAGES.clear()
        title = f"{label} {combo}"
        self.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
        _settle(self.app, 0.2)
        names = [str(well["name"]) for well in self.controller.activeVisualWells]
        plan = [(role, field, well_for(v_type, role)) for role, field in roles]
        offered = [(role, field, well) for role, field, well in plan if well in names]
        missing = [{"role": role, "field": field, "well": well or role,
                    "message": f"the {v_type} type has no {role} well"}
                   for role, field, well in plan if well not in names]
        if not offered:
            self.not_rendered.append({"type": key, "type_id": v_type, "combo": combo, "adds": missing})
            self.clear()
            return False

        adds = []
        for role, field, well in offered:
            entry = self.add_checked(well, field)
            held = well_map(self.controller).get(well, [])
            if entry["outcome"] == "pending":
                entry["outcome"] = "added" if field in held else "refused"
            entry["role"] = role
            adds.append(entry)
        if legend_on:
            self.controller.set_visual_property("show_legend", True)
        _settle(self.app, 0.4)
        card = _find_card(self.window, title)
        if card is None:
            _settle(self.app, 0.5)
            card = _find_card(self.window, title)

        findings: list[str] = []
        detail: dict[str, str] = {}
        record = {
            "type": key, "type_id": v_type, "combo": combo, "title": title, "rendered": card is not None,
            "legend_on": legend_on, "wells": well_map(self.controller), "adds": adds, "missing_wells": missing,
            "png": None,
        }
        if missing:
            findings.append("well_missing")
            detail["well_missing"] = "; ".join(f"{m['role']} ({m['field']}): {m['message']}" for m in missing)
        if card is None:
            findings.append("card_missing")
            detail["card_missing"] = "no visible card object for this visual"
        else:
            _settle(self.app, 0.15)
            self._measure(card, record, findings, detail, key, v_type, combo, roles, charts_dir, legend_on)
        for entry in adds:
            if entry["outcome"] in ("refused", "raised"):
                findings.append("well_refused")
                detail["well_refused"] = f"{entry['well']} <- {entry['field']}: {entry['message'][:160]}"
                break
        if MESSAGES:
            findings.append("qml_warning")
            detail["qml_warning"] = MESSAGES[0][:200] + (f" (+{len(MESSAGES) - 1} more)" if len(MESSAGES) > 1 else "")
        record["findings"] = sorted(set(findings), key=findings.index)
        record["finding_detail"] = detail
        self.renders.append(record)
        self.clear()
        return any(role == "legend" for role, _, _ in offered)

    def _measure(self, card, record, findings, detail, key, v_type, combo, roles, charts_dir, legend_on) -> None:
        from PySide6.QtCore import QPointF

        title = record["title"]
        origin = card.mapToScene(QPointF(0, 0))
        window_image = self.window.grabWindow()
        scale = window_image.width() / max(1, self.window.width())
        card_crop = _trim_white(_grab_item(card, window_image, scale))
        png = charts_dir / f"{key}__{combo}.png"
        card_crop.save(str(png))
        record["png"] = f"charts/{png.name}"
        plot = next((item for item in _items(card)
                     if item.objectName() == "chartCanvas_" + title and item.isVisible()), None)
        plot_image = _grab_item(plot, window_image, scale) if plot is not None else card_crop

        show_legend = bool(card.property("showLegend")) if card.property("showLegend") is not None else False
        position = card.property("legendPosition")
        legend_objects = [item for item in _items(card) if item.objectName() in LEGEND_OBJECTS]
        legend_filled = any(entry["outcome"] == "added" and entry.get("role") == "legend"
                            for entry in record["adds"])
        if v_type in QML_LEGEND_TYPES and legend_objects and not (legend_filled and v_type in SPLIT_CANVAS_TYPES):
            legend_drawn = any(item.isVisible() for item in legend_objects)
            legend_source = "qml_legend_item"
        else:
            legend_drawn = None
            legend_source = "canvas_when_split" if legend_filled and v_type in SPLIT_CANVAS_TYPES else "not_exposed_by_qml"
        # UX3.4: a canvas-drawn legend is read from the card's legendEntries (text and colour of each item the paint drew)
        legend_entries = [dict(entry) for entry in _list_property(card, "legendEntries") if isinstance(entry, dict)]
        if legend_drawn is None and show_legend and card.property("legendEntries") is not None and (
                legend_entries or v_type in CANVAS_TYPES):
            legend_drawn = bool(legend_entries)
            legend_source = "canvas_legend_entries"

        plotted_total = 0.0
        plotted_count = 0
        labels: list[str] = []
        if v_type in ("card",):
            value = _parse_card_value(self.controller.visualCardData(title).get("value", ""))
            plotted_total, plotted_count = (value or 0.0), (1 if value is not None else 0)
            labels = []
        elif v_type not in ("table", "matrix"):
            s_total, s_count, s_labels = _numbers(self.controller.visualSeries(title))
            line_items = self.controller.visualLineSeries(title) if v_type == "lineClusteredColumn" else []
            l_total, l_count, l_labels = _numbers(line_items)
            plotted_total, plotted_count = s_total + l_total, s_count + l_count
            labels = sorted(set(s_labels + l_labels))
        series_n = len(labels)
        controller_figures = {"items": plotted_count, "total": round(plotted_total, 2)}
        empty_message = _empty_state(card, v_type)
        if empty_message is not None:
            plotted_total, plotted_count, labels = 0.0, 0, []
            findings.append("empty_state_shown")
            detail["empty_state_shown"] = (f"the card shows '{empty_message}' and nothing is drawn "
                                           f"(controller holds {controller_figures['items']} items)")
        record["controller_figures"] = controller_figures

        legend_field = next((field for role, field in roles if role == "legend"), None)
        expected_legend = self.facts["distinct"].get(legend_field, 0) if legend_field else 0
        category_field = next((field for role, field in roles if role == "category"), None)
        category_added = any(entry["outcome"] == "added" and entry.get("role") == "category"
                             for entry in record["adds"])
        colour_note = None
        if v_type in PIE_TYPES and legend_filled:
            colour_field = legend_field
        elif v_type in PIE_TYPES:
            colour_field = category_field if category_added else None
            if category_field == "OrderDate":
                colour_field = None
                colour_note = "pie slices are dates (one per day), so the slice count is not compared with the colours"
        else:
            colour_field = legend_field if legend_filled else None
        expected_colours = self.facts["distinct"].get(colour_field, 0) if colour_field else 0
        # UX2.1: a line is a thin stroke (about 0.03-0.04% of the plot per series), so lines use a smaller floor
        colour = _colour_stats(card_crop, plot_image, 0.0005 if v_type == "line" else 0.005)
        colour["expected"] = expected_colours
        colour["expected_from"] = colour_field
        if colour_note:
            colour["note"] = colour_note
        record["legend"] = {
            "show_legend": show_legend, "legend_on": legend_on, "legend_position": position,
            "legend_drawn": legend_drawn, "legend_source": legend_source,
            "series_labels": labels[:12], "series_exposed": series_n, "expected_legend_values": expected_legend,
            "legend_entries": legend_entries[:12],
        }
        if v_type in PIE_TYPES:
            record["legend"]["note"] = ("pie/donut slices follow the Legend well when one is set, else the category "
                                        "well; the legend is compared with the plotted labels only for legend_ignored")
        record["plotted"] = {"items": plotted_count, "total": round(plotted_total, 2)}
        record["series_sample"] = [str(item)[:160] for item in (self.controller.visualSeries(title) or [])[:3]]
        record["colours"] = colour

        if legend_filled and not legend_on and not show_legend:
            findings.append("legend_off_by_default")
            detail["legend_off_by_default"] = f"legend well = {legend_field}; the app default has the Legend toggle off"
        if legend_filled and legend_on:
            if not show_legend:
                reason = "the Legend toggle did not turn on"
            elif legend_drawn is False or series_n < 2:
                reason = f"legend drawn={legend_drawn}; series exposed={series_n}"
            else:
                reason = None
            if reason:
                findings.append("legend_ignored")
                detail["legend_ignored"] = f"legend well = {legend_field}; show_legend={show_legend}; {reason}"
            if show_legend and legend_drawn is None:
                findings.append("legend_unknown")
                detail["legend_unknown"] = (f"{v_type} draws its legend on the canvas and exposes no legend item; "
                                            f"series exposed={series_n}")
        legend_values = self.facts["values"].get(legend_field, []) if legend_field else []
        entry_texts = {str(entry.get("text")) for entry in legend_entries}
        if legend_filled and labels and v_type not in PIE_TYPES and not any(value in labels for value in legend_values) \
                and not any(value in entry_texts for value in legend_values):  # UX3.4: a drawn legend entry is a split
            findings.append("legend_not_split")
            detail["legend_not_split"] = (f"no {legend_field} value appears in the plotted labels "
                                          f"(first: {', '.join(labels[:3])})")
        measured_colours = colour["distinct_series_colours"]
        if colour_field and expected_colours >= 2 and measured_colours <= 1:
            findings.append("one_colour_for_many_series")
            detail["one_colour_for_many_series"] = (
                f"{colour_field} has {expected_colours} values, plot shows {measured_colours} colour(s)")
        elif colour_field and expected_colours >= 2 and measured_colours < expected_colours:
            findings.append("fewer_colours_than_legend_values")
            detail["fewer_colours_than_legend_values"] = (
                f"{colour_field} has {expected_colours} values, plot shows {measured_colours} colours "
                f"(partial count, informational)")
        if v_type not in ("table", "matrix") and empty_message is None and (
                plotted_count == 0 or colour["ink_fraction"] < 0.003):
            findings.append("empty_plot")
            detail["empty_plot"] = f"plotted items {plotted_count}, ink fraction {colour['ink_fraction']}"
        tick_texts = [str(text) for text in _list_property(card, "valueTickTexts")]
        record["value_tick_texts"] = tick_texts
        if v_type in VALUE_AXIS_TYPES and empty_message is None and plotted_count > 0 and not tick_texts:
            findings.append("value_axis_missing")
            detail["value_axis_missing"] = (f"{v_type} draws no value-axis tick text "
                                            f"(valueTickTexts is empty, plotted items {plotted_count})")
        daily_labels = [label for label in labels if date_axis_is_daily([label])]
        if any(role == "category" and field == "OrderDate" for role, field in roles) and daily_labels:
            findings.append("date_axis_daily")
            detail["date_axis_daily"] = (f"the Date axis plots one category per day ({len(daily_labels)} daily "
                                         "labels on the axis), not grouped by year or month")

        clipped = _clipped_text(card)
        if clipped:
            findings.append("clipped_text")
            detail["clipped_text"] = "; ".join(clipped[:3])

        value_adds = [entry for entry in record["adds"]
                      if entry["outcome"] == "added" and entry.get("role") in ("value", "value2")]
        if v_type == "card":
            expected = self.facts["totals"]["Sales"]
            tolerance = 0.01
        elif v_type in ("table", "matrix", "scatter") or not value_adds or empty_message is not None:
            expected = None
        elif v_type in PERCENT_TYPES:
            expected = None
            record["plotted"]["note"] = "100% chart: values are shares, total not compared"
        else:
            expected = sum(self.facts["totals"].get(entry["field"], 0.0) for entry in value_adds)
            tolerance = 0.01 * max(1, plotted_count)
        if expected is not None:
            record["plotted"]["expected_total"] = round(expected, 2)
            if abs(plotted_total - expected) > tolerance:
                findings.append("values_not_matching")
                detail["values_not_matching"] = f"plotted total {plotted_total:.2f} vs group-by total {expected:.2f}"


def _contact_sheets(charts_dir: Path, renders: list[dict]) -> list[str]:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter

    tile_w, label_h, gap = 480, 22, 10
    tile_h = round(tile_w * CELL[1] / CELL[0])
    written = []
    for sheet_index in range(0, len(renders), 6):
        batch = renders[sheet_index:sheet_index + 6]
        if not batch:
            continue
        rows_n = (len(batch) + 1) // 2
        width = 2 * tile_w + 3 * gap
        height = rows_n * (label_h + tile_h + gap) + gap
        sheet = QImage(width, height, QImage.Format.Format_RGB32)
        sheet.fill(QColor("#f4f4f4"))
        painter = QPainter(sheet)
        painter.setFont(QFont("Arial", 10))
        for index, record in enumerate(batch):
            column, row = index % 2, index // 2
            x = gap + column * (tile_w + gap)
            y = gap + row * (label_h + tile_h + gap)
            painter.setPen(QColor("#202020"))
            painter.drawText(x, y + label_h - 6, f"{record['type']} {record['combo']}  findings: "
                             + (", ".join(record["findings"]) or "none"))
            tile_path = charts_dir / Path(record["png"]).name
            if tile_path.exists():
                tile = QImage(str(tile_path)).scaledToWidth(tile_w, Qt.TransformationMode.SmoothTransformation)
                painter.drawImage(x, y + label_h, tile)
        painter.end()
        name = f"contact_{sheet_index // 6 + 1:02d}.png"
        sheet.save(str(charts_dir / name))
        written.append(f"charts/{name}")
    return written


def run(out: Path, only_types: str = "") -> int:
    from PySide6.QtCore import QSettings, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt

    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file
    from analytics_studio.fonts import install_bundled_fonts, prepare_fontconfig

    wanted = [item for item in (only_types.split(",") if only_types else []) if item]
    known = {key for key, _, _ in CHART_TYPES}
    unknown = [item for item in wanted if item not in known]
    if unknown:
        print(f"unknown type keys: {', '.join(unknown)}", file=sys.stderr)
        return 2
    selected = [item for item in CHART_TYPES if not wanted or item[0] in wanted]

    charts_dir = out / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    QQuickStyle.setStyle("Basic")
    prepare_fontconfig()
    app = QApplication.instance() or QApplication(["Analytics Studio chart renders"])
    install_bundled_fonts()
    available = {name.casefold(): name for name in QFontDatabase.families()}
    ui_font = next((available[name.casefold()] for name in ("Segoe UI", "Arial", "Helvetica Neue")
                    if name.casefold() in available), "Arial")
    app.setFont(QFont(ui_font))
    app.setCursorFlashTime(0)
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    except Exception:
        pass
    qInstallMessageHandler(_on_message)

    with tempfile.TemporaryDirectory(prefix="ui_charts_") as tmp:
        tmp_path = Path(tmp)
        rows = make_rows()
        source = tmp_path / "synthetic-sales.csv"
        with source.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        controller = StudioController(app, QSettings(str(tmp_path / "qml-settings.ini"), QSettings.Format.IniFormat))
        if not controller._commit_import(source, parse_file(source)):
            print("synthetic table could not be committed", file=sys.stderr)
            return 1
        engine = QQmlApplicationEngine(app)
        component = QQmlComponent(engine)
        component.loadUrl(QUrl.fromLocalFile(str(ROOT / "analytics_studio/qml/Main.qml")))
        if component.isError():
            print("; ".join(error.toString() for error in component.errors()), file=sys.stderr)
            return 1
        window = component.createWithInitialProperties({"studioController": controller})
        if window is None:
            print("Main.qml did not create a window", file=sys.stderr)
            return 1
        window.resize(1600, 900)
        window.show()
        controller.setCurrentView("Report")
        _settle(app, 0.4)

        run_state = _Run(app, window, controller, out, expected_facts(rows), rows)
        controller.statusChanged.connect(run_state.status.append)
        for key, v_type, kind in selected:
            controller.add_blank_visual(v_type)
            created = [item for item in controller.activeVisualObjects if item.get("type") == v_type]
            run_state.clear()
            if not created:
                run_state.missing.append(key)
                continue
            label = str(created[-1].get("title", ""))
            run_state.clear()
            for combo, roles in COMBOS[kind]:
                has_legend = run_state.render(key, v_type, kind, label, combo, roles, charts_dir)
                if has_legend:
                    run_state.render(key, v_type, kind, label, f"{combo}_legend_on", roles, charts_dir, legend_on=True)
        window.hide()

    renders = run_state.renders
    twin_findings(renders)
    sheets = _contact_sheets(charts_dir, renders)
    counts = {flag: sum(1 for record in renders if flag in record["findings"]) for flag in FLAGS}
    report = {
        "types_rendered": sorted({record["type"] for record in renders}, key=lambda k: [t[0] for t in CHART_TYPES].index(k)),
        "types_missing": run_state.missing,
        "renders_total": len(renders),
        "not_rendered": run_state.not_rendered,
        "finding_counts": counts,
        "serious_total": sum(count for flag, count in counts.items() if flag not in INFO_FLAGS),
        "informational_total": sum(counts[flag] for flag in INFO_FLAGS),
        "info_flags": list(INFO_FLAGS),
        "notes": [
            "clipped_text checks text items only: labels drawn on chart canvases cannot be measured from outside",
            "each combo renders with the app defaults (Legend toggle off); a combo with a Legend well is also rendered as <combo>_legend_on with show_legend set through controller.set_visual_property",
            "legend_drawn comes from the chartLegendTop/chartLegendBottom items for column, bar, line, area and lineClusteredColumn; other types draw their legend on the canvas, so legend_drawn is null and legend_unknown is reported",
            "well_missing: the type offers no such well (for example lineClusteredColumn has no Legend or Small multiples well); the offered roles still render",
            "colour count groups chromatic plot-area pixels (channel spread at least 24 and at least 10 % of the brightest channel, so greys and whites are skipped) into colours (RGB distance under 30 is the same colour) and counts only groups of at least 0.5 % of the plot pixels (anti-aliased edges fall below this)",
            "the expected colour count is the Legend well's distinct values; for pie and donut it is the category well's distinct values, because their slices take colours from the category; pie/donut with an OrderDate category is not compared",
            "one_colour_for_many_series is serious: measured colours at most 1 while the expected count is at least 2; fewer_colours_than_legend_values is informational: measured colours from 2 up to the expected count minus 1 (partial count)",
            "pie and donut skip legend_not_split, because their legend lists the category values and the slices are not split by the Legend well",
            "empty_state_shown: the card's own empty test (the canvas paints 'No data is available yet.' instead of the plot) is true; plotted figures are zero then and controller_figures keeps what the controller holds; combos get a Line Y-axis value, and X_no_line keeps the column-only case",
            "not_rendered lists only combinations where no requested well is offered; Size, Details and Small multiples are not offered by every type",
            "legend_off_by_default is informational and is not a serious finding",
        ],
        "contact_sheets": sheets,
        "renders": renders,
    }
    (charts_dir / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(f"renders: {len(renders)}  missing types: {run_state.missing or 'none'}  not rendered: {len(run_state.not_rendered)}")
    print("findings: " + ", ".join(f"{flag}={count}" for flag, count in counts.items()))
    serious = {flag: count for flag, count in counts.items() if flag not in INFO_FLAGS}
    info = {flag: counts[flag] for flag in INFO_FLAGS}
    print(f"serious findings: {sum(serious.values())} (" + ", ".join(f"{flag}={count}" for flag, count in serious.items() if count) + ")")
    print(f"informational flags: {sum(info.values())} (" + ", ".join(f"{flag}={count}" for flag, count in info.items()) + ")")
    print(f"report: {charts_dir / 'report.json'}")
    sys.stdout.flush()
    return 0
