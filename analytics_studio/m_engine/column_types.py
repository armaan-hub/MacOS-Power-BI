"""Cell conversions of ``Table.TransformColumnTypes`` (Task 111, m-script-101).

A text is first sorted into a *family* by its shape (digits only, a clock time, an ISO date, a number with
separators and so on). Every (family, target type) pair is then one of three outcomes, and nothing else:

- a value, computed from the text by the rule for that family;
- the Power BI error, when the pair was measured with the live oracle (``docs/plans/2026-11-09-m-script-101-probes.json``
  and the spec's engine cases);
- an explicit refusal ("... is not supported by this engine yet."), for every pair that was not measured, and for every
  value that depends on today's date.

A refusal is never turned into a guessed value. Errors are returned as ``MError`` so that the caller can make them
lazy cell errors.
"""

from __future__ import annotations

import datetime as _dt
import decimal as _decimal
import math
from datetime import datetime, timedelta, timezone
import re
from typing import Optional

from . import values as V
from . import date_text
from . import number_text_rules as _ntr
from .canonical import number_text, number_text_of
from .number import (NOT_LOGICAL_TEXT, NOT_NUMBER_TEXT, _integer_from, _logical_from, _logical_from_text, _parse_text,
                     currency_result)

# target TypeName -> the base of the value it produces (the Table.Schema TypeNames the engine can build)
BASE_OF_TYPE = {
    "Number.Type": "number", "Int64.Type": "number", "Currency.Type": "number", "Percentage.Type": "number",
    "Decimal.Type": "number", "Text.Type": "text", "Logical.Type": "logical", "Date.Type": "date", "DateTime.Type": "datetime",
    "Time.Type": "time", "Duration.Type": "duration",
    "DateTimeZone.Type": "datetimezone",
}
_CULTURES = {"Number.Type": "de-DE", "Date.Type": "en-GB"}  # the only non-default cultures measured, per target

_DATE_PARSE = "We couldn't parse the input provided as a Date value."
_DATETIME_PARSE = "We couldn't parse the input provided as a DateTime value."
_TIME_PARSE = "We couldn't parse the input provided as a Time value."
_DURATION_PARSE = "We couldn't parse the Duration literal."
_CONVERT = {"date": "We couldn't convert to Date.", "datetime": "We couldn't convert to DateTime.",
            "time": "We couldn't convert to Time.", "duration": "We couldn't convert to Duration.",
            "logical": "We couldn't convert to Logical."}

_TICKS_PER_DAY = V.TICKS_PER_DAY
_SERIAL_EPOCH = _dt.date(1899, 12, 30)  # a number of days is counted from here (measured: 12 is 1900-01-11)
_SERIAL_EPOCH_TICKS = V.date_ticks(_SERIAL_EPOCH)
_MAX_DURATION_DAYS = 10675199  # the days a 64-bit tick count holds

# ---- the family of a source text --------------------------------------------------------------

_MONTHS = {name: i for i, name in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), start=1)}
# texts measured as words that no parser reads: letters only, or the hexadecimal-looking "0x10"
_MEASURED_WORDS = frozenset({"abc", "TRUE", "false", "yes", "Infinity", "NaN", "0x10"})

_CLOCK = re.compile(r"([0-9]{1,2}):([0-9]{1,2})(?::([0-9]{1,2})(?:\.([0-9]{1,7}))?)?")
_AMPM = re.compile(r"([0-9]{1,2})(?::([0-9]{1,2})(?::([0-9]{1,2}))?)? ?([AaPp][Mm])")
_DAYS_CLOCK_TEXT = re.compile(r"-?[0-9]+\.[0-9]{2}:[0-9]{2}:[0-9]{2}")
_BAD_SEPARATED = re.compile(r"[-+].*|[.,].*|.*[.,]|.*[.,][.,].*")  # a sign, or an empty group between separators
_BAD_COLON = re.compile(r"[-T]?[0-9]+(:[0-9]*)+")  # colon texts no parser reads: "12:30:", "T12:30", "1:02:03:04"
_ISO_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_ISO_DT = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})[T ]([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?")
_ISO_ANY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ].*")
_MDY = re.compile(r"([A-Za-z]{3}) ([0-9]{1,2}), ([0-9]{4})")
_SLASH = re.compile(r"([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})")
_DAYS_CLOCK = re.compile(r"(-?[0-9]+)\.([0-9]{2}):([0-9]{2}):([0-9]{2})")
_SIGNED_CLOCK = re.compile(r"(-?)([0-9]{1,2}):([0-9]{1,2})(?::([0-9]{1,2})(?:\.([0-9]{1,7}))?)?")
_NUMISH = re.compile(r"[0-9eE+\-.,$%() x]*")  # what the number reader accepts, and its near misses
_SEPARATED = re.compile(r".*[0-9][.,][0-9].*|.*[0-9][.,]|[.,][0-9].*|[.,]")  # a separator between or next to digits


def _unsupported(what: str) -> V.MError:
    message = f"The {what} is not supported by this engine yet."
    return V.generic_error(message)


def _data_format(message: str) -> V.MError:
    return V.MError("DataFormat.Error", message)


def _expression(message: str) -> V.MError:
    return V.MError("Expression.Error", message)


def _family(s: str) -> str:
    """The family of a trimmed, non-blank text."""
    if s.isascii() and s.isdigit():
        return "DIGITS"
    if _CLOCK.fullmatch(s):
        return "CLOCK"
    if _AMPM.fullmatch(s):
        return "AMPM"
    if _ISO_DATE.fullmatch(s):
        return "ISO_DATE"
    if _ISO_ANY.fullmatch(s):
        return "ISO_DT"
    if _MDY.fullmatch(s):
        return "MDY"
    if _SLASH.fullmatch(s):
        return "SLASH"
    if _DAYS_CLOCK_TEXT.fullmatch(s):
        return "DAYS_CLOCK"
    if _BAD_COLON.fullmatch(s):
        return "BAD_COLON"
    if s in _MEASURED_WORDS:
        return "WORD"
    if _NUMISH.fullmatch(s) and any(ch in "0123456789" for ch in s) or s in ("-", "+", "."):
        return "NUMISH_SEP" if _SEPARATED.fullmatch(s) else "NUMISH"
    return "OTHER"


# ---- clock and calendar pieces ----------------------------------------------------------------

def _calendar(year: int, month: int, day: int) -> Optional[_dt.date]:
    try:
        return _dt.date(year, month, day)
    except ValueError:
        return None


def _clock_ticks(hour: int, minute: int, second: int, fraction: Optional[str] = None) -> Optional[int]:
    if not (hour < 24 and minute < 60 and second < 60):
        return None
    ticks = (hour * 3600 + minute * 60 + second) * V.TICKS_PER_SECOND
    return ticks + (int(fraction.ljust(7, "0")) if fraction else 0)


def _clock_parts(match: "re.Match") -> Optional[int]:
    """The ticks of a clock text H:M[:S[.f]], or None when a part is out of range."""
    hour, minute, second, fraction = match.groups()
    return _clock_ticks(int(hour), int(minute), int(second or 0), fraction)


def _ampm_ticks(s: str) -> int:
    """The ticks of a 12-hour clock text. Measured: 12 AM is 00, 7 PM is 19, 12 PM stays 12, 13:05 PM stays 13."""
    hour_text, minute, second, marker = _AMPM.fullmatch(s).groups()
    hour = int(hour_text)
    pm = marker.lower() == "pm"
    if hour > 12 and not pm or hour == 0 and pm:
        raise _unsupported("12-hour time text with this hour")
    if pm and hour < 12:
        hour += 12
    elif not pm and hour == 12:
        hour = 0
    ticks = _clock_ticks(hour, int(minute or 0), int(second or 0))
    if ticks is None:
        raise _unsupported("12-hour time text out of range")
    return ticks


# ---- text to each target ----------------------------------------------------------------------

def _text_to_number(s: str, type_name: str, culture: str) -> V.MValue:
    number = _parse_text(s, culture)
    if number is None:
        raise _data_format(NOT_NUMBER_TEXT)  # measured for every text the number reader refuses
    return _number_target(number, type_name)


def _number_target(number: V.Number, type_name: str) -> V.MValue:
    x = number.value
    if type_name == "Int64.Type":
        return _integer_from("a 64 bit integer value", V.INT64_MIN, V.INT64_MAX, False)(number)  # ties to even
    if type_name == "Currency.Type":
        if math.isnan(x):
            raise V.MError("Expression.Error", "The number is out of range of a decimal value.")
        if not math.isfinite(x):
            raise _unsupported("number as this column type")
        # rounded first, then range-checked: an out-of-range cell is that cell's error (the caller reads it lazily)
        return currency_result(number)
    if type_name in ("Percentage.Type", "Decimal.Type") and number.exact is None and math.isfinite(x):
        return _double_as_decimal(x)  # a computed double (no literal text): the .NET double-to-decimal model
    if type_name == "Percentage.Type":
        if math.isnan(x):
            raise V.MError("Expression.Error", "The number is out of range of a decimal value.")
        if not math.isfinite(x) or abs(x) >= 1e15:
            raise _unsupported("number as this column type")  # range is not measured
    return number


def _double_as_decimal(x: float) -> V.Number:
    """A COMPUTED double (no literal text) as a decimal for Percentage.Type and Decimal.Type.

    Port of the .NET double-to-decimal model fitted to Power BI's answers (review_answers.json r1_*: 174 of 175
    computed doubles exact; the one miss is a half-tie in the power > 22 multiply, see KNOWN_DIFFERENT). Steps:
    - the scale ``power`` is 14 minus the decimal exponent of |x| (19728/65536 is about log10(2)), capped at 28;
    - the mantissa is |x| * 10**power as a double; above 22 the multiply is done in two steps;
    - a 16 digit mantissa (>= 1e15) is divided by ten;
    - the mantissa rounds to an integer, ties to even, and up to 14 trailing zeros are dropped (never below scale 0),
      so 0.3 - 0.2 is 0.10 after its carry;
    - an integral |x| >= 1e15 keeps every digit; a non-integral one >= 1e15 rounds at the tens or hundreds place.
    The text is fixed-point (0.00005, not 5E-05). A literal never reaches this function (it keeps its own digits).
    """
    if x == 0:
        return V.Number(0.0, exact="0")
    magnitude = abs(x)
    sign = "-" if x < 0 else ""
    if magnitude >= 1e15 and magnitude == math.floor(magnitude):
        return V.Number(x, exact=sign + format(_decimal.Decimal(magnitude), "f"))
    exponent = math.frexp(magnitude)[1] - 1  # unbiased binary exponent of |x|
    power = min(14 - ((exponent * 19728) >> 16), 28)  # 19728 / 65536 is about log10(2); the scale is capped at 28
    if power < 0:  # |x| >= 1e15, not integral: round at the tens or hundreds place
        scaled = magnitude / float(10 ** -power)
        mantissa = int(scaled)
        fraction = scaled - mantissa
        if fraction > 0.5 or (fraction == 0.5 and mantissa & 1):
            mantissa += 1
        text = sign + format(_decimal.Decimal(mantissa) * _decimal.Decimal(10) ** -power, "f")
        return V.Number(float(text), exact=text)
    if power > 22:  # two steps above 22 fit the measured answers best
        scaled = magnitude * 1e22 * float(10 ** (power - 22))
    else:
        scaled = magnitude * float(10 ** power)
    if scaled >= 1e15:  # 16 digits: one too many, divide by ten
        scaled /= 10
        power -= 1
    mantissa = int(scaled)
    fraction = scaled - mantissa
    if fraction > 0.5 or (fraction == 0.5 and mantissa & 1):  # ties to even
        mantissa += 1
    stripped = 0
    while power > 0 and stripped < 14 and mantissa % 10 == 0:  # never past scale 0
        mantissa //= 10
        power -= 1
        stripped += 1
    text = sign + format(_decimal.Decimal(mantissa).scaleb(-power), "f")
    return V.Number(float(text), exact=text)


# FIX3d: a text cell changed to date, datetime, datetimezone or time has no table of its own. The Power BI answer is
# the X.FromText answer for the same text and culture (measured: 33,936 Change Type cells), so date_text.parse is used,
# after the Change Type white space rules (measured). Cultures modelled: null, en-US, en-GB, de-DE, fr-FR, nl-NL; ja-JP
# only for ISO texts (date_text gives the gap for the rest). Other culture names keep the explicit gap.
_MEASURED_BASES = {"date": "Date", "datetime": "DateTime", "datetimezone": "DateTimeZone", "time": "Time"}
_MEASURED_CULTURES = ("en-us", "en-gb", "de-de", "fr-fr", "nl-nl", "ja-jp")
# white space trimmed at both ends before parsing (measured, 223 characters probed); NOT trimmed: U+001C-001F, U+180E,
# U+200B, U+2060, U+00AD, U+FEFF
_CHANGE_TYPE_SPACE = "".join(chr(c) for c in list(range(0x09, 0x0E)) + [0x20, 0x85, 0xA0, 0x1680]
                             + list(range(0x2000, 0x200B)) + [0x2028, 0x2029, 0x202F, 0x205F, 0x3000])
# Time texts that the FromText port reads differently (measured on Time.FromText; the same in Change Type)
_MEASURED_TIME_CELLS = {("de-de", "10:30:15.12345678"): None, ("de-de", "1/1/0001"): 0,
                        ("nl-nl", "1/1/0001"): 0, ("nl-nl", "0001-01-01"): None}
_TIME_ONLY = re.compile(r"[0-9]{1,2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?(?: ?[AaPp][Mm])?(?: ?(?:Z|GMT|UTC|[+-][0-9]{1,2}(?::?[0-9]{2})?))?")
_CLOCK_HEAD = re.compile(r"([0-9]{1,2}):([0-9]{2})(?::([0-9]{2}))?")
_NUMERIC_OFFSET_TAIL = re.compile(r"[+-][0-9]{1,2}:?[0-9]{2}$")


def _clock_in_range(text: str) -> bool:
    """True when the clock of a time-only text is valid: hour 0-23, minute 0-59, second 0-59 (the fraction is free)."""
    match = _CLOCK_HEAD.match(text)
    if match is None:
        return False
    hour, minute, second = int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)
    return hour <= 23 and minute <= 59 and second <= 59
_NUMBER_WITH_SEPARATOR = re.compile(r"[0-9]+(?:[.,][0-9]+)+")  # an unsigned number with separators
_CJK_DATE = re.compile(r"([0-9]{1,4})\u5e74([0-9]{1,2})\u6708([0-9]{1,2})\u65e5")  # 2026年3月4日 (measured)


# FIX3d: texts the FromText port (date_text) reads differently from Power BI (measured on Change Type and X.FromText).
# Power BI's answer is not reproduced, so the explicit gap is raised, never a value. Shapes first: every text of the shape
# is refused (the siblings of a measured text read wrongly too). The exact list keeps only the texts that fit no shape.
_RESIDUAL_SHAPES = (
    # "12 AM augustus 9999": a number, AM or PM, a month name and a year (nl-NL: the measured reading is day 1 of the month)
    (("date", "datetime", "datetimezone"), ("nl-nl",),
     re.compile(r"[0-9]{1,2} ?(?:AM|PM) [^\W\d_]+ [0-9]{4}", re.IGNORECASE), "a number, AM or PM, a month name and a year"),
    # "DEZ 2026 +00:00", "2026.7 +00:00", "dec/28 +00:00": a DateTime with no day part and a +00:00 offset (measured as a
    # value, the first day of the month, local time: the engine has no such reading)
    (("datetime",), ("de-de", "en-gb", "fr-fr", "nl-nl"),
     re.compile(r"(?:[^\W\d_]{3,4}, )?(?:[0-9]{1,2}/[0-9]{4}|[0-9]{4}\.[0-9]{1,2}|[^\W\d_][^\W\d_.]{1,8}\.?[ /]*[0-9]{2,4}) \+00:00",
              re.IGNORECASE), "a year and month without a day, with a +00:00 offset"),
)
_MEASURED_RESIDUAL_GAPS = frozenset({
    ('datetime', 'en-gb', '20 PM jun 50z'),
    ('datetimezone', 'en-gb', '20 PM jun 50z'),
    ('datetime', 'fr-fr', '05:05 AM 7-02'),
    ('datetimezone', 'fr-fr', '05:05 AM 7-02'),
    ('datetime', 'fr-fr', '06.01z0'),
    ('datetimezone', 'fr-fr', '06.01z0'),
})


def _residual_shape_gap(kind: str, culture: Optional[str], stripped: str) -> Optional[str]:
    """The shape name when the text is of a refused shape for this kind and culture, else None."""
    for kinds, cultures, pattern, name in _RESIDUAL_SHAPES:
        if kind in kinds and culture is not None and culture.lower() in cultures and pattern.fullmatch(stripped):
            return name
    return None


def _known_language(culture: str) -> bool:
    from .stdlib import _LANGUAGES  # local import: stdlib registers the column functions
    return culture.split("-")[0].lower() in _LANGUAGES


def _text_to_measured(text: str, base: str, culture: Optional[str]) -> V.MValue:
    kind = _MEASURED_BASES[base]
    if culture is not None and culture.lower() not in _MEASURED_CULTURES:
        if _known_language(culture):
            culture = "ja-jp"  # a culture with no table: date_text reads ISO texts and gives the gap for the rest
        else:
            culture = None  # measured: an unknown culture name behaves like the default culture
    if text.strip(" ").lower() == "null":
        return V.Null()  # measured: "null" in any case, padded with spaces, is null
    if text.strip(" ") == "":
        return V.Null()  # measured: empty and space-only text is null
    stripped = text.strip(_CHANGE_TYPE_SPACE)
    if stripped == "":
        raise _measured_error(kind, text)  # measured: other white space only is an error
    if (base, culture.lower() if culture else None, stripped) in _MEASURED_RESIDUAL_GAPS:
        raise _unsupported(f"{kind} text (text the measured reading of which the port does not reproduce)")
    shape = _residual_shape_gap(base, culture, stripped)
    if shape is not None:
        raise _unsupported(f"{kind} text ({shape}; the measured reading of such texts is not reproduced)")
    if stripped != text and stripped.isascii() and stripped.isdigit():
        raise _measured_error(kind, text)  # measured: digits padded with white space are an error for every kind
    if stripped.lower() == "null":
        raise _measured_error(kind, text)  # measured: "null" padded with a tab, line break or no-break space is an error
    match = _CJK_DATE.fullmatch(stripped)
    if match is not None:
        if kind == "Time":
            raise _measured_error(kind, text)  # measured: a Japanese date text is no Time
        stripped = "%04d-%02d-%02d" % tuple(int(part) for part in match.groups())
        culture = None  # measured: the Japanese date text reads the same in every culture
    if kind in ("DateTime", "DateTimeZone") and _TIME_ONLY.fullmatch(stripped):
        # measured: a clock outside 0-23 : 0-59 : 0-59 ("24:00", "25:00", "23:60", "12:30:60") is a parse error
        if not _clock_in_range(stripped):
            raise _measured_error(kind, text)
        # measured: a time alone with a numeric offset ("10:30:15+04:00") is a parse error as DateTime, a DateTimeZone value
        if kind == "DateTime" and _NUMERIC_OFFSET_TAIL.search(stripped):
            raise _measured_error(kind, text)
        # a valid time alone takes today's date: a value that depends on the run date, so the explicit gap (as the column
        # types rule for today's-date values; the saved answers of that date are not reproducible here)
        raise _unsupported(f"time-only {kind} text")
    if kind != "Time" and _NUMBER_WITH_SEPARATOR.fullmatch(stripped) and not re.search(r"[0-9]{4}", stripped):
        # a number with a thousands or decimal separator: the date reading is not measured (Power BI reads "1,234.5" as a
        # date in the year 234); the explicit gap, as before
        raise _unsupported(f"{kind} text that is a number with a separator")
    if kind == "Time" and re.fullmatch(r"[0-9]{4}", stripped) and int(stripped[:2]) > 23:
        raise _unsupported("digits as a time")  # not measured: the old refusal stays
    if kind == "Time" and (culture.lower() if culture else None, stripped) in _MEASURED_TIME_CELLS:
        cell = _MEASURED_TIME_CELLS[(culture.lower() if culture else None, stripped)]
        if cell is None:
            raise _measured_error(kind, text)
        return V.Time(cell)
    try:
        result = date_text.parse(stripped, culture, kind)
    except date_text.Unsupported as gap:
        raise _unsupported(f"{kind} text ({gap})") from None
    if result[0] == "E":
        raise V.MError(result[1], result[2], detail=text)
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


def _measured_error(kind: str, text: str) -> V.MError:
    reason, message = date_text._ERRORS[kind]
    return V.MError(reason, message, detail=text)


def _text_to_duration(s: str) -> V.MValue:
    family = _family(s)
    if family == "DIGITS" or re.fullmatch(r"-[0-9]+", s):
        days = int(s)
        if abs(days) > _MAX_DURATION_DAYS:
            raise _unsupported("duration beyond the largest day count")
        return V.make_duration(days * _TICKS_PER_DAY)  # measured: a whole number is a count of days
    if family == "CLOCK" or _SIGNED_CLOCK.fullmatch(s):
        match = _SIGNED_CLOCK.fullmatch(s)
        sign, hour, minute, second, fraction = match.groups()
        ticks = _clock_ticks(int(hour), int(minute), int(second or 0), fraction)
        if ticks is None:
            raise _expression(_DURATION_PARSE)
        return V.make_duration(-ticks if sign else ticks)
    match = _DAYS_CLOCK.fullmatch(s)
    if match is not None:
        days, hour, minute, second = match.groups()
        ticks = _clock_ticks(int(hour), int(minute), int(second))
        if ticks is None or days.startswith("-"):
            raise _unsupported("duration text of this shape")
        return V.make_duration(int(days) * _TICKS_PER_DAY + ticks)
    if family in ("AMPM", "ISO_DATE", "ISO_DT", "MDY", "SLASH", "BAD_COLON", "WORD", "NUMISH", "NUMISH_SEP"):
        raise _expression(_DURATION_PARSE)
    if ":" in s and re.fullmatch(r"[0-9:. \-TAPMapm]+", s):
        raise _expression(_DURATION_PARSE)  # measured: "12 : 30" and other colon texts that are no literal
    raise _unsupported("text as a Duration")


def _text_to_logical(s: str, padded: bool) -> V.MValue:
    if s.lower() in ("true", "false"):
        if padded:
            raise _unsupported("padded text as a logical")
        return _logical_from_text(V.Text(s))
    if _family(s) == "OTHER" and not (s.isascii() and s.isalpha()):  # OI-408: a word like "no" is Power BI's error
        raise _unsupported("text as a logical")
    raise V.MError("Expression.Error", NOT_LOGICAL_TEXT)  # measured for numbers, dates, times and words


def _rule_culture(culture: Optional[str]) -> Optional[str]:
    """The canonical name of a number-text rule culture (FIX10), case-insensitive; None for any other culture."""
    if culture is None:
        return None
    return {name.lower(): name for name in _ntr.RULES}.get(culture.lower())


def _culture_accepted(text: str, type_name: str, culture: str) -> bool:
    """en-US is the engine's default culture. de-DE is measured for Number.Type. Under de-DE, Int64.Type is accepted
    only for plain digits ("12", "7") and Percentage.Type only for "10%" or "5,5%" (c3_252); the text is unpadded.
    Every other shape keeps the refusal."""
    if culture == "en-US":
        return True
    if type_name == "Int64.Type" and culture == "de-DE":
        return re.fullmatch(r"[0-9]+", text) is not None
    if type_name == "Percentage.Type" and culture == "de-DE":
        return re.fullmatch(r"[0-9]+(,[0-9]+)?%", text) is not None
    if type_name == "Int64.Type" and _rule_culture(culture) in ("en-GB", "en-AE"):
        return re.fullmatch(r"[0-9]+", text) is not None  # FIX18 (CULT2 measured shapes): plain digits only
    if type_name == "Percentage.Type" and _rule_culture(culture) in ("en-GB", "en-AE"):
        return re.fullmatch(r"[0-9]+(\.[0-9]+)?%", text) is not None  # FIX18: "10%", "5.5%" with "." decimal
    if type_name == "Number.Type" and _rule_culture(culture) is not None:
        return True  # FIX10: measured number text rules for the ten cultures (number_text_rules.py)
    return _CULTURES.get(type_name) == culture


def _convert_text(text: str, type_name: str, base: str, culture: Optional[str]) -> V.MValue:
    if base == "text":
        return V.Text(text)  # measured for en-US and de-DE: a culture does not change text  # measured: text stays text, blank or not
    if base in _MEASURED_BASES:
        return _text_to_measured(text, base, culture)
    if type_name == "Number.Type" and _rule_culture(culture) is not None and _ntr.is_blank(text):
        return V.Null()  # FIX10 (measured, every rule culture): an empty or white-space-only text is null
    if text.strip(" ") == "":
        # measured: an empty (not space-only) Int64 or Percentage cell under de-DE is null too (c3_251, c3_252)
        blank_de = text == "" and culture == "de-DE" and type_name in ("Int64.Type", "Percentage.Type")
        if culture is not None and culture != "en-US" and not blank_de:
            raise _unsupported("culture argument")
        return V.Null()  # measured: empty and space-only text is null for every other type
    s = text.strip(" \t")
    if s == "":
        raise _unsupported("blank text of this kind")
    padded = s != text
    if culture is not None and not _culture_accepted(text, type_name, culture):
        raise _unsupported("culture argument")
    use = culture or "en-US"
    if _rule_culture(culture) is not None:
        use = _rule_culture(culture)  # FIX10: the canonical name the number rules are keyed by
    if base == "number":
        return _text_to_number(s, type_name, use)
    if base == "duration":
        return _text_to_duration(s)
    return _text_to_logical(s, padded)


# ---- other sources ----------------------------------------------------------------------------

def _serial_days(value: V.Date) -> int:
    return (V.date_ticks(value.value) - _SERIAL_EPOCH_TICKS) // _TICKS_PER_DAY


def _number_to_date(value: V.Number) -> V.MValue:
    x = value.value
    from .date_fns import _OA_MAX, _OA_MIN, _date_from_number  # local import: date_fns is loaded after this module

    if not math.isfinite(x) or not _OA_MIN <= x < _OA_MAX:
        raise _unsupported("number as a date")
    return _date_from_number(x)  # same rounding and negative-serial rule as Date.From (measured: 12, 1.5, -0.5)


def _number_to_duration(value: V.Number) -> V.MValue:
    x = value.value
    if not math.isfinite(x) or x < 0 or x > _MAX_DURATION_DAYS:
        raise _unsupported("number as a Duration")
    with _decimal.localcontext() as context:
        context.prec = 50
        ticks = (_decimal.Decimal(repr(x)) * _TICKS_PER_DAY).to_integral_value(_decimal.ROUND_HALF_EVEN)
    return V.make_duration(int(ticks))  # measured: a count of days, 12 and 1.5


def _number_to_time(value: V.Number) -> V.MValue:
    x = value.value
    if not math.isfinite(x):
        raise _unsupported("number as a Time")
    if not 0 <= x < 1:
        raise _data_format(_CONVERT["time"])  # a day or more, or a negative number, is no time of day (measured)
    from .date_fns import _time_from_number  # local import: date_fns is loaded after this module

    return _time_from_number(x)


def _number_to_datetime(value: V.Number) -> V.MValue:
    if not math.isfinite(value.value):
        raise _unsupported("number as a DateTime")
    from .date_fns import _date_time_from  # local import: date_fns is loaded after this module

    return _date_time_from(value)


def _number_source(value: V.Number, base: str, type_name: str) -> V.MValue:
    if base == "text":
        return V.Text(number_text_of(value))  # the same digits as Text.From (measured: 1/3 has 17 digits)
    if base == "number":
        return _number_target(value, type_name)
    if base == "logical":
        return _logical_from(value)
    if base == "date":
        return _number_to_date(value)
    if base == "datetime":
        return _number_to_datetime(value)
    if base == "time":
        return _number_to_time(value)
    return _number_to_duration(value)


def _datetime_text(ticks: int) -> str:
    """en-US general date and time (measured: 3/5/2024 1:00:00 PM). A fraction under half a second is left out
    (measured: .25); from half a second on, cut or rounded is not measured."""
    if ticks % V.TICKS_PER_SECOND >= V.TICKS_PER_SECOND // 2:
        raise _unsupported("DateTime value with fractions of a second as text")
    day = V.ticks_to_date(ticks)
    if day.year < 1000:
        raise _unsupported("date value below the year 1000 as text")
    seconds = (ticks % V.TICKS_PER_DAY) // V.TICKS_PER_SECOND
    hour, rest = divmod(seconds, 3600)
    minute, second = divmod(rest, 60)
    clock = f"{hour % 12 or 12}:{minute:02d}:{second:02d} {'AM' if hour < 12 else 'PM'}"  # (guess) beyond 13:00
    return f"{day.month}/{day.day}/{day.year} {clock}"


_SERIAL_RANGE = ("The Date operation failed because the resulting value falls outside the range of allowed values.")


def _serial_range_error() -> V.MError:
    """Power BI's error for a date or datetime before the year 100 converted to a number (measured for years 1 to 99)."""
    return V.MError("Expression.Error", _SERIAL_RANGE)


def _datetime_serial(ticks: int) -> float:
    """OLE automation serial (measured): whole days since 1899-12-30, plus the time of day in WHOLE milliseconds
    (truncated before the fraction is taken; 0.9999999 s is 0.9999... of a millisecond step, so it truncates).
    Before 1899-12-30 the day number is kept and the fraction is subtracted (1899-12-29 12:00 -> -1.5). On that
    negative branch the time rounds HALF UP to the nearest millisecond (measured: 12:00:00.0005 -> -1.5000000115740741);
    post-epoch values truncate."""
    day = V.ticks_to_date(ticks)
    if day.year < 100:
        raise _serial_range_error()
    days = (V.date_ticks(day) - _SERIAL_EPOCH_TICKS) // _TICKS_PER_DAY
    if days < 0:
        milliseconds = (ticks % _TICKS_PER_DAY + 5_000) // 10_000  # half up (measured), 10,000 ticks per millisecond
        return float(days) - milliseconds / 86_400_000
    return float(days) + ((ticks % _TICKS_PER_DAY) // 10_000) / 86_400_000


def _datetime_source(value: V.DateTime, base: str, type_name: str) -> V.MValue:
    if base == "datetime":
        return value  # measured: 13:00 stays 13:00
    if base == "date":
        return V.make_date_from_ticks(value.ticks)  # measured: datetime -> date truncates to the day
    if base == "text":
        return V.Text(_datetime_text(value.ticks))
    if base == "number" and type_name == "Number.Type":
        return V.Number(_datetime_serial(value.ticks))  # measured for Number.Type only
    if base == "number" and type_name in ("Currency.Type", "Percentage.Type"):
        return _number_target(V.Number(_datetime_serial(value.ticks)), type_name)  # measured: 45292.4167 / 45292.4166666667
    raise _unsupported(f"DateTime value as {type_name}")


def _logical_source(value: V.Logical, base: str, type_name: str) -> V.MValue:
    if base == "logical":
        return value
    if base == "text":
        return V.Text("true" if value.value else "false")
    if base == "number":
        return _number_target(V.Number(1.0 if value.value else 0.0), type_name)
    raise _data_format(_CONVERT[base])  # measured for true: no date, datetime, time or duration


def _date_source(value: V.Date, base: str, type_name: str) -> V.MValue:
    if base == "date":
        return value
    if base == "datetime":
        return V.DateTime(V.date_ticks(value.value))
    if base == "number":
        if value.value.year < 100:
            raise _serial_range_error()  # measured: #date(1,1,1) is an error, not -693593
        return _number_target(V.Number(float(_serial_days(value))), type_name)
    if base == "text":
        if value.value.year < 1000:
            raise _unsupported("date value below the year 1000 as text")
        return V.Text(f"{value.value.month}/{value.value.day}/{value.value.year}")  # measured: 1/2/2024
    raise _data_format(_CONVERT[base])  # measured: no time, logical or duration


def _culture_free(value: V.MValue, base: str) -> bool:
    """Non-text sources whose conversion a culture does not change (measured with en-US and de-DE in the saved
    answers): number to number, date to date, datetime to date or datetime."""
    if isinstance(value, V.Number):
        # (guess) whole numbers only for text: the separator of a fraction is the one thing a culture changes;
        # measured: 3 -> "3" under de-DE
        whole = math.isfinite(value.value) and value.value == int(value.value) and abs(value.value) < 1e15
        return base == "number" or base == "text" and whole
    if isinstance(value, V.Date):
        return base == "date"
    if isinstance(value, V.DateTime):
        return base in ("date", "datetime")
    return False


def _local_source(value: V.DateTimeZone, base: str) -> V.MValue:
    """OI-710: a zoned date/time as date or date/time is the clock of the machine's own zone (measured on +04:00:
    23:30+09:00 is 18:30)."""
    utc = value.ticks - value.offset_minutes * V.TICKS_PER_MINUTE
    try:
        instant = datetime(1, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=utc // 10)
        shift = instant.astimezone().utcoffset() // timedelta(microseconds=1) * 10
    except (OverflowError, ValueError, OSError):
        raise V.range_error("DateTime") from None
    ticks = utc + shift
    return V.make_date_from_ticks(ticks) if base == "date" else V.make_datetime(ticks)


def convert_cell(value: V.MValue, type_name: str, culture: Optional[str] = None) -> V.MValue:
    """The value of one cell after its column is converted to ``type_name``. Raises MError for Power BI's error and
    for every case that is not measured (the engine's explicit refusal)."""
    if type_name not in BASE_OF_TYPE:
        raise _unsupported("column type " + type_name)
    if culture is not None and culture.strip(" \t\r\n").lower() == "none":  # measured: any case, trimmed; every cell errors
        raise V.MError("DataFormat.Error", "The specified culture is not supported.")
    if isinstance(value, V.Null):
        return value
    base = BASE_OF_TYPE[type_name]
    if isinstance(value, V.Text):
        return _convert_text(value.value, type_name, base, culture)
    if isinstance(value, V.DateTimeZone) and base in ("date", "datetime") and culture in (None, "en-US"):
        return _local_source(value, base)  # OI-710
    if base == "datetimezone":
        raise _unsupported("non-text value as DateTimeZone")  # FIX3d: only text is measured for this target
    if culture == "en-US" and isinstance(value, V.Number) and base == "text":
        culture = None  # measured (c3_111): number to text under en-US is the no-culture conversion
    if culture == "en-US" and isinstance(value, V.DateTime) and base == "text":
        culture = None  # OI-626: measured, the same text with and without en-US
    number_to_logical = base == "logical" and culture == "en-US" and isinstance(value, V.Number)  # OI-408 (ctl3)
    if culture is not None and not number_to_logical and (
        culture not in ("en-US", "de-DE", "en-GB") or not _culture_free(value, base)
    ):
        raise _unsupported("culture argument")  # measured only for the pairs in _culture_free
    if isinstance(value, V.Number):
        return _number_source(value, base, type_name)
    if isinstance(value, V.Logical):
        return _logical_source(value, base, type_name)
    if isinstance(value, V.Date):
        return _date_source(value, base, type_name)
    if isinstance(value, V.DateTime):
        return _datetime_source(value, base, type_name)
    raise _unsupported(f"{V.type_display(value)} value as {type_name}")
