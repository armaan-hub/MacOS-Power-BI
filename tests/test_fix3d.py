"""FIX3d: a text cell changed to date, datetime, datetimezone or time (Table.TransformColumnTypes) follows Power BI.

The engine reads the text with the FromText port (analytics_studio/m_engine/date_text.py) after the Change Type white
space rules and the Japanese date rule of column_types.py. Replay rows come from tests/pq_fix3d_answers.json (built by
script from the measured Power BI results, see the "built" key). Every replay row must be equal to Power BI or raise the
explicit gap ("not supported by this engine yet"); a row that differs is a failure, never a known difference. The clock
is frozen as in tests/test_fix3b.py.
"""

import datetime as dt
import json
import os

import pytest

from analytics_studio.m_engine import clock
from analytics_studio.m_engine import column_types as C
from analytics_studio.m_engine import date_text as T
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_fix3d_answers.json")
FROZEN_LOCAL = dt.datetime(2026, 12, 8, 0, 46)
FROZEN_OFFSET = 330
TARGET = {"date": "Date.Type", "datetime": "DateTime.Type", "datetimezone": "DateTimeZone.Type", "time": "Time.Type"}
# Replay counts of the build (pinned: a change here means the engine's reading changed and must be explained).
EXPECTED_ROWS = 9358
# FIX24: 8 rows with non-ASCII digits (measured Power BI errors) were gaps; the engine now gives the measured error
EXPECTED_EQUAL = 7550
EXPECTED_GAP = 1808


@pytest.fixture
def frozen():
    with clock.freeze(FROZEN_LOCAL, FROZEN_OFFSET):
        yield


def _outcome(text, kind, culture):
    """The engine's answer in the answer-file form, or ("GAP", message)."""
    try:
        value = C.convert_cell(V.Text(text), TARGET[kind], culture)
    except V.MError as error:
        if "not supported by this engine yet" in error.message:
            return ("GAP", error.message)
        return ["E", error.reason, error.message]
    if isinstance(value, V.Null):
        return ["N"]
    if isinstance(value, V.Date):
        return ["V", "date", T.canonical("date", value.value)]
    if isinstance(value, V.Time):
        return ["V", "time", T.canonical("time", value.ticks)]
    if isinstance(value, V.DateTime):
        return ["V", "datetime", T.canonical("datetime", value.ticks)]
    return ["V", "datetimezone", T.canonical("datetimezone", (value.ticks, value.offset_minutes))]


def _answer_rows():
    with open(ANSWERS, encoding="utf-8") as handle:
        return json.load(handle)["rows"]


def _value(text, kind, culture=None):
    outcome = _outcome(text, kind, culture)
    assert outcome[0] != "GAP", outcome
    return outcome


def test_replay_rows_equal_power_bi_or_gap(frozen):
    rows = _answer_rows()
    assert len(rows) == EXPECTED_ROWS
    equal = gaps = 0
    failures = []
    for source, kind, culture, text, expected in rows:
        got = _outcome(text, kind, culture)
        if got[0] == "GAP":
            gaps += 1
        elif got == expected:
            equal += 1
        else:
            failures.append((source, kind, culture, text, expected, got))
    print(f"\nFIX3d replay: rows {len(rows)} equal {equal} gap {gaps} failures {len(failures)}")
    assert failures == []
    assert (equal, gaps) == (EXPECTED_EQUAL, EXPECTED_GAP)


# ---- white space rules (measured) -----------------------------------------------------------------------------------

@pytest.mark.parametrize("padding", [" ", "\t", "\n", "\r\n", " ", "　", " \t "])
def test_padding_is_trimmed_before_a_date_is_read(frozen, padding):
    assert _value(padding + "2026-03-04" + padding, "date") == ["V", "date", T.canonical("date", _d(2026, 3, 4))]


@pytest.mark.parametrize("text", ["\t", "\n", " ", "　\t"])
def test_white_space_other_than_spaces_only_is_an_error(frozen, text):
    assert _outcome(text, "date", None)[0] == "E"
    assert _outcome(text, "time", None)[0] == "E"


@pytest.mark.parametrize("text", ["", "   "])
def test_empty_and_space_only_text_is_null(frozen, text):
    assert _outcome(text, "date", None) == ["N"]
    assert _outcome(text, "time", None) == ["N"]


@pytest.mark.parametrize("text", ["null", "NULL", "Null", "  null  "])
def test_null_text_in_any_case_and_padded_with_spaces_is_null(frozen, text):
    assert _outcome(text, "date", None) == ["N"]
    assert _outcome(text, "datetime", "en-GB") == ["N"]


@pytest.mark.parametrize("text", ["\tnull", "null　", "\nnull"])
def test_null_padded_with_other_white_space_is_an_error(frozen, text):
    assert _outcome(text, "date", None)[0] == "E"


def test_zero_width_space_is_not_trimmed(frozen):
    assert _outcome("​2026-03-04", "date", None)[0] == "E"
    assert _outcome("2026-03-04﻿", "date", None)[0] == "E"


@pytest.mark.parametrize("text", ["  2026  ", "\t20260304", "20260304 "])
def test_digits_padded_with_white_space_are_an_error_for_every_kind(frozen, text):
    for kind in TARGET:
        assert _outcome(text, kind, None)[0] == "E", (text, kind)


# ---- the Japanese date (measured: the same in every culture) -------------------------------------------------------

@pytest.mark.parametrize("culture", [None, "en-US", "en-GB", "de-DE", "fr-FR", "nl-NL", "ja-JP"])
def test_japanese_date_text_is_a_date_in_every_culture(frozen, culture):
    expected = ["V", "date", T.canonical("date", _d(2026, 3, 4))]
    assert _outcome("2026年3月4日", "date", culture) == expected
    assert _outcome("2026年3月4日", "datetime", culture)[0] == "V"
    assert _outcome("2026年3月4日", "datetimezone", culture)[0] == "V"


def test_japanese_date_text_is_an_error_as_time(frozen):
    assert _outcome("2026年3月4日", "time", None) == ["E", "Expression.Error",
                                                     "We couldn't parse the input provided as a Time value."]


# ---- year and digit texts (measured) ---------------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [("2026", (2026, 1, 1)), ("0001", (1, 1, 1)), ("9999", (9999, 1, 1)),
                                           ("20260304", (2026, 3, 4))])
def test_year_and_eight_digit_texts_are_dates(frozen, text, expected):
    assert _value(text, "date") == ["V", "date", T.canonical("date", _d(*expected))]


@pytest.mark.parametrize("text", ["0000", "10000", "202603", "2026030", "123"])
def test_other_digit_lengths_and_years_are_errors(frozen, text):
    assert _outcome(text, "date", None)[0] == "E"


# ---- the four texts the old engine got wrong ---------------------------------------------------------------------

def test_single_digit_month_and_day_with_dashes(frozen):
    assert _value("2026-3-4", "date", "en-US") == ["V", "date", T.canonical("date", _d(2026, 3, 4))]


def test_eight_digits_as_a_date(frozen):
    assert _value("20260304", "date", "en-GB") == ["V", "date", T.canonical("date", _d(2026, 3, 4))]


def test_day_first_in_en_gb(frozen):
    assert _value("04-03-2026", "date", "en-GB") == ["V", "date", T.canonical("date", _d(2026, 3, 4))]


def test_month_name_with_dashes(frozen):
    assert _value("04-Mar-2026", "date", None) == ["V", "date", T.canonical("date", _d(2026, 3, 4))]


# ---- cultures -----------------------------------------------------------------------------------------------------

def test_unknown_culture_name_behaves_like_the_default_culture(frozen):
    assert _value("06/08/2025", "date", "xx-XX") == _value("06/08/2025", "date", None)


def test_measured_time_cells(frozen):
    assert _outcome("10:30:15.12345678", "time", "de-DE")[0] == "E"
    assert _value("1/1/0001", "time", "de-DE") == ["V", "time", T.canonical("time", 0)]
    assert _value("1/1/0001", "time", "nl-NL") == ["V", "time", T.canonical("time", 0)]
    assert _outcome("0001-01-01", "time", "nl-NL")[0] == "E"


def test_other_culture_reads_iso_text_and_gaps_other_text(frozen):
    assert _value("2026-03-04", "date", "ja-JP") == ["V", "date", T.canonical("date", _d(2026, 3, 4))]
    assert _outcome("04-Mar-2026", "date", "ja-JP")[0] == "GAP"


def test_day_first_text_in_de_de_and_fr_fr(frozen):
    for culture in ("de-DE", "fr-FR", "nl-NL"):
        assert _value("06/08/2025", "date", culture) == ["V", "date", T.canonical("date", _d(2025, 8, 6))]


def test_en_us_reads_month_first(frozen):
    assert _value("06/08/2025", "date", "en-US") == ["V", "date", T.canonical("date", _d(2025, 6, 8))]


# ---- DateTimeZone (a new Change Type target) ---------------------------------------------------------------------

def test_datetimezone_text_with_an_offset(frozen):
    assert _value("2026-03-04 10:00:00+04:00", "datetimezone", None)[0] == "V"


def test_time_only_text_with_a_zone_is_the_explicit_gap(frozen):
    assert _outcome("10:30:15Z", "datetimezone", None)[0] == "GAP"


def test_non_text_value_as_datetimezone_is_the_explicit_gap():
    with pytest.raises(V.MError) as error:
        C.convert_cell(V.Number(5.0, exact="5"), "DateTimeZone.Type", None)
    assert "not supported by this engine yet" in error.value.message


# ---- the M level: Table.TransformColumnTypes -------------------------------------------------------------------------

def test_nullable_and_plain_date_types_give_the_same_cell(frozen):
    plain = evaluate_to_text('Table.TransformColumnTypes(#table({"c"},{{"2026-3-4"}}), {{"c", type date}}){0}[c]')
    nullable = evaluate_to_text('Table.TransformColumnTypes(#table({"c"},{{"2026-3-4"}}), {{"c", type nullable date}}){0}[c]')
    assert plain == nullable == "V:date:2026-03-04"


def test_typed_table_source_text_column_to_date_and_datetime(frozen):
    date = evaluate_to_text('Table.TransformColumnTypes(#table(type table [c = text], {{"2026-03-04"}}), {{"c", type date}}){0}[c]')
    datetime = evaluate_to_text('Table.TransformColumnTypes(#table(type table [c = nullable text], {{"2026-03-04"}}), {{"c", type datetime}}){0}[c]')
    assert (date, datetime) == ("V:date:2026-03-04", "V:datetime:2026-03-04T00:00:00.0000000")


def test_datetime_column_from_a_japanese_date_text(frozen):
    text = evaluate_to_text('Table.TransformColumnTypes(#table({"c"},{{"2026年3月4日"}}), {{"c", type datetime}}){0}[c]')
    assert text == "V:datetime:2026-03-04T00:00:00.0000000"


def test_padded_digits_in_a_column_are_an_error_in_the_cell(frozen):
    text = evaluate_to_text('Table.TransformColumnTypes(#table({"c"},{{"  2026  "}}), {{"c", type date}}){0}[c]')
    assert text.startswith("ERR:DataFormat.Error:")


# ---- FIX3d_fix: time-only texts by clock, offset and shape (measured) ------------------------------------------------

_DATETIME_ERROR = "We couldn't parse the input provided as a DateTime value."
_DATETIMEZONE_ERROR = "We couldn't parse the input provided as a DateTimeZone value."


@pytest.mark.parametrize("culture", [None, "de-DE", "en-GB", "en-US", "fr-FR", "ja-JP", "nl-NL"])
@pytest.mark.parametrize("text", ["24:00", "24:60:00", "25:00", "23:60", "12:30:60"])
def test_invalid_clock_time_only_is_a_parse_error(frozen, culture, text):
    assert _outcome(text, "datetime", culture) == ["E", "DataFormat.Error", _DATETIME_ERROR]
    assert _outcome(text, "datetimezone", culture) == ["E", "DataFormat.Error", _DATETIMEZONE_ERROR]


@pytest.mark.parametrize("culture", [None, "de-DE", "en-US", "nl-NL"])
@pytest.mark.parametrize("text", ["23:59", "00:00", "10:30:15.1234567", "10:30 PM", "13:00 PM", "10:30 GMT"])
def test_valid_clock_time_only_is_the_explicit_gap(frozen, culture, text):
    assert _outcome(text, "datetime", culture)[0] == "GAP"
    assert _outcome(text, "datetimezone", culture)[0] == "GAP"


@pytest.mark.parametrize("culture", [None, "de-DE", "en-GB", "fr-FR"])
@pytest.mark.parametrize("text", ["10:30:15+04:00", "10:30 +04:00"])
def test_time_only_with_numeric_offset_is_a_parse_error_as_datetime(frozen, culture, text):
    assert _outcome(text, "datetime", culture) == ["E", "DataFormat.Error", _DATETIME_ERROR]
    assert _outcome(text, "datetimezone", culture)[0] == "GAP"


def test_time_only_as_time_is_unchanged(frozen):
    assert _value("24:00", "time", None)[0] == "E"


# ---- FIX3d_fix: residual shapes (every sibling of a measured residual is refused) ---------------------------------

@pytest.mark.parametrize("text", ["12 AM augustus 9999", "11 AM augustus 9999", "12 AM juli 2025", "3 PM mei 1999"])
@pytest.mark.parametrize("kind", ["date", "datetime", "datetimezone"])
def test_number_ampm_month_name_year_in_nl_nl_is_refused(frozen, kind, text):
    assert _outcome(text, kind, "nl-NL")[0] == "GAP"


def test_number_ampm_month_name_year_time_is_unchanged(frozen):
    assert _outcome("12 AM augustus 9999", "time", "nl-NL") == [
        "E", "Expression.Error", "We couldn't parse the input provided as a Time value."]


@pytest.mark.parametrize("text,kind,culture", [
    ("DEZ 2026 +00:00", "datetime", "de-DE"),
    ("2026.7 +00:00", "datetime", "de-DE"),
    ("SEPTEMBER0526 +00:00", "datetime", "en-GB"),
    ("Wed, 03/2000 +00:00", "datetime", "en-GB"),
    ("dec/28 +00:00", "datetime", "fr-FR"),
    ("AUGUST 24 +00:00", "datetime", "nl-NL"),
    ("Jul 2030 +00:00", "datetime", "en-GB"),
])
def test_year_and_month_without_day_with_offset_as_datetime_is_refused(frozen, text, kind, culture):
    assert _outcome(text, kind, culture)[0] == "GAP"


@pytest.mark.parametrize("text,culture", [("dec/28 +00:00", "fr-FR"), ("AUGUST 24 +00:00", "nl-NL"),
                                          ("DEZ 2026 +00:00", "de-DE")])
def test_year_and_month_with_offset_as_datetimezone_is_still_a_value(frozen, text, culture):
    assert _outcome(text, "datetimezone", culture)[0] == "V"


@pytest.mark.parametrize("text", ["2026-03-04 +00:00", "27 Jan/50 +00:00", "4Nov2050 +00:00"])
def test_full_date_with_offset_as_datetime_is_not_refused(frozen, text):
    assert _outcome(text, "datetime", "nl-NL")[0] != "GAP"


@pytest.mark.parametrize("text", ["05:05 AM 7-02", "06.01z0"])
def test_exact_residuals_in_fr_fr_are_refused(frozen, text):
    assert _outcome(text, "datetime", "fr-FR")[0] == "GAP"
    assert _outcome(text, "datetimezone", "fr-FR")[0] == "GAP"


def _d(year, month, day):
    return dt.date(year, month, day)
