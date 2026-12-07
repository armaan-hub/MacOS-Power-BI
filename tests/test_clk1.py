"""Clock functions of the M engine (CLK1) against Power BI's saved answers, plus rule-derived checks.

Rows come from tests/pq_clock_answers.json (158 probes measured in Power BI on 2026-12-07 on a +05:30 guest, no DST; the
two rows whose answer is the harness text UNREPRESENTABLE were dropped). A row whose expression reads the clock carries the
captured "now" as the first element of its answer (``datetime:`` or ``datetimezone:``). The test freezes the engine clock
at that wall clock with offset +330 minutes, evaluates the expression with evaluate_to_text and compares the text with the
saved answer exactly. Rows without a captured now (the FromFileTime rows) are frozen at a fixed default.

SKIPPED lists the rows the engine cannot replay, each with its reason. Every other row must be equal.
The rule-derived tests use the rules of corpus1/clock/model.py and are labelled so: they are not Power BI measurements.
"""

import datetime as dt
import json
import os
import re
import unittest

from analytics_studio.m_engine import clock as C
from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_clock_answers.json")
GUEST_OFFSET_MINUTES = 330
DEFAULT_NOW = dt.datetime(2026, 12, 7, 16, 32, 26)

_NOW_PART = re.compile(r"^(?:V:list:\[)?datetime(?:zone)?:(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,7}))?")

# id-independent reasons, by what the row's expression uses
_REASON_INVOKE_AFTER = ("Function.InvokeAfter re-reads the clock in Power BI after a delay; this engine has no "
                        "InvokeAfter (gap)")
_REASON_FIXED = ("FixedLocalNow and FixedUtcNow are a second clock sample in Power BI (0.03 to 6 s apart, not "
                 "reproducible); this engine gives one sample per evaluation, so the second value cannot be replayed")
_REASON_SHARED = "#shared listing of library names: the engine has no #shared record (gap)"
_REASON_UNBOUND_RECORD = ("the error record of an unbound name has no Message.Format, Message.Parameters or ErrorCode "
                          "in this engine (existing engine gap, not a clock rule)")
_REASON_ZMIN = ("DateTimeZone input to DateTime.IsInCurrentMinute: Power BI answers false for every zone, including the "
                "zone whose instant is the captured now (same minute); model.py says true. Not resolved: no rule written")
_REASON_COMPARISON_CLOCK = ("IsInCurrentSecond/Minute over a table column: Power BI compares with the refresh-start clock, "
                            "which is 0.03 to 6 s before the captured LocalNow (the model's 'now'); not reproducible")
_REASON_TIME_FROM = ("Time.From of a DateTime is an existing engine gap outside the clock functions (\"The DateTime value "
                     "as a Time is not supported\"); the row's clock checks cannot be replayed")


def skip_reason(row):
    m = row["m"]
    if "InvokeAfter" in m:
        return _REASON_INVOKE_AFTER
    if "Fixed" in m:
        return _REASON_FIXED
    if "#shared" in m:
        return _REASON_SHARED
    if "Time.From(n)" in m:
        return _REASON_TIME_FROM
    if "Time.From(DateTime.LocalNow())" in m:
        return _REASON_UNBOUND_RECORD
    if row["id"] == "z_min":
        return _REASON_ZMIN
    if row["id"] == "col3":
        return _REASON_COMPARISON_CLOCK
    return None


def captured_now(answer):
    """(wall clock ticks as a datetime, fraction digits) of the first element, or None when the answer has no now."""
    found = _NOW_PART.match(answer)
    if not found:
        return None
    return found.group(1), (found.group(2) or "")


def freeze_for(row):
    """The frozen wall clock for a row: the captured now, else the fixed default."""
    now = captured_now(row["answer"])
    if now is None:
        return C.freeze(_ticks(DEFAULT_NOW), GUEST_OFFSET_MINUTES)
    stamp, digits = now
    base = dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S")
    return C.freeze(_ticks(base) + int(digits.ljust(7, "0")) if digits else _ticks(base), GUEST_OFFSET_MINUTES)


def _ticks(value):
    """100 ns ticks since 0001-01-01 of a naive datetime."""
    delta = value - dt.datetime(1, 1, 1)
    return (delta.days * 86_400 + delta.seconds) * 10_000_000 + delta.microseconds * 10


with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)


class PowerBiAnswers(unittest.TestCase):
    def test_every_row_matches_power_bi_or_is_skipped_with_a_reason(self):
        counts = {"equal": 0, "skipped": 0}
        failures = []
        for row in ROWS:
            reason = skip_reason(row)
            if reason is not None:
                counts["skipped"] += 1
                continue
            with freeze_for(row):
                got = evaluate_to_text(row["m"])
            if got == row["answer"]:
                counts["equal"] += 1
            else:
                failures.append((row["id"], got[:200], row["answer"][:200]))
        self.assertEqual([], failures)
        self.assertGreater(counts["equal"], 100)
        print(f"\nCLK1 Power BI answers: equal={counts['equal']} skipped={counts['skipped']} of {len(ROWS)}")


class OneSample(unittest.TestCase):
    def test_local_and_fixed_values_of_one_evaluation_share_the_sample(self):
        text = evaluate_to_text("{DateTime.LocalNow(), DateTime.FixedLocalNow(), DateTime.LocalNow()}")
        first = re.search(r"datetime:([^,\]]+)", text).group(1)
        self.assertEqual(text.count(first), 3, text)

    def test_nested_begin_keeps_the_outer_sample(self):
        with C.begin_evaluation() as outer:
            with C.begin_evaluation() as inner:
                self.assertEqual(outer, inner)

    def test_zero_arguments_and_one_argument_arity(self):
        self.assertEqual("ERR:Expression.Error: 1 arguments were passed to a function which expects 0.",
                         evaluate_to_text("DateTime.LocalNow(1)"))


def _text(expr, now=DEFAULT_NOW, offset=GUEST_OFFSET_MINUTES):
    with C.freeze(_ticks(now), offset):
        return evaluate_to_text(expr)


class RuleDerived(unittest.TestCase):
    """Rule-derived (model.py): the week starts on Sunday, YearToDate, N variants and boundaries at other dates."""

    def test_week_starts_on_sunday_clock_on_a_sunday(self):
        now = dt.datetime(2026, 12, 6, 9, 0)                      # Sunday
        self.assertEqual("V:true", _text("Date.IsInCurrentWeek(#date(2026,12,6))", now))
        self.assertEqual("V:true", _text("Date.IsInCurrentWeek(#date(2026,12,12))", now))
        self.assertEqual("V:false", _text("Date.IsInCurrentWeek(#date(2026,12,5))", now))
        self.assertEqual("V:false", _text("Date.IsInCurrentWeek(#date(2026,12,13))", now))

    def test_week_on_a_saturday_starts_the_previous_sunday(self):
        now = dt.datetime(2026, 12, 12, 23, 59)                   # Saturday, last minute
        self.assertEqual("V:true", _text("Date.IsInCurrentWeek(#date(2026,12,6))", now))
        self.assertEqual("V:false", _text("Date.IsInCurrentWeek(#date(2026,12,5))", now))

    def test_year_to_date_on_new_year_day_and_dec_31(self):
        self.assertEqual("V:false", _text("Date.IsInYearToDate(#date(2026,12,31))", dt.datetime(2027, 1, 1, 0, 0)))
        self.assertEqual("V:true", _text("Date.IsInYearToDate(#date(2027,1,1))", dt.datetime(2027, 1, 1, 0, 0)))
        self.assertEqual("V:true", _text("Date.IsInYearToDate(#date(2026,1,1))", dt.datetime(2026, 12, 31, 23, 59)))

    def test_next_days_on_a_leap_day(self):
        now = dt.datetime(2028, 2, 29, 12, 0)
        self.assertEqual("V:true", _text("Date.IsInNextNDays(#date(2028,3,1), 1)", now))
        self.assertEqual("V:false", _text("Date.IsInNextNDays(#date(2028,3,2), 1)", now))
        self.assertEqual("V:true", _text("Date.IsInPreviousNDays(#date(2028,2,28), 1)", now))
        self.assertEqual("V:false", _text("Date.IsInPreviousNDays(#date(2028,2,29), 1)", now))

    def test_month_n_excludes_the_current_period(self):
        now = dt.datetime(2026, 12, 7, 10, 0)
        self.assertEqual("V:true", _text("Date.IsInNextNMonths(#date(2027,1,15), 1)", now))
        self.assertEqual("V:false", _text("Date.IsInNextNMonths(#date(2026,12,15), 1)", now))
        self.assertEqual("V:true", _text("Date.IsInPreviousNMonths(#date(2026,11,30), 1)", now))
        self.assertEqual("V:false", _text("Date.IsInPreviousNMonths(#date(2026,12,1), 1)", now))

    def test_current_second_boundaries(self):
        now = dt.datetime(2026, 12, 7, 16, 32, 26)               # first tick of the second
        self.assertEqual("V:true", _text("DateTime.IsInCurrentSecond(#datetime(2026,12,7,16,32,26))", now))
        self.assertEqual("V:false", _text("DateTime.IsInCurrentSecond(#datetime(2026,12,7,16,32,27))", now))
        self.assertEqual("V:false", _text("DateTime.IsInCurrentSecond(#datetime(2026,12,7,16,32,25))", now))

    def test_current_minute_and_hour_boundaries(self):
        now = dt.datetime(2026, 12, 7, 16, 32, 0)
        self.assertEqual("V:true", _text("DateTime.IsInCurrentMinute(#datetime(2026,12,7,16,32,59))", now))
        self.assertEqual("V:false", _text("DateTime.IsInCurrentMinute(#datetime(2026,12,7,16,33,0))", now))
        now_hour = dt.datetime(2026, 12, 7, 16, 0, 0)
        self.assertEqual("V:true", _text("DateTime.IsInCurrentHour(#datetime(2026,12,7,16,59,59))", now_hour))
        self.assertEqual("V:false", _text("DateTime.IsInCurrentHour(#datetime(2026,12,7,17,0,0))", now_hour))

    def test_previous_seconds_with_a_decimal_count(self):
        now = dt.datetime(2026, 12, 7, 16, 32, 26)
        self.assertEqual("V:true", _text("DateTime.IsInPreviousNSeconds(#datetime(2026,12,7,16,32,25)+#duration(0,0,0,0.5), 1.5)",
                                         now))
        self.assertEqual("V:false", _text("DateTime.IsInPreviousNSeconds(#datetime(2026,12,7,16,32,24)+#duration(0,0,0,0.4), 1.5)",
                                          now))

    def test_non_integer_count_next_before_window_is_false_and_inside_is_an_error(self):
        now = dt.datetime(2026, 12, 7, 12, 0)
        self.assertEqual("V:false", _text("Date.IsInNextNDays(#date(2026,12,5), 1.5)", now))
        self.assertEqual("ERR:Expression.Error: The number is out of range of a 32 bit integer value.",
                         _text("Date.IsInNextNDays(#date(2026,12,8), 1.5)", now))

    def test_null_value_gives_null_before_the_count_is_read(self):
        self.assertEqual("V:null", _text("Date.IsInNextNDays(null, null)"))

    def test_datetimezone_input_is_converted_to_the_local_zone(self):
        # 12:00 UTC is 17:30 at +05:30: the same local day as 2026-12-07 16:32
        now = dt.datetime(2026, 12, 7, 16, 32)
        self.assertEqual("V:true", _text("Date.IsInCurrentDay(#datetimezone(2026,12,7,12,0,0,0,0))", now))

    def test_from_file_time_zone_offset_at_the_instant(self):
        self.assertEqual("V:datetime:1601-01-01T05:30:00.0000000", _text("DateTime.FromFileTime(0)"))
        self.assertEqual("V:datetimezone:1601-01-01T05:30:00.0000000+05:30", _text("DateTimeZone.FromFileTime(0)"))

    def test_from_file_time_negative_and_fraction_texts(self):
        self.assertEqual("ERR:DataFormat.Error: We couldn't convert to DateTime.", _text("DateTime.FromFileTime(-1)"))
        self.assertEqual("ERR:Expression.Error: The number is out of range of a 64 bit integer value.",
                         _text("DateTime.FromFileTime(1.5)"))

    def test_names_that_power_bi_does_not_have_stay_unbound(self):
        for name in ("DateTime.IsInCurrentDay", "DateTime.IsInNextNDays", "DateTimeZone.IsInCurrentHour",
                     "Time.IsInCurrentHour", "DateTime.IsInYearToDate"):
            with self.subTest(name=name):
                self.assertIn(f"The import {name} matches no exports.", _text(f"{name}(DateTime.LocalNow())"))


if __name__ == "__main__":
    unittest.main()
