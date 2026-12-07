"""FIX3b: Date, DateTime, DateTimeZone and Time text parsing follows Power BI (analytics_studio/m_engine/date_text.py).

Replay rows come from tests/pq_fix3b_answers.json, built by the FIX3b coder from Power BI answers:
* master rows: 912 shaped texts x four kinds x culture null, en-US, en-GB, de-DE, fr-FR, nl-NL (all of them);
* 2,000 random rows of the fuzz corpus and 2,000 of the ISO corpus (seed 20261208), each with its Power BI answer;
* known: rows the port reads differently from Power BI and that are not gaps, each with its reason.
Expected values: ["N"] for null, ["V", canonical] for a value (canonical text as in the answer), ["E", reason] for a parse
error. The clock is frozen at the measured guest wall clock, 2026-12-08 00:46 in +330 minutes (2026-12-07 19:16 UTC).

Every replay row must be equal to Power BI or raise the explicit gap ("not supported by this engine yet"). The known
rows are the port's residual differences; the test checks that each one still differs (a known row that now equals
Power BI must leave the list). These residuals are NOT covered by the "equal or gap" rule and are reported, not hidden.
"""

import datetime as dt
import json
import os
import random
import re

import pytest

from analytics_studio.m_engine import clock
from analytics_studio.m_engine import date_text as T
from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_fix3b_answers.json")
FROZEN_LOCAL = dt.datetime(2026, 12, 8, 0, 46)
FROZEN_OFFSET = 330
GAP_TEXT = "not supported by this engine yet"
M_TAG = {"Date": "date", "Time": "time", "DateTime": "datetime", "DateTimeZone": "datetimezone"}
M_FN = {"Date": "Date.From", "DateTime": "DateTime.From", "DateTimeZone": "DateTimeZone.From", "Time": "Time.From"}
DATE_MESSAGES = {
    "DataFormat.Error": {"Date": "We couldn't parse the input provided as a Date value.",
                         "DateTime": "We couldn't parse the input provided as a DateTime value.",
                         "DateTimeZone": "We couldn't parse the input provided as a DateTimeZone value."},
    "Expression.Error": {"Time": "We couldn't parse the input provided as a Time value."},
}


def _load():
    with open(ANSWERS, encoding="utf-8") as handle:
        return json.load(handle)


def _outcome(text, culture, kind):
    """The engine's answer in the answer-file form, or ("GAP", message)."""
    culture = None if culture in (None, "null") else culture
    try:
        result = T.parse(text, culture, kind)
    except T.Unsupported as gap:
        return ("GAP", str(gap))
    if result[0] == "N":
        return ["N"]
    if result[0] == "E":
        return ["E", result[1]]
    return ["V", T.canonical(*result[1])]


@pytest.fixture
def frozen():
    with clock.freeze(FROZEN_LOCAL, FROZEN_OFFSET):
        yield


# ---- replay -----------------------------------------------------------------------------------------------------------

def test_replay_rows_equal_power_bi_or_gap(frozen):
    rows = _load()["rows"]
    equal = gaps = 0
    failures = []
    for source, kind, culture, text, expected in rows:
        got = _outcome(text, culture, kind)
        if got[0] == "GAP":
            gaps += 1
        elif got == expected:
            equal += 1
        else:
            failures.append((source, kind, culture, text, expected, got))
    print(f"\nFIX3b replay: rows {len(rows)} equal {equal} gap {gaps} failures {len(failures)} (gap rows are checked by test_gap_rows_are_gap_or_equal_never_different)")
    assert not failures, failures[:10]
    assert equal > 15000  # the master rows alone are 16,000+ equal answers


KNOWN_CLASSES = {
    "AM/PM word or glued meridiem",
    "offset after a date-only junk text",
    "time with a partial or junk date",
    "other junk (glued or odd separators)",
    "shaped Time text: 8-digit fraction or 1/1/0001 (de-DE, nl-NL)",
}


def test_gap_rows_are_gap_or_equal_never_different(frozen):
    """Every stored gap row (status "gap") must still raise the explicit gap, or now equal Power BI's answer."""
    different = []
    for row in _load()["gap"]:
        got = _outcome(row["text"], row["culture"], row["kind"])
        if got[0] != "GAP" and got != row["expected"]:
            different.append((row["kind"], row["culture"], row["text"], row["expected"], got))
    assert not different, different[:10]


def test_known_rows_still_differ_from_power_bi(frozen):
    """Open LOW item: model_a's own misreads of junk texts (about 0.9% of random junk). Each row must still belong to a
    named class and still differ from Power BI; a row that now equals Power BI must leave the list."""
    known = _load()["known"]
    unnamed, now_equal = [], []
    for source, kind, culture, text, expected, cls in known:
        if cls not in KNOWN_CLASSES:
            unnamed.append((text, cls))
        got = _outcome(text, culture, kind)
        if got == expected:
            now_equal.append((source, kind, culture, text))
    print(f"\nFIX3b known rows: {len(known)} by class: " + ", ".join(
        f"{name} {sum(1 for r in known if r[5] == name)}" for name in sorted(KNOWN_CLASSES)))
    assert not unnamed, unnamed[:10]
    assert not now_equal, ("listed as different but now equal to Power BI; remove them from known", now_equal[:10])


def test_replay_through_the_m_functions(frozen):
    """A sample of the answer rows through X.From(text[, culture]), the path a query takes."""
    rows = [r for r in _load()["rows"] if not re.search(r"[\x00-\x1f\\]", r[3])]
    rng = random.Random(20261209)
    sample = rng.sample(rows, min(400, len(rows)))
    mismatches = []
    for source, kind, culture, text, expected in sample:
        culture = None if culture == "null" else culture
        literal = '"' + text.replace('"', '""') + '"'
        call = f"{M_FN[kind]}({literal})" if culture is None else f'{M_FN[kind]}({literal}, "{culture}")'
        got = evaluate_to_text(call)
        if expected[0] == "N":
            ok = got == "V:null"
        elif expected[0] == "V":
            ok = got == f"V:{M_TAG[kind]}:{expected[1]}"
        else:
            ok = got.startswith(f"ERR:{expected[1]}:") or GAP_TEXT in got
        if not ok:
            mismatches.append((call, expected, got))
    assert not mismatches, mismatches[:5]


# ---- rule families ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, culture, kind, canonical", [
    ("2026", None, "Date", "2026-01-01"),
    ("20260304", None, "Date", "2026-03-04"),
    ("2026-03", None, "Date", "2026-03-01"),
    ("2026-03-04", None, "Date", "2026-03-04"),
    ("2026-03-04T10", None, "DateTime", "2026-03-04T10:00:00.0000000"),
    ("2026-03-04T1030", None, "DateTime", "2026-03-04T10:30:00.0000000"),
    ("2026-03-04T10:30:15.5Z", None, "DateTime", "2026-03-04T16:00:15.5000000"),
    ("2026-03-04T10:00:00+14:00", None, "DateTimeZone", "2026-03-04T10:00:00.0000000+14:00"),
    ("2026-03-04T1000Z", None, "DateTimeZone", "2026-03-04T10:00:00.0000000+00:00"),
])
def test_iso_stage_values(frozen, text, culture, kind, canonical):
    assert _outcome(text, culture, kind) == ["V", canonical]


@pytest.mark.parametrize("text, kind", [
    ("2026-W10", "Date"), ("2026-063", "Date"), ("2026-03-04T10:30+05:30", "DateTime"),
    ("2026-03-04T10:00:00+14:30", "DateTimeZone"), ("2026-02-30", "Date"), ("bogus", "Date"),
])
def test_iso_refusals_are_parse_errors(frozen, text, kind):
    assert _outcome(text, None, kind)[0] == "E"


@pytest.mark.parametrize("text, culture, canonical", [
    ("03/04/2026", "en-US", "2026-03-04"),
    ("03/04/2026", "en-GB", "2026-04-03"),
    ("3.4.2026", "de-DE", "2026-04-03"),
    ("03/04/2026", "fr-FR", "2026-04-03"),
    ("3-4-2026", "nl-NL", "2026-04-03"),
    ("1/2/49", "en-US", "2049-01-02"),
    ("1/2/50", "en-US", "1950-01-02"),
])
def test_numeric_order_and_pivot_year(frozen, text, culture, canonical):
    assert _outcome(text, culture, "Date") == ["V", canonical]


@pytest.mark.parametrize("text, culture, canonical", [
    ("March 4, 2026", "en-US", "2026-03-04"),
    ("Sep 4, 2026", "en-US", "2026-09-04"),
    ("4. März 2026", "de-DE", "2026-03-04"),
    ("4 mars 2026", "fr-FR", "2026-03-04"),
    ("Wed, March 4, 2026", "en-US", "2026-03-04"),
    ("04-Mar-2026", None, "2026-03-04"),
    ("24-Mar-2026", None, "2026-03-24"),
    ("4-Mar-26", None, "2026-03-04"),
    ("04-Mar-2026", "en-GB", "2026-03-04"),
])
def test_month_and_weekday_names(frozen, text, culture, canonical):
    assert _outcome(text, culture, "Date") == ["V", canonical]


@pytest.mark.parametrize("text, culture", [
    ("Sept 4, 2026", "en-US"),   # Sept fails in Power BI
    ("Thu, March 4, 2026", "en-US"),  # 4 March 2026 is a Wednesday
    ("2026-03-04 UTC", None),
])
def test_names_and_weekday_refusals(frozen, text, culture):
    assert _outcome(text, culture, "Date")[0] == "E"


def test_incomplete_date_takes_the_clock_year(frozen):
    assert _outcome("March 2026", "en-US", "Date") == ["V", "2026-03-01"]


@pytest.mark.parametrize("text, culture, canonical", [
    ("10:30 PM", "en-US", "22:30:00.0000000"),
    ("12:00 AM", "en-US", "00:00:00.0000000"),
    ("2026", None, "20:26:00.0000000"),
])
def test_time_rules(frozen, text, culture, canonical):
    assert _outcome(text, culture, "Time") == ["V", canonical]


def test_datetime_time_only_takes_the_local_date(frozen):
    assert _outcome("10:30", None, "DateTime") == ["V", "2026-12-08T10:30:00.0000000"]


def test_datetimezone_time_only_takes_local_offset(frozen):
    assert _outcome("10:00", None, "DateTimeZone") == ["V", "2026-12-08T10:00:00.0000000+05:30"]


@pytest.mark.parametrize("text", ["", "   ", "null"])
def test_null_cases(frozen, text):
    assert _outcome(text, None, "Date") == ["N"]
    assert _outcome(text, "en-GB", "Time") == ["N"]


def test_error_texts_are_measured(frozen):
    assert _outcome("bogus", None, "Date") == ["E", "DataFormat.Error"]
    assert _outcome("bogus", None, "Time") == ["E", "Expression.Error"]
    assert T.parse("bogus", None, "Time")[2] == DATE_MESSAGES["Expression.Error"]["Time"]
    assert T.parse("bogus", None, "DateTime")[2] == DATE_MESSAGES["DataFormat.Error"]["DateTime"]


def test_gap_for_a_culture_outside_the_measured_five(frozen):
    assert _outcome("4 mars 2026", "ja-JP", "Date")[0] == "GAP"
    assert _outcome("2026-03-04", "ja-JP", "Date") == ["V", "2026-03-04"]


def test_gap_for_am_or_pm_glued_to_a_number(frozen):
    assert _outcome("5PM", None, "Time")[0] == "GAP"
    assert _outcome("10:30PM", None, "Time") == ["V", "22:30:00.0000000"]


def test_gap_for_year_less_date_with_a_time(frozen):
    assert _outcome("Apr 20 15:31", "en-US", "DateTime")[0] == "GAP"


def test_date_like_time_keeps_the_parse_error(frozen):
    # Power BI answers a parse error for date-shaped texts read as a Time (saved answers in test_m_engine_eval)
    assert _outcome("Feb 29, 2024", "en-US", "Time") == ["E", "Expression.Error"]
    assert _outcome("2024-02-29", None, "Time") == ["E", "Expression.Error"]
    assert _outcome("10:30:15.1234567", None, "Time") == ["V", "10:30:15.1234567"]


def test_the_clock_is_read_only_through_clock_module():
    source = open(T.__file__, encoding="utf-8").read()
    assert "datetime.now" not in source
    assert "time.time" not in source
    assert "date.today" not in source


def test_no_machine_paths_in_new_files():
    for path in (T.__file__, ANSWERS):
        text = open(path, encoding="utf-8").read()
        assert ("/" + "Users") not in text and ("pbi" + "_scratch") not in text, path


# ---- measured shapes added after the review ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, kind", [
    ("005:06:07", "Time"), ("023:00", "DateTime"), ("01:005:45 pm", "Time"), ("9:00005", "Time"),
    ("2026-03-04 005:06", "DateTime"),
])
def test_hour_and_minute_of_more_than_two_digits_is_a_parse_error(frozen, text, kind):
    assert _outcome(text, None, kind)[0] == "E"


@pytest.mark.parametrize("text, expected", [
    ("2026-03-04 10:30:15Z", "2026-03-04T10:30:15.0000000+05:30"),   # measured: the local zone
    ("2026-03-04 10:30Z", "2026-03-04T10:30:00.0000000+00:00"),       # measured: +00:00
    ("2026-03-04 10:30:15.5Z", "2026-03-04T10:30:15.5000000+00:00"),  # measured: +00:00
])
def test_space_z_quirk_applies_only_to_hh_mm_ss_z(frozen, text, expected):
    assert _outcome(text, None, "DateTimeZone") == ["V", expected]


@pytest.mark.parametrize("text, kind", [
    ("2026-03-04T1030Z", "DateTime"), ("2026-03-04T10Z", "DateTime"), ("2026-03-04T10:30:15,5Z", "DateTime"),
    ("20260304T10:30", "DateTimeZone"), ("2026-03-04T10:30:15,5", "DateTimeZone"),
])
def test_measured_iso_variant_errors(frozen, text, kind):
    assert _outcome(text, None, kind)[0] == "E"


def test_invalid_culture_names_are_data_format_errors():
    from analytics_studio.m_engine.evaluator import evaluate_to_text as run
    for name in ("zz-ZZ", "xx", "not a culture"):
        assert run(f'Date.From("2026-03-04", "{name}")') == \
            "ERR:DataFormat.Error: The specified culture is not supported."
        assert run(f'Date.FromText("2026-03-04", [Culture="{name}"])') == \
            "ERR:DataFormat.Error: The specified culture is not supported."


def test_valid_unmodelled_culture_takes_iso_and_gaps_otherwise():
    from analytics_studio.m_engine.evaluator import evaluate_to_text as run
    assert run('Date.From("2026-03-04", "en-AU")') == "V:date:2026-03-04"
    assert "not supported by this engine yet" in run('Date.From("4 mars 2026", "en-AU")')


def _with_zone(name):
    import time
    previous = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    return previous


def _restore_zone(previous):
    import time
    if previous is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = previous
    time.tzset()


@pytest.mark.parametrize("zone, text, expected", [
    ("America/New_York", "2026-07-01T10:00:00Z", "2026-07-01T06:00:00.0000000"),  # EDT, -4
    ("America/New_York", "2026-01-15T10:00:00Z", "2026-01-15T05:00:00.0000000"),  # EST, -5
    ("Asia/Dubai", "2026-07-01T10:00:00Z", "2026-07-01T14:00:00.0000000"),        # +4 all year
])
def test_utc_mark_uses_the_zone_offset_at_that_instant(zone, text, expected):
    """Guess, not measured: the machine's zone offset at the instant, DST included (no frozen clock here)."""
    previous = _with_zone(zone)
    try:
        assert _outcome(text, None, "DateTime") == ["V", expected]
    finally:
        _restore_zone(previous)
