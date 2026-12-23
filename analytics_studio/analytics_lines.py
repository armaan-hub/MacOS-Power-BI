"""UX6.7: the Analytics pane lines of a chart (constant, average, min, max, median, percentile, trend).

The lines are saved on the visual as the key "analyticsLines": a list of dicts
    {"id", "kind", "measure", "value", "color", "style", "transparency", "position", "label"}
A visual without the key draws as before. Every figure comes from the plotted points (after filters, slicers and
drill), never from the raw table. The Power BI rules are from the docs ("Add reference lines / analytics to a
visual"), not measured: Min, Max, Average and Median are taken over the plotted values; the Percentile line uses
linear interpolation between ranks (the PERCENTILE.INC rule, a guess); the Trend line is the least-squares line over
the plotted points (category index on a column, bar or line chart, the X value on a scatter).
"""

from __future__ import annotations

import math
import re
from typing import Any

KINDS = ("constant", "average", "min", "max", "median", "percentile", "trend")
KIND_LABELS = {
    "constant": "Constant line",
    "average": "Average line",
    "min": "Min line",
    "max": "Max line",
    "median": "Median line",
    "percentile": "Percentile line",
    "trend": "Trend line",
}
STYLES = ("solid", "dashed", "dotted")
POSITIONS = ("front", "behind")
# the chart types that can draw each kind of line (Power BI offers a different set per visual type)
VALUE_LINE_TYPES = frozenset({"column", "bar", "line"})
TREND_LINE_TYPES = frozenset({"line", "scatter", "column", "bar"})  # UX7.4: clustered column and bar draw it too
DEFAULT_COLORS = {
    "constant": "#E66C37",
    "average": "#252423",  # OI-029: 3:1 against the blue bars and the white card
    "min": "#6B007B",
    "max": "#12239E",
    "median": "#744EC2",
    "percentile": "#D64550",
    "trend": "#197278",
}
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
MAX_LINES = 20
EMPTY_TYPE_TEXT = "This visual type has no analytics lines yet. Lines are available on column, bar and line charts, and a trend line on column, bar, line and scatter charts."


def kinds_for_type(visual_type: str) -> list[str]:
    """The line kinds the Analytics pane offers for a visual type (an empty list when it has none)."""
    out = []
    for kind in KINDS:
        if kind == "trend":
            if visual_type in TREND_LINE_TYPES:
                out.append(kind)
        elif visual_type in VALUE_LINE_TYPES:
            out.append(kind)
    return out


def supports(visual_type: str) -> bool:
    return bool(kinds_for_type(visual_type))


def is_hex_color(value: object) -> bool:
    return isinstance(value, str) and bool(_HEX.match(value))


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def default_line(kind: str, measure: str = "", line_id: str = "") -> dict[str, Any]:
    line: dict[str, Any] = {
        "id": line_id,
        "kind": kind,
        "measure": measure,
        "color": DEFAULT_COLORS[kind],
        "style": "dashed" if kind != "trend" else "solid",
        "transparency": 0,
        "position": "front",
        "label": False,
    }
    if kind == "constant":
        line["value"] = 0
    elif kind == "percentile":
        line["value"] = 50
    return line


def validate_lines(value: object) -> str | None:
    """None when the saved "analyticsLines" value is well formed, else the problem as a sentence."""
    if not isinstance(value, list):
        return "Report visual analyticsLines must be a list of lines."
    if len(value) > MAX_LINES:
        return f"Report visual analyticsLines can hold at most {MAX_LINES} lines."
    for line in value:
        if not isinstance(line, dict):
            return "Each analytics line must be an object."
        if line.get("kind") not in KINDS:
            return "An analytics line has an unknown kind."
        if "measure" in line and not isinstance(line["measure"], str):
            return "An analytics line measure must be text."
        if "id" in line and not isinstance(line["id"], str):
            return "An analytics line id must be text."
        if line["kind"] in {"constant", "percentile"}:
            if not _is_number(line.get("value")):
                return "A constant or percentile line needs a number value."
            if line["kind"] == "percentile" and not 0 <= line["value"] <= 100:
                return "A percentile line value must be between 0 and 100."
        if "color" in line and not is_hex_color(line["color"]):
            return "An analytics line color must be #RRGGBB."
        if "style" in line and line["style"] not in STYLES:
            return "An analytics line style must be solid, dashed or dotted."
        if "position" in line and line["position"] not in POSITIONS:
            return "An analytics line position must be front or behind."
        if "transparency" in line and (not _is_number(line["transparency"]) or not 0 <= line["transparency"] <= 100):
            return "An analytics line transparency must be between 0 and 100."
        if "label" in line and type(line["label"]) is not bool:
            return "An analytics line label must be true or false."
    return None


def percentile(values: list[float], percent: float) -> float:
    """Linear interpolation between ranks (rank = p/100 * (n - 1)); from docs, not measured (the exact rule is a guess)."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("no values")
    rank = percent / 100.0 * (len(ordered) - 1)
    low = int(math.floor(rank))
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def trend_fit(xs: list[float], ys: list[float]) -> tuple[float, float] | None:
    """(slope, intercept) of the least-squares line y = slope * x + intercept, or None with fewer than two distinct x."""
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = sxy / sxx
    return slope, mean_y - slope * mean_x


def line_name(line: dict[str, Any]) -> str:
    kind = str(line.get("kind"))
    name = KIND_LABELS.get(kind, kind)
    if kind == "percentile" and _is_number(line.get("value")):
        value = line["value"]
        return f"{name} ({value:g}%)"
    return name


def resolve(
    lines: list[dict[str, Any]],
    visual_type: str,
    points: list[tuple[float, float]],
) -> list[dict[str, Any]]:
    """The lines to draw: one dict per saved line that this visual type can draw and that has figures.

    points = the plotted (x, y) pairs: x is the category position (0, 1, 2 ...) on a column, bar or line chart and the
    X value on a scatter. A line that cannot be computed (no points, or a trend with fewer than two distinct x) is
    returned with "ok" False and a "message", so the pane can say why nothing is drawn."""
    ys = [y for _, y in points]
    out: list[dict[str, Any]] = []
    for index, line in enumerate(lines or []):
        kind = str(line.get("kind"))
        if kind not in kinds_for_type(visual_type):
            continue
        item: dict[str, Any] = {
            "index": index,
            "kind": kind,
            "name": line_name(line),
            "color": line.get("color") if is_hex_color(line.get("color")) else DEFAULT_COLORS[kind],
            "style": line.get("style") if line.get("style") in STYLES else "dashed",
            "transparency": float(line["transparency"]) if _is_number(line.get("transparency")) else 0.0,
            "position": line.get("position") if line.get("position") in POSITIONS else "front",
            "showLabel": line.get("label") is True,
            "ok": False,
            "message": "",
            "value": None,
        }
        if kind == "constant":
            item["value"] = float(line["value"]) if _is_number(line.get("value")) else None
            item["ok"] = item["value"] is not None
        elif kind == "trend":
            fit = trend_fit([x for x, _ in points], ys)
            if fit is None:
                item["message"] = "A trend line needs at least two points with different positions."
            else:
                slope, intercept = fit
                x0 = min(x for x, _ in points)
                x1 = max(x for x, _ in points)
                item.update(ok=True, slope=slope, intercept=intercept, x0=x0, x1=x1,
                            y0=slope * x0 + intercept, y1=slope * x1 + intercept)
                item["value"] = item["y1"]
        elif not ys:
            item["message"] = "No plotted values to take the line from."
        elif kind == "average":
            item.update(value=sum(ys) / len(ys), ok=True)
        elif kind == "min":
            item.update(value=min(ys), ok=True)
        elif kind == "max":
            item.update(value=max(ys), ok=True)
        elif kind == "median":
            item.update(value=percentile(ys, 50), ok=True)
        elif kind == "percentile":
            pct = float(line["value"]) if _is_number(line.get("value")) else 50.0
            item.update(value=percentile(ys, pct), ok=True)
        out.append(item)
    return out


def axis_values(resolved: list[dict[str, Any]]) -> list[float]:
    """The values the value axis must reach so every drawn line is inside the plot (a guess for Power BI, not measured)."""
    out: list[float] = []
    for item in resolved:
        if not item.get("ok"):
            continue
        if item["kind"] == "trend":
            out.extend([float(item["y0"]), float(item["y1"])])
        elif item.get("value") is not None:
            out.append(float(item["value"]))
    return out
