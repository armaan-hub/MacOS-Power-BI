"""Power Query ``Date.*``, ``DateTime.*``, ``DateTimeZone.*``, ``Time.*`` and ``Duration.*`` functions and the ``Day.*``
constants (Task 106, m-date-96).

Every answer is computed from the arguments: calendar arithmetic on day ordinals, wall-clock ticks and offsets,
.NET-style standard and custom format strings for the cultures in ``_CULTURES``, and the text parsers below. Nothing is
looked up.

Refused, never guessed (an explicit ERR): anything that depends on the machine's time zone (``DateTime.From`` of a
DateTimeZone, ``DateTimeZone.FromText`` and ``DateTimeZone.From`` without an offset, a time alone read as a DateTime), cultures and format specifiers this module
has no rules for, and every input whose Power BI answer has not been measured.

Messages are copied from measured answers; a pattern is generalised only where the measured answers show the pattern.
"""

from __future__ import annotations

import calendar
import datetime as _dt
import math
import re
from dataclasses import dataclass
from typing import Optional

from . import date_format, date_text
from . import values as V
from .clock_fns import CLOCK_GLOBALS, CLOCK_NAMES
from .values import MError, MValue

TPS = V.TICKS_PER_SECOND
TPM = V.TICKS_PER_MINUTE
TPH = V.TICKS_PER_HOUR
TPD = V.TICKS_PER_DAY


# ---- helpers ---------------------------------------------------------------

def _native(params: tuple, fn) -> V.Function:
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)

    def invoke(bound: list) -> MValue:
        return fn(*[V.force(item) for item in bound])

    return V.Function(specs, invoke)


def _unsupported(what: str) -> MError:
    """Not a Power BI answer this engine has measured: an explicit ERR, never a guessed value."""
    return V.generic_error(f"The {what} is not supported by this engine yet.")


class _Invalid(Exception):
    """The text is not in the form the function reads: Power BI's parse error for the kind."""


class _Refuse(Exception):
    """A text whose Power BI answer depends on the clock, the machine's zone or a form not measured."""


def _num(x) -> V.Number:
    return V.Number(float(x))


def _whole(value: MValue, what: str) -> int:
    """An integral Number argument (the day, month or hour counts); anything else is refused."""
    if isinstance(value, V.Number) and math.isfinite(value.value) and value.value == int(value.value):
        return int(value.value)
    raise _unsupported(f"{what} argument that is not a whole number")


def _first_day(value: MValue) -> int:
    """firstDayOfWeek: Day.Sunday (0) when omitted or null; Day.Monday is 1 and so on."""
    if isinstance(value, V.Null):
        return 0
    number = _whole(value, "firstDayOfWeek")
    if 0 <= number <= 6:
        return number
    raise _unsupported("firstDayOfWeek outside Day.Sunday to Day.Saturday")


def _net_dow(day: _dt.date) -> int:
    """.NET DayOfWeek: Sunday is 0."""
    return (day.weekday() + 1) % 7


def _day_ticks(ordinal: int) -> int:
    return (ordinal - 1) * TPD


def _range(kind: str) -> MError:
    return V.range_error(kind)


# ---- cultures ----------------------------------------------------------------

@dataclass(frozen=True)
class _Culture:
    name: str
    months: tuple
    abbr_months: Optional[tuple]
    days: Optional[tuple]  # Sunday first, as .NET DayOfWeek
    abbr_days: Optional[tuple]
    date_sep: str


_EN_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
              "November", "December")
_EN_ABBR_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_EN_DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
_EN_ABBR_DAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_DE_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
              "November", "Dezember")
_DE_DAYS = ("Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag")
_FR_MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
              "novembre", "décembre")

_CULTURES = {
    "en-us": _Culture("en-us", _EN_MONTHS, _EN_ABBR_MONTHS, _EN_DAYS, _EN_ABBR_DAYS, "/"),
    "en-gb": _Culture("en-gb", _EN_MONTHS, _EN_ABBR_MONTHS, _EN_DAYS, _EN_ABBR_DAYS, "/"),
    "de-de": _Culture("de-de", _DE_MONTHS, None, _DE_DAYS, None, "."),
    "fr-fr": _Culture("fr-fr", _FR_MONTHS, None, None, None, "/"),
}


def _culture(name: MValue) -> _Culture:
    """The culture of a text argument; null is the current culture, en-US."""
    if isinstance(name, V.Null):
        return _CULTURES["en-us"]
    if not isinstance(name, V.Text):
        raise _unsupported("culture that is not text")
    key = name.value.lower() or "en-us"
    culture = _CULTURES.get(key)
    if culture is None:
        from .stdlib import _unsupported_culture  # local import: stdlib registers this module

        raise _unsupported_culture(name.value)
    return culture


# ---- the moments: Date, DateTime, DateTimeZone, Time -------------------------

@dataclass(frozen=True)
class _When:
    kind: str  # "date", "datetime", "datetimezone" or "time"
    wall: int  # wall-clock ticks since 0001-01-01 (for a time: ticks into the day)
    offset: int = 0  # minutes east of UTC (datetimezone only)


DATE_ARG = ("date", "datetime", "datetimezone")
TIME_ARG = ("time", "datetime", "datetimezone")


def _when(value: MValue, accept: tuple, convert_from: tuple = (), convert_to: Optional[str] = None,
          text_is_date: bool = False) -> Optional[_When]:
    """The moment behind a value: None for null. A kind named in ``convert_from`` raises the measured conversion
    error to ``convert_to``; a text argument of a date function raises the measured date-component message."""
    if isinstance(value, V.Null):
        return None
    kind = V.kind_of(value)
    if kind in accept:
        if kind == "date":
            return _When(kind, V.date_ticks(value.value))
        if kind == "datetimezone":
            return _When(kind, value.ticks, value.offset_minutes)
        return _When(kind, value.ticks)
    if convert_to is not None and kind in convert_from:
        raise V.convert_error(value, V.TypeValue(convert_to))
    if text_is_date and kind == "text":
        raise MError("Expression.Error", "The Date value must contain the Date component.",
                     fmt="The Date value must contain the Date component.")
    raise _unsupported(f"{V.type_display(value)} value")


def _day(w: _When) -> _dt.date:
    return V.ticks_to_date(w.wall - w.wall % TPD)


def _result(kind: str, wall: int, offset: int = 0) -> MValue:
    """Build a value of ``kind`` from wall-clock ticks, checking the range the way Power BI reports it."""
    if kind == "date":
        if not 0 <= wall <= V.MAX_DATETIME_TICKS or wall % TPD:
            raise _range("Date")
        return V.Date(V.ticks_to_date(wall))
    if kind == "datetime":
        return V.make_datetime(wall)
    if kind == "datetimezone":
        return V.make_datetimezone(wall, offset)
    if not 0 <= wall < TPD:
        raise _range("Time")
    return V.Time(wall)


def _with_day(w: _When, day_ordinal: int, tod: int) -> MValue:
    return _result(w.kind, _day_ticks(day_ordinal) + tod, w.offset)


def _at(w: _When, ordinal: int, last: bool) -> MValue:
    """The start (or, with ``last``, the end) of a day: a Date keeps no time; a DateTime or DateTimeZone runs to
    23:59:59.9999999 at the end."""
    ticks = _day_ticks(ordinal)
    if last and w.kind != "date":
        ticks += TPD - 1
    return _result(w.kind, ticks, w.offset)


def _ordinal(w: _When) -> int:
    return w.wall // TPD + 1


def _ymd(w: _When) -> tuple:
    day = _day(w)
    return day.year, day.month, day.day


# ---- Date -----------------------------------------------------------------

def _date_component(getter):
    def invoke(value: MValue) -> MValue:
        w = _when(value, DATE_ARG, text_is_date=True)
        return V.Null() if w is None else getter(w)

    return invoke


def _year(w): return _num(_day(w).year)


def _month(w): return _num(_day(w).month)


def _day_of_month(w): return _num(_day(w).day)


def _day_of_year(w): return _num(_day(w).timetuple().tm_yday)


def _days_in_month(w):
    y, m, _ = _ymd(w)
    return _num(calendar.monthrange(y, m)[1])


def _quarter(w): return _num((_day(w).month - 1) // 3 + 1)


def _is_leap(value: MValue) -> MValue:
    if isinstance(value, V.Null):
        return V.Null()
    if isinstance(value, V.Number):
        if not math.isfinite(value.value):
            raise _unsupported("non-finite number as a year")
        return V.Logical(calendar.isleap(int(value.value)))
    w = _when(value, DATE_ARG, text_is_date=True)
    return V.Null() if w is None else V.Logical(calendar.isleap(_day(w).year))


def _day_of_week(value: MValue, first: MValue = V.Null()) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    return _num((_net_dow(_day(w)) - _first_day(first)) % 7)


def _week_of_month(value: MValue, first: MValue = V.Null()) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    day = _day(w)
    start = day.replace(day=1)
    offset = (_net_dow(start) - _first_day(first)) % 7
    return _num((day.day - 1 + offset) // 7 + 1)


def _week_of_year(value: MValue, first: MValue = V.Null()) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    day = _day(w)
    jan1 = _dt.date(day.year, 1, 1)
    offset = (_net_dow(jan1) - _first_day(first)) % 7
    return _num((day.timetuple().tm_yday - 1 + offset) // 7 + 1)


def _start_of_week(value: MValue, first: MValue = V.Null()) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    day = _day(w)
    start = _ordinal(w) - (_net_dow(day) - _first_day(first)) % 7
    return _at(w, start, last=False)


def _end_of_week(value: MValue, first: MValue = V.Null()) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    day = _day(w)
    start = _ordinal(w) - (_net_dow(day) - _first_day(first)) % 7
    return _at(w, start + 6, last=True)


def _start_of_day(value: MValue) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    return V.Null() if w is None else _at(w, _ordinal(w), last=False)


def _end_of_day(value: MValue) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    return V.Null() if w is None else _at(w, _ordinal(w), last=True)


def _start_of_month(value: MValue) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    y, m, _ = _ymd(w)
    return _at(w, _dt.date(y, m, 1).toordinal(), last=False)


def _end_of_month(value: MValue) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    y, m, _ = _ymd(w)
    return _at(w, _dt.date(y, m, calendar.monthrange(y, m)[1]).toordinal(), last=True)


def _start_of_quarter(value: MValue) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    y, m, _ = _ymd(w)
    first_month = (m - 1) // 3 * 3 + 1
    return _at(w, _dt.date(y, first_month, 1).toordinal(), last=False)


def _end_of_quarter(value: MValue) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    y, m, _ = _ymd(w)
    last_month = (m - 1) // 3 * 3 + 3
    return _at(w, _dt.date(y, last_month, calendar.monthrange(y, last_month)[1]).toordinal(), last=True)


def _start_of_year(value: MValue) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    return V.Null() if w is None else _at(w, _dt.date(_ymd(w)[0], 1, 1).toordinal(), last=False)


def _end_of_year(value: MValue) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    return V.Null() if w is None else _at(w, _dt.date(_ymd(w)[0], 12, 31).toordinal(), last=True)


DATE_COMPONENT = "The Date value must contain the Date component."
INT32_RANGE = "The number is out of range of a 32 bit integer value."


def _count_number(count: MValue) -> V.Number:
    """The count of a Date.Add* function, checked first (measured for every first argument, null included): a count
    that is not a number raises the conversion error ("We cannot convert the value ... to type Number.", Detail = Value
    and Type)."""
    if not isinstance(count, V.Number):
        raise V.convert_error(count, V.TypeValue("number"))
    return count


def _whole_count(count: V.Number) -> int:
    """A count outside the 32 bit integers, a fraction and a non-finite number raise the 32 bit range error with the
    count as Detail (measured for AddDays, AddWeeks, AddMonths, AddQuarters and AddYears)."""
    x = count.value
    if not math.isfinite(x) or x != int(x) or not -2147483648 <= x <= 2147483647:
        raise MError("Expression.Error", INT32_RANGE, detail=count, fmt=INT32_RANGE)
    return int(x)


def _shift_days(w: _When, days: int) -> MValue:
    return _result(w.kind, w.wall + days * TPD, w.offset)


def _add_days(value: MValue, count: MValue) -> MValue:
    number = _count_number(count)
    if isinstance(value, V.Time):  # measured: the Date component check comes before the count's 32 bit check
        raise MError("Expression.Error", DATE_COMPONENT, detail=value, fmt=DATE_COMPONENT)
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    return _shift_days(w, _whole_count(number))


def _add_weeks(value: MValue, count: MValue) -> MValue:
    number = _count_number(count)
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    days = _whole_count(number) * 7
    if w.kind == "date" and not -2147483648 <= days <= 2147483647:
        raise _range("DateTime")  # measured: weeks * 7 beyond 32 bits on a date gives the DateTime message
    if w.kind == "datetime" and -2147483648 <= days <= 2147483647:
        wall = w.wall + days * TPD
        if not 0 <= wall <= V.MAX_DATETIME_TICKS:
            raise _range("Date")  # measured quirk: AddWeeks on a datetime out of range gives the Date message
    return _shift_days(w, days)


def _add_months(w: _When, months: int) -> MValue:
    y, m, d = _ymd(w)
    total = y * 12 + (m - 1) + months
    new_year, new_month = total // 12, total % 12 + 1
    if not 1 <= new_year <= 9999:
        raise _range(_kind_name(w.kind))
    new_day = min(d, calendar.monthrange(new_year, new_month)[1])
    tod = w.wall % TPD
    return _result(w.kind, V.date_ticks(_dt.date(new_year, new_month, new_day)) + tod, w.offset)


def _kind_name(kind: str) -> str:
    return {"date": "Date", "datetime": "DateTime", "datetimezone": "DateTimeZone", "time": "Time"}[kind]


def _add_month_count(value: MValue, count: MValue, factor: int) -> MValue:
    """AddMonths (factor 1), AddQuarters (3) and AddYears (12): the count is checked as in _add_count."""
    number = _count_number(count)
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    return _add_months(w, _whole_count(number) * factor)


# (function, culture) pairs measured beyond the four cultures of this module (Power BI answers c3_270): MonthName es-ES.
# DayOfWeekName es-ES and every other pair outside the four cultures keep the gap.
MEASURED_NAME_PAIRS = {("MonthName", "es-es")}


def _name_culture(culture: MValue, function: str = "MonthName") -> _Culture:
    """The culture of Date.MonthName / Date.DayOfWeekName: the four cultures of this module; beyond them only the
    measured (function, culture) pairs of MEASURED_NAME_PAIRS, read from date_format. Anything else is the gap."""
    if isinstance(culture, V.Null) or not isinstance(culture, V.Text):
        return _culture(culture)
    key = culture.value.lower() or "en-us"
    if key in _CULTURES:
        return _CULTURES[key]
    data = date_format.CULTURES.get(key)
    if data is None or data.months is None or data.days is None or (function, key) not in MEASURED_NAME_PAIRS:
        return _culture(culture)  # raises the culture gap (or the DataFormat.Error for a name that is no culture)
    return _Culture(data.name, tuple(data.months), tuple(data.abbr_months) if data.abbr_months else None,
                    tuple(data.days), tuple(data.abbr_days) if data.abbr_days else None, data.date_sep)


def _month_name(value: MValue, culture: MValue = V.Null()) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    text_culture = _name_culture(culture, "MonthName")
    if w.kind == "date" and w.wall == 0:  # measured: the first day of year 1 has no local time (positive zones)
        raise MError("DataFormat.Error", "We couldn't convert to DateTimeZone.")
    if text_culture.months is None:
        raise _unsupported("month name in this culture")
    return V.Text(text_culture.months[_day(w).month - 1])


def _day_of_week_name(value: MValue, culture: MValue = V.Null()) -> MValue:
    w = _when(value, DATE_ARG, text_is_date=True)
    if w is None:
        return V.Null()
    text_culture = _name_culture(culture, "DayOfWeekName")
    if w.kind == "date" and w.wall == 0:  # measured, as for MonthName
        raise MError("DataFormat.Error", "We couldn't convert to DateTimeZone.")
    if text_culture.days is None:
        raise _unsupported("day name in this culture")
    return V.Text(text_culture.days[_net_dow(_day(w))])


def _null_to_record_error(type_name: str) -> MError:
    """FIX6 item 1: X.ToRecord(null) is an error in Power BI (saved answers c4_128, c4_130, c4_132, c4_134, c4_143)."""
    return MError("Expression.Error", f"We cannot convert the value null to type {type_name}.")


def _date_to_record(value: MValue) -> MValue:
    if isinstance(value, V.Null):
        raise _null_to_record_error("Date")
    w = _when(value, ("date",), convert_from=("datetime", "datetimezone"), convert_to="date")
    if w is None:
        return V.Null()
    y, m, d = _ymd(w)
    return V.Record((("Year", _num(y)), ("Month", _num(m)), ("Day", _num(d))))


# ---- formatting ------------------------------------------------------------

def _text_option(value: MValue) -> Optional[str]:
    if isinstance(value, V.Null):
        return None
    if isinstance(value, V.Text):
        return value.value
    raise _unsupported("format that is not text")


def _format_options(value: MValue) -> tuple:
    """(format, culture) from a format argument: null, a text (the format) or a record [Format, Culture]."""
    if isinstance(value, V.Null):
        return None, V.Null()
    if isinstance(value, V.Text):
        return value.value, V.Null()
    if not isinstance(value, V.Record):
        raise _unsupported("format argument")
    for name in value.names():
        if name not in ("Format", "Culture"):
            raise _unsupported("format option")
    fmt = value.get("Format")
    culture = value.get("Culture")
    return _text_option(fmt if fmt is not None else V.Null()), culture if culture is not None else V.Null()


def _value_dict(w: _When) -> dict:
    """The value in the shape date_format reads (wall-clock fields, fraction ticks, offset of a DateTimeZone)."""
    day = _day(w)
    tod = w.wall % TPD
    return {"kind": _kind_name(w.kind), "y": day.year, "mo": day.month, "d": day.day, "h": tod // TPH,
            "mi": (tod % TPH) // TPM, "s": (tod % TPM) // TPS, "ticks": w.wall % TPS,
            "off": w.offset if w.kind == "datetimezone" else None}


def _format_culture(culture: MValue) -> str:
    """The culture name of a ToText call: null is en-US; a name the formatting rules do not know is a gap, and a
    name that is no culture at all is Power BI's DataFormat.Error."""
    if isinstance(culture, V.Null):
        return "en-US"
    if not isinstance(culture, V.Text):
        raise _unsupported("culture that is not text")
    name = culture.value or "en-US"
    if date_format.CULTURES.get(name.lower()) is None:
        from .stdlib import _unsupported_culture  # local import: stdlib registers this module

        raise _unsupported_culture(name)
    return name


def _text(w: _When, options: MValue, culture_arg: MValue, what: str) -> MValue:
    """ToText of a moment: the format and culture come from the record, the text or the third argument."""
    fmt, culture = _format_options(options)
    if not isinstance(culture_arg, V.Null):
        if isinstance(options, V.Record):  # a record and a positional culture together: not measured (FIX3c1)
            raise _unsupported(f"{what} options record with a culture argument")
        culture = culture_arg
    if isinstance(culture, V.Text) and culture.value.lower() == "en-ae" and fmt in EN_AE_FORMATS:
        culture = V.Text("en-US")  # FIX13 (corpus8 c8_052): en-AE names are the en-US names in these three formats
    name = _format_culture(culture)
    value = _value_dict(w)
    try:
        positional = isinstance(options, V.Text) and fmt is not None and value["kind"] in ("Date", "Time", "DateTime")
        if positional and "z" in date_format._tokens_present(fmt):
            # FIX29e: a positional zone token refuses (Power BI prints the guest machine's zone, not an error)
            raise date_format.Unsupported("time zone token in a positional format")
        if positional and value["kind"] in ("Date", "Time") \
                and (fmt == "" or date_format.positional_needs_datetime(fmt, value["kind"])):
            # FIX29a/e: a positional format has no component check (Power BI, measured); "" is the DateTime default
            return V.Text(date_format.positional_text(value, fmt, date_format.culture_of(name)))
        return V.Text(date_format.to_text(value, fmt, date_format.culture_of(name)))
    except date_format.FormatError as error:  # Power BI's measured error text
        if isinstance(options, V.Record) and "component" in str(error):  # FIX29b: Parameter.Error (measured)
            raise MError("Parameter.Error", str(error), fmt=str(error)) from None
        raise V.generic_error(str(error)) from None
    except date_format.Unsupported as gap:
        raise _unsupported(f"{what} format ({gap})") from None


def _date_to_text(value: MValue, options: MValue = V.Null(), culture: MValue = V.Null()) -> MValue:
    w = _when(value, ("date",), convert_from=("datetime", "datetimezone"), convert_to="date")
    if w is None:
        return V.Null()
    return _text(w, options, culture, "Date.ToText")


# ---- parsing --------------------------------------------------------------

_DURATION_CLOCK = re.compile(r"(-)?(?:(\d+)\.)?(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,7}))?)?")
_DURATION_ISO = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)(?:\.(\d{1,7}))?S)?)?")


def _make_day(year: int, month: int, day: int) -> _dt.date:
    try:
        return _dt.date(year, month, day)
    except ValueError:
        raise _Invalid()


_FORMAT_TOKEN = re.compile(r"yyyy|yy|MMMM|MMM|MM|M|dd|d|[-/. ,]")


# The only month-name and two-digit-year Format shapes measured against Power BI (c3_214, c3_297). Every other shape
# with MMM, MMMM or yy keeps the gap, and so does a two-digit year of 30 or more (the pivot is unmeasured here).
MEASURED_NAME_FORMATS = ("dd-MMM-yy", "dd-MMM-yyyy", "d MMM yyyy", "d-MMM-yy")  # d-MMM-yy and d MMM yyyy: FIX13
# FIX13 (corpus8 c8_052): the en-AE Date.ToText formats measured with the en-US names (Power BI answers).
EN_AE_FORMATS = ("dd-MMM-yyyy", "MMMM yyyy", "dddd")
MEASURED_NAME_CULTURE = "en-US"


def is_name_or_short_year_format(fmt: str) -> bool:
    """True for a Format that uses month names (MMM, MMMM) or a two-digit year (yy)."""
    return "MMM" in fmt or re.search(r"(?<!y)yy(?!y)", fmt) is not None


def _date_from_format(text: str, fmt: str, culture: _Culture) -> _dt.date:
    """Date.FromText with a custom Format: yyyy, yy, MM, M, MMM, MMMM (culture month names), dd, d and the separators
    - / . space comma. A yy year is read with the two-digit pivot (date_text._pivot). Any other letter is a gap."""
    if is_name_or_short_year_format(fmt) and fmt not in MEASURED_NAME_FORMATS:
        raise _Refuse()  # only the two measured shapes read month names or two-digit years
    parts = []
    seen = set()
    two_digit_year = False
    pos = 0
    while pos < len(fmt):
        token = _FORMAT_TOKEN.match(fmt, pos)
        if token is None:
            raise _Refuse()  # any other letter or symbol: not a form this module reads
        piece = token.group(0)
        pos = token.end()
        if piece in ("MMMM", "MMM"):
            names = culture.months if piece == "MMMM" else culture.abbr_months
            if names is None:
                raise _Refuse()  # this culture has no measured name list for the month
            field = "month"
            if field in seen:
                raise _Refuse()
            seen.add(field)
            alternatives = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
            parts.append(f"(?P<{field}>{alternatives})")
        elif piece in ("yyyy", "yy", "MM", "M", "dd", "d"):
            field = "year" if piece in ("yyyy", "yy") else "month" if piece in ("MM", "M") else "day"
            if field in seen:
                raise _Refuse()
            seen.add(field)
            body = {"yyyy": r"\d{4}", "yy": r"\d{2}", "MM": r"\d{2}", "M": r"\d{1,2}", "dd": r"\d{2}",
                    "d": r"\d{1,2}"}[piece]
            two_digit_year = two_digit_year or piece == "yy"
            parts.append(f"(?P<{field}>{body})")
        else:
            separator = culture.date_sep if piece == "/" else piece
            parts.append(re.escape(separator))
    if seen != {"year", "month", "day"}:
        raise _Refuse()
    match = re.fullmatch("".join(parts), text, re.IGNORECASE if "MMM" in fmt else 0)
    if match is None:
        raise _Invalid()
    year = int(match.group("year"))
    if two_digit_year and len(match.group("year")) == 2:
        if year >= 30:
            raise _Refuse()  # the two-digit pivot is measured only for 00 to 29 on the Format path
        year = date_text._pivot(year)
    month_text = match.group("month")
    if month_text.isdigit():
        month = int(month_text)
    else:
        names = culture.months if len(month_text) > 3 and culture.months else culture.abbr_months
        lowered = [name.lower() for name in names]
        month = lowered.index(month_text.lower()) + 1
    return _make_day(year, month, int(match.group("day")))


def _parse_failure(kind: str) -> MError:
    if kind == "Duration":
        message = "We couldn't parse the Duration literal."
        return MError("Expression.Error", message, fmt=message)
    message = f"We couldn't parse the input provided as a {kind} value."
    reason = "Expression.Error" if kind == "Time" else "DataFormat.Error"
    return MError(reason, message, fmt=message)


def _culture_only(culture: MValue) -> MValue:
    """A From function's culture argument, as the options record the FromText functions read."""
    return V.Null() if isinstance(culture, V.Null) else V.Record((("Culture", culture),))


def _text_arg(value: MValue) -> Optional[str]:
    """The text of a parse argument: None for null or an empty text (a null answer)."""
    if isinstance(value, V.Null):
        return None
    if not isinstance(value, V.Text):
        raise _unsupported("text argument that is not text")
    return value.value or None


def _parse_as(text: str, kind: str, culture: _Culture, fmt: str):
    """The value a text gives with a custom Format (Date only); _Invalid -> the parse error; _Refuse -> an explicit ERR."""
    if kind != "Date":
        raise _Refuse()
    return V.Date(_date_from_format(text, fmt, culture))


def _culture_name(name: MValue) -> Optional[str]:
    """The culture name of a parse option: None for null (en-US), else the text. A name that is no culture at all is
    Power BI's DataFormat.Error (the same check as the custom-format path, before any text is read)."""
    if isinstance(name, V.Null):
        return None
    if not isinstance(name, V.Text):
        raise _unsupported("culture that is not text")
    from .stdlib import _LANGUAGES, _unsupported_culture  # local import: stdlib registers this module
    if name.value and name.value.split("-")[0].lower() not in _LANGUAGES:
        raise _unsupported_culture(name.value)
    return name.value or None


def _measured_text_value(text: str, kind: str, culture: Optional[str]) -> MValue:
    """The value of a text under the measured Power BI rules (date_text.py); a gap or the parse error otherwise."""
    try:
        result = date_text.parse(text, culture, kind)
    except date_text.Unsupported as gap:
        raise _unsupported(f"{kind} text ({gap})") from None
    if result[0] == "E":
        raise _parse_failure(kind)
    if result[0] == "N":
        return V.Null()
    tag, payload = result[1]
    if tag == "date":
        return V.Date(payload)
    if tag == "time":
        return V.Time(payload)
    if tag == "datetime":
        return V.DateTime(payload)
    return V.make_datetimezone(payload[0], payload[1])


# FIX10 (measured 2026-12-09, corpus6 fr-FR_dateparse DATETIME-FT, first 20 texts): DateTime.FromText(t, "fr-FR")
# for exactly these texts. The 20th, "2026-03-05T14:07:09Z", is converted to the guest's zone (not modelled): refused.
_FR_DATETIME_MEASURED = frozenset([
    "05/03/2026 14:07", "05/03/2026 14:07:05", "05/03/2026 2:07 PM", "05/03/2026 2:07 pm", "05/03/2026 2:07PM",
    "05/03/2026 02:07:05 AM", "05/03/2026 14:07 PM", "05/03/2026 12:00 AM", "05/03/2026 12:00 PM",
    "05/03/2026 24:00", "05/03/2026 14:07:05.123", "05/03/2026 14.07", "05/03/2026 14h07", "2026-03-05 14:07:09",
    "2026-03-05T14:07:09", "2026-03-05T14:07:09+04:00", "2026-03-05 14:07:09.5", "2026-03-05T14:07", "2026-03-05T14",
])


def _parse_text_value(value: MValue, kind: str, options: MValue = V.Null()) -> MValue:
    text = _text_arg(value)
    if text is None:
        return V.Null()
    if date_text.has_non_ascii_digit(text) and not _arabic_option(options):
        raise _parse_failure(kind)  # FIX24: non-ASCII digits are a parse error (Power BI, measured 2026-12-09)
    if kind == "DateTime" and isinstance(options, V.Text) and options.value == "fr-FR" \
            and text in _FR_DATETIME_MEASURED:
        return _measured_text_value(text, kind, "fr-FR")
    if isinstance(options, V.Text) and kind not in ("Date", "Time"):
        raise _unsupported(f"{kind} text with a culture argument")  # FIX8: measured for Date and Time only
    fmt, culture_value = _record_format(options)
    if fmt is None:
        return _measured_text_value(text, kind, _culture_name(culture_value))
    if isinstance(options, V.Record) and kind in ("Date", "Time"):  # FIX29b: the component check, Parameter.Error
        try:
            date_format._check_components(fmt, kind)
        except date_format.FormatError as error:
            raise MError("Parameter.Error", str(error), fmt=str(error)) from None
    if kind == "Time" and _measured_name_culture(culture_value):
        plain = _plain_time(text, fmt)  # FIX29e-7: the plain time tokens (en-US AM/PM); anything else refuses below
        if plain is not None:
            return plain
    if is_name_or_short_year_format(fmt) and not _measured_name_culture(culture_value):
        raise _unsupported(f"{kind} text '{text}'")  # the measured shapes are read for en-US (or no culture) only
    culture = _culture(culture_value)
    try:
        return _parse_as(text, kind, culture, fmt)
    except _Invalid:
        raise _parse_failure(kind)
    except _Refuse:
        raise _unsupported(f"{kind} text '{text}'") from None


_PLAIN_TIME_TOKENS = {"H": r"(\d{1,2})", "HH": r"(\d{2})", "h": r"(\d{1,2})", "hh": r"(\d{2})",
                      "m": r"(\d{1,2})", "mm": r"(\d{2})", "s": r"(\d{1,2})", "ss": r"(\d{2})", "tt": r"(AM|PM)"}


def _plain_time(text: str, fmt: str) -> Optional[V.Time]:
    """FIX29e-7: Time.FromText of the plain time tokens H HH h hh m mm s ss tt with ':' / ' ' separators (en-US AM and
    PM, case-insensitive). None when the format has any other token or the text does not match the strict pattern:
    the caller refuses then. Hours of 'h' or 'hh' need a designator."""
    pattern, fields, i = [], [], 0
    while i < len(fmt):
        if fmt[i:i + 2] == "tt":
            pattern.append(_PLAIN_TIME_TOKENS["tt"]); fields.append(("t", None)); i += 2
            continue
        if fmt[i] in "Hhms":
            j = i
            while j < len(fmt) and fmt[j] == fmt[i]:
                j += 1
            token = fmt[i:j]
            if token not in _PLAIN_TIME_TOKENS:
                return None
            pattern.append(_PLAIN_TIME_TOKENS[token]); fields.append((fmt[i], token)); i = j
            continue
        if fmt[i] in ": ":
            pattern.append(re.escape(fmt[i])); i += 1
            continue
        return None
    match = re.fullmatch("".join(pattern), text, re.IGNORECASE)
    if match is None:
        return None
    hour = minute = second = 0
    hour12, pm = None, None
    for (letter, _token), group in zip(fields, match.groups()):
        if letter == "t":
            pm = group.upper() == "PM"
        elif letter == "H":
            hour = int(group)
        elif letter == "h":
            hour12 = int(group)
        elif letter == "m":
            minute = int(group)
        elif letter == "s":
            second = int(group)
    if hour12 is not None:
        if pm is None or not 1 <= hour12 <= 12:
            return None
        hour = hour12 % 12 + (12 if pm else 0)
    if hour > 23 or minute > 59 or second > 59:
        return None
    return V.Time((hour * 3600 + minute * 60 + second) * TPS)


def _arabic_option(options: MValue) -> bool:
    """True when the parse options name an ar-* culture (text or Culture field of a record)."""
    if isinstance(options, V.Text):
        return date_text.is_arabic_culture(options.value)
    if isinstance(options, V.Record):
        culture = options.get("Culture")
        return isinstance(culture, V.Text) and date_text.is_arabic_culture(culture.value)
    return False


def _measured_name_culture(culture_value: MValue) -> bool:
    """No Culture option, or the exact culture name en-US (a lower-case name is not measured on this path)."""
    if isinstance(culture_value, V.Null):
        return True
    return isinstance(culture_value, V.Text) and culture_value.value == MEASURED_NAME_CULTURE


def _record_format(options: MValue) -> tuple:
    if isinstance(options, V.Null):
        return None, V.Null()
    if isinstance(options, V.Text):  # FIX8: a text second argument is the culture name (c4_149, c4_310, c4_363)
        return None, options
    if not isinstance(options, V.Record):
        raise _unsupported("parse options that are not a record")
    for name in options.names():
        if name not in ("Format", "Culture"):
            raise _unsupported("parse option")
    fmt = options.get("Format")
    culture = options.get("Culture")
    return _text_option(fmt if fmt is not None else V.Null()), culture if culture is not None else V.Null()


def _date_from_text(value: MValue, options: MValue = V.Null()) -> MValue:
    return _parse_text_value(value, "Date", options)


def _duration_from_text(value: MValue, options: MValue = V.Null()) -> MValue:
    text = _text_arg(value)
    if text is None:
        return V.Null()
    if date_text.has_non_ascii_digit(text):
        raise _parse_failure("Duration")  # FIX24: non-ASCII digits are a parse error
    match = _DURATION_CLOCK.fullmatch(text)
    if match:
        days = int(match.group(2) or 0)
        hours, minutes = int(match.group(3)), int(match.group(4))
        seconds = int(match.group(5) or 0)
        if hours > 23 or minutes > 59 or seconds > 59:
            raise _unsupported("duration outside the clock ranges")
        fraction = int((match.group(6) or "").ljust(7, "0") or 0)
        ticks = days * TPD + hours * TPH + minutes * TPM + seconds * TPS + fraction
        return V.make_duration(-ticks if match.group(1) else ticks)
    match = _DURATION_ISO.fullmatch(text)
    if match:
        if not any(match.groups()) or text.endswith("T"):
            raise _unsupported("ISO 8601 duration with no value")
        days, hours, minutes = (int(match.group(i) or 0) for i in (1, 2, 3))
        seconds = int(match.group(4) or 0)
        fraction = int((match.group(5) or "").ljust(7, "0") or 0)
        return V.make_duration(days * TPD + hours * TPH + minutes * TPM + seconds * TPS + fraction)
    if re.fullmatch(r"-?[\d.:]+", text) or text.startswith("P"):
        raise _unsupported("duration text")
    raise _parse_failure("Duration")


def _date_time_from_text(value: MValue, options: MValue = V.Null()) -> MValue:
    return _parse_text_value(value, "DateTime", options)


def _datetimezone_from_text(value: MValue, options: MValue = V.Null()) -> MValue:
    return _parse_text_value(value, "DateTimeZone", options)


def _time_from_text(value: MValue, options: MValue = V.Null()) -> MValue:
    return _parse_text_value(value, "Time", options)


# ---- numbers as dates and times (OLE automation dates) ----------------------

_OA_MIN, _OA_MAX = -657435.0, 2958466.0
_OA_DAY0 = _dt.date(1899, 12, 30).toordinal()  # the ordinal of OLE automation day 0


def _oa_number(value: MValue) -> float:
    x = value.value
    if not math.isfinite(x):
        raise _unsupported("non-finite number as a date")
    return x


_OA_MAX_TICKS = (_dt.date(9999, 12, 31).toordinal() - 1) * TPD + TPD  # the end of 9999-12-31, exclusive


def _oa_ticks(x: float) -> int:
    """DateTime.FromOADate (.NET), exactly, as ticks from 0001-01-01 (reviewer's model, matched by Power BI's probes).

    millis = trunc(x * 86400000 + 0.5 for x >= 0, -0.5 otherwise); a negative millis moves by its own whole-day
    remainder (C# sign of the dividend): millis -= (millis % 86400000) * 2; then the OADate epoch 1899-12-30 is added.
    So the fraction rounds to whole milliseconds and the ties follow float noise (DateTime.From(-37.99999999999) is
    1899-11-22). A result outside 0001-01-01..9999-12-31 is refused as a gap (Power BI itself fails there).
    """
    millis = math.trunc(x * 86400000.0 + (0.5 if x >= 0 else -0.5))
    if millis < 0:
        remainder = abs(millis) % 86400000
        millis -= (-remainder if millis < 0 else remainder) * 2
    ticks = (_OA_DAY0 - 1) * TPD + millis * 10000
    if not 0 <= ticks < _OA_MAX_TICKS:
        raise _unsupported("date value outside 0001-01-01 to 9999-12-31")
    return ticks


def _date_from_number(x: float) -> MValue:
    if not _OA_MIN <= x < _OA_MAX:
        raise MError("DataFormat.Error", "We couldn't convert to Date.")
    return V.Date(V.ticks_to_date(_oa_ticks(x)))


def _datetime_from_number(x: float) -> MValue:
    if not _OA_MIN <= x < _OA_MAX:
        raise _unsupported("number outside the OLE automation date range")
    return V.make_datetime(_oa_ticks(x))


def _time_from_number(x: float) -> MValue:
    if not 0 <= x < 1:
        raise MError("DataFormat.Error", "We couldn't convert to Time.")
    # 0 <= x < 1: the fraction of the day in 100 ns ticks, rounded to the nearest tick (guess: the half-tick rule is
    # not measured)
    # measured (r1_102..r1_149, b1_x4): the tick is the double product rounded half to even, and a rounding that reaches
    # the next day wraps to 00:00:00 (0.99999999999999 is 00:00:00)
    return V.Time(round(x * TPD) % TPD)


# ---- the From functions -----------------------------------------------------

def _date_from(value: MValue, culture: MValue = V.Null()) -> MValue:
    if isinstance(value, V.Null):
        return V.Null()
    if isinstance(value, V.Date):
        return value
    if isinstance(value, (V.DateTime, V.DateTimeZone)):
        return V.Date(V.ticks_to_date(value.ticks))
    if isinstance(value, V.Number):
        return _date_from_number(_oa_number(value))
    if isinstance(value, V.Text):
        return _date_from_text(value, _culture_only(culture))
    raise _unsupported(f"{V.type_display(value)} value as a Date")


def _date_time_from(value: MValue, culture: MValue = V.Null()) -> MValue:
    if isinstance(value, V.Null):
        return V.Null()
    if isinstance(value, V.DateTime):
        return value
    if isinstance(value, V.Date):
        return V.DateTime(V.date_ticks(value.value))
    if isinstance(value, V.Number):
        return _datetime_from_number(_oa_number(value))
    if isinstance(value, V.Text):
        return _date_time_from_text(value, _culture_only(culture))
    raise _unsupported(f"{V.type_display(value)} value as a DateTime")


def _datetimezone_from(value: MValue, culture: MValue = V.Null()) -> MValue:
    if isinstance(value, V.Null):
        return V.Null()
    if isinstance(value, V.DateTimeZone):
        return value
    if isinstance(value, V.Text):
        return _datetimezone_from_text(value, _culture_only(culture))
    raise _unsupported(f"{V.type_display(value)} value as a DateTimeZone (the machine's zone)")


def _time_from(value: MValue, culture: MValue = V.Null()) -> MValue:
    if isinstance(value, V.Null):
        return V.Null()
    if isinstance(value, V.Time):
        return value
    if isinstance(value, V.Number):
        return _time_from_number(_oa_number(value))
    if isinstance(value, V.Text):
        return _time_from_text(value, _culture_only(culture))
    if isinstance(value, V.DateTime):  # FIX29d: the time part of the DateTime (Power BI, measured: 00:00:00)
        return _datetime_time(value)
    raise _unsupported(f"{V.type_display(value)} value as a Time")


def _duration_from(value: MValue, culture: MValue = V.Null()) -> MValue:
    if isinstance(value, V.Null):
        return V.Null()
    if isinstance(value, V.Duration):
        return value
    if isinstance(value, V.Number):
        if not math.isfinite(value.value):
            raise _unsupported("non-finite number as a duration")
        return V.Duration(int(round(value.value * TPD)))
    if isinstance(value, V.Text):
        return _duration_from_text(value)
    raise _unsupported(f"{V.type_display(value)} value as a Duration")


# ---- DateTime and Time ------------------------------------------------------

def _hour(value: MValue) -> MValue:
    w = _when(value, TIME_ARG)
    return V.Null() if w is None else _num((w.wall % TPD) // TPH)


def _minute(value: MValue) -> MValue:
    w = _when(value, TIME_ARG)
    return V.Null() if w is None else _num((w.wall % TPH) // TPM)


def _second(value: MValue) -> MValue:
    w = _when(value, TIME_ARG)
    return V.Null() if w is None else V.Number((w.wall % TPM) / TPS)


def _start_of_hour(value: MValue) -> MValue:
    w = _when(value, TIME_ARG)
    return V.Null() if w is None else _result(w.kind, w.wall - w.wall % TPH, w.offset)


def _end_of_hour(value: MValue) -> MValue:
    w = _when(value, TIME_ARG)
    return V.Null() if w is None else _result(w.kind, w.wall - w.wall % TPH + TPH - 1, w.offset)


def _time_to_record(value: MValue) -> MValue:
    if isinstance(value, V.Null):
        raise _null_to_record_error("Time")
    w = _when(value, ("time",))
    if w is None:
        return V.Null()
    return V.Record((("Hour", _num((w.wall % TPD) // TPH)), ("Minute", _num((w.wall % TPH) // TPM)),
                     ("Second", V.Number((w.wall % TPM) / TPS))))


def _time_to_text(value: MValue, options: MValue = V.Null(), culture: MValue = V.Null()) -> MValue:
    w = _when(value, ("time",))
    if w is None:
        return V.Null()
    return _text(w, options, culture, "Time.ToText")


def _datetime_parts(w: _When) -> tuple:
    day = _day(w)
    tod = w.wall % TPD
    return (day.year, day.month, day.day, tod // TPH, (tod % TPH) // TPM, V.Number((tod % TPM) / TPS))


def _datetime_to_record(value: MValue) -> MValue:
    if isinstance(value, V.Null):
        raise _null_to_record_error("DateTime")
    w = _when(value, ("datetime",), convert_from=("datetimezone",), convert_to="datetime")
    if w is None:
        return V.Null()
    y, mo, d, h, mi, s = _datetime_parts(w)
    return V.Record((("Year", _num(y)), ("Month", _num(mo)), ("Day", _num(d)), ("Hour", _num(h)),
                     ("Minute", _num(mi)), ("Second", s)))


def _datetime_to_text(value: MValue, options: MValue = V.Null(), culture: MValue = V.Null()) -> MValue:
    w = _when(value, ("datetime",), convert_from=("datetimezone",), convert_to="datetime")
    if w is None:
        return V.Null()
    return _text(w, options, culture, "DateTime.ToText")


def _datetime_date(value: MValue) -> MValue:
    w = _when(value, ("datetime", "datetimezone"))
    return V.Null() if w is None else V.Date(_day(w))


def _datetime_time(value: MValue) -> MValue:
    w = _when(value, ("datetime", "datetimezone"))
    return V.Null() if w is None else V.Time(w.wall % TPD)


def _add_zone(value: MValue, hours: MValue, minutes: MValue = V.Null()) -> MValue:
    w = _when(value, ("datetime",), convert_from=("datetimezone",), convert_to="datetime")
    if w is None:
        return V.Null()
    total = _whole(hours, "hours") * 60 + (0 if isinstance(minutes, V.Null) else _whole(minutes, "minutes"))
    return V.make_datetimezone(w.wall, total)


# ---- DateTimeZone -------------------------------------------------------------

def _dtz(value: MValue) -> Optional[_When]:
    return _when(value, ("datetimezone",))


def _zone_hours(value: MValue) -> MValue:
    w = _dtz(value)
    if w is None:
        return V.Null()
    sign = -1 if w.offset < 0 else 1
    return _num(sign * (abs(w.offset) // 60))


def _zone_minutes(value: MValue) -> MValue:
    w = _dtz(value)
    if w is None:
        return V.Null()
    sign = -1 if w.offset < 0 else 1
    return _num(sign * (abs(w.offset) % 60))


def _to_utc(value: MValue) -> MValue:
    w = _dtz(value)
    if w is None:
        return V.Null()
    return V.make_datetimezone(w.wall - w.offset * TPM, 0)


def _switch_zone(value: MValue, hours: MValue, minutes: MValue = V.Null()) -> MValue:
    w = _dtz(value)
    if w is None:
        return V.Null()
    new_offset = _whole(hours, "hours") * 60 + (0 if isinstance(minutes, V.Null) else _whole(minutes, "minutes"))
    utc = w.wall - w.offset * TPM
    return V.make_datetimezone(utc + new_offset * TPM, new_offset)


def _remove_zone(value: MValue) -> MValue:
    w = _dtz(value)
    if w is None:
        return V.Null()
    return V.make_datetime(w.wall)


def _datetimezone_to_record(value: MValue) -> MValue:
    if isinstance(value, V.Null):
        raise _null_to_record_error("DateTimeZone")
    w = _dtz(value)
    if w is None:
        return V.Null()
    y, mo, d, h, mi, s = _datetime_parts(w)
    return V.Record((("Year", _num(y)), ("Month", _num(mo)), ("Day", _num(d)), ("Hour", _num(h)),
                     ("Minute", _num(mi)), ("Second", s), ("ZoneHours", _zone_hours(value)),
                     ("ZoneMinutes", _zone_minutes(value))))


def _datetimezone_to_text(value: MValue, options: MValue = V.Null(), culture: MValue = V.Null()) -> MValue:
    w = _dtz(value)
    if w is None:
        return V.Null()
    return _text(w, options, culture, "DateTimeZone.ToText")


def _to_local(value: MValue) -> MValue:
    if isinstance(value, V.Null):
        return V.Null()
    raise _unsupported("conversion to the machine's local time zone")


# ---- Duration -----------------------------------------------------------------

def _dur(value: MValue) -> Optional[int]:
    if isinstance(value, V.Null):
        return None
    if not isinstance(value, V.Duration):
        raise _unsupported(f"{V.type_display(value)} value as a Duration")
    return value.ticks


def _signed(sign: int, magnitude) -> V.Number:
    return V.Number(float(sign * magnitude) + 0.0)


def _duration_days(value: MValue) -> MValue:
    t = _dur(value)
    if t is None:
        return V.Null()
    return _signed(-1 if t < 0 else 1, abs(t) // TPD)


def _duration_hours(value: MValue) -> MValue:
    t = _dur(value)
    if t is None:
        return V.Null()
    return _signed(-1 if t < 0 else 1, (abs(t) % TPD) // TPH)


def _duration_minutes(value: MValue) -> MValue:
    t = _dur(value)
    if t is None:
        return V.Null()
    return _signed(-1 if t < 0 else 1, (abs(t) % TPH) // TPM)


def _duration_seconds(value: MValue) -> MValue:
    t = _dur(value)
    if t is None:
        return V.Null()
    return _signed(-1 if t < 0 else 1, (abs(t) % TPM) / TPS)


def _total(divisor: int):
    def invoke(value: MValue) -> MValue:
        t = _dur(value)
        return V.Null() if t is None else V.Number(t * (1.0 / divisor))  # .NET: ticks * (1 / ticks per unit)

    return invoke


def _duration_to_record(value: MValue) -> MValue:
    if isinstance(value, V.Null):
        raise _null_to_record_error("Duration")
    if _dur(value) is None:
        return V.Null()
    return V.Record((("Days", _duration_days(value)), ("Hours", _duration_hours(value)),
                     ("Minutes", _duration_minutes(value)), ("Seconds", _duration_seconds(value))))


def _duration_to_text(value: MValue) -> MValue:
    from .canonical import duration_text

    t = _dur(value)
    return V.Null() if t is None else V.Text(duration_text(t))


# ---- registration -------------------------------------------------------------

DATE_GLOBALS: dict = {
    "Date.Year": _native((("date", False),), _date_component(_year)),
    "Date.Month": _native((("date", False),), _date_component(_month)),
    "Date.Day": _native((("date", False),), _date_component(_day_of_month)),
    "Date.DayOfYear": _native((("date", False),), _date_component(_day_of_year)),
    "Date.DaysInMonth": _native((("date", False),), _date_component(_days_in_month)),
    "Date.QuarterOfYear": _native((("date", False),), _date_component(_quarter)),
    "Date.IsLeapYear": _native((("date", False),), _is_leap),
    "Date.DayOfWeek": _native((("date", False), ("firstDayOfWeek", True)), _day_of_week),
    "Date.WeekOfMonth": _native((("date", False), ("firstDayOfWeek", True)), _week_of_month),
    "Date.WeekOfYear": _native((("date", False), ("firstDayOfWeek", True)), _week_of_year),
    "Date.StartOfWeek": _native((("date", False), ("firstDayOfWeek", True)), _start_of_week),
    "Date.EndOfWeek": _native((("date", False), ("firstDayOfWeek", True)), _end_of_week),
    "Date.StartOfDay": _native((("date", False),), _start_of_day),
    "Date.EndOfDay": _native((("date", False),), _end_of_day),
    "Date.StartOfMonth": _native((("date", False),), _start_of_month),
    "Date.EndOfMonth": _native((("date", False),), _end_of_month),
    "Date.StartOfQuarter": _native((("date", False),), _start_of_quarter),
    "Date.EndOfQuarter": _native((("date", False),), _end_of_quarter),
    "Date.StartOfYear": _native((("date", False),), _start_of_year),
    "Date.EndOfYear": _native((("date", False),), _end_of_year),
    "Date.AddDays": _native((("date", False), ("numberOfDays", False)), _add_days),
    "Date.AddWeeks": _native((("date", False), ("numberOfWeeks", False)), _add_weeks),
    "Date.AddMonths": _native((("date", False), ("numberOfMonths", False)),
                              lambda v, n: _add_month_count(v, n, 1)),
    "Date.AddQuarters": _native((("date", False), ("numberOfQuarters", False)),
                                lambda v, n: _add_month_count(v, n, 3)),
    "Date.AddYears": _native((("date", False), ("numberOfYears", False)),
                             lambda v, n: _add_month_count(v, n, 12)),
    "Date.MonthName": _native((("date", False), ("culture", True)), _month_name),
    "Date.DayOfWeekName": _native((("date", False), ("culture", True)), _day_of_week_name),
    "Date.ToRecord": _native((("date", False),), _date_to_record),
    "Date.ToText": _native((("date", False), ("format", True), ("culture", True)), _date_to_text),
    "Date.FromText": _native((("text", False), ("options", True)), _date_from_text),
    "Date.From": _native((("value", False), ("culture", True)), _date_from),
    "Date.Type": V.TypeValue("date"),
    "Day.Sunday": V.Number(0.0),
    "Day.Monday": V.Number(1.0),
    "Day.Tuesday": V.Number(2.0),
    "Day.Wednesday": V.Number(3.0),
    "Day.Thursday": V.Number(4.0),
    "Day.Friday": V.Number(5.0),
    "Day.Saturday": V.Number(6.0),
}

DATETIME_GLOBALS: dict = {
    "DateTime.Date": _native((("datetime", False),), _datetime_date),
    "DateTime.Time": _native((("datetime", False),), _datetime_time),
    "DateTime.ToRecord": _native((("datetime", False),), _datetime_to_record),
    "DateTime.ToText": _native((("datetime", False), ("format", True), ("culture", True)), _datetime_to_text),
    "DateTime.FromText": _native((("text", False), ("options", True)), _date_time_from_text),
    "DateTime.From": _native((("value", False), ("culture", True)), _date_time_from),
    "DateTime.AddZone": _native((("datetime", False), ("hours", False), ("minutes", True)), _add_zone),
    "DateTime.Type": V.TypeValue("datetime"),
}

DATETIMEZONE_GLOBALS: dict = {
    "DateTimeZone.ZoneHours": _native((("datetimezone", False),), _zone_hours),
    "DateTimeZone.ZoneMinutes": _native((("datetimezone", False),), _zone_minutes),
    "DateTimeZone.ToUtc": _native((("datetimezone", False),), _to_utc),
    "DateTimeZone.SwitchZone": _native((("datetimezone", False), ("hours", False), ("minutes", True)),
                                       _switch_zone),
    "DateTimeZone.RemoveZone": _native((("datetimezone", False),), _remove_zone),
    "DateTimeZone.ToRecord": _native((("datetimezone", False),), _datetimezone_to_record),
    "DateTimeZone.ToText": _native((("datetimezone", False), ("format", True), ("culture", True)),
                                   _datetimezone_to_text),
    "DateTimeZone.FromText": _native((("text", False), ("options", True)), _datetimezone_from_text),
    "DateTimeZone.From": _native((("value", False), ("culture", True)), _datetimezone_from),
    "DateTimeZone.ToLocal": _native((("datetimezone", False),), _to_local),
    "DateTimeZone.Type": V.TypeValue("datetimezone"),
}

TIME_GLOBALS: dict = {
    "Time.Hour": _native((("time", False),), _hour),
    "Time.Minute": _native((("time", False),), _minute),
    "Time.Second": _native((("time", False),), _second),
    "Time.StartOfHour": _native((("time", False),), _start_of_hour),
    "Time.EndOfHour": _native((("time", False),), _end_of_hour),
    "Time.ToRecord": _native((("time", False),), _time_to_record),
    "Time.ToText": _native((("time", False), ("format", True), ("culture", True)), _time_to_text),
    "Time.FromText": _native((("text", False), ("options", True)), _time_from_text),
    "Time.From": _native((("value", False), ("culture", True)), _time_from),
    "Time.Type": V.TypeValue("time"),
}

DURATION_GLOBALS: dict = {
    "Duration.Days": _native((("duration", False),), _duration_days),
    "Duration.Hours": _native((("duration", False),), _duration_hours),
    "Duration.Minutes": _native((("duration", False),), _duration_minutes),
    "Duration.Seconds": _native((("duration", False),), _duration_seconds),
    "Duration.TotalDays": _native((("duration", False),), _total(TPD)),
    "Duration.TotalHours": _native((("duration", False),), _total(TPH)),
    "Duration.TotalMinutes": _native((("duration", False),), _total(TPM)),
    "Duration.TotalSeconds": _native((("duration", False),), _total(TPS)),
    "Duration.ToRecord": _native((("duration", False),), _duration_to_record),
    "Duration.ToText": _native((("duration", False), ("format", True)),
                               V.refuse_given_optionals(_duration_to_text, 1, "Duration.ToText format argument")),
    "Duration.FromText": _native((("text", False),), lambda text: _duration_from_text(text, V.Null())),
    "Duration.From": _native((("value", False),), lambda value: _duration_from(value, V.Null())),
    "Duration.Type": V.TypeValue("duration"),
}

# The clock functions (LocalNow, IsIn*, FromFileTime, ...) live in clock_fns.py (CLK1); the names are re-exported here.
_CLOCK_NAMES = CLOCK_NAMES

DATE_TIME_GLOBALS: dict = {**DATE_GLOBALS, **DATETIME_GLOBALS, **DATETIMEZONE_GLOBALS, **TIME_GLOBALS,
                           **DURATION_GLOBALS, **CLOCK_GLOBALS}
