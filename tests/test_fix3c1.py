"""Date, DateTime, DateTimeZone and Time .ToText with Format and Culture against Power BI's answers (FIX3c1).

tests/pq_fix3c1_answers.json holds the Power BI answer rows of the Date/DateTime/DateTimeZone/Time ToText probes for 18
cultures (kind, culture, the value literals, the format sources, and per format and value either the answer text or the
error message). It was built once from the answer files of the Power BI answer check; 22 harness rows whose M text Power
BI could not parse (a PARTITION error, not a ToText answer) are left out and listed in harness_left_out.

Every answer is evaluated by the engine. The engine must equal the answer, or raise the explicit gap
"is not supported by this engine yet" (never a different value). A gap is accepted only where the format has a backslash:
the measured answer for a format with backslashes ("\\d\\d": "truncated") is not reproduced, so the engine refuses it.
"""
import datetime
import json
import os
import re
import subprocess
import sys
import time

import pytest

from analytics_studio.m_engine import clock
from analytics_studio.m_engine.evaluator import evaluate_to_text

# The "U" letter converts the local value with the machine's zone offset. Every replay runs with the clock frozen at
# UTC+05:30 (the offset the saved "U" answers were measured at), so the answers do not depend on the test machine.
FROZEN_WALL = datetime.datetime(2026, 3, 4, 5, 6, 7)
MEASURED_OFFSET = 330

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_fix3c1_answers.json")
GAP = "is not supported by this engine yet"

# format -> reason the engine refuses it (the only measured answers with a backslash)
KNOWN_GAP_FORMATS = {
    "\\\\d\\\\d": "Power BI answers 'We couldn't parse your format string as it appears to be truncated.' for "
              "\\d\\d; the engine refuses every format with a backslash rather than guess",
}

with open(ANSWERS, encoding="utf-8") as handle:
    DOC = json.load(handle)
MESSAGES = DOC["messages"]


def _expr(kind: str, value: str, fmt: str, culture) -> str:
    text_fmt = '"' + fmt.replace('"', '""') + '"'
    if culture is None:
        return f"{kind}.ToText({value}, {text_fmt})"
    return f"{kind}.ToText({value}, [Format={text_fmt}, Culture=\"{culture}\"])"


def _wrap(expr: str) -> str:
    return ('let r = try (' + expr + ') in if r[HasError] then "ERR:" & r[Error][Message] else r[Value]')


def _run(expr: str, offset: int = MEASURED_OFFSET):
    """('V', text) for a value, ('E', message) for a Power BI error, ('G', message) for an engine gap."""
    with clock.freeze(FROZEN_WALL, offset):
        got = evaluate_to_text(_wrap(expr))
    if got == "V:null":
        return ("V", None)
    if got.startswith("ERR:") and GAP in got:  # FIX8: try no longer catches an engine refusal; the refusal is the outcome
        return ("G", got)
    match = re.fullmatch(r'V:text:"(.*)"', got, re.S)
    assert match, got
    inner = match.group(1).replace('""', '"')
    if inner.startswith("ERR:"):
        message = inner[4:]
        return ("G", message) if GAP in message else ("E", message)
    return ("V", inner)


def _answer_cases():
    for row in DOC["rows"]:
        for item_index, item in enumerate(row["items"]):
            for call_index, (value, source) in enumerate(row["calls"]):
                fmt = item if source == "x" else source[1:-1].replace('""', '"')
                value_text = re.sub(r"\bx\b", str(item), value) if isinstance(item, int) else value
                kind_, expected = row["out"][item_index][call_index]
                exp = ("V", expected) if kind_ == "V" else ("E", MESSAGES[expected])
                yield row["id"], row["kind"], value_text, fmt, row["culture"], exp


CASES = list(_answer_cases())


def test_answer_rows_are_complete():
    assert len(DOC["rows"]) == 514
    assert len(DOC["harness_left_out"]) == 22
    assert len(CASES) == 17376


def test_every_answer_equals_power_bi_or_is_an_explicit_gap():
    equal = gap = 0
    failures = []
    for row_id, kind, value, fmt, culture, expected in CASES:
        got = _run(_expr(kind, value, fmt, culture))
        if got[0] == "G":
            if any(part in fmt for part in KNOWN_GAP_FORMATS):
                gap += 1
                continue
            failures.append((row_id, fmt, culture, "unexpected gap", got[1][:90]))
        elif got == expected:
            equal += 1
        else:
            failures.append((row_id, fmt, culture, expected, got))
    assert not failures, failures[:10]
    assert equal + gap == len(CASES)
    # counts reported to the coder: equal answers, known gaps (backslash formats only)
    assert equal == 17288 and gap == 88


# ---- one assertion per rule family (each expected text is a saved Power BI answer) -------------------------------

@pytest.mark.parametrize("expr, expected", [
    # genitive month name when the format has a day token (ru-RU 'm' is "d MMMM")
    ('Date.ToText(#date(2026,3,4), [Format="m", Culture="ru-RU"])', "4 марта"),
    # Hijri calendar for ar-SA: 2026-03-04 is 15 Ramadan 1447
    ('Date.ToText(#date(2026,3,4), [Format="d", Culture="ar-SA"])', "15/09/47"),
    ('DateTimeZone.ToText(#datetimezone(2026,3,4,5,6,7.1234567,4,0), [Format="d MMMM", Culture="ar-SA"])', "15 رمضان"),
    # Buddhist year for th-TH
    ('Date.ToText(#date(2026,3,4), [Format="yyyy", Culture="th-TH"])', "2569"),
    # standard letters with a culture; positional culture (3rd argument)
    ('Date.ToText(#date(2026,3,4), [Format="D", Culture="fr-FR"])', "mercredi 4 mars 2026"),
    ('Date.ToText(#date(2026,3,4), "D", "fr-FR")', "mercredi 4 mars 2026"),
    ('Date.ToText(#date(2026,3,4), "D", "pl-PL")', "środa, 4 marca 2026"),
    ('DateTime.ToText(#datetime(2026,11,23,15,42,56.5), "U", "ar-SA")', "23 نوفمبر, 2026 10:12:56 ص"),
    # AM/PM designators per culture (de-DE has an empty designator)
    ('Time.ToText(#time(15,42,56.5), [Format="hh \'o\'\'clock\' tt", Culture="en-US"])', "03 oclock PM"),
    ('Time.ToText(#time(5,6,7.1234567), [Format="hh \'o\'\'clock\' tt", Culture="de-DE"])', "05 oclock "),
    # standard time letter
    ('Time.ToText(#time(15,42,56.5), [Format="t", Culture="en-US"])', "3:42 PM"),
    ('Time.ToText(#time(5,6,7.1234567), [Format="t", Culture="de-DE"])', "05:06"),
    # defaults: Date d, DateTime G, DateTimeZone G zzz, Time t
    ('Date.ToText(#date(2026,3,4))', "3/4/2026"),
    ('DateTime.ToText(#datetime(2026,3,4,5,6,7.1234567))', "3/4/2026 5:06:07 AM"),
    ('DateTimeZone.ToText(#datetimezone(2026,3,4,5,6,7,4,0))', "3/4/2026 5:06:07 AM +04:00"),
    ('Time.ToText(#time(15,42,56.5))', "3:42 PM"),
    # the record form and the positional form agree
    ('Date.ToText(#date(2026,3,4), [Format="D", Culture="fr-FR"])', "mercredi 4 mars 2026"),
    # positional formats have no component check: the value is formatted as a DateTime (FIX29a, measured)
    ('Date.ToText(#date(2026,3,4), "HH:mm")', "00:00"),
    ('Time.ToText(#time(15,42,56.5), "dddd")', "Monday"),
    # null input
    ('Date.ToText(null, "d", "fr-FR")', None),
])
def test_rule_family(expr, expected):
    got = _run(expr)
    assert got == ("V", expected)


@pytest.mark.parametrize("expr, message", [
    # component checks: the record form keeps them (FIX29a: a positional format has no component check)
    ('Date.ToText(#date(2026,3,4), [Format="HH:mm", Culture="en-US"])',
     "We couldn't use the specified value as a date format because it includes a time component."),
    ('Time.ToText(#time(15,42,56.5), [Format="dddd", Culture="en-US"])',
     "We couldn't use the specified value as a time format because it includes a date component."),
    # unknown culture is not a culture at all: Power BI's DataFormat.Error text
    ('Date.ToText(#date(2026,3,4), "d", "xx-YY")', "The specified culture is not supported."),
])
def test_component_and_culture_errors(expr, message):
    assert _run(expr) == ("E", message)


@pytest.mark.parametrize("expr", [
    # a real culture without rules here, a backslash format, a Hijri date before the table, and a Gregorian month
    # of ar-SA "U" that was not measured: explicit gaps, never a guessed value
    'Date.ToText(#date(2026,3,4), "d", "es-MX")',
    'Date.ToText(#date(2026,3,4), "\\d\\d", "en-US")',
    'Date.ToText(#date(1900,1,1), "d", "ar-SA")',
    'DateTime.ToText(#datetime(2026,1,5,1,2,3), "U", "ar-SA")',
    # a custom Time format for ar-SA / th-TH: no saved Power BI answer (only t/T are measured)
    'Time.ToText(#time(15,42,56.5), [Format="tt", Culture="ar-SA"])',
    'Time.ToText(#time(15,42,56.5), "HH:mm", "th-TH")',
    # an options record without a culture plus a positional culture: not measured
    'Date.ToText(#date(2026,3,4), [Format="d"], "fr-FR")',
])
def test_gaps_are_explicit(expr):
    kind, text = _run(expr)
    assert kind == "G" and GAP in text


def test_u_follows_the_machine_offset():
    # the same local value at UTC+04:00 (240 min): 15:42:56.5 - 4 h = 11:42:56
    with clock.freeze(FROZEN_WALL, 240):
        got = evaluate_to_text('let r = try (DateTime.ToText(#datetime(2026,11,23,15,42,56.5), "U", "ar-SA")) in r[Value]')
    assert got == 'V:text:"23 نوفمبر, 2026 11:42:56 ص"'


def _ticks_since_0001(local: datetime.datetime) -> int:
    delta = local - datetime.datetime(1, 1, 1)
    return (delta.days * 86_400 + delta.seconds) * 10_000_000 + delta.microseconds * 10


def test_u_instant_is_the_local_wall_time_in_100ns_ticks_when_unfrozen(monkeypatch):
    # no freeze: the clock module is asked for the zone at the local value, read as an instant in 100 ns ticks
    seen = []

    def record(utc_ticks):
        seen.append(utc_ticks)
        return 0

    monkeypatch.setattr(clock, "_machine_offset_minutes", record)
    assert clock._state.frozen is None
    local = datetime.datetime(2026, 1, 4, 12, 0, 0)
    got = evaluate_to_text(_wrap('DateTime.ToText(#datetime(2026,1,4,12,0,0), "U", "en-US")'))
    assert _ticks_since_0001(local) in seen
    assert got.startswith('V:text:"') and "12:00:00 PM" in got


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset is not available on this platform")
@pytest.mark.parametrize("local, expected", [
    # Europe/London: winter is +0, summer is +1 (BST); the local value is shifted by the zone at that instant
    (datetime.datetime(2026, 1, 4, 12, 0, 0), "12:00:00 PM"),
    (datetime.datetime(2026, 7, 4, 12, 0, 0), "11:00:00 AM"),
])
def test_u_follows_the_real_zone_in_a_child_process(local, expected):
    code = (
        "import time\n"
        "time.tzset()\n"
        "from analytics_studio.m_engine.evaluator import evaluate_to_text\n"
        "import sys\n"
        "print(evaluate_to_text(sys.argv[1]))\n"
    )
    expr = ('let r = try (DateTime.ToText(#datetime(%d,%d,%d,%d,0,0), "U", "en-US")) in '
            'if r[HasError] then "ERR:" & r[Error][Message] else r[Value]'
            % (local.year, local.month, local.day, local.hour))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, TZ="Europe/London")
    done = subprocess.run([sys.executable, "-c", code, expr], cwd=root, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-800:]
    assert expected in done.stdout, done.stdout


@pytest.mark.parametrize("expr, offset", [
    # the shift leaves the calendar: year 0 (year 1 at +05:30) and year 10000 (year 9999 at -05:30)
    ('DateTime.ToText(#datetime(1,1,1,1,0,0), "U", "en-US")', 330),
    ('DateTime.ToText(#datetime(9999,12,31,23,0,0), "U", "en-US")', -330),
])
def test_u_at_the_calendar_edge_is_an_explicit_gap(expr, offset):
    kind, text = _run(expr, offset)
    assert kind == "G" and GAP in text
