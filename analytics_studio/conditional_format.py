"""UX4.7: conditional formatting of table and matrix value cells (background colour, font colour, data bars).

Power BI rule used (from docs, not measured; Microsoft "Apply conditional table formatting"): Background and Font colour
default to a gradient, the lowest value takes the minimum colour, the highest the maximum colour and the rest are linear in
between; a blank cell is not formatted. Data bars take a positive and a negative colour; the bar length runs from the lowest
value (zero when every value is positive) to the highest, and a negative bar grows left of the axis.
"""

from __future__ import annotations

import math
from typing import Any

CF_KINDS = ("background", "font", "data_bars", "icons")
# UX7.5: a background or font colour is a gradient (the saved entry has no ``style``), colour rules, or a field value.
CF_STYLES = ("gradient", "rules", "field_value")
RULE_OPERATORS = (">=", ">", "<", "<=", "=", "between")
ICON_SHAPES = ("circle", "triangle", "diamond")
DEFAULT_TEXT_COLOR = "#344251"  # the table cell text colour (TableCard.qml) when no font rule is set
MIN_TEXT_CONTRAST = 4.5
MIN_BAR_CONTRAST = 3.0
CELL_WHITE = "#ffffff"
DEFAULT_ICON_COLOR = "#344251"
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
    if kind == "icons":
        return {"rules": []}
    raise ValueError(f"Unknown conditional format kind {kind!r}.")


_RULE_KEYS = {
    "background": ("min_color", "max_color"),
    "font": ("min_color", "max_color"),
    "data_bars": ("positive_color", "negative_color"),
}


def default_colour_rule(style: str) -> dict[str, Any]:
    """A new colour rule set of the given style ("rules" starts with no rule; "field_value" with no field chosen)."""
    if style == "rules":
        return {"style": "rules", "rules": []}
    if style == "field_value":
        return {"style": "field_value", "field": ""}
    raise ValueError(f"Unknown conditional format style {style!r}.")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _validate_rule_list(rules: Any, kind: str) -> str | None:
    if not isinstance(rules, list):
        return f"The {kind} conditional format rules must be a list."
    for rule in rules:
        if not isinstance(rule, dict):
            return f"Each {kind} conditional format rule must be an object."
        allowed = {"op", "value", "value2", "icon" if kind == "icons" else "color"}
        if kind == "icons":
            allowed.add("color")
        if set(rule) - allowed:
            return f"A {kind} conditional format rule has an unknown key."
        if rule.get("op") not in RULE_OPERATORS:
            return f"A {kind} conditional format rule needs an operator: {', '.join(RULE_OPERATORS)}."
        if not _is_number(rule.get("value")):
            return f"A {kind} conditional format rule needs a number as its value."
        if rule["op"] == "between":
            if not _is_number(rule.get("value2")):
                return f"A between rule of the {kind} conditional format needs a second number."
        elif "value2" in rule:
            return f"Only a between rule of the {kind} conditional format has a second number."
        if kind == "icons":
            if rule.get("icon") not in ICON_SHAPES:
                return f"An icons rule needs an icon: {', '.join(ICON_SHAPES)}."
            if "color" in rule and not is_hex_color(rule["color"]):
                return "Conditional format colors must use #RRGGBB hex values."
        elif not is_hex_color(rule.get("color")):
            return "Conditional format colors must use #RRGGBB hex values."
    return None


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
                return f"Unknown conditional format {kind!r}; use background, font, data_bars or icons."
            if not isinstance(rule, dict):
                return f"The {kind} conditional format must be an object."
            if kind == "icons":
                if set(rule) - {"rules"}:
                    return "The icons conditional format must be an object with rules."
                problem = _validate_rule_list(rule.get("rules"), kind)
                if problem:
                    return problem
                continue
            style = rule.get("style", "gradient")
            if kind == "data_bars" and style != "gradient":
                return "Data bars have no style."
            if style not in CF_STYLES:
                return f"Unknown conditional format style {style!r}; use gradient, rules or field_value."
            if style == "rules":
                if set(rule) - {"style", "rules"}:
                    return f"The {kind} rules conditional format must be an object with style and rules."
                problem = _validate_rule_list(rule.get("rules"), kind)
                if problem:
                    return problem
                continue
            if style == "field_value":
                if set(rule) - {"style", "field"}:
                    return f"The {kind} field value conditional format must be an object with style and field."
                if not isinstance(rule.get("field"), str):
                    return f"The {kind} field value conditional format needs a field name."
                continue
            if set(rule) - set(_RULE_KEYS[kind]) - {"style"}:
                return f"The {kind} conditional format must be an object with {' and '.join(_RULE_KEYS[kind])}."
            if any(not is_hex_color(rule.get(key)) for key in rule if key != "style"):
                return "Conditional format colors must use #RRGGBB hex values."
    return None


def rule_matches(rule: dict[str, Any], number: float) -> bool:
    """Whether one ``if value <op> <number>`` rule holds (between runs from the lower to the higher number, both included)."""
    operator, bound = rule.get("op"), rule.get("value")
    if operator == "between":
        low, high = sorted((float(bound), float(rule.get("value2"))))
        return low <= number <= high
    if operator == ">=":
        return number >= bound
    if operator == ">":
        return number > bound
    if operator == "<=":
        return number <= bound
    if operator == "<":
        return number < bound
    return number == bound  # "="


def first_matching_rule(rules: list[dict[str, Any]], number: float) -> dict[str, Any] | None:
    """The first rule in the saved order that holds for ``number`` (first match wins), else None."""
    for rule in rules:
        if isinstance(rule, dict) and rule_matches(rule, number):
            return rule
    return None


def _luminance(color: str) -> float:
    channels = []
    for offset in (1, 3, 5):
        value = int(color[offset:offset + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(first: str, second: str) -> float:
    """The WCAG contrast ratio of two #RRGGBB colours (1 to 21)."""
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def readable_text_color(background: str, current: str = DEFAULT_TEXT_COLOR) -> str | None:
    """None when ``current`` already reads on ``background`` (>= 4.5:1); else black or white, whichever has the higher contrast."""
    if contrast_ratio(current, background) >= MIN_TEXT_CONTRAST:
        return None
    return "#000000" if contrast_ratio("#000000", background) >= contrast_ratio("#ffffff", background) else "#ffffff"


def visible_bar_color(color: str, cell_color: str) -> str:
    """``color`` itself when it reaches 3:1 against the cell; else the nearest darker (or lighter) shade that does."""
    if contrast_ratio(color, cell_color) >= MIN_BAR_CONTRAST:
        return color
    for target in ("#000000", "#ffffff"):
        for step in range(1, 21):
            candidate = _mix(color, target, step / 20)
            if contrast_ratio(candidate, cell_color) >= MIN_BAR_CONTRAST:
                return candidate
    return "#000000" if contrast_ratio("#000000", cell_color) >= contrast_ratio("#ffffff", cell_color) else "#ffffff"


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


def cell_formats(
    values: list[Any], rules: dict[str, Any], field_texts: dict[str, list[Any]] | None = None,
) -> list[dict[str, Any] | None]:
    """Per-cell format for one field's cells (``values`` in display order; a blank or text cell is None).

    Each result is None (unformatted) or a dict with the keys present: ``background`` and ``font`` (#rrggbb),
    ``bar_start``, ``bar_end`` (0..1 of the cell width; the bar fills start to end), ``bar_color``, and ``icon`` (a shape of
    ICON_SHAPES) with ``icon_color``.
    A gradient over equal values takes the minimum colour (guess: Power BI shows the minimum colour for a single value).
    ``field_texts`` maps a field name to that field's text in each row, for the "field_value" style.
    UX7.5: a background or font entry has a ``style`` (gradient when absent, "rules", "field_value"); the rule styles need a
    number in the cell and take the first rule that holds; the field value style takes the row's text when it is #RRGGBB.
    """
    numbers = [_number(value) for value in values]
    present = [number for number in numbers if number is not None]
    if not rules:
        return [None] * len(numbers)
    low, high = (min(present), max(present)) if present else (0.0, 0.0)
    span = high - low
    bar_low, bar_high = min(0.0, low), max(0.0, high)
    bar_span = bar_high - bar_low
    axis = (0.0 - bar_low) / bar_span if bar_span > 0 else 0.0
    result: list[dict[str, Any] | None] = []
    for row_index, number in enumerate(numbers):
        cell: dict[str, Any] = {}
        fraction = (number - low) / span if number is not None and span > 0 else 0.0
        for kind in ("background", "font"):
            rule = rules.get(kind)
            if not isinstance(rule, dict):
                continue
            style = rule.get("style", "gradient")
            if style == "field_value":
                texts = (field_texts or {}).get(str(rule.get("field", "")), [])
                text = str(texts[row_index]).strip() if row_index < len(texts) and texts[row_index] is not None else ""
                if is_hex_color(text):
                    cell[kind] = text.lower()
            elif number is None:
                continue
            elif style == "rules":
                match = first_matching_rule(rule.get("rules", []), number)
                if match is not None:
                    cell[kind] = str(match["color"]).lower()
            else:
                defaults = default_rule(kind)
                cell[kind] = _mix(
                    str(rule.get("min_color", defaults["min_color"])),
                    str(rule.get("max_color", defaults["max_color"])),
                    fraction,
                )
        if number is not None:
            icons = rules.get("icons")
            if isinstance(icons, dict):
                match = first_matching_rule(icons.get("rules", []), number)
                if match is not None:
                    cell["icon"] = match["icon"]
                    cell["icon_color"] = str(match.get("color", DEFAULT_ICON_COLOR)).lower()
            bars = rules.get("data_bars")
            if isinstance(bars, dict) and bar_span > 0:
                defaults = default_rule("data_bars")
                position = (number - bar_low) / bar_span
                if number >= 0:
                    cell["bar_start"], cell["bar_end"] = axis, position
                    cell["bar_color"] = str(bars.get("positive_color", defaults["positive_color"]))
                    default_bar = defaults["positive_color"]
                else:
                    cell["bar_start"], cell["bar_end"] = position, axis
                    cell["bar_color"] = str(bars.get("negative_color", defaults["negative_color"]))
                    default_bar = defaults["negative_color"]
                if cell["bar_color"].lower() == default_bar.lower():  # only the default colour is adjusted, never the user's
                    cell["bar_color"] = visible_bar_color(cell["bar_color"], cell.get("background", CELL_WHITE))
        if "background" in cell and "font" not in cell and "font" not in rules:
            text_color = readable_text_color(cell["background"])  # UX7.5: the default text reads on the cell colour
            if text_color is not None:
                cell["font"] = text_color
        result.append(cell or None)
    return result
