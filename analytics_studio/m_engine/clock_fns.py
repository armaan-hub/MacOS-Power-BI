"""The clock functions of the M engine (CLK1): ``DateTime.LocalNow``, ``DateTimeZone.UtcNow``, ``FixedLocalNow``,
``FixedUtcNow``, ``FromFileTime``, and the ``IsIn*`` family.

The model is ``corpus1/clock/model.py`` (clock-injected Python model of Power BI, measured 2026-12-07 on a +05:30 guest
with no DST). Rules that come from the measured answers are marked "measured"; rules that the model does not pin down
and that were written from the model's arithmetic are marked "rule-derived (model.py)".

Names that Power BI does not have are NOT here: ``DateTime.IsInCurrentDay`` and the other ``DateTime.IsIn*Day/Week/
Month/Quarter/Year``, ``DateTime.IsInYearToDate``, ``DateTime.IsInNext/PreviousNDays..Years``, every ``DateTimeZone.IsIn*``
and every ``Time.IsIn*``. They stay unbound, so the engine reports "matches no exports" for them.

"Now" is the single sample of ``clock.py`` (see its docstring). ``FromFileTime`` takes the zone offset at the instant
(guess for DST: not measured).

OPEN (CLK1, probe z_min): the engine implements the model.py rule for a DateTimeZone input to IsInCurrentMinute, which
gives true for the zone whose instant is the captured now. Power BI returned false for that probe. Probable cause (guess,
not verified): Power BI's reference clock is the refresh-start clock, a few seconds before the captured LocalNow (the same
cause as probe col3). The probe is skipped in tests/test_clk1.py with that reason.
"""

from __future__ import annotations

import datetime as _dt
import math
from decimal import Decimal, InvalidOperation
from fractions import Fraction

from . import clock as C
from . import values as V
from .values import MError, MValue

TPS = V.TICKS_PER_SECOND
TPM = V.TICKS_PER_MINUTE
TPD = V.TICKS_PER_DAY
_DAY_ZERO = (_dt.date(1899, 12, 30).toordinal() - 1) * TPD      # the serial-number epoch (Date/DateTime from a number)
_SECOND_UNITS = {"Hour": 3600 * TPS, "Minute": 60 * TPS, "Second": TPS}
_SIGN = {"Current": 0, "Next": 1, "Previous": -1}
_DATE_UNITS = ("Day", "Week", "Month", "Quarter", "Year")
_PLURAL = {"Day": "Days", "Week": "Weeks", "Month": "Months", "Quarter": "Quarters", "Year": "Years"}
_TIME_UNITS = ("Hour", "Minute", "Second")


class _EarlyFalse(Exception):
    """A non-integer count that Power BI answers with false, not with an error (measured quirk, see ``_lazy_int``)."""


def _native(params: tuple, fn) -> V.Function:
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)

    def invoke(bound: list) -> MValue:
        return fn(*[V.force(item) for item in bound])

    return V.Function(specs, invoke)


def _now_local() -> tuple:
    """(local wall-clock ticks, zone offset in minutes) of this evaluation's sample."""
    sample = C.current()
    return sample.utc_ticks + sample.offset_minutes * TPM, sample.offset_minutes


# ---- the four "now" values -----------------------------------------------------------------------

def _datetime_now() -> MValue:
    local, _ = _now_local()
    return V.DateTime(local)


def _datetimezone_now() -> MValue:
    local, offset = _now_local()
    return V.DateTimeZone(local, offset)


def _datetimezone_utc_now() -> MValue:
    sample = C.current()
    return V.DateTimeZone(sample.utc_ticks, 0)


# ---- FromFileTime ---------------------------------------------------------------------------------

def _file_time(value: MValue, kind: str) -> MValue:
    """Windows file time (100 ns ticks since 1601-01-01 UTC) to the local wall clock (measured ranges and messages)."""
    if isinstance(value, V.Null):
        return V.Null()
    if not isinstance(value, V.Number):
        raise V.convert_error(value, V.TypeValue("number"))
    try:
        exact = Decimal(value.exact or repr(value.value))
    except (InvalidOperation, ValueError):
        raise MError("Expression.Error", "The number is out of range of a 64 bit integer value.")
    if exact != exact.to_integral_value() or not -(2 ** 63) <= exact < 2 ** 63:
        raise MError("Expression.Error", "The number is out of range of a 64 bit integer value.")
    file_ticks = int(exact)
    if file_ticks < 0:
        raise MError("DataFormat.Error", f"We couldn't convert to {kind}.")
    utc = C.FILETIME_EPOCH_TICKS + file_ticks
    offset = C.local_offset_minutes(utc)
    local = utc + offset * TPM
    if kind == "DateTime":
        return V.make_datetime(local)
    return V.make_datetimezone(local, offset)


# ---- IsIn* input conversion (model.py _to_datetime) ------------------------------------------------

def _to_ticks(value: MValue, for_date: bool):
    """The local wall-clock ticks of a date-like input, or None for null."""
    kind = "Date" if for_date else "DateTime"
    if isinstance(value, V.Null):
        return None
    if isinstance(value, V.Logical):
        raise MError("DataFormat.Error", f"We couldn't convert to {kind}.")
    if isinstance(value, V.DateTime):
        return value.ticks
    if isinstance(value, V.Date):
        return V.date_ticks(value.value)
    if isinstance(value, V.DateTimeZone):                       # converted to the LOCAL zone at that instant
        utc = V.utc_ticks(value)
        return utc + C.local_offset_minutes(utc) * TPM
    if isinstance(value, V.Time):
        if for_date:
            raise MError("DataFormat.Error", "We couldn't convert to Date.")
        return _DAY_ZERO + value.ticks                           # measured: a time alone is 1899-12-30 + time
    if isinstance(value, V.Number):
        number = float(value.value)
        if not math.isfinite(number):
            raise V.generic_error(f"The {kind} of a non-finite number is not supported by this engine yet.")
        ticks = _DAY_ZERO + int(round(number * TPD))             # serial number (rule-derived from model.py)
        if not 0 <= ticks <= V.MAX_DATETIME_TICKS:
            raise V.range_error(kind)
        return ticks
    if isinstance(value, V.Text):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = _dt.datetime.strptime(value.value, fmt)
            except ValueError:
                continue
            delta = parsed - _dt.datetime(1, 1, 1)
            return (delta.days * 86_400 + delta.seconds) * TPS + delta.microseconds * 10
        raise MError("DataFormat.Error", f"We couldn't parse the input provided as a {kind} value.")
    raise MError("DataFormat.Error", f"We couldn't convert to {kind}.")


def _count_of(count: MValue) -> float:
    """The count argument as a number; anything else is the engine's convert error (measured texts)."""
    if isinstance(count, V.Number):
        if not math.isfinite(count.value):
            raise V.generic_error("The count of a non-finite number is not supported by this engine yet.")
        return count.value
    raise V.convert_error(count, V.TypeValue("number"))


def _lazy_int(count: float, early_false: bool) -> None:
    """A non-integer count: Previous* always raises 'out of range of a 32 bit integer'; Next* raises only when the value
    is not before the window start, otherwise the answer is false (measured quirk ``lz_*``)."""
    if count != int(count):
        if early_false:
            raise _EarlyFalse()
        raise MError("Expression.Error", "The number is out of range of a 32 bit integer value.")


def _week_start(day: _dt.date) -> _dt.date:
    """Weeks start on SUNDAY (measured: Date.IsInCurrentWeek takes no first-day argument)."""
    return day - _dt.timedelta(days=(day.weekday() + 1) % 7)


def _period(day: _dt.date, unit: str) -> int:
    if unit == "Day":
        return day.toordinal()
    if unit == "Week":
        return _week_start(day).toordinal() // 7
    if unit == "Month":
        return day.year * 12 + day.month - 1
    if unit == "Quarter":
        return day.year * 4 + (day.month - 1) // 3
    return day.year


def _decide_date(word: str, unit: str, counted: bool, ticks: int, count: MValue, now: int) -> bool:
    today = V.ticks_to_date(now)
    day = V.ticks_to_date(ticks)
    if counted:
        c = _count_of(count)
        if unit == "Day":
            diff = day.toordinal() - today.toordinal()          # days are rolling
        else:
            diff = _period(day, unit) - _period(today, unit)
        _lazy_int(c, word == "Next" and diff < 1)
        return (1 <= diff <= c) if word == "Next" else (-c <= diff <= -1)
    return _period(day, unit) - _period(today, unit) == _SIGN[word]


def _decide_time(word: str, unit: str, counted: bool, ticks: int, count: MValue, now: int) -> bool:
    size = _SECOND_UNITS[unit]
    if counted:
        c = _count_of(count)
        start = (now // size) * size
        if unit != "Second":
            _lazy_int(c, word == "Next" and ticks < start + size)
        if unit == "Second":                                      # seconds: a continuous window on ticks, decimals allowed
            span = Fraction(c) * size
            if word == "Next":
                return start + size <= ticks < start + size + span
            return start - span <= ticks < start
        whole = int(c) * size
        if word == "Next":
            return start + size <= ticks < start + size + whole
        return start - whole <= ticks < start
    return ticks // size - now // size == _SIGN[word]


def _is_in(for_date: bool, word: str, unit: str, counted: bool, value: MValue, count: MValue) -> MValue:
    ticks = _to_ticks(value, for_date)
    if ticks is None:                                             # null in, null out (before any count check)
        return V.Null()
    now, _ = _now_local()
    try:
        decide = _decide_date if for_date else _decide_time
        return V.Logical(decide(word, unit, counted, ticks, count, now))
    except _EarlyFalse:
        return V.Logical(False)


def _year_to_date(value: MValue) -> MValue:
    ticks = _to_ticks(value, True)
    if ticks is None:
        return V.Null()
    now, _ = _now_local()
    day = V.ticks_to_date(ticks)
    today = V.ticks_to_date(now)
    return V.Logical(day.year == today.year and day <= today)


def _from_file_time_fn(kind: str):
    return _native((("fileTime", False),), lambda value: _file_time(value, kind))


def _make_is_in(name: str):
    """The function for one ``IsIn*`` name (the name says the module, the direction and the unit)."""
    mod, rest = name.split(".", 1)
    for_date = mod == "Date"
    body = rest[len("IsIn"):]
    word = next(w for w in _SIGN if body.startswith(w))
    span = body[len(word):]
    if span.startswith("N"):
        unit = _SINGULAR[span[1:]]
        params = (("dateTime" if for_date else "value", False), ("count", False))
        return _native(params, lambda value, count: _is_in(for_date, word, unit, True, value, count))
    params = (("dateTime" if for_date else "value", False),)
    return _native(params, lambda value: _is_in(for_date, word, span, False, value, V.Null()))


_SINGULAR = {"Days": "Day", "Weeks": "Week", "Months": "Month", "Quarters": "Quarter", "Years": "Year",
             "Hours": "Hour", "Minutes": "Minute", "Seconds": "Second"}


def _build() -> dict:
    table: dict = {
        "DateTime.LocalNow": _native((), lambda: _datetime_now()),
        "DateTime.FixedLocalNow": _native((), lambda: _datetime_now()),
        "DateTime.FromFileTime": _from_file_time_fn("DateTime"),
        "DateTimeZone.LocalNow": _native((), lambda: _datetimezone_now()),
        "DateTimeZone.FixedLocalNow": _native((), lambda: _datetimezone_now()),
        "DateTimeZone.UtcNow": _native((), lambda: _datetimezone_utc_now()),
        "DateTimeZone.FixedUtcNow": _native((), lambda: _datetimezone_utc_now()),
        "DateTimeZone.FromFileTime": _from_file_time_fn("DateTimeZone"),
        "Date.IsInYearToDate": _native((("dateTime", False),), _year_to_date),
    }
    for name in CLOCK_NAMES:
        if ".IsIn" in name and not name.endswith("YearToDate"):
            table[name] = _make_is_in(name)
    return table


CLOCK_NAMES: tuple = (
    *(f"Date.IsIn{word}{unit}" for word in _SIGN for unit in _DATE_UNITS),
    "Date.IsInYearToDate",
    *(f"Date.IsIn{word}N{_PLURAL[unit]}" for word in ("Next", "Previous") for unit in _DATE_UNITS),
    *(f"DateTime.IsIn{word}{unit}" for word in _SIGN for unit in _TIME_UNITS),
    *(f"DateTime.IsIn{word}N{unit}s" for word in ("Next", "Previous") for unit in _TIME_UNITS),
    "DateTime.LocalNow", "DateTime.FixedLocalNow", "DateTime.FromFileTime",
    "DateTimeZone.LocalNow", "DateTimeZone.UtcNow", "DateTimeZone.FixedLocalNow", "DateTimeZone.FixedUtcNow",
    "DateTimeZone.FromFileTime",
)

CLOCK_GLOBALS: dict = _build()
