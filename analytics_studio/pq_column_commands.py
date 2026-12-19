"""UX5.4: the Power Query column commands that write one M function call (Extract, Date, Rounding, Format).

One table (``COMMANDS``) drives both ribbon pages:

* Add Column > Extract / Date / Rounding adds a new column: an ``add_custom_column`` step whose formula is
  ``expression(key, column_ref="[Code]", args)``, e.g. ``Table.AddColumn(prev, "Length", each Text.Length([Code]), Int64.Type)``.
* Transform > Extract / Date / Rounding / Format replaces the column in place: a ``transform_column_function`` step,
  written as ``Table.TransformColumns(prev, {{"Code", each Text.Length(_), Int64.Type}})``.

The M functions come from the Power Query M engine (``analytics_studio/m_engine``); this module only names them.

Names, step names and the "which column type enables the command" rule are **from docs, not measured** (Microsoft's
"Add a column from examples", "Add Column" and "Transform" ribbon pages); the parked Power BI answer check can measure
them later, and every one of them is in ``COMMANDS`` below so there is one place to change. Nothing here imports the
transformations module (it imports this one).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Column types (app names) each input kind accepts.
INPUT_TYPES: dict[str, tuple[str, ...]] = {
    "text": ("text",),
    "date": ("date", "datetime"),
    "number": ("whole_number", "decimal_number"),
    "time": ("time", "datetime"),
}
INPUT_KIND_WORDS = {"text": "text", "date": "date or date/time", "number": "number", "time": "time or date/time"}


@dataclass(frozen=True)
class ColumnCommand:
    key: str
    group: str                    # "extract" | "date" | "time" | "rounding" | "format"
    label: str                    # menu text
    input_kind: str               # "text" | "date" | "number"
    template: str                 # M with {c} for the column and {0} {1} for the arguments
    output_type: str              # app type, or "same" (the input column's own type), or "round" (digits decide)
    arg_names: tuple[str, ...] = ()
    new_column_name: str | None = None   # Add Column name; None = the command exists on Transform only
    add_step_name: str | None = None     # from docs, not measured
    transform_step_name: str | None = None  # from docs, not measured


_COMMAND_LIST = (
    # Extract (text)
    ColumnCommand("text_length", "extract", "Length", "text", "Text.Length({c})", "whole_number", (),
                  "Length", "Inserted Text Length", "Extracted Text Length"),
    ColumnCommand("first_characters", "extract", "First Characters...", "text", "Text.Start({c}, {0})", "text", ("count",),
                  "First Characters", "Inserted First Characters", "Extracted First Characters"),
    ColumnCommand("last_characters", "extract", "Last Characters...", "text", "Text.End({c}, {0})", "text", ("count",),
                  "Last Characters", "Inserted Last Characters", "Extracted Last Characters"),
    ColumnCommand("text_range", "extract", "Range...", "text", "Text.Middle({c}, {0}, {1})", "text", ("start", "count"),
                  "Text Range", "Inserted Text Range", "Extracted Text Range"),
    # Date (date, date/time)
    ColumnCommand("date_year", "date", "Year", "date", "Date.Year({c})", "whole_number", (),
                  "Year", "Inserted Year", "Extracted Year"),
    ColumnCommand("date_month", "date", "Month", "date", "Date.Month({c})", "whole_number", (),
                  "Month", "Inserted Month", "Extracted Month"),
    ColumnCommand("date_month_name", "date", "Name of Month", "date", "Date.MonthName({c})", "text", (),
                  "Month Name", "Inserted Month Name", "Extracted Month Name"),
    ColumnCommand("date_quarter", "date", "Quarter of Year", "date", "Date.QuarterOfYear({c})", "whole_number", (),
                  "Quarter", "Inserted Quarter", "Extracted Quarter"),
    ColumnCommand("date_day", "date", "Day", "date", "Date.Day({c})", "whole_number", (),
                  "Day", "Inserted Day", "Extracted Day"),
    ColumnCommand("date_day_name", "date", "Name of Day", "date", "Date.DayOfWeekName({c})", "text", (),
                  "Day Name", "Inserted Day Name", "Extracted Day Name"),
    ColumnCommand("date_start_of_month", "date", "Start of Month", "date", "Date.StartOfMonth({c})", "same", (),
                  "Start of Month", "Inserted Start of Month", "Calculated Start of Month"),
    ColumnCommand("date_end_of_month", "date", "End of Month", "date", "Date.EndOfMonth({c})", "same", (),
                  "End of Month", "Inserted End of Month", "Calculated End of Month"),
    # UX6.1: more Date commands (the engine evaluates all of these; names and step names from docs, not measured)
    ColumnCommand("date_week_of_year", "date", "Week of Year", "date", "Date.WeekOfYear({c})", "whole_number", (),
                  "Week of Year", "Inserted Week of Year", "Extracted Week of Year"),
    ColumnCommand("date_day_of_week", "date", "Day of Week", "date", "Date.DayOfWeek({c})", "whole_number", (),
                  "Day of Week", "Inserted Day of Week", "Extracted Day of Week"),
    ColumnCommand("date_day_of_year", "date", "Day of Year", "date", "Date.DayOfYear({c})", "whole_number", (),
                  "Day of Year", "Inserted Day of Year", "Extracted Day of Year"),
    ColumnCommand("date_start_of_quarter", "date", "Start of Quarter", "date", "Date.StartOfQuarter({c})", "same", (),
                  "Start of Quarter", "Inserted Start of Quarter", "Calculated Start of Quarter"),
    ColumnCommand("date_end_of_quarter", "date", "End of Quarter", "date", "Date.EndOfQuarter({c})", "same", (),
                  "End of Quarter", "Inserted End of Quarter", "Calculated End of Quarter"),
    ColumnCommand("date_start_of_year", "date", "Start of Year", "date", "Date.StartOfYear({c})", "same", (),
                  "Start of Year", "Inserted Start of Year", "Calculated Start of Year"),
    ColumnCommand("date_end_of_year", "date", "End of Year", "date", "Date.EndOfYear({c})", "same", (),
                  "End of Year", "Inserted End of Year", "Calculated End of Year"),
    # Time (time, date/time): UX6.1
    ColumnCommand("time_hour", "time", "Hour", "time", "Time.Hour({c})", "whole_number", (),
                  "Hour", "Inserted Hour", "Extracted Hour"),
    ColumnCommand("time_minute", "time", "Minute", "time", "Time.Minute({c})", "whole_number", (),
                  "Minute", "Inserted Minute", "Extracted Minute"),
    ColumnCommand("time_second", "time", "Second", "time", "Time.Second({c})", "whole_number", (),
                  "Second", "Inserted Second", "Extracted Second"),
    # Rounding (number)
    ColumnCommand("round", "rounding", "Round...", "number", "Number.Round({c}, {0})", "round", ("digits",),
                  "Rounded Off", "Inserted Rounded Off", "Rounded Off"),
    ColumnCommand("round_up", "rounding", "Round Up", "number", "Number.RoundUp({c})", "whole_number", (),
                  "Rounded Up", "Inserted Rounded Up", "Rounded Up"),
    ColumnCommand("round_down", "rounding", "Round Down", "number", "Number.RoundDown({c})", "whole_number", (),
                  "Rounded Down", "Inserted Rounded Down", "Rounded Down"),
    # Format (text, Transform tab only)
    ColumnCommand("add_prefix", "format", "Add Prefix...", "text", "{0} & {c}", "text", ("text",),
                  None, None, "Added Prefix"),
    ColumnCommand("add_suffix", "format", "Add Suffix...", "text", "{c} & {0}", "text", ("text",),
                  None, None, "Added Suffix"),
)
COMMANDS: dict[str, ColumnCommand] = {command.key: command for command in _COMMAND_LIST}
GROUP_KEYS = ("extract", "date", "time", "rounding", "format")


def commands_in(group: str, *, add_column: bool) -> list[ColumnCommand]:
    return [
        command for command in _COMMAND_LIST
        if command.group == group and (not add_column or command.new_column_name is not None)
    ]


def _m_text(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def check_arguments(key: str, args: list[Any]) -> list[Any]:
    """The arguments of one command, validated. Raises ValueError with a sentence for the user."""
    command = COMMANDS[key]
    if len(args) != len(command.arg_names):
        raise ValueError(f"{command.label.rstrip('.')} needs {len(command.arg_names)} value(s).")
    clean: list[Any] = []
    for name, value in zip(command.arg_names, args):
        if name == "text":
            if not isinstance(value, str) or value == "":
                raise ValueError("Enter the text to add.")
            clean.append(value)
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name.title()} must be a whole number.")
        if name in {"count", "start"} and value < 0:
            raise ValueError(f"{name.title()} must be zero or greater.")
        if abs(value) > 10_000:
            raise ValueError(f"{name.title()} is too large.")
        clean.append(value)
    return clean


def column_reference(column: str) -> str:
    """A field reference as M writes it inside ``each``: ``[Code]`` or ``[#"Odd]Name"]``."""
    if re.fullmatch(r"[A-Za-z0-9_ ]+", column) and column == column.strip() and column:
        return f"[{column}]"
    return f'[#{_m_text(column)}]'


def expression(key: str, column_ref: str, args: list[Any]) -> str:
    """The M expression of a command; ``column_ref`` is ``[Code]`` (Add Column) or ``_`` (Transform)."""
    command = COMMANDS[key]
    values = [_m_text(value) if isinstance(value, str) else str(value) for value in args]
    return command.template.format(*values, c=column_ref)


def resolved_output_type(key: str, args: list[Any], input_type: str | None) -> str:
    command = COMMANDS[key]
    if command.output_type == "same":
        return "datetime" if input_type == "datetime" else "date"
    if command.output_type == "round":
        return "decimal_number" if args and args[0] > 0 else "whole_number"
    return command.output_type


def disabled_reason(key: str, column_type: str | None, *, column_name: str | None = None) -> str | None:
    """Why a command cannot run on a column of this type (None = it can).

    Power BI greys these out for a column of another type (from docs, not measured). An unknown type counts as text."""
    command = COMMANDS[key]
    actual = column_type or "text"
    if actual == "number":
        actual = "decimal_number"
    if actual in INPUT_TYPES[command.input_kind]:
        return None
    target = f"column {column_name!r}" if column_name else "the selected column"
    return (
        f"{command.label.rstrip('.')} needs a {INPUT_KIND_WORDS[command.input_kind]} column; "
        f"{target} is {actual.replace('_', ' ')}."
    )


_FIELD_PATTERN = r'(?P<col>\[#"(?:[^"]|"")*"\]|\[[A-Za-z0-9_ ]+\])'


def _match_template(text: str, column_pattern: str) -> tuple[str, list[Any], re.Match[str]] | None:
    """Match ``text`` against every command template; ``column_pattern`` stands for ``{c}``."""
    text = text.strip()
    for key, command in COMMANDS.items():
        pattern = ""
        for part in re.split(r"(\{c\}|\{\d\})", command.template):
            if part == "{c}":
                pattern += column_pattern
            elif re.fullmatch(r"\{\d\}", part):
                pattern += f"(?P<a{part[1]}>.+?)"
            else:
                pattern += re.escape(part)
        match = re.fullmatch(pattern, text, re.DOTALL)
        if match is None:
            continue
        args: list[Any] = []
        try:
            for index, name in enumerate(command.arg_names):
                raw = match.group(f"a{index}").strip()
                if name == "text":
                    literal = re.fullmatch(r'"((?:[^"]|"")*)"', raw, re.DOTALL)
                    if literal is None:
                        raise ValueError(raw)
                    args.append(literal.group(1).replace('""', '"'))
                else:
                    args.append(int(raw))
        except ValueError:
            continue
        return key, args, match
    return None


def parse_transform_body(body: str) -> tuple[str, list[Any]] | None:
    """Read the ``each`` body of a Table.TransformColumns entry back to (command key, arguments), or None.

    ``body`` is the text after ``each`` with ``_`` as the column, e.g. ``Text.Start(_, 3)``."""
    found = _match_template(body, "_")
    return None if found is None else (found[0], found[1])


def formula_output_type(expression: str, column_types: dict[str, str] | None) -> str | None:
    """The app type an Add Column formula written by one of these commands gives (None when it is not one of them).

    ``expression`` is the text after ``each`` with ``[Code]`` as the column; the type follows the command's own rule
    (``resolved_output_type``), so the M check can type formulas the expression compiler does not know."""
    found = _match_template(expression, _FIELD_PATTERN)
    if found is None:
        return None
    key, args, match = found
    field = match.group("col")
    if field.startswith("[#"):
        column = field[3:-2].replace('""', '"')
    else:
        column = field[1:-1]
    return resolved_output_type(key, args, (column_types or {}).get(column))
