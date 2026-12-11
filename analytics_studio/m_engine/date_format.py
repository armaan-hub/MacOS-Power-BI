"""Format strings of Date, DateTime, DateTimeZone and Time .ToText for the cultures in ``culture_data``.

A port of the measured rules (FIX3c1, from the Power BI answer probes): standard letters expanded through the culture's
pattern table, custom tokens (y M d h H m s f t z K : / quotes and %), genitive month names when the format has a day
token, the Hijri calendar for ar-SA, the Buddhist year for th-TH, the component checks with Power BI's error texts.

Nothing here reads a file. The one clock use is the machine's zone offset for the "U" letter (``clock.local_offset_minutes``,
the machine's zone; a frozen offset in tests). Whatever is not measured raises ``Unsupported`` (the engine's explicit gap),
never a guessed text. A user format with a backslash is a gap: the measured answer for a format with backslashes is
not reproduced, while the backslashes inside the measured standard patterns are read as escapes.
"""

from __future__ import annotations

import bisect
import datetime as _dt
from dataclasses import replace

from . import clock
from .culture_data import CULTURES, CultureData
from .culture_patterns import LETTERS, STANDARD
from .hijri_data import HIJRI_FIRST_YEAR, HIJRI_LAST_ORDINAL, HIJRI_START

# Long universal patterns measured for the two calendar cultures whose "U" is not their F pattern.
UNIVERSAL_PATTERN = {
    "ar-SA": "dd MMMM, yyyy hh:mm:ss tt",
    "th-TH": "'วัน'dddd'ที่' d MMMM yyyy H:mm:ss",
}
# ar-SA "U" writes Gregorian month names. Only these four were measured (answers, U rows); other months are a gap.
ARSA_GREGORIAN_MEASURED = {3: "مارس", 6: "يونيو", 11: "نوفمبر", 12: "ديسمبر"}

STD_LETTERS = set("dDfFgGmMyYtTuUsoOrR")
_NO_MEASURE = "is not supported by this engine yet"


class FormatError(Exception):
    """A Power BI error text, copied from a measured answer."""


class Unsupported(Exception):
    """A culture, format or value this port has no measured rule for: the engine raises its explicit gap."""


def culture_of(name: str) -> CultureData:
    data = CULTURES.get(name.lower())
    if data is None:
        raise Unsupported(f"culture '{name}'")
    return data


def _hijri(y: int, mo: int, d: int) -> tuple:
    """Gregorian date -> Hijri (year, month, day); outside the table the value has no Hijri date (a range error)."""
    o = _dt.date(y, mo, d).toordinal()
    i = bisect.bisect_right(HIJRI_START, o) - 1
    if i < 0 or o > HIJRI_LAST_ORDINAL:
        raise Unsupported("Hijri date outside the measured table")
    return HIJRI_FIRST_YEAR + i // 12, i % 12 + 1, o - HIJRI_START[i] + 1


def _fields(cal: str, v: dict) -> tuple:
    """(year, month, day) in the calendar ``cal``; a time has no date part, so no calendar applies to it."""
    if v["kind"] == "Time":
        return v["y"], v["mo"], v["d"]
    if cal == "hijri":
        return _hijri(v["y"], v["mo"], v["d"])
    if cal == "buddhist":
        return v["y"] + 543, v["mo"], v["d"]
    return v["y"], v["mo"], v["d"]


def _weekday_sunday0(v: dict) -> int:
    return (_dt.date(v["y"], v["mo"], v["d"]).weekday() + 1) % 7


def _use_genitive(fmt: str, index: int, toklen: int) -> bool:
    """.NET IsUseGenitiveForm: look back, then forward, for a day token of length <= 2 (measured)."""
    i = index - 1
    while i >= 0 and fmt[i] != "d":
        i -= 1
    if i >= 0:
        rep = 0
        i -= 1
        while i >= 0 and fmt[i] == "d":
            rep += 1
            i -= 1
        if rep <= 1:
            return True
    i = index + toklen
    while i < len(fmt) and fmt[i] != "d":
        i += 1
    if i < len(fmt):
        rep = 0
        i += 1
        while i < len(fmt) and fmt[i] == "d":
            rep += 1
            i += 1
        if rep <= 1:
            return True
    return False


def _month_name(cd: CultureData, cal: str, month: int, full: bool, fmt: str, index: int, toklen: int) -> str:
    """Month text for M (abbreviated when not ``full``), with the genitive form when the format has a day token."""
    if cal == "hijri":
        return cd.hijri_months[month - 1]  # measured: the Hijri names are used for both M and MMM
    if full:
        nominative, table = cd.months, cd.genitive_months
    else:
        nominative, table = cd.abbr_months, cd.genitive_abbr_months
    if nominative is None:
        raise Unsupported(f"month name in {cd.name}")
    if cal == "gregorian" and table is not None and _use_genitive(fmt, index, toklen):
        return table[month - 1]
    return nominative[month - 1]


def _custom(fmt: str, v: dict, cd: CultureData, cal: str, escapes: bool) -> str:
    """A custom pattern. ``escapes`` is True only for the measured standard patterns (a user backslash is a gap)."""
    out = []
    kind = v["kind"]
    y, mo, dd = _fields(cal, v)
    h = v.get("h", 0)
    i, n = 0, len(fmt)
    while i < n:
        ch = fmt[i]
        j = i
        while j < n and fmt[j] == ch:
            j += 1
        k = j - i
        if ch == "d":
            if k == 1:
                out.append(str(dd))
            elif k == 2:
                out.append(f"{dd:02d}")
            elif k == 3:
                out.append(cd.abbr_days[_weekday_sunday0(v)])
            else:
                out.append(cd.days[_weekday_sunday0(v)])
            i = j
        elif ch == "M":
            if k == 1:
                out.append(str(mo))
            elif k == 2:
                out.append(f"{mo:02d}")
            elif k == 3:
                out.append(_month_name(cd, cal, mo, False, fmt, i, k))
            else:
                out.append(_month_name(cd, cal, mo, True, fmt, i, k))
            i = j
        elif ch == "y":
            if k == 1:
                out.append(str(y % 100))
            elif k == 2:
                out.append(f"{y % 100:02d}")
            else:
                out.append(f"{y:0{k}d}")
            i = j
        elif ch == "g":
            out.append(cd.era)
            i = j
        elif ch == "h":
            hh = h % 12 or 12
            out.append(str(hh) if k == 1 else f"{hh:02d}")
            i = j
        elif ch == "H":
            out.append(str(h) if k == 1 else f"{h:02d}")
            i = j
        elif ch == "m":
            out.append(str(v["mi"]) if k == 1 else f"{v['mi']:02d}")
            i = j
        elif ch == "s":
            out.append(str(v["s"]) if k == 1 else f"{v['s']:02d}")
            i = j
        elif ch in "fF":
            if k > 7:
                raise FormatError(f"The output {'DateTime' if kind == 'Date' else kind} format specified isn't supported.")
            digits = f"{v.get('ticks', 0):07d}"[:k]
            if ch == "F":
                digits = digits.rstrip("0")
                if not digits and out and out[-1] == ".":
                    out.pop()  # measured (answers d3, "ss.F" with a zero fraction): the point goes with the empty fraction
            out.append(digits)
            i = j
        elif ch == "t":
            marker = cd.pm if h >= 12 else cd.am
            out.append(marker[:1] if k == 1 else marker)
            i = j
        elif ch == "z":
            off = v.get("off")
            if off is None:
                raise Unsupported("offset of a value without a zone")
            sign = "+" if off >= 0 else "-"
            hours, minutes = divmod(abs(off), 60)
            if k == 1:
                out.append(f"{sign}{hours}")
            elif k == 2:
                out.append(f"{sign}{hours:02d}")
            else:
                out.append(f"{sign}{hours:02d}:{minutes:02d}")
            i = j
        elif ch == "K":
            if kind == "DateTimeZone":  # each K is its own token (KK doubles); +00:00 for UTC (measured)
                off = v["off"]
                sg = "+" if off >= 0 else "-"
                out.append(f"{sg}{abs(off) // 60:02d}:{abs(off) % 60:02d}" * k)
            i = j
        elif ch == ":":
            out.append(":")
            i += 1
        elif ch == "/":
            out.append(cd.date_sep)
            i += 1
        elif ch in "'\"":
            e = fmt.find(ch, i + 1)
            if e < 0:
                raise Unsupported("unterminated quoted literal")
            out.append(fmt[i + 1:e])
            i = e + 1
        elif ch == "\\":
            if not escapes or i + 1 >= n:
                raise Unsupported("backslash in a format")
            out.append(fmt[i + 1])
            i += 2
        elif ch == "%":
            if i + 1 >= n or fmt[i + 1] in "%\\":
                raise Unsupported("percent specifier")
            out.append(_custom(fmt[i + 1], v, cd, cal, escapes))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _tokens_present(fmt: str) -> list:
    """Letters of the format outside quotes and escapes; a %-escaped token is not checked (measured)."""
    out = []
    i, n = 0, len(fmt)
    while i < n:
        ch = fmt[i]
        if ch in "'\"":
            e = fmt.find(ch, i + 1)
            if e < 0:
                raise Unsupported("unterminated quoted literal")
            i = e + 1
        elif ch == "\\":
            raise Unsupported("backslash in a format")
        elif ch == "%":
            if i + 1 >= n:
                raise Unsupported("percent specifier")
            i += 2
        else:
            out.append(ch)
            i += 1
    return out


def _check_components(fmt: str, kind: str) -> None:
    """The record-form component check (measured token matrix, FIX29e): the FIRST token of the format that does not
    belong to the kind decides the message. Date: time tokens (h H m s f F t and ":") and the zone "z" are wrong;
    Time: date tokens (d M y and "/") and "z" are wrong; DateTime: only "z". "g" belongs to neither kind; K is no zone."""
    wrong = {"Date": "hHmsftF:z", "Time": "dMy/z", "DateTime": "z"}.get(kind)
    if wrong is None:
        return
    for ch in _tokens_present(fmt):
        if ch not in wrong:
            continue
        if ch == "z":
            name = {"Date": "date", "Time": "time", "DateTime": "datetime"}[kind]
            raise FormatError(f"We couldn't use the specified value as a {name} format because it includes a time zone component.")
        if kind == "Date":
            raise FormatError("We couldn't use the specified value as a date format because it includes a time component.")
        raise FormatError("We couldn't use the specified value as a time format because it includes a date component.")


def _shift(v: dict, minutes: int) -> dict:
    d = _dt.datetime(v["y"], v["mo"], v["d"], v.get("h", 0), v["mi"], v["s"]) + _dt.timedelta(minutes=minutes)
    return dict(v, y=d.year, mo=d.month, d=d.day, h=d.hour, mi=d.minute, s=d.second)


def _machine_offset(v: dict) -> int:
    """Zone offset in minutes of the local wall time v, from the clock module (the machine's zone; frozen in tests).

    The local ticks are used as the instant (a guess: the two differ by the offset, which matters only at a DST edge)."""
    local = _dt.datetime(v["y"], v["mo"], v["d"], v.get("h", 0), v["mi"], v["s"])
    # clock ticks are 100 ns since 0001-01-01: microseconds * 10 (a timedelta of 100 microseconds would be 1000 ticks)
    ticks = ((local - _dt.datetime(1, 1, 1)) // _dt.timedelta(microseconds=1)) * 10
    return clock.local_offset_minutes(ticks)


def _universal(v: dict, cd: CultureData) -> str:
    """The "U" letter: the universal pattern in Gregorian, after the local-to-UTC conversion with the machine's offset."""
    try:
        value = dict(_shift(v, -_machine_offset(v)), kind="DateTime")
    except OverflowError:  # a date at the edge of the calendar shifted out of range: not measured
        raise Unsupported("U of a date at the calendar edge is not measured") from None
    pattern = UNIVERSAL_PATTERN.get(cd.name) or STANDARD[cd.name.lower()][LETTERS.index("F")]
    if cd.name == "ar-SA":
        if value["mo"] not in ARSA_GREGORIAN_MEASURED:
            raise Unsupported("ar-SA Gregorian month name not measured")
        cd = replace(cd, months=tuple(ARSA_GREGORIAN_MEASURED.get(m) for m in range(1, 13)), genitive_months=None)
    return _custom(pattern, value, cd, "gregorian", escapes=True)


def _to_utc(v: dict) -> dict:
    return dict(_shift(v, -v["off"]), off=0)


_INVARIANT = CULTURES["en-us"]  # invariant formats use the English names in the Gregorian calendar (as measured)


def _default_format(kind: str) -> str:
    return {"Date": "d", "DateTime": "G", "DateTimeZone": "G", "Time": "t"}[kind]


def positional_needs_datetime(fmt: str, kind: str) -> bool:
    """FIX29a (measured): a format string passed as the second argument of Date.ToText or Time.ToText has no component
    check; it is formatted as a DateTime. True when the format would fail the component check of its own kind (a
    single letter outside the kind's letters, or a multi-letter format with the other component's tokens)."""
    if kind not in ("Date", "Time"):
        return False
    if len(fmt) == 1:
        own = "dDmMyY" if kind == "Date" else "tT"
        return fmt in STD_LETTERS and fmt not in own
    s = set(_tokens_present(fmt))
    if kind == "Date":
        return bool(s & set("hHmsfFt:"))  # FIX29e: ":" is a time component, as in the record form
    return bool(s & set("dMy/g"))  # "/" is a date component; "g" stays a Time-side trigger (measured before FIX29e)


def positional_text(v: dict, fmt: str, cd: CultureData) -> str:
    """FIX29a: the text of a Date (midnight) or Time (on 0001-01-01) in a positional format, as the DateTime it is.
    A zone token is not measured (the guest machine's zone is not known): raised as Unsupported."""
    if set(_tokens_present(fmt)) & set("z"):  # FIX29e: a zone token refuses (the machine's zone is not known)
        raise Unsupported("time zone token in a positional Date or Time format")
    if v["kind"] == "Date":
        dv = dict(v, kind="DateTime", h=0, mi=0, s=0, ticks=0)
    else:
        dv = dict(v, kind="DateTime", y=1, mo=1, d=1)
    return to_text(dv, fmt, cd)


def to_text(v: dict, fmt, cd: CultureData) -> str:
    """Text of the value v (kind, y, mo, d, h, mi, s, ticks, off) in format ``fmt`` and culture ``cd``.

    ``fmt`` None or "" is the kind's default format. Raises FormatError with Power BI's measured text, or Unsupported."""
    kind = v["kind"]
    cal = cd.calendar
    if fmt is None or fmt == "":
        fmt = _default_format(kind)
        if kind == "DateTimeZone":
            return to_text(v, fmt, cd) + " " + _custom("zzz", v, cd, cal, escapes=False)
    if len(fmt) != 1:
        if kind == "Time" and cd.name in ("ar-SA", "th-TH"):
            raise Unsupported("custom Time format for ar-SA / th-TH is not measured")
        _check_components(fmt, kind)
        return _custom(fmt, v, cd, cal, escapes=False)
    letter = fmt
    shown = "DateTime" if kind == "Date" else kind
    if letter not in STD_LETTERS:
        raise FormatError(f"The output {shown} format specified isn't supported.")
    if kind == "Date" and letter not in "dDmMyY":
        raise FormatError("We couldn't use the specified value as a date format because it includes a time component.")
    if kind == "Time" and letter not in "tT":
        raise FormatError("We couldn't use the specified value as a time format because it includes a date component.")
    if letter == "U" and kind == "DateTimeZone":
        raise FormatError(f"The output {kind} format specified isn't supported.")
    if letter in "soO":
        pattern = "yyyy-MM-dd'T'HH:mm:ss" + (".fffffff" if letter in "oO" else "")
        if letter in "oO" and kind == "DateTimeZone":
            pattern += "zzz"
        return _custom(pattern, v, _INVARIANT, "gregorian", escapes=True)
    if letter in "rRu":
        value = _to_utc(v) if kind == "DateTimeZone" else v
        pattern = "ddd, dd MMM yyyy HH:mm:ss 'GMT'" if letter in "rR" else "yyyy-MM-dd HH:mm:ss'Z'"
        return _custom(pattern, value, _INVARIANT, "gregorian", escapes=True)
    if letter == "U":
        return _universal(v, cd)
    return _custom(STANDARD[cd.name.lower()][LETTERS.index(letter)], v, cd, cal, escapes=True)
