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
    "number": ("whole_number", "decimal_number", "fixed_decimal", "percentage"),
    "time": ("time", "datetime"),
    "datetime": ("datetime",),
    "duration": ("duration",),
}
INPUT_KIND_WORDS = {"text": "text", "date": "date or date/time", "number": "number", "time": "time or date/time", "datetime": "date/time", "duration": "duration"}


@dataclass(frozen=True)
class ColumnCommand:
    key: str
    group: str                    # "extract" | "date" | "time" | "rounding" | "format" | "information" | "scientific" | "standard" | "trigonometry"
    label: str                    # menu text
    input_kind: str               # "text" | "date" | "number"
    template: str                 # M with {c} for the column and {0} {1} for the arguments
    output_type: str              # app type, or "same" (the input column's own date type), "number_arg" (whole when the input and the argument are whole), or "round" (digits decide)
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
    # UX8.3 A: Week of Month, Start / End of Week, End of Day (default first day of the week, no Day.* argument; labels, new column names and
    # step names are NEEDS-PBI-CHECK). Date.WeekOfMonth(#date(2024,3,31)) = 6 and (#date(2026,12,31)) = 5: tests/pq_audit1_answers.json key 326,
    # tests/pq_datetime_answers.json d1_218. Date.StartOfWeek(#date(2026,12,31)) = 2026-12-27: pq_datetime_answers.json d1_95 (audit1 key 334).
    # Date.EndOfWeek(#datetime(2024,3,6,1,2,3)) = 3/9/2024 11:59:59 PM: pq_audit1_answers.json key 336. Date.EndOfDay(#date(2026,6,15)) = 2026-06-15:
    # pq_datetime_answers.json d1_324 (a date stays a date). On a date/time column End of Week / End of Day give 23:59:59.9999999, which the app cannot
    # store (100 ns; same refusal as End of Month today): OPEN_ITEMS line, not widened here.
    ColumnCommand("date_week_of_month", "date", "Week of Month", "date", "Date.WeekOfMonth({c})", "whole_number", (),
                  "Week of Month", "Inserted Week of Month", "Extracted Week of Month"),
    ColumnCommand("date_start_of_week", "date", "Start of Week", "date", "Date.StartOfWeek({c})", "same", (),
                  "Start of Week", "Inserted Start of Week", "Calculated Start of Week"),
    ColumnCommand("date_end_of_week", "date", "End of Week", "date", "Date.EndOfWeek({c})", "same", (),
                  "End of Week", "Inserted End of Week", "Calculated End of Week"),
    ColumnCommand("date_end_of_day", "date", "End of Day", "date", "Date.EndOfDay({c})", "same", (),
                  "End of Day", "Inserted End of Day", "Calculated End of Day"),
    # UX7.3 D: Date Only (a date/time column becomes its date). DateTime.Date: tests/pq_datetime_answers.json, tests/pq_audit1_answers.json.
    ColumnCommand("date_only", "date", "Date Only", "datetime", "DateTime.Date({c})", "date", (),
                  "Date Only", "Inserted Date", "Extracted Date"),
    # Time (time, date/time): UX6.1
    ColumnCommand("time_hour", "time", "Hour", "time", "Time.Hour({c})", "whole_number", (),
                  "Hour", "Inserted Hour", "Extracted Hour"),
    ColumnCommand("time_minute", "time", "Minute", "time", "Time.Minute({c})", "whole_number", (),
                  "Minute", "Inserted Minute", "Extracted Minute"),
    ColumnCommand("time_second", "time", "Second", "time", "Time.Second({c})", "whole_number", (),
                  "Second", "Inserted Second", "Extracted Second"),
    # UX8.3 B: Duration group (a duration column; labels, new column names and step names are NEEDS-PBI-CHECK). The M functions are the engine's
    # own; measured answers: Duration.Days tests/pq_audit1_answers.json key 353 (359), pq_datetime_answers.json d1_155 (1), d1_56 (-1);
    # Duration.Hours d1_247 (-20); Duration.Minutes d1_228 (2); Duration.Seconds d1_59 (4); Duration.TotalDays d1_5 (10), d3_61
    # (1.0854629629629629); Duration.TotalHours d1_133 (26.051111111111108); Duration.TotalSeconds audit1 key 357 (3599), d1_28 (0).
    # Total Years / Total Minutes / Subtract / Multiply / Divide / Statistics are not here (no measured answer or not built: OPEN_ITEMS).
    ColumnCommand("duration_days", "duration", "Days", "duration", "Duration.Days({c})", "whole_number", (),
                  "Days", "Inserted Days", "Extracted Days"),
    ColumnCommand("duration_hours", "duration", "Hours", "duration", "Duration.Hours({c})", "whole_number", (),
                  "Hours", "Inserted Hours", "Extracted Hours"),
    ColumnCommand("duration_minutes", "duration", "Minutes", "duration", "Duration.Minutes({c})", "whole_number", (),
                  "Minutes", "Inserted Minutes", "Extracted Minutes"),
    ColumnCommand("duration_seconds", "duration", "Seconds", "duration", "Duration.Seconds({c})", "decimal_number", (),
                  "Seconds", "Inserted Seconds", "Extracted Seconds"),
    ColumnCommand("duration_total_days", "duration", "Total Days", "duration", "Duration.TotalDays({c})", "decimal_number", (),
                  "Total Days", "Inserted Total Days", "Calculated Total Days"),
    ColumnCommand("duration_total_hours", "duration", "Total Hours", "duration", "Duration.TotalHours({c})", "decimal_number", (),
                  "Total Hours", "Inserted Total Hours", "Calculated Total Hours"),
    ColumnCommand("duration_total_seconds", "duration", "Total Seconds", "duration", "Duration.TotalSeconds({c})", "decimal_number", (),
                  "Total Seconds", "Inserted Total Seconds", "Calculated Total Seconds"),
    # UX8.3 C: Transform > JSON (a text column of JSON text -> Record / List cells). Json.Document of text: measured, tests/pq_audit1_answers.json
    # key 439 (record with a list, a number and a text), tests/pq_kinds_answers.json r7_json (a record that Table.ExpandRecordColumn expands),
    # tests/pq_fix5_answers.json FIX5b-06 (a list of numbers). Transform only. The step name "Parsed JSON" is NEEDS-PBI-CHECK.
    ColumnCommand("json_parse", "json", "JSON", "text", "Json.Document({c})", "any", (),
                  None, None, "Parsed JSON"),
    # Rounding (number)
    ColumnCommand("round", "rounding", "Round...", "number", "Number.Round({c}, {0})", "round", ("digits",),
                  "Rounded Off", "Inserted Rounded Off", "Rounded Off"),
    ColumnCommand("round_up", "rounding", "Round Up", "number", "Number.RoundUp({c})", "whole_number", (),
                  "Rounded Up", "Inserted Rounded Up", "Rounded Up"),
    ColumnCommand("round_down", "rounding", "Round Down", "number", "Number.RoundDown({c})", "whole_number", (),
                  "Rounded Down", "Inserted Rounded Down", "Rounded Down"),
    # UX7.3 A: Information and Scientific (number). The M functions are the engine's, each with a measured answer
    # (Number.IsEven / IsOdd / Sign: tests/pq_datetime_answers.json, tests/pq_audit1_answers.json; Number.Abs / Sqrt / Exp / Ln /
    # Log10 / Power / Factorial: tests/pq_math1_answers.json, tests/pq_audit1_answers.json). Labels, new column names, step names and
    # the result types are NEEDS-PBI-CHECK (UX7.3 OPEN_ITEMS line).
    ColumnCommand("number_is_even", "information", "Is Even", "number", "Number.IsEven({c})", "boolean", (),
                  "Is Even", "Inserted Is Even", "Calculated Is Even"),
    ColumnCommand("number_is_odd", "information", "Is Odd", "number", "Number.IsOdd({c})", "boolean", (),
                  "Is Odd", "Inserted Is Odd", "Calculated Is Odd"),
    ColumnCommand("number_sign", "information", "Sign", "number", "Number.Sign({c})", "whole_number", (),
                  "Sign", "Inserted Sign", "Calculated Sign"),
    ColumnCommand("number_abs", "scientific", "Absolute Value", "number", "Number.Abs({c})", "decimal_number", (),
                  "Absolute Value", "Inserted Absolute Value", "Calculated Absolute Value"),
    ColumnCommand("number_power", "scientific", "Power...", "number", "Number.Power({c}, {0})", "decimal_number", ("value",),
                  "Power", "Inserted Power", "Calculated Power"),
    ColumnCommand("number_sqrt", "scientific", "Square Root", "number", "Number.Sqrt({c})", "decimal_number", (),
                  "Square Root", "Inserted Square Root", "Calculated Square Root"),
    ColumnCommand("number_exp", "scientific", "Exponent", "number", "Number.Exp({c})", "decimal_number", (),
                  "Exponent", "Inserted Exponent", "Calculated Exponent"),
    ColumnCommand("number_log10", "scientific", "Logarithm Base-10", "number", "Number.Log10({c})", "decimal_number", (),
                  "Base-10 Logarithm", "Inserted Base-10 Logarithm", "Calculated Base-10 Logarithm"),
    ColumnCommand("number_ln", "scientific", "Natural Logarithm", "number", "Number.Ln({c})", "decimal_number", (),
                  "Natural Logarithm", "Inserted Natural Logarithm", "Calculated Natural Logarithm"),
    ColumnCommand("number_factorial", "scientific", "Factorial", "number", "Number.Factorial({c})", "decimal_number", (),
                  "Factorial", "Inserted Factorial", "Calculated Factorial"),
    # UX7.3 B: Standard (Add Column only; plain M operators and Number.IntegerDivide / Number.Mod, answers: tests/pq_small_fns_answers.json,
    # tests/pq_signature_answers.json). Percentage and Percent Of are NOT wired: no measured answer (NEEDS-PBI-CHECK).
    ColumnCommand("number_add", "standard", "Add...", "number", "{c} + {0}", "number_arg", ("value",),
                  "Addition", "Inserted Addition", None),
    ColumnCommand("number_multiply", "standard", "Multiply...", "number", "{c} * {0}", "number_arg", ("value",),
                  "Multiplication", "Inserted Multiplication", None),
    ColumnCommand("number_subtract", "standard", "Subtract...", "number", "{c} - {0}", "number_arg", ("value",),
                  "Subtraction", "Inserted Subtraction", None),
    ColumnCommand("number_divide", "standard", "Divide...", "number", "{c} / {0}", "decimal_number", ("value",),
                  "Division", "Inserted Division", None),
    ColumnCommand("number_integer_divide", "standard", "Integer-Divide...", "number", "Number.IntegerDivide({c}, {0})", "number_arg", ("value",),
                  "Integer-Division", "Inserted Integer-Division", None),
    ColumnCommand("number_mod", "standard", "Modulo...", "number", "Number.Mod({c}, {0})", "number_arg", ("value",),
                  "Modulo", "Inserted Modulo", None),
    # UX7.3 B: Trigonometry (answers: tests/pq_math1_answers.json). The engine refuses the angle where Power BI refuses it.
    ColumnCommand("number_sin", "trigonometry", "Sine", "number", "Number.Sin({c})", "decimal_number", (),
                  "Sine", "Inserted Sine", "Calculated Sine"),
    ColumnCommand("number_cos", "trigonometry", "Cosine", "number", "Number.Cos({c})", "decimal_number", (),
                  "Cosine", "Inserted Cosine", "Calculated Cosine"),
    ColumnCommand("number_tan", "trigonometry", "Tangent", "number", "Number.Tan({c})", "decimal_number", (),
                  "Tangent", "Inserted Tangent", "Calculated Tangent"),
    ColumnCommand("number_asin", "trigonometry", "Arcsine", "number", "Number.Asin({c})", "decimal_number", (),
                  "Arcsine", "Inserted Arcsine", "Calculated Arcsine"),
    ColumnCommand("number_acos", "trigonometry", "Arccosine", "number", "Number.Acos({c})", "decimal_number", (),
                  "Arccosine", "Inserted Arccosine", "Calculated Arccosine"),
    ColumnCommand("number_atan", "trigonometry", "Arctangent", "number", "Number.Atan({c})", "decimal_number", (),
                  "Arctangent", "Inserted Arctangent", "Calculated Arctangent"),
    # Format (text, Transform tab only)
    ColumnCommand("add_prefix", "format", "Add Prefix...", "text", "{0} & {c}", "text", ("text",),
                  None, None, "Added Prefix"),
    ColumnCommand("add_suffix", "format", "Add Suffix...", "text", "{c} & {0}", "text", ("text",),
                  None, None, "Added Suffix"),
)
COMMANDS: dict[str, ColumnCommand] = {command.key: command for command in _COMMAND_LIST}
GROUP_KEYS = ("extract", "date", "time", "duration", "json", "rounding", "format", "information", "scientific", "standard", "trigonometry")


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
        if name == "value":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) == float("inf"):
                raise ValueError("Enter a number.")
            if abs(value) > 1e12:
                raise ValueError("Value is too large.")
            if command.key in {"number_divide", "number_integer_divide", "number_mod"} and value == 0:
                raise ValueError(f"{command.label.rstrip('.')} needs a number other than zero.")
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


def _m_number(value: Any) -> str:
    """A number as M writes it: ``2`` for 2.0, ``2.5`` for 2.5."""
    text = repr(float(value)) if isinstance(value, float) else str(value)
    if text.endswith(".0"):
        text = text[:-2]
    return text


def column_reference(column: str) -> str:
    """A field reference as M writes it inside ``each``: ``[Code]`` or ``[#"Odd]Name"]``."""
    if re.fullmatch(r"[A-Za-z0-9_ ]+", column) and column == column.strip() and column:
        return f"[{column}]"
    return f'[#{_m_text(column)}]'


def expression(key: str, column_ref: str, args: list[Any]) -> str:
    """The M expression of a command; ``column_ref`` is ``[Code]`` (Add Column) or ``_`` (Transform)."""
    command = COMMANDS[key]
    values = [_m_text(value) if isinstance(value, str) else _m_number(value) for value in args]
    return command.template.format(*values, c=column_ref)


def resolved_output_type(key: str, args: list[Any], input_type: str | None) -> str:
    command = COMMANDS[key]
    if command.output_type == "same":
        return "datetime" if input_type == "datetime" else "date"
    if command.output_type == "round":
        return "decimal_number" if args and args[0] > 0 else "whole_number"
    if command.output_type == "number_arg":
        # whole number in, whole number argument: whole; any decimal makes the result a decimal
        return "whole_number" if input_type == "whole_number" and all(isinstance(a, int) for a in args) else "decimal_number"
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
                elif name == "value":
                    if re.fullmatch(r"-?\d+", raw):
                        args.append(int(raw))
                    elif re.fullmatch(r"-?\d+\.\d+", raw):
                        args.append(float(raw))
                    else:
                        raise ValueError(raw)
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
        return statistic_formula_output_type(expression, column_types)
    key, args, match = found
    field = match.group("col")
    if field.startswith("[#"):
        column = field[3:-2].replace('""', '"')
    else:
        column = field[1:-1]
    return resolved_output_type(key, args, (column_types or {}).get(column))


# ---- UX7.3 B: Statistics (Sum, Minimum, Maximum, Median, Average, Standard Deviation, Count Values, Count Distinct Values)
# The M functions are the engine's own, each with measured Power BI answers (List.Sum / Min / Max / Median / Average /
# StandardDeviation / NonNullCount / Count / Distinct: tests/pq_audit1_answers.json, tests/pq_fix3_answers.json,
# tests/pq_kindorder3_answers.json; Count Distinct Values is written the way the measured Group By writes it,
# ``List.Count(List.Distinct(...))``). The column names and step names are NEEDS-PBI-CHECK labels.
# Transform > Statistics: the query becomes one value (a one-row table of one column named after the statistic, as Count Rows does).
# Add Column > Statistics: one new column from two or more selected columns, ``List.Sum({[A], [B]})``.
@dataclass(frozen=True)
class Statistic:
    key: str
    label: str
    template: str          # M with {l} for the list
    result: str            # "same" (the input number type for Sum / Min / Max), "decimal" or "count"
    column_name: str       # the Add Column name and the header of the one-value table
    transform_step_name: str
    add_step_name: str


STATISTICS: dict[str, Statistic] = {item.key: item for item in (
    Statistic("sum", "Sum", "List.Sum({l})", "same", "Sum", "Calculated Sum", "Inserted Sum"),
    Statistic("min", "Minimum", "List.Min({l})", "same", "Minimum", "Calculated Minimum", "Inserted Minimum"),
    Statistic("max", "Maximum", "List.Max({l})", "same", "Maximum", "Calculated Maximum", "Inserted Maximum"),
    Statistic("median", "Median", "List.Median({l})", "decimal", "Median", "Calculated Median", "Inserted Median"),
    Statistic("average", "Average", "List.Average({l})", "decimal", "Average", "Calculated Average", "Inserted Average"),
    Statistic("standard_deviation", "Standard Deviation", "List.StandardDeviation({l})", "decimal",
              "Standard Deviation", "Calculated Standard Deviation", "Inserted Standard Deviation"),
    Statistic("count_values", "Count Values", "List.NonNullCount({l})", "count", "Count Values",
              "Counted Values", "Inserted Count Values"),
    Statistic("count_distinct", "Count Distinct Values", "List.Count(List.Distinct({l}))", "count", "Count Distinct Values",
              "Counted Distinct Values", "Inserted Count Distinct Values"),
)}


def statistic_disabled_reason(column_types: list[str | None], names: list[str] | None = None) -> str | None:
    """Why a statistic cannot run on these columns (None = it can): every column must be a number column."""
    for index, column_type in enumerate(column_types):
        actual = column_type or "text"
        if actual not in INPUT_TYPES["number"] and actual != "number":
            who = f"column {names[index]!r}" if names else "the selected column"
            return f"Statistics need number columns; {who} is {actual.replace('_', ' ')}."
    return None


def statistic_output_type(key: str, input_types: list[str | None]) -> str:
    statistic = STATISTICS[key]
    if statistic.result == "count":
        return "whole_number"
    if statistic.result == "same" and input_types and all(t == "whole_number" for t in input_types):
        return "whole_number"
    return "decimal_number"


def statistic_transform_expression(key: str, previous: str, column: str) -> str:
    """The value of Transform > Statistics: ``List.Sum(Table.Column(#"Changed Type", "Amount"))``."""
    return STATISTICS[key].template.format(l=f"Table.Column({previous}, {_m_text(column)})")


def statistic_add_expression(key: str, columns: list[str]) -> str:
    """The formula of Add Column > Statistics over several columns: ``List.Sum({[A], [B]})``."""
    return STATISTICS[key].template.format(l="{" + ", ".join(column_reference(c) for c in columns) + "}")


def parse_statistic_add_expression(expression: str) -> tuple[str, list[str]] | None:
    """The reverse of ``statistic_add_expression`` (None when the text is not one of them)."""
    text = expression.strip()
    for key, statistic in STATISTICS.items():
        pattern = ""
        for part in re.split(r"(\{l\})", statistic.template):
            pattern += r"\{(?P<cols>[^{}]*)\}" if part == "{l}" else re.escape(part)
        match = re.fullmatch(pattern, text)
        if match is None:
            continue
        fields = re.findall(_FIELD_PATTERN, match.group("cols"))
        if not fields or re.sub(_FIELD_PATTERN, "", match.group("cols")).replace(",", "").strip():
            continue
        columns = [f[3:-2].replace('""', '"') if f.startswith("[#") else f[1:-1] for f in fields]
        return key, columns
    return None


def statistic_formula_output_type(expression: str, column_types: dict[str, str] | None) -> str | None:
    """The app type of an Add Column statistic formula (None when the formula is not one of them)."""
    found = parse_statistic_add_expression(expression)
    if found is None:
        return None
    key, columns = found
    types = [(column_types or {}).get(c) for c in columns]
    if any(t not in {"whole_number", "decimal_number", "fixed_decimal", "percentage"} for t in types):
        return None  # a column of an unknown or other type: the formula is not typed here (the parser refuses it, as before UX7.3)
    return statistic_output_type(key, types)
