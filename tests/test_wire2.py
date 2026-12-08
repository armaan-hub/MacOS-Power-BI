"""WIRE2: Power Query script steps through the app path, against Power BI's saved answers.

The fixture tests/pq_wire2_answers.json holds five real scripts, their workbooks (base64) and Power BI's saved answers
(parsed from the saved chunks, copied verbatim). Each script runs through evaluate_m_query, the same path the corpus
runner uses. Scripts that the app still refuses are asserted to stay refused.

Measured rules used here (all from saved answers, see the comments in table_fns._profile):
- Table.Profile: one row per column, sorted by column name; a text column may hold nulls (DistinctCount counts null
  as one value); a date column's Average is the floor of the mean day number; a number's StandardDeviation is the
  List.StandardDeviation (Welford) value.
- A duration column loads as its days (WIRE1); the saved answer shows the same duration as text.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from analytics_studio.m_engine import stdlib
from analytics_studio.m_engine import values as V
from analytics_studio.m_query_source import evaluate_m_query
from analytics_studio.transformations import TransformationError

FIXTURE = Path(__file__).with_name("pq_wire2_answers.json")
TICKS_PER_DAY = 864_000_000_000


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _entry(sid: str) -> dict:
    return next(item for item in _fixture()["scripts"] if item["id"] == sid)


def _run(entry: dict, script: str | None = None):
    """The candidate of the script through the app path (File.Contents answers the workbook bytes)."""
    book = base64.b64decode(entry["workbook_base64"])
    path = "C:\\Users\\x\\" + entry["workbook"]
    text = (script if script is not None else entry["script"]).replace("<PATH>", '"' + path + '"')
    # restore the previous File.Contents afterwards: a leaked stub made later Parquet tests read 0 bytes (FIX4)
    previous = stdlib.GLOBALS.get("File.Contents")
    stdlib.GLOBALS["File.Contents"] = stdlib._native((("path", False),), lambda p: V.Binary(book))
    try:
        return evaluate_m_query(text, "src", "Q", files={path: book})
    finally:
        if previous is None:
            stdlib.GLOBALS.pop("File.Contents", None)
        else:
            stdlib.GLOBALS["File.Contents"] = previous


def _power_bi_days(text: str) -> Fraction:
    """A saved duration text (for example '-672.00:00:00' or '47.03:00:00') as exact days."""
    match = re.fullmatch(r"(-?)(?:(\d+)\.)?(\d{2}):(\d{2}):(\d{2})", text)
    assert match, text
    sign, days, hours, minutes, seconds = match.groups()
    days = days or "0"
    ticks = ((int(days) * 24 + int(hours)) * 60 + int(minutes)) * 60 + int(seconds)
    value = Fraction(ticks, 86400)
    return -value if sign else value


def _cell_matches(expected, actual) -> bool:
    if expected is None:
        return actual is None
    if isinstance(expected, bool):
        return actual is expected
    kind, text = expected
    if kind == "text":
        return isinstance(actual, str) and actual == text
    if kind == "number":
        return isinstance(actual, (int, float, Decimal)) and not isinstance(actual, bool) and Decimal(str(actual)) == Decimal(text)
    if kind == "date":
        return isinstance(actual, date) and not isinstance(actual, datetime) and actual.isoformat() == text
    if kind == "datetime":
        return isinstance(actual, datetime) and f"{actual:%Y-%m-%dT%H:%M:%S}.{actual.microsecond * 10:07d}" == text
    if kind == "duration":
        # WIRE1: a duration is stored as its days (the loaded double); the saved text gives the same days
        return isinstance(actual, Decimal) and Fraction(str(actual)) == _power_bi_days(text)
    raise AssertionError(f"unknown saved cell kind {kind}")


def _assert_table_equals_saved(candidate, saved: dict) -> None:
    headers = [name for name, _ in saved["columns"]]
    assert candidate.headers == headers
    assert len(candidate.rows) == len(saved["rows"])
    for row_index, (row, saved_row) in enumerate(zip(candidate.rows, saved["rows"])):
        for header, expected in zip(headers, saved_row):
            assert _cell_matches(expected, row[header]), (row_index, header, expected, row[header])


# ---- the five scripts against Power BI's saved answers -------------------------------------------------------------

def test_profile_of_mixed_columns_equals_saved_power_bi_answer():
    """c2_172: Table.Profile of OrderDate (date), OrderId, Qty, UnitPrice (numbers) and Region (text, 3 nulls)."""
    entry = _entry("c2_172")
    candidate = _run(entry)
    _assert_table_equals_saved(candidate, entry["pbi"])


def test_duration_columns_equal_saved_power_bi_days_c107():
    entry = _entry("c107")
    candidate = _run(entry)
    assert "Dur" in candidate.duration_headers
    _assert_table_equals_saved(candidate, entry["pbi"])


def test_duration_columns_equal_saved_power_bi_days_c2_096():
    entry = _entry("c2_096")
    candidate = _run(entry)
    assert "Dur" in candidate.duration_headers
    _assert_table_equals_saved(candidate, entry["pbi"])


@pytest.mark.parametrize("sid", ["c2_111", "c2_179", "c2_073"])
def test_scripts_still_refused_explicitly(sid):
    """Datetimezone columns, a table-typed column and a NaN cell have no app cell type yet: the step is refused."""
    entry = _entry(sid)
    with pytest.raises(TransformationError):
        _run(entry)


# ---- unit tests: duration storage, NaN and datetimezone refusals, unrelated columns ------------------------------

def _table_script(extra: str, last: str) -> str:
    return (
        'let Source = #table({"Id", "Stamp"}, {{1, #datetime(2026, 1, 3, 6, 0, 0)}, {2, #datetime(2026, 1, 1, 0, 0, 0)}}),'
        f" Added = Table.AddColumn(Source, \"Dur\", each [Stamp] - #datetime(2026, 1, 1, 0, 0, 0), type duration){extra}"
        f" in {last}"
    )


def test_duration_column_is_stored_as_days_and_unrelated_columns_unchanged():
    candidate = _run({"workbook": "x.xlsx", "workbook_base64": ""}, _table_script("", "Added"))
    assert candidate.duration_headers == ("Dur",)
    assert [row["Dur"] for row in candidate.rows] == [Decimal("2.25"), Decimal("0")]
    assert [row["Id"] for row in candidate.rows] == [Decimal("1"), Decimal("2")]


def test_later_step_that_names_a_duration_column_is_refused():
    """A script step after a duration column: the step names Dur, so it is refused (WIRE1 rule, now also for pasted
    queries). The script starts with the source binding, as a script step must, so only the duration check decides."""
    from analytics_studio.m_script_step import run_m_script

    candidate = _run({"workbook": "x.xlsx", "workbook_base64": ""}, _table_script("", "Added"))
    assert candidate.duration_headers == ("Dur",)  # the pasted-query path must mark the duration column
    later = 'let Source = Q, Sorted = Table.Sort(Source, {{"Dur", Order.Ascending}}) in Sorted'
    with pytest.raises(TransformationError, match="reads a duration column"):
        run_m_script(candidate, later, "Source", dict(candidate.column_types))


def test_nullable_duration_column_with_no_rows_is_still_marked_and_refused_later():
    """The kind of a nullable duration is duration~Duration.Type~1: the marker uses the base kind, so zero rows count."""
    from analytics_studio.m_script_step import run_m_script

    candidate = _run({"workbook": "x.xlsx", "workbook_base64": ""},
                     'let Source = #table(type table [Id = number, Dur = nullable duration], {}) in Source')
    assert candidate.duration_headers == ("Dur",)
    later = 'let Source = Q, Sorted = Table.Sort(Source, {{"Dur", Order.Ascending}}) in Sorted'
    with pytest.raises(TransformationError, match="reads a duration column"):
        run_m_script(candidate, later, "Source", dict(candidate.column_types))


def test_number_mod_nan_cell_is_refused_not_stored():
    script = ('let Source = #table({"A", "C"}, {{0, 0}, {5, 2}}), '
              'Added = Table.AddColumn(Source, "Mod", each Number.Mod([A], [C]), type number) in Added')
    with pytest.raises(TransformationError):
        _run({"workbook": "x.xlsx", "workbook_base64": ""}, script)


def test_datetimezone_cell_is_refused_not_stored():
    script = ('let Source = #table({"Id"}, {{1}}), '
              'Added = Table.AddColumn(Source, "Zone", each #datetimezone(2026, 3, 8, 10, 0, 0, 4, 30), type datetimezone) '
              "in Added")
    with pytest.raises(TransformationError):
        _run({"workbook": "x.xlsx", "workbook_base64": ""}, script)


def test_profile_sorts_rows_by_column_name_and_counts_null_as_distinct_for_text():
    """Names given in unsorted order (Score before Name) come out sorted; null counts as one distinct text value."""
    script = ('let Source = #table(type table [Score = number, Name = nullable text], '
              '{{1, "b"}, {3, null}, {2, "a"}, {5, "b"}}), '
              "Profile = Table.Profile(Source) in Profile")
    candidate = _run({"workbook": "x.xlsx", "workbook_base64": ""}, script)
    assert [row["Column"] for row in candidate.rows] == ["Name", "Score"]
    name_row = candidate.rows[0]
    assert name_row["Count"] == Decimal("4")
    assert name_row["NullCount"] == Decimal("1")
    assert name_row["DistinctCount"] == Decimal("3")  # "a", "b" and null
    assert name_row["Min"] == "a" and name_row["Max"] == "b"


def _profile_of(declared: str, rows: str) -> str:
    return f"let Source = #table(type table [{declared}], {rows}), Profile = Table.Profile(Source) in Profile"


@pytest.mark.parametrize("values, expected", [("{0.1, 0.2, 0.3}", 0.2), ("{1.1, 2.2, 3.3}", 2.2)])
def test_profile_average_is_list_average_rule(values, expected):
    rows = "{" + ", ".join("{" + v + "}" for v in values.strip("{}").split(", ")) + "}"
    candidate = _run({"workbook": "x.xlsx", "workbook_base64": ""}, _profile_of("A = number", rows))
    assert candidate.rows[0]["Average"] == Decimal(str(expected))


@pytest.mark.parametrize("type_name", ["Currency.Type", "Percentage.Type", "Decimal.Type"])
def test_profile_refuses_number_type_names_that_are_not_measured(type_name):
    script = (f'let Source = Table.TransformColumnTypes(#table({{"A"}}, {{{{1}}, {{2}}}}), {{{{"A", {type_name}}}}}), '
              "Profile = Table.Profile(Source) in Profile")
    with pytest.raises(TransformationError):
        _run({"workbook": "x.xlsx", "workbook_base64": ""}, script)


@pytest.mark.parametrize("names", [('"a2"', '"a10"'), ('"B"', '"a"', '"A"'), ('"_x"', '"y"'), ('"\u00e9"', '"z"')])
def test_profile_refuses_row_order_when_collation_is_not_measured(names):
    columns = ", ".join(names)
    types = ", ".join(f"{{{n}, Int64.Type}}" for n in names)
    one = "{" + ", ".join(["1"] * len(names)) + "}"
    script = (f"let Source = Table.TransformColumnTypes(#table({{{columns}}}, {{{one}, {one}}}), {{{types}}}), "
              "Profile = Table.Profile(Source) in Profile")
    with pytest.raises(TransformationError):
        _run({"workbook": "x.xlsx", "workbook_base64": ""}, script)


def test_profile_of_untyped_columns_keeps_input_order():
    candidate = _run({"workbook": "x.xlsx", "workbook_base64": ""},
                     'let Source = #table({"a10", "_k"}, {{1, 2}}), Profile = Table.Profile(Source) in Profile')
    assert [row["Column"] for row in candidate.rows] == ["a10", "_k"]


def test_profile_refuses_text_that_differs_only_by_case_or_has_non_ascii():
    for values in ('{"x", "X"}', '{"\u00e9", "z"}'):
        rows = "{" + ", ".join("{" + v + "}" for v in values.strip("{}").split(", ")) + "}"
        script = f'let Source = #table(type table [T = text], {rows}), Profile = Table.Profile(Source) in Profile'
        with pytest.raises(TransformationError):
            _run({"workbook": "x.xlsx", "workbook_base64": ""}, script)


def test_profile_keeps_ascii_text_min_and_max():
    candidate = _run({"workbook": "x.xlsx", "workbook_base64": ""},
                     'let Source = #table(type table [T = text], {{"y"}, {"x"}, {"z"}}), Profile = Table.Profile(Source) in Profile')
    assert candidate.rows[0]["Min"] == "x" and candidate.rows[0]["Max"] == "z"


def test_profile_refuses_date_average_when_fraction_rounds_up():
    """Only the floor rule is measured: the mean of 2026-01-01 and 2026-01-02 has a fraction of one half."""
    script = ('let Source = #table(type table [D = date], {{#date(2026, 1, 1)}, {#date(2026, 1, 2)}}), '
              "Profile = Table.Profile(Source) in Profile")
    with pytest.raises(TransformationError):
        _run({"workbook": "x.xlsx", "workbook_base64": ""}, script)
