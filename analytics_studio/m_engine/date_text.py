"""Text parsing for the Date, DateTime, DateTimeZone and Time ``FromText`` functions (FIX3b).

A port of the measured model (corpus2 fix3, ``model_a``), which reproduces Power BI Desktop's answers for the texts of
the shaped corpus (912 texts x 4 kinds x 6 culture settings) and most of the random corpus. Rules:

* Stage 1, strict ISO: Date ``yyyy``, ``yyyyMMdd``, ``yyyy-MM``, ``yyyy-MM-dd``; DateTime and DateTimeZone a date, ``T``
  and a time (``hh``, ``hhmm``, ``hhmmss(.f)``, ``hh:mm``, ``hh:mm:ss(.f|,f)``), then ``Z`` or an offset; ISO week and
  ordinal dates are refused.
* Stage 2, .NET ``DateTime.Parse`` like: numeric order MDY for en-US and DMY for en-GB, de-DE, fr-FR and nl-NL, a
  four-digit first number is the year, two-digit years pivot at 49, month and weekday names case-insensitive (culture
  names first, then English), a wrong weekday fails, separators ``- / . space ,`` interchangeable.
* The clock is read only through ``clock`` (``now_ticks()`` and ``local_offset_minutes()``): a missing year is the
  current year, a time alone takes the local date (DateTime) or today's date in the given offset (DateTimeZone).

Not modelled, so the engine raises the explicit gap "not supported by this engine yet" (never a guessed value): text
in a culture other than the five above unless it is stage-1 ISO; an AM/PM marker glued to a number that is not a
clock-form time; a year-less or day-less date with a time; a date-like text read as a Time. Texts the model still
misreads are listed as KNOWN in the replay test (tests/test_fix3b.py).

* DST (guess, unmeasured): a UTC mark or a DateTimeZone without an offset takes the machine's zone offset at that
  instant (``clock.local_offset_minutes``); a time-only text and a time with an offset use the offset of today's clock.
  The measured answers were all taken in a zone without DST, so the DST rule is not checked against Power BI.
* Measured forms outside the model's reading: a DateTimeZone with a space before ``Z`` and no fraction (``HH:mm:ssZ``,
  upper case) takes the local zone; a DateTime with a zone needs the extended time and a dot fraction; a DateTimeZone
  without a zone needs the extended date and the colon time; an hour or a minute of more than two digits is a parse error.

Results: ``parse(text, culture, kind)`` returns ``("N",)`` for null, ``("V", (tag, payload))`` for a value (payload: a
date; ticks into the day for a time; wall ticks since 0001-01-01 for a DateTime; ``(wall_ticks, offset_minutes)`` for a
DateTimeZone) or ``("E", reason, message)`` for Power BI's parse error. Raises ``Unsupported`` for a gap.
"""

from __future__ import annotations

import datetime as _dt
import re
import unicodedata
from typing import Optional

from . import clock
from .number_text_rules import TRIM as TRIM_CHARS

TICKS_PER_MINUTE = 600_000_000
TICKS_PER_HOUR = 60 * TICKS_PER_MINUTE
TICKS_PER_DAY = 24 * TICKS_PER_HOUR
_MAX_DAY_ORDINAL = 3652059  # DateTime.MaxValue's ordinal range: ticks past this are not representable

_ERRORS = {
    "Date": ("DataFormat.Error", "We couldn't parse the input provided as a Date value."),
    "DateTime": ("DataFormat.Error", "We couldn't parse the input provided as a DateTime value."),
    "DateTimeZone": ("DataFormat.Error", "We couldn't parse the input provided as a DateTimeZone value."),
    "Time": ("Expression.Error", "We couldn't parse the input provided as a Time value."),
}
# Culture names for the text parser (FIX3b): the measured month and day names of the five supported cultures.
# Generated from the measured culture table; days are listed Sunday first (.NET DayOfWeek order).
CULTURE_NAMES = {
    'en-us': (
        ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'),
        ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'),
        ('Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'),
        ('Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat')),
    'en-gb': (
        ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'),
        ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'),
        ('Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'),
        ('Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat')),
    'de-de': (
        ('Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember'),
        ('Jan', 'Feb', 'Mrz', 'Apr', 'Mai', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dez'),
        ('Sonntag', 'Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag'),
        ('So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa')),
    'fr-fr': (
        ('janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'),
        ('janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.'),
        ('dimanche', 'lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi'),
        ('dim.', 'lun.', 'mar.', 'mer.', 'jeu.', 'ven.', 'sam.')),
    'nl-nl': (
        ('januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus', 'september', 'oktober', 'november', 'december'),
        ('jan', 'feb', 'mrt', 'apr', 'mei', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'),
        ('zondag', 'maandag', 'dinsdag', 'woensdag', 'donderdag', 'vrijdag', 'zaterdag'),
        ('zo', 'ma', 'di', 'wo', 'do', 'vr', 'za')),
}
_CULTURE_ORDER = {"en-us": "MDY", "en-gb": "DMY", "de-de": "DMY", "fr-fr": "DMY", "nl-nl": "DMY"}
_CULTURE_DATE_SEPARATOR = {"en-us": "/", "en-gb": "/", "de-de": ".", "fr-fr": "/", "nl-nl": "-"}
_CULTURE_MERIDIEM = {"en-us": ("AM", "PM"), "en-gb": ("AM", "PM")}  # the other cultures have no AM or PM name




class Unsupported(Exception):
    """A text whose Power BI answer is not modelled: the engine raises the explicit gap."""


class _Fail(Exception):
    """A text the model rejects: Power BI's parse error for the kind."""


# ---- culture tables -------------------------------------------------------------------------------------------------

_EN_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
              "November", "December")
_EN_ABBR_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_EN_DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
_EN_ABBR_DAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")


class _Culture:
    __slots__ = ("name", "order", "datesep", "months", "abbr_months", "days", "abbr_days", "am", "pm")

    def __init__(self, name: str, names: tuple) -> None:
        self.name = name
        self.order = _CULTURE_ORDER[name]
        self.datesep = _CULTURE_DATE_SEPARATOR[name]
        self.months, self.abbr_months, self.days, self.abbr_days = names
        self.am, self.pm = _CULTURE_MERIDIEM.get(name, ("", ""))


_CULTURES = {name: _Culture(name, names) for name, names in CULTURE_NAMES.items()}


_ENGLISH = _Culture("en-us", (_EN_MONTHS, _EN_ABBR_MONTHS, _EN_DAYS, _EN_ABBR_DAYS))


def _culture_for(culture: Optional[str]) -> Optional[_Culture]:
    """The table of a culture name (null or empty is en-US); None for a culture outside the supported five."""
    if not culture:
        return _CULTURES["en-us"]
    return _CULTURES.get(culture.lower())


# ---- small helpers --------------------------------------------------------------------------------------------------

def _mk_date(year: int, month: int, day: int) -> _dt.date:
    if not (1 <= year <= 9999 and 1 <= month <= 12 and 1 <= day <= 31):
        raise _Fail()
    try:
        return _dt.date(year, month, day)
    except ValueError:
        raise _Fail()


def _pivot(year: int) -> int:
    return 2000 + year if year < 50 else 1900 + year


def _ticks(day: _dt.date, tod: int) -> int:
    return (day.toordinal() - 1) * TICKS_PER_DAY + tod


def _unticks(ticks: int):
    ordinal, rest = divmod(ticks, TICKS_PER_DAY)
    if ordinal < 0 or ordinal >= _MAX_DAY_ORDINAL:
        raise _Fail()
    return _dt.date.fromordinal(ordinal + 1), rest


def _frac7(frac: Optional[str]) -> int:
    """Fraction digits as 100 ns ticks; an 8th digit rounds half up."""
    if not frac:
        return 0
    value = int((frac + "0000000")[:7])
    if len(frac) > 7 and frac[7] >= "5":
        value += 1
    return value


def _tod(hour: int, minute: int, second: int, frac: Optional[str]) -> int:
    if hour > 23 or minute > 59 or second > 59:
        raise _Fail()
    return hour * TICKS_PER_HOUR + minute * TICKS_PER_MINUTE + second * 10_000_000 + _frac7(frac)


def _fmt_date(day: _dt.date) -> str:
    return f"{day.year:04d}-{day.month:02d}-{day.day:02d}"


def _fmt_tod(ticks: int) -> str:
    return (f"{ticks // TICKS_PER_HOUR:02d}:{ticks // TICKS_PER_MINUTE % 60:02d}:{ticks // 10_000_000 % 60:02d}."
            f"{ticks % 10_000_000:07d}")


def _fmt_offset(minutes: int) -> str:
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return f"{sign}{minutes // 60:02d}:{minutes % 60:02d}"


def canonical(tag: str, payload) -> str:
    """The text of a parsed value (used by the replay test to compare with Power BI's answers)."""
    if tag == "date":
        return _fmt_date(payload)
    if tag == "time":
        return _fmt_tod(payload)
    if tag == "datetime":
        day, rest = _unticks(payload)
        return f"{_fmt_date(day)}T{_fmt_tod(rest)}"
    wall, offset = payload
    day, rest = _unticks(wall)
    return f"{_fmt_date(day)}T{_fmt_tod(rest)}{_fmt_offset(offset)}"


# ---- stage 1: strict ISO --------------------------------------------------------------------------------------------

_ISO_TIME = (r"(?:(\d{2})(?:(\d{2})(?:(\d{2})(?:\.(\d+))?)?)?|(\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)")
_ISO_DATE_TIME = re.compile(r"(\d{4})(-?)(\d{2})(-?)(\d{2})T" + _ISO_TIME + r"(Z|[+-]\d{2}(?::?\d{2})?)?")
_ISO_DATE_ONLY = re.compile(r"(\d{4})(\d{2})(\d{2})")
_ISO_DATE_HYPHEN = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_ISO_YEAR_MONTH = re.compile(r"(\d{4})-(\d{2})")
_ZONE = re.compile(r"([+-])(\d{1,2})(?::?(\d{1,2}))?")


def _zone_minutes(zone: str) -> int:
    if zone in ("Z", "z"):
        return 0
    match = _ZONE.fullmatch(zone)
    if not match:
        raise _Fail()
    hours = int(match.group(2))
    minutes = int(match.group(3) or 0)
    if match.group(3) is not None and len(match.group(3)) < 2 and ":" not in zone:
        raise _Fail()
    if hours > 14 or minutes > 59 or (hours == 14 and minutes > 0):
        raise _Fail()
    total = hours * 60 + minutes
    return -total if match.group(1) == "-" else total


def _iso_strict(text: str, kind: str):
    """(day, tod, zone text or None, colon form, basic form) for a stage-1 ISO text, else None."""
    match = _ISO_DATE_TIME.fullmatch(text)
    if not match or match.group(2) != match.group(4):
        return None
    day = _mk_date(int(match.group(1)), int(match.group(3)), int(match.group(5)))
    groups = match.groups()
    basic = match.group(2) == ""
    if groups[5] is not None:  # basic time: hh[mm[ss[.f]]]
        hour, minute = int(groups[5]), int(groups[6] or 0)
        second, frac = int(groups[7] or 0), groups[8]
        colon = False
    else:
        hour, minute = int(groups[9]), int(groups[10])
        second, frac = int(groups[11] or 0), groups[12]
        colon = True
    return day, _tod(hour, minute, second, frac), groups[13], colon, basic


# ---- stage 2: .NET-like reading -------------------------------------------------------------------------------------

_WHITESPACE = " \xa0"  # space and no-break space


def _tokenize(text: str, culture: _Culture) -> list:
    tokens = []
    pos, end = 0, len(text)
    while pos < end:
        ch = text[pos]
        if ch in _WHITESPACE:
            tokens.append(("sp", ch))
            pos += 1
        elif ch.isdigit() and ch.isascii():
            stop = pos
            while stop < end and text[stop].isdigit() and text[stop].isascii():
                stop += 1
            tokens.append(("num", text[pos:stop]))
            pos = stop
        elif ch.isalpha():
            stop = pos
            while stop < end and text[stop].isalpha():
                stop += 1
            word = text[pos:stop]
            # a name with a trailing dot keeps the dot when the culture has the name so ("janv.")
            if stop < end and text[stop] == "." and any(
                    x.lower() == (word + ".").lower() for x in culture.abbr_months + culture.abbr_days):
                word += "."
                stop += 1
            tokens.append(("word", word))
            pos = stop
        elif ch in ",.-/:+":
            tokens.append(("p", ch))
            pos += 1
        else:
            raise _Fail()
    return tokens


def _name_lookup(word: str, culture: _Culture):
    """('M', 1..12) | ('D', 0..6) | ('AM',) | ('PM',) | ('Z', text) | ('GMT',) | ('T',) | None."""
    low = word.lower()
    for names in (culture.months, culture.abbr_months, _EN_MONTHS, _EN_ABBR_MONTHS):
        for index, name in enumerate(names):
            if name.lower() == low and name:
                return ("M", index + 1)
    for names in (culture.days, culture.abbr_days, _EN_DAYS, _EN_ABBR_DAYS):
        for index, name in enumerate(names):
            if name.lower() == low and name:
                return ("D", index)
    if low in ("am", "a.m.") or (culture.am and low == culture.am.lower()):
        return ("AM",)
    if low in ("pm", "p.m.") or (culture.pm and low == culture.pm.lower()):
        return ("PM",)
    if low == "z":
        return ("Z", word)
    if low == "gmt":
        return ("GMT",)
    if low == "t":
        return ("T",)
    return None


class _Run:
    """One parse: the clock sample is read once, at the start."""

    def __init__(self, culture: Optional[_Culture], kind: str) -> None:
        self.culture = culture
        self.kind = kind
        self.now = clock.now_ticks()
        self.local = clock.local_offset_minutes(self.now)
        self.yearless = False
        self.dayless = False

    def today_local(self) -> _dt.date:
        return self._date_at(self.local)

    def _date_at(self, offset: int) -> _dt.date:
        ordinal, _ = divmod(self.now + offset * TICKS_PER_MINUTE, TICKS_PER_DAY)
        return _dt.date.fromordinal(ordinal + 1)

    def _year_of(self, digits: str) -> int:
        return _pivot(int(digits)) if len(digits) <= 2 else int(digits)

    # -- the date from the numbers and month names of a text
    def _assemble(self, seq: list, weekday) -> _dt.date:
        self.yearless = False
        self.dayless = False
        try:
            return self._assemble_once(seq, False)
        except _Fail:
            # an invalid day makes .NET read the two numbers the other way round (day and year swap)
            return self._assemble_once(seq, True)

    def _assemble_once(self, seq: list, swap: bool) -> _dt.date:
        nums = [x for x in seq if x[0] == "N"]
        mons = [x for x in seq if x[0] == "M"]
        today = self.today_local()
        if len(mons) > 1:
            raise _Fail()
        order = self.culture.order
        if len(mons) == 1:
            month = mons[0][1]
            pos = [x[0] for x in seq]
            digits = [x[1] for x in nums]
            if not digits:
                raise _Fail()
            if len(digits) == 1:
                text = digits[0]
                if len(text) >= 3:
                    self.dayless = True
                    return _mk_date(int(text), month, 1)
                value = int(text)
                if pos == ["M", "N"]:
                    if order == "MDY":
                        self.yearless = True
                        return _mk_date(today.year, month, value)
                    self.dayless = True
                    return _mk_date(_pivot(value), month, 1)
                self.yearless = True  # N M
                return _mk_date(today.year, month, value)
            if len(digits) == 2:
                a, b = digits
                if swap:
                    a, b = b, a
                    if len(b) >= 3 or len(a) >= 3:
                        raise _Fail()
                    if pos in (["N", "M", "N"], ["M", "N", "N"], ["N", "N", "M"]):
                        return _mk_date(self._year_of(b), month, int(a))
                if pos == ["N", "M", "N"]:
                    if len(a) >= 3:
                        return _mk_date(int(a), month, int(b))  # y M d
                    return _mk_date(self._year_of(b), month, int(a))
                if pos in (["M", "N", "N"], ["N", "N", "M"]):
                    if len(a) >= 3:
                        return _mk_date(int(a), month, int(b))
                    return _mk_date(self._year_of(b), month, int(a))
            raise _Fail()
        digits = [x[1] for x in nums]
        if len(digits) == 3:
            a, b, y = digits
            if len(a) >= 3:
                return _mk_date(int(a), int(b), int(y))
            if order == "MDY":
                return _mk_date(self._year_of(y), int(a), int(b))
            return _mk_date(self._year_of(y), int(b), int(a))
        if len(digits) == 2:
            a, b = digits
            if len(a) >= 3:
                self.dayless = True
                return _mk_date(int(a), int(b), 1)
            if len(b) >= 3:
                self.dayless = True
                return _mk_date(int(b), int(a), 1)
            self.yearless = True
            if order == "MDY":
                return _mk_date(today.year, int(a), int(b))
            return _mk_date(today.year, int(b), int(a))
        raise _Fail()


def _net_parse_once(run: _Run, text: str, bare: bool) -> dict:
    culture = run.culture
    if culture is None:
        raise Unsupported("text outside the supported cultures")
    items = []
    space = False
    for kind_of, value in _tokenize(text, culture):
        if kind_of == "sp":
            space = True
            continue
        items.append([kind_of, value, space])
        space = False
    n = len(items)
    # punctuation: '.' and ',' are free separators; any other mark sits alone between two words or numbers
    for q in range(n):
        if items[q][0] == "p" and items[q][1] not in ".,":
            left = q > 0 and items[q - 1][0] != "p"
            right = q + 1 < n and items[q + 1][0] != "p"
            if not (left and right):
                raise _Fail()
        elif items[q][0] == "p" and q == n - 1 and items[q][1] == culture.datesep and culture.name.startswith("de"):
            raise _Fail()
    for q in range(n - 1):
        if items[q][0] == "p" and items[q][1] == "." and items[q + 1][0] == "p" and items[q + 1][1] not in ".,":
            raise _Fail()
    used = [False] * n
    p = {"date": None, "tod": None, "off": None}
    t_used = any(x[0] == "word" and x[1] in ("T", "t") for x in items)
    # ---- the zone at the end: [+|-]num[:num] or a word Z / GMT
    i = n
    zone = None
    while i > 0 and items[i - 1][0] == "p" and items[i - 1][1] in ".,":
        used[i - 1] = True
        i -= 1
    if i > 0 and items[i - 1][0] == "word":
        named = _name_lookup(items[i - 1][1], culture)
        if named and named[0] in ("Z", "GMT"):
            if named[0] == "GMT" and run.kind == "Time":
                raise _Fail()
            zone = ("Z" if named[0] == "Z" else "GMT", items[i - 1][2], items[i - 1][1])
            used[i - 1] = True
            i -= 1
    if zone is None:
        k = i - 1
        if k >= 0 and items[k][0] == "num":
            e = None
            if k - 3 >= 0 and items[k - 1][0] == "p" and items[k - 1][1] == ":" and items[k - 2][0] == "num" \
                    and items[k - 3][0] == "p" and items[k - 3][1] in "+-":
                e = k - 3
            elif k - 1 >= 0 and items[k - 1][0] == "p" and items[k - 1][1] in "+-":
                e = k - 1
            if e is not None:
                sign = items[e][1]
                txt = sign + "".join(x[1] for x in items[e + 1:i])
                before = items[:e]
                has_time = any(b[0] == "p" and b[1] == ":" for b in before) or any(
                    b[0] == "word" and _name_lookup(b[1], culture) and _name_lookup(b[1], culture)[0] in ("AM", "PM")
                    for b in before)
                nn = sum(1 for b in before if b[0] == "num")
                nm_ = sum(1 for b in before if b[0] == "word" and _name_lookup(b[1], culture)
                          and _name_lookup(b[1], culture)[0] == "M")
                # a '-' sign is a zone only when something complete precedes it
                if sign == "+" or has_time or nn + nm_ >= 3:
                    zone = ("OFF", items[e][2], _zone_minutes(txt))
                    for q in range(e, i):
                        used[q] = True
                    i = e
    if zone is not None and zone[0] != "OFF":
        p["off"] = 0
    elif zone is not None:
        p["off"] = zone[2]
    # ---- the time of day
    idx = None
    for q in range(i):
        if items[q][0] == "num" and q + 2 < i and items[q + 1][0] == "p" and items[q + 1][1] == ":" \
                and items[q + 2][0] == "num":
            idx = q
            break
    ampm = None
    time_start = None
    if idx is not None:
        q = idx
        time_start = idx
        if len(items[q][1]) > 2 or len(items[q + 2][1]) > 2:
            raise _Fail()  # hour and minute of at most two digits (measured: 005:06:07 is a parse error)
        hour = int(items[q][1])
        used[q] = True
        minute = int(items[q + 2][1])
        used[q + 1] = used[q + 2] = True
        q += 3
        second, frac = 0, None
        if q + 1 < i and items[q][0] == "p" and items[q][1] == ":" and items[q + 1][0] == "num":
            second = int(items[q + 1][1])
            used[q] = used[q + 1] = True
            q += 2
            if q < i and items[q][0] == "p" and items[q][1] == ".":
                used[q] = True
                if q + 1 < i and items[q + 1][0] == "num":
                    frac = items[q + 1][1]
                    used[q + 1] = True
                    q += 2
                else:
                    q += 1
        if q < i and items[q][0] == "word":
            named = _name_lookup(items[q][1], culture)
            if named and named[0] in ("AM", "PM"):
                ampm = named[0]
                used[q] = True
                q += 1
        tod_hour = hour
        if ampm == "PM" and hour < 12:
            tod_hour = hour + 12
        elif ampm == "AM" and hour == 12:
            tod_hour = 0
        elif ampm == "AM" and hour > 12:
            raise _Fail()
        p["tod"] = _tod(tod_hour, minute, second, frac)
        seconds_text = items[idx + 4][1] if (idx + 4 < n and items[idx + 3][1] == ":"
                                             and items[idx + 4][0] == "num") else "00"
        if t_used and (ampm or len(items[idx][1]) != 2 or len(items[idx + 2][1]) != 2 or len(seconds_text) != 2
                       or (zone is not None and zone[0] == "GMT")):
            raise _Fail()
    else:
        # an hour with AM or PM only
        for q in range(i - 1):
            if bare and items[q][0] == "num" and items[q + 1][0] == "word":
                named = _name_lookup(items[q + 1][1], culture)
                if named and named[0] in ("AM", "PM"):
                    p["tod"] = _tod(12 if named[0] == "PM" else 0, 0, 0, None)
                    p["bare"] = True
                    used[q + 1] = True
                    ampm = named[0]
                    break
            elif not bare and items[q][0] == "num" and items[q + 1][0] == "word":
                named = _name_lookup(items[q + 1][1], culture)
                if (named and named[0] in ("AM", "PM") and q + 1 == i - 1) or (
                        named and named[0] in ("AM", "PM")
                        and all(used[x] or items[x][0] == "p" for x in range(q + 2, i))):
                    hour = int(items[q][1])
                    if not (1 <= hour <= 12) and not (named[0] == "PM" and hour <= 23):
                        raise _Fail()
                    tod_hour = hour + 12 if (named[0] == "PM" and hour < 12) else (
                        0 if (named[0] == "AM" and hour == 12) else hour)
                    p["tod"] = _tod(tod_hour, 0, 0, None)
                    used[q] = used[q + 1] = True
                    time_start = q
                    if t_used:
                        raise _Fail()
                    break
    # ---- the date and the weekday from what is left
    seq = []
    weekday = None
    for q in range(i):
        if used[q]:
            continue
        kind_of, value, _ = items[q]
        if kind_of == "num":
            seq.append(("N", value))
        elif kind_of == "word":
            named = _name_lookup(value, culture)
            if named is None:
                raise _Fail()
            if named[0] == "M":
                seq.append(("M", named[1]))
            elif named[0] == "D":
                weekday = named[1]
            elif named[0] == "T" and sum(1 for x in seq if x[0] == "N") == 3 and not any(
                    x[0] == "M" for x in seq) and seq[0][0] == "N" and len(seq[0][1]) == 4 and q + 1 < n and used[q + 1]:
                pass
            else:
                raise _Fail()
    if seq:
        if culture.order == "DMY" and [x[0] for x in seq] == ["N", "M"] and len(seq[0][1]) <= 2 and n > 0 \
                and items[n - 1][0] == "p" and items[n - 1][1] in ".," and items[n - 2][0] == "word" and n >= 4 \
                and items[n - 3][0] == "p":
            seq = [("M", seq[1][1]), ("N", seq[0][1])]
        day = run._assemble(seq, weekday)
        if weekday is not None and (day.weekday() + 1) % 7 != weekday:
            raise _Fail()
        p["date"] = day
        if (run.yearless or run.dayless) and p["tod"] is not None:
            raise Unsupported("a year-less or day-less date with a time")
        dpos = [qq for qq in range(i) if not used[qq] and items[qq][0] in ("num", "word")]
        time_first = p["tod"] is not None and time_start is not None and bool(dpos) and time_start < dpos[0]
        if run.yearless and p["off"] is not None:
            raise _Fail()
        if (run.yearless or run.dayless) and p["tod"] is not None and not time_first:
            raise _Fail()
        if run.dayless and p["off"] is not None and (run.kind != "DateTimeZone" or (zone is not None and zone[0] != "OFF")):
            raise _Fail()
    elif weekday is not None:
        raise _Fail()
    if p["date"] is None and p["tod"] is None:
        raise _Fail()
    return p


def _net_parse(run: _Run, text: str) -> dict:
    try:
        return _net_parse_once(run, text, False)
    except _Fail:
        return _net_parse_once(run, text, True)


def _parse_core(run: _Run, text: str, kind: str) -> dict:
    if kind == "Time" and re.fullmatch(r"\d{1,2}:\d{1,2}:\d{1,2},\d+", text):
        text = text.replace(",", ".")
    if kind == "DateTimeZone" and re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}Z", text):
        p = _net_parse(run, text)
        p["zone_glued_local"] = True
        return p
    if kind == "Time" and re.fullmatch(r"0001-01-01", text):
        return {"date": None, "tod": 0, "off": None}
    iso = _iso_strict(text, kind)
    if iso is not None:
        day, tod, zone, colon, basic = iso
        p = {"date": day, "tod": tod, "off": None}
        if kind in ("Date", "Time"):
            raise _Fail()
        if zone is not None:
            offset = _zone_minutes(zone)
            if kind == "DateTime":
                if offset != 0 or (zone != "Z" and zone != "+00:00"):
                    raise _Fail()
                if basic:
                    raise _Fail()
                # measured: a zone needs the extended time (no hhmm, no hh) and a dot fraction, not a comma
                if not colon or "," in text:
                    raise _Fail()
            p["off"] = offset
        elif kind == "DateTimeZone":
            # measured: no zone needs the colon time, the extended date and a dot fraction
            if not colon or basic or "," in text:
                raise _Fail()
        return p
    if kind == "Date":
        if re.fullmatch(r"\d{4}", text):
            if int(text) < 1:
                raise _Fail()
            return {"date": _mk_date(int(text), 1, 1), "tod": None, "off": None}
        match = _ISO_DATE_ONLY.fullmatch(text)
        if match:
            return {"date": _mk_date(int(match.group(1)), int(match.group(2)), int(match.group(3))),
                    "tod": None, "off": None}
        match = _ISO_DATE_HYPHEN.fullmatch(text)
        if match:
            return {"date": _mk_date(int(match.group(1)), int(match.group(2)), int(match.group(3))),
                    "tod": None, "off": None}
        match = _ISO_YEAR_MONTH.fullmatch(text)
        if match:
            return {"date": _mk_date(int(match.group(1)), int(match.group(2)), 1), "tod": None, "off": None}
    if kind == "Time":
        match = re.fullmatch(r"(\d{2})(\d{2})?(\d{2})?", text)
        if match:
            return {"date": None, "tod": _tod(int(match.group(1)), int(match.group(2) or 0),
                                              int(match.group(3) or 0), None), "off": None}
    return _net_parse(run, text)


def _local_offset_at(run: _Run, wall: int) -> int:
    """The machine's zone offset at a wall-clock time (DST guess: the instant is taken as wall minus the offset now)."""
    return clock.local_offset_minutes(wall - run.local * TICKS_PER_MINUTE)


def _finish(run: _Run, p: dict, kind: str) -> tuple:
    day, tod, offset = p.get("date"), p.get("tod"), p.get("off")
    if kind == "Date":
        if day is None or (tod is not None and not (p.get("bare") and tod == 0)) or offset is not None:
            raise _Fail()
        return ("V", ("date", day))
    if kind == "Time":
        if day is not None or tod is None:
            raise _Fail()
        if offset is not None:
            return ("V", ("time", (tod - offset * TICKS_PER_MINUTE + run.local * TICKS_PER_MINUTE) % TICKS_PER_DAY))
        return ("V", ("time", tod))
    time_only = day is None
    if kind == "DateTime":
        if offset is not None and offset != 0:
            raise _Fail()
        if time_only:
            day = run.today_local()
        if tod is None:
            tod = 0
        if offset == 0:  # a UTC mark: converted to the local zone at that instant
            utc = _ticks(day, tod)
            wall = utc + clock.local_offset_minutes(utc) * TICKS_PER_MINUTE
            _unticks(wall)
            return ("V", ("datetime", wall))
        return ("V", ("datetime", _ticks(day, tod)))
    # DateTimeZone
    if tod is None:
        tod = 0
    if offset is None:
        zone = None  # the local zone at that wall time, below
        if time_only:
            day = run.today_local()
    else:
        zone = offset
        if time_only:
            day = run._date_at(offset)
    if zone is None or p.get("zone_glued_local"):
        zone = _local_offset_at(run, _ticks(day, tod))
    _unticks(_ticks(day, tod) - zone * TICKS_PER_MINUTE)  # the UTC instant must be representable
    return ("V", ("datetimezone", (_ticks(day, tod), zone)))


def _is_date_like(text: str, culture: Optional[_Culture]) -> bool:
    """A text with a date's shape (numbers joined by date separators, no clock colon) or a month or weekday name."""
    if ":" not in text and _DATE_SHAPE.search(text):
        return True
    for word in _WORD.findall(text):
        for table in ((culture,) if culture else ()) + (_ENGLISH,):
            if _name_lookup(word, table) is not None and _name_lookup(word, table)[0] in ("M", "D"):
                return True
    return False


# ---- the gaps the engine raises before any parse ---------------------------------------------------------------------

_GLUED_MERIDIEM = re.compile(r"\d(?i:am|pm)")
_CLOCK_12H = re.compile(r"\d{1,2}:\d{1,2}(?::\d{1,2}(?:\.\d{1,7})?)?(?i:am|pm)")
_DATE_SHAPE = re.compile(r"\d{1,4}[-/.]\d{1,2}[-/.]\d|\d[-/]\d")
_WORD = re.compile(r"[^\W\d_]{3,}")


# FIX10c: ASCII spaces may stand between the parts of a Japanese date (measured: "2026年 3月5日", "2026年3月5 日")
_JP_SP = " *"
_FR_JAPANESE_YMD = re.compile(r"([0-9]{4})" + _JP_SP + "年" + _JP_SP + "([0-9]{1,2})" + _JP_SP + "月" + _JP_SP + "([0-9]{1,2})" + _JP_SP + "日")  # 2026年3月5日, 2026年03月05日
_FR_JAPANESE_MD = re.compile(r"([0-9]{1,2})" + _JP_SP + "月" + _JP_SP + "([0-9]{1,2})" + _JP_SP + "日")  # measured: 3月5日 (the year is the clock's year)
_FR_JAPANESE_YM = re.compile(r"([0-9]{4})" + _JP_SP + "年" + _JP_SP + "([0-9]{1,2})" + _JP_SP + "月")  # measured: 2026年3月 is 2026-03-01
_FR_JAPANESE_M = re.compile(r"([0-9]{1,2})" + _JP_SP + "月")  # measured: 3月 is the clock's year, March 1
# FIX10c: a one- or two-digit year reads as 2000 + year (measured: 0年3月5日 = 2000, 1年3月5日 = 2001, 26年3月5日 = 2026);
# years 30 to 99 are not measured and refuse
_FR_SHORT_JAPANESE = re.compile(r"([0-9]{1,2})" + _JP_SP + "年" + _JP_SP + "([0-9]{1,2})" + _JP_SP + "月" + _JP_SP + "([0-9]{1,2})" + _JP_SP + "日")
_FR_THREE_DIGIT_YEAR_JAPANESE = re.compile(r"[0-9]{3}" + _JP_SP + "年.*")  # not measured: refuse
_FR_MIDDLE_YEAR = re.compile(r"([0-9]{2})/([0-9]{4})/([0-9]{2})")  # measured 03/2026/05 = 2026-03-05 (month/year/day)
_FR_MIDDLE_YEAR_OTHER = re.compile(r"[0-9]{1,2}/[0-9]{4}/[0-9]{1,2}")  # other month/year/day shapes: not measured


# fr-FR date text: measured trims are space, CR, NBSP, NNBSP, ideographic space and EM SPACE. TAB and LF are measured
# as errors in the saved answers ("3/4/2026\t", "3/4/2026\n") and are refused at either end, never trimmed.
_FR_TRIM = " \r\xa0\u202f\u3000\u2003"
_NUMBER_WITH_SEPARATOR_FR = re.compile(r"[0-9]+[.,][0-9]+")  # FIX10d: one separator only (measured 3-part texts stay)

_FR_GLUED_CLOCK = re.compile(r"\d{2}/\d{2}/\d{4} \d{1,2}:\d{2}(?i:am|pm)")


def _fr_glued_clock(text: str, culture: Optional["_Culture"], kind: str) -> bool:
    """FIX10 (measured fr-FR DateTime, "05/03/2026 2:07PM" = 14:07): a date with a 12-hour clock glued to AM or PM."""
    return culture is not None and culture.name == "fr-fr" and kind == "DateTime" and _FR_GLUED_CLOCK.fullmatch(text) is not None


def _fr_text_trim(text: str, kind: str) -> str:
    """FIX10c fr-FR padding, measured in probes_4 and probes_3. Date: space, CR, NBSP, NNBSP, ideographic space,
    EM SPACE and TAB are trimmed, and a TAB inside the text is a space; a padded year-only or day-only digit text
    is a DataFormat.Error (see parse). Time: TAB and the other white space trim; a bare hour is an error (parse).
    Anything left at an end that is not measured refuses."""
    if kind == "Date":
        stripped = text.strip(_FR_TRIM + "\t")
        if stripped == "":
            raise Unsupported("a fr-FR date text that is white space only")
        if "\t" in text and re.fullmatch(r"[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}", stripped.replace("\t", "")) \
                and not re.fullmatch(r"[0-9]{2}/[0-9]{2}/[0-9]{4}", stripped.replace("\t", "")):
            raise Unsupported("a fr-FR date with a TAB whose saved fix3b answer is an error (3/4/2026 shape)")
        stripped = stripped.replace("\t", " ")
    elif kind == "Time":
        stripped = text.strip(TRIM_CHARS)
        if stripped == "":
            raise Unsupported("a fr-FR text that is white space only")
    else:
        stripped = text.strip(_FR_TRIM)  # DateTime and the rest keep the FIX10 trim
    if stripped[0] in TRIM_CHARS or stripped[-1] in TRIM_CHARS:
        raise Unsupported("a fr-FR text with a white space that is not measured at its end")
    return stripped


def _fr_fix10(text: str, run: "_Run", kind: str):
    """FIX10 fr-FR rules measured on 2026-12-09 (corpus6 fr-FR_dateparse): digits of any script other than
    0-9 are an error (Arabic-Indic, Persian, full-width, Devanagari); the Japanese year-month-day and month-day
    shapes are read as dates. None: the text is not one of these shapes."""
    if any(unicodedata.category(ch) == "Nd" and ch not in "0123456789" for ch in text):
        return ("E",) + _ERRORS[kind]
    short = _FR_SHORT_JAPANESE.fullmatch(text)
    if short is not None:
        if kind != "Date":
            raise Unsupported("a Japanese date text for " + kind)
        if int(short.group(1)) >= 30:
            raise Unsupported("a Japanese date text with a year of 30 to 99 (not measured)")
        return ("V", ("date", _mk_date(2000 + int(short.group(1)), int(short.group(2)), int(short.group(3)))))
    if _FR_THREE_DIGIT_YEAR_JAPANESE.fullmatch(text):
        raise Unsupported("a Japanese date text with a three-digit year")
    mid = _FR_MIDDLE_YEAR.fullmatch(text)
    if mid is not None:
        if kind != "Date":
            raise Unsupported("a date text of the shape month/year/day for " + kind)
        return ("V", ("date", _mk_date(int(mid.group(2)), int(mid.group(1)), int(mid.group(3)))))
    if _FR_MIDDLE_YEAR_OTHER.fullmatch(text):
        raise Unsupported("a date text of the shape month/year/day (not measured)")
    m = _FR_JAPANESE_YMD.fullmatch(text)
    md = None if m else _FR_JAPANESE_MD.fullmatch(text)
    ym = None if (m or md) else _FR_JAPANESE_YM.fullmatch(text)
    mo = None if (m or md or ym) else _FR_JAPANESE_M.fullmatch(text)
    if m is None and md is None and ym is None and mo is None:
        return None
    if kind != "Date":
        raise Unsupported("a Japanese date text for " + kind)
    if m is not None:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    elif md is not None:
        year, month, day = run.today_local().year, int(md.group(1)), int(md.group(2))
    elif ym is not None:
        year, month, day = int(ym.group(1)), int(ym.group(2)), 1
    else:
        year, month, day = run.today_local().year, int(mo.group(1)), 1
    try:
        return ("V", ("date", _mk_date(year, month, day)))
    except _Fail:
        return ("E",) + _ERRORS[kind]


def has_non_ascii_digit(text: str) -> bool:
    """FIX24: a digit of another script (Arabic-Indic, Persian, full-width, Devanagari ...), not 0-9. Power BI rejects
    such digits in every date, time, datetime, datetimezone and duration text (measured 2026-12-09)."""
    return any((ch.isdigit() or unicodedata.category(ch) == "Nd") and not "0" <= ch <= "9" for ch in text)


def is_arabic_culture(culture: Optional[str]) -> bool:
    """The ar-* and fr-* cultures keep their answers as the engine has them (FIX24, brief): Power BI crashes on ar-*,
    and fr-FR non-ASCII digit texts have their own measured rules (FIX10) that stay as they are."""
    return culture is not None and culture.lower().startswith(("ar", "fr"))


def parse(text: str, culture: Optional[str], kind: str):
    """The Power BI answer for ``kind``.FromText of ``text`` in ``culture`` (None: en-US).

    Returns ("N",), ("V", (tag, payload)) or ("E", reason, message). Raises Unsupported for a gap."""
    if text.strip(" ") == "" or text == "null":
        return ("N",)
    culture_table = _culture_for(culture)
    if has_non_ascii_digit(text) and not is_arabic_culture(culture):
        return ("E",) + _ERRORS[kind]  # FIX24: non-ASCII digits are an error in every measured culture (not ar-*, fr-*)
    if culture_table is not None and culture_table.name == "fr-fr":
        trimmed = _fr_text_trim(text, kind)
        if trimmed != text and kind == "Date" and re.fullmatch(r"[0-9]+", trimmed):
            return ("E",) + _ERRORS[kind]  # FIX10c (measured): a padded year-only or digit-only text is an error
        if trimmed != text and kind == "Time" and ":" not in trimmed and not _GLUED_MERIDIEM.search(trimmed):
            return ("E",) + _ERRORS[kind]  # FIX10c (measured): a padded bare hour is an error
        if kind == "Date" and _NUMBER_WITH_SEPARATOR_FR.fullmatch(trimmed) and not re.search(r"[0-9]{4}", trimmed):
            raise Unsupported("Date text that is a number with a separator")  # FIX10d: refused, as Change Type does
        text = trimmed
    if _GLUED_MERIDIEM.search(text) and not _CLOCK_12H.fullmatch(text) and not _fr_glued_clock(text, culture_table, kind):
        raise Unsupported("AM or PM glued to a number")
    run = _Run(culture_table, kind)
    if culture_table is not None and culture_table.name == "fr-fr":
        fr = _fr_fix10(text, run, kind)
        if fr is not None:
            return fr
    try:
        result = _finish(run, _parse_core(run, text, kind), kind)
    except _Fail:
        result = None
    if result is None:
        reason, message = _ERRORS[kind]
        return ("E", reason, message)
    # a date-like text read as a Time: Power BI's answer is measured only where it is a parse error; a value is a gap
    if kind == "Time" and _is_date_like(text, culture_table):
        raise Unsupported("Time.FromText of a date-like text")
    return result
