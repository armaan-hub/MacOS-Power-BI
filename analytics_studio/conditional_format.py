"""UX4.7: conditional formatting of table and matrix value cells (background colour, font colour, data bars).

Power BI rule used (from docs, not measured; Microsoft "Apply conditional table formatting"): Background and Font colour
default to a gradient, the lowest value takes the minimum colour, the highest the maximum colour and the rest are linear in
between; a blank cell is not formatted. Data bars take a positive and a negative colour; the bar length runs from the lowest
value (zero when every value is positive) to the highest, and a negative bar grows left of the axis.
"""

from __future__ import annotations

import math
from typing import Any

CF_KINDS = ("background", "font", "data_bars")
# Defaults (from docs, not measured): the light-blue to blue gradient of the Power BI default theme.
DEFAULT_MIN_COLOR = "#DEEFFF"
DEFAULT_MAX_COLOR = "#118DFF"
DEFAULT_FONT_MIN_COLOR = "#118DFF"
DEFAULT_FONT_MAX_COLOR = "#0B3D75"
DEFAULT_POSITIVE_BAR_COLOR = "#118DFF"
DEFAULT_NEGATIVE_BAR_COLOR = "#D64550"


def is_hex_color(value: Any) -> bool:
    return (
        isinstance(value, str) and len(value) == 7 and value[0] == "#"
        and all(character in "0123456789abcdefABCDEF" for character in value[1:])
    )


def default_rule(kind: str) -> dict[str, str]:
    if kind == "background":
        return {"min_color": DEFAULT_MIN_COLOR, "max_color": DEFAULT_MAX_COLOR}
    if kind == "font":
        return {"min_color": DEFAULT_FONT_MIN_COLOR, "max_color": DEFAULT_FONT_MAX_COLOR}
    if kind == "data_bars":
        return {"positive_color": DEFAULT_POSITIVE_BAR_COLOR, "negative_color": DEFAULT_NEGATIVE_BAR_COLOR}
    raise ValueError(f"Unknown conditional format kind {kind!r}.")


_RULE_KEYS = {
    "background": ("min_color", "max_color"),
    "font": ("min_color", "max_color"),
    "data_bars": ("positive_color", "negative_color"),
}


def validate_conditional_formats(value: Any) -> str | None:
    """Return a message when the saved ``conditional_formats`` value is malformed, else None."""
    if not isinstance(value, dict):
        return "Report visual conditional_formats must be an object."
    for field, rules in value.items():
        if not isinstance(field, str) or not field:
            return "Report visual conditional_formats needs a field name for each entry."
        if not isinstance(rules, dict):
            return "Each conditional format entry must be an object."
        for kind, rule in rules.items():
            if kind not in CF_KINDS:
                return f"Unknown conditional format {kind!r}; use background, font or data_bars."
            if not isinstance(rule, dict) or set(rule) - set(_RULE_KEYS[kind]):
                return f"The {kind} conditional format must be an object with {' and '.join(_RULE_KEYS[kind])}."
            if any(not is_hex_color(rule.get(key)) for key in rule):
                return "Conditional format colors must use #RRGGBB hex values."
    return None


def _mix(low: str, high: str, fraction: float) -> str:
    fraction = min(1.0, max(0.0, fraction))
    channels = []
    for offset in (1, 3, 5):
        a, b = int(low[offset:offset + 2], 16), int(high[offset:offset + 2], 16)
        channels.append(round(a + (b - a) * fraction))
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def cell_formats(values: list[Any], rules: dict[str, Any]) -> list[dict[str, Any] | None]:
    """Per-cell format for one field's cells (``values`` in display order; a blank or text cell is None).

    Each result is None (unformatted) or a dict with the keys present: ``background`` and ``font`` (#rrggbb),
    ``bar_start``, ``bar_end`` (0..1 of the cell width; the bar fills start to end) and ``bar_color``.
    A gradient over equal values takes the minimum colour (guess: Power BI shows the minimum colour for a single value).
    """
    numbers = [_number(value) for value in values]
    present = [number for number in numbers if number is not None]
    if not present or not rules:
        return [None] * len(numbers)
    low, high = min(present), max(present)
    span = high - low
    bar_low, bar_high = min(0.0, low), max(0.0, high)
    bar_span = bar_high - bar_low
    axis = (0.0 - bar_low) / bar_span if bar_span > 0 else 0.0
    result: list[dict[str, Any] | None] = []
    for number in numbers:
        if number is None:
            result.append(None)
            continue
        cell: dict[str, Any] = {}
        fraction = (number - low) / span if span > 0 else 0.0
        for kind in ("background", "font"):
            rule = rules.get(kind)
            if isinstance(rule, dict):
                defaults = default_rule(kind)
                cell[kind] = _mix(
                    str(rule.get("min_color", defaults["min_color"])),
                    str(rule.get("max_color", defaults["max_color"])),
                    fraction,
                )
        bars = rules.get("data_bars")
        if isinstance(bars, dict) and bar_span > 0:
            defaults = default_rule("data_bars")
            position = (number - bar_low) / bar_span
            if number >= 0:
                cell["bar_start"], cell["bar_end"] = axis, position
                cell["bar_color"] = str(bars.get("positive_color", defaults["positive_color"]))
            else:
                cell["bar_start"], cell["bar_end"] = position, axis
                cell["bar_color"] = str(bars.get("negative_color", defaults["negative_color"]))
        result.append(cell or None)
    return result
