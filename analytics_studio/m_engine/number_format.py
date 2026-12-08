"""Number.ToText(x, format, culture) and Number.FromText(text, culture) for the 28 measured cultures (FIX3c2).

The per-culture number format info lives in number_culture_data.py (pure literals). The rules here were derived from
Power BI's measured answers and are checked cell by cell by tests/test_fix3c2.py:

- rounding is half away from zero on the shortest decimal text of the double (2.675 -> 2.68, 1.005 -> 1.01);
- a group separator is accepted anywhere in the digits when reading (1,5 -> 15);
- hi-IN and en-IN group as 3,2; NaN, Infinity and the currency / percent patterns come from the per-culture data;
- a format the rules do not cover raises NumError, and the engine turns it into an explicit gap.

en-US and de-DE do not use this module: their behaviour is measured and locked in number.py.
"""
import math
import re
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Optional, Tuple

# Working precision for every Decimal operation: a double has at most 309 integer digits plus the rounding places.
_PREC = 1000


class NumError(Exception):
    """A format or text the culture rules do not answer (the message is Power BI's when measured)."""


INTEGER_EXPECTED = "We expected an integer value."
NOT_A_NUMBER = "We couldn't convert to Number."
_INFINITY = "∞"  # the infinity symbol, the same in every measured culture

_STANDARD = re.compile(r"([A-Za-z])(\d{0,2})")
_DIGIT_RUN = r"\d(?:[\d.,  ’' ]*\d)?"


def _dec(x: float) -> Decimal:
    """The shortest decimal text of the double: measured rounding works on it, not on the binary value."""
    return Decimal(repr(float(x)))


def _round(d: Decimal, places: int) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _PREC
        return d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _group(intdigits: str, sizes, sep: str) -> str:
    if not sep or not sizes or sizes[0] == 0:
        return intdigits
    first = sizes[0]
    rest = sizes[1] if len(sizes) > 1 else sizes[0]
    out = []
    s = intdigits
    out.append(s[-first:])
    s = s[:-first]
    while s:
        out.append(s[-rest:])
        s = s[:-rest]
    return sep.join(reversed(out))


def _fixed(d: Decimal, places: int, dec: str, grp: str, sizes, grouped: bool) -> Tuple[str, bool]:
    """(digits of |d| rounded to places with the separators, the rounded value is zero)."""
    r = _round(abs(d), places)
    txt = f"{r:f}"
    ip, _, fp = txt.partition(".")
    fp = (fp + "0" * places)[:places] if places else ""
    ip = _group(ip, sizes, grp) if grouped else ip
    return ip + (dec + fp if places else ""), r == 0


def _shortest(x: float) -> Decimal:
    return Decimal(repr(float(x)))


def _sci_digits(d: Decimal, nd: int) -> Tuple[str, int]:
    """d != 0: (digits string of length nd, decimal exponent), rounded half up."""
    if d == 0:
        return "0" * nd, 0
    with localcontext() as ctx:
        ctx.prec = _PREC
        e = d.adjusted()
        m = d.scaleb(-e)
        m = m.quantize(Decimal(1).scaleb(-(nd - 1)), rounding=ROUND_HALF_UP)
        if m >= 10:
            m = m / 10
            e += 1
            m = m.quantize(Decimal(1).scaleb(-(nd - 1)), rounding=ROUND_HALF_UP)
    return f"{m:f}".replace(".", ""), e


def _plain(digs: str, e: int, dec: str) -> str:
    """digits d.ddd x 10^e as plain decimal text"""
    if e >= 0:
        ip = digs[:e + 1].ljust(e + 1, "0")
        fp = digs[e + 1:]
    else:
        ip = "0"
        fp = "0" * (-e - 1) + digs
    return ip + (dec + fp if fp else "")


def format_culture_number(x: float, fmt: Optional[str], nfi: dict) -> str:
    """Number.ToText(x, fmt, culture) for the culture whose format info is ``nfi``. x is a double."""
    if fmt and re.fullmatch(r"[DdXx]\d{0,2}", fmt) and isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        raise NumError(INTEGER_EXPECTED)
    if isinstance(x, float) and math.isnan(x):
        return nfi["nan"]
    if isinstance(x, float) and math.isinf(x):
        return _INFINITY if x > 0 else "-" + _INFINITY
    if fmt is None or fmt == "":
        fmt = "G"
    m = _STANDARD.fullmatch(fmt)
    if m:
        return _standard(x, m.group(1), m.group(2), nfi)
    return _custom(x, fmt, nfi)


def _standard(x: float, letter: str, prec: str, nfi: dict) -> str:
    u = letter.upper()
    d = _dec(x)
    neg = d < 0
    p = int(prec) if prec != "" else None
    dec, grp = nfi["dec"], nfi["grp"]
    if u == "C":
        p = nfi["cur_digits"] if p is None else p
        t, iszero = _fixed(d, p, nfi["cur_dec"], nfi["cur_grp"], nfi["cur_sizes"], True)
        neg = neg and not iszero
        return (nfi["cur_neg"] if neg else nfi["cur_pos"]).replace("n", t)
    if u == "N":
        p = 2 if p is None else p
        t, iszero = _fixed(d, p, dec, grp, nfi["sizes"], True)
        neg = neg and not iszero
        return nfi["neg_pat"].replace("n", t) if neg else t
    if u == "F":
        p = 2 if p is None else p
        t, iszero = _fixed(d, p, dec, "", nfi["sizes"], False)
        return ("-" + t) if neg and not iszero else t
    if u == "P":
        p = 2 if p is None else p
        t, iszero = _fixed(d * 100, p, nfi["pct_dec"], nfi["pct_grp"], nfi["pct_sizes"], True)
        neg = neg and not iszero
        return (nfi["pct_neg"] if neg else nfi["pct_pos"]).replace("n", t)
    if u == "E":
        p = 6 if p is None else p
        digs, e = _sci_digits(abs(d), p + 1)
        mant = digs[0] + (dec + digs[1:] if p else "")
        if d == 0:
            e = 0
        s = f"{mant}{letter}{'+' if e >= 0 else '-'}{abs(e):03d}"
        return ("-" + s) if neg and d != 0 else s
    if u in "GR":
        if p == 0:
            p = None
        if u == "R" or (p is None and u == "G"):
            dd = abs(_shortest(x))
            if dd == 0:
                return "0"
            e = dd.adjusted()
            digs = "".join(ch for ch in f"{dd.scaleb(-e).normalize():f}" if ch != ".").rstrip("0") or "0"
            if e > 15 or e < -4:  # 1E+15 is plain (measured); beyond 1E+15 is the scientific form
                mant = digs[0] + (dec + digs[1:] if len(digs) > 1 else "")
                s = f"{mant}E{'+' if e >= 0 else '-'}{abs(e):02d}"
            else:
                s = _plain(digs, e, dec)
            return ("-" + s) if neg else s
        pp = p if p else 15
        dd = abs(d)
        if dd == 0:
            return "0"
        digs, e = _sci_digits(dd, pp)
        digs = digs.rstrip("0") or "0"
        if e >= pp or e < -4:
            mant = digs[0] + (dec + digs[1:] if len(digs) > 1 else "")
            s = f"{mant}E{'+' if e >= 0 else '-'}{abs(e):02d}"
        else:
            s = _plain(digs, e, dec)
        return ("-" + s) if neg else s
    if u in "DX":
        if d != d.to_integral_value():
            raise NumError(INTEGER_EXPECTED)
        n = int(d)
        if u == "D":
            s = str(abs(n)).rjust(p or 0, "0")
            return ("-" + s) if n < 0 else s
        if n < 0:
            n += 1 << 64  # two's complement: -1 is FFFFFFFFFFFFFFFF
        s = f"{n:X}" if letter == "X" else f"{n:x}"
        return s.rjust(p or 0, "0")
    raise NumError("Format specifier was invalid.")


# ------------------------------------------------------------------ custom formats

def _split_sections(fmt: str) -> list:
    secs, cur, i, q = [], [], 0, None
    while i < len(fmt):
        ch = fmt[i]
        if q:
            cur.append(ch)
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
            cur.append(ch)
        elif ch == "\\" and i + 1 < len(fmt):
            cur.append(ch + fmt[i + 1])
            i += 1
        elif ch == ";":
            secs.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    secs.append("".join(cur))
    return secs


def _custom(x: float, fmt: str, nfi: dict) -> str:
    d = _dec(x)
    secs = _split_sections(fmt)
    neg = d < 0

    def pick(is_zero):
        if len(secs) == 1:
            return secs[0], False
        if len(secs) == 2:
            return (secs[1], True) if neg and not is_zero else (secs[0], False)
        return (secs[2], False) if is_zero else ((secs[1], True) if neg else (secs[0], False))

    tmpl, own = pick(False)
    text, is_zero = _render(d, tmpl, nfi, own)
    if is_zero and len(secs) == 3:
        text, _ = _render(d, secs[2], nfi, False)
    elif is_zero and len(secs) == 2:
        text, _ = _render(d, secs[0], nfi, False)
    if neg and not own and not is_zero:
        text = "-" + text
    return text


def _tokenize(sec: str, dec: str) -> list:
    toks = []
    i = 0
    while i < len(sec):
        ch = sec[i]
        if ch in "'\"":
            e = sec.find(ch, i + 1)
            e = len(sec) if e < 0 else e
            toks.append(("lit", sec[i + 1:e]))
            i = e + 1
        elif ch == "\\" and i + 1 < len(sec):
            toks.append(("lit", sec[i + 1]))
            i += 2
        elif ch in "0#":
            toks.append(("dig", ch))
            i += 1
        elif ch == ",":
            toks.append(("comma", ","))
            i += 1
        elif ch == ".":
            toks.append(("dot", "."))
            i += 1
        elif ch == "%":
            toks.append(("pct", "%"))
            i += 1
        elif ch == "‰":
            toks.append(("pml", "‰"))
            i += 1
        elif ch in "eE" and i + 1 < len(sec) and sec[i + 1] in "+-" and i + 2 < len(sec) and sec[i + 2] == "0":
            j = i + 2
            while j < len(sec) and sec[j] == "0":
                j += 1
            toks.append(("exp", (ch, sec[i + 1], j - i - 2)))
            i = j
        else:
            toks.append(("lit", ch))
            i += 1
    return toks


def _render(d: Decimal, sec: str, nfi: dict, own_neg: bool) -> Tuple[str, bool]:
    dec, grp = nfi["dec"], nfi["grp"]
    toks = _tokenize(sec, dec)
    dig_idx = [k for k, t in enumerate(toks) if t[0] == "dig"]
    first_dig = dig_idx[0] if dig_idx else None
    dot_idx = next((k for k, t in enumerate(toks) if t[0] == "dot"), None)
    # trailing commas (after the last digit placeholder before the point) scale by 1000 each
    intend = dot_idx if dot_idx is not None else len(toks)
    last_int_dig = max([k for k in dig_idx if k < intend], default=None)
    trailing = 0
    if last_int_dig is not None:
        k = last_int_dig + 1
        while k < intend and toks[k][0] == "comma":
            trailing += 1
            k += 1
    use_group = False
    if first_dig is not None:
        for k, t in enumerate(toks):
            if t[0] == "comma" and k > first_dig and (last_int_dig is not None and k < last_int_dig):
                use_group = True
    with localcontext() as ctx:
        ctx.prec = _PREC
        val = d
        if any(t[0] == "pct" for t in toks):
            val *= 100
        if any(t[0] == "pml" for t in toks):
            val *= 1000
        val = val.scaleb(-3 * trailing)
    expt = next((t[1] for t in toks if t[0] == "exp"), None)
    int_slots = [t for k, t in enumerate(toks) if t[0] == "dig" and (dot_idx is None or k < dot_idx)]
    frac_slots = [t for k, t in enumerate(toks) if t[0] == "dig" and dot_idx is not None and k > dot_idx]
    req_int = sum(1 for t in int_slots if t[1] == "0")
    fplaces = len(frac_slots)
    absval = abs(val)
    if expt:
        return _render_scientific(toks, absval, expt, int_slots, frac_slots, req_int, fplaces, dot_idx, nfi)
    r = _round(absval, fplaces)
    ip, _, fp = f"{r:f}".partition(".")
    fp = (fp + "0" * fplaces)[:fplaces]
    iszero = r == 0
    ip = ip.lstrip("0").rjust(req_int, "0")
    # '#' fraction slots drop trailing zeros
    fl = list(fp)
    for idx in range(len(frac_slots) - 1, -1, -1):
        if frac_slots[idx][1] == "#" and fl and fl[idx] == "0":
            fl[idx] = None
        else:
            break
    fl = [c for c in fl if c is not None]
    grouped = _group(ip, nfi["sizes"], grp) if use_group else ip
    out = []
    emitted_int = False
    for k, t in enumerate(toks):
        if t[0] == "dig":
            if dot_idx is not None and k > dot_idx:
                continue
            if not emitted_int:
                out.append(grouped)
                emitted_int = True
        elif t[0] == "comma":
            continue
        elif t[0] == "dot":
            if fl:
                out.append(dec + "".join(fl))
        elif t[0] == "pct":
            out.append("%")
        elif t[0] == "pml":
            out.append("‰")
        else:
            out.append(t[1])
    return "".join(out), iszero


def _render_scientific(toks, absval, expt, int_slots, frac_slots, req_int, fplaces, dot_idx, nfi):
    dec = nfi["dec"]
    n_int = max(len(int_slots), 1)
    with localcontext() as ctx:
        ctx.prec = _PREC
        if absval == 0:
            e = 0
            m = Decimal(0)
        else:
            e = absval.adjusted() - (n_int - 1)
            m = _round(absval.scaleb(-e), fplaces)
            if m >= Decimal(10) ** n_int:
                e += 1
                m = _round(absval.scaleb(-e), fplaces)
    ip, _, fp = f"{m:f}".partition(".")
    fp = (fp + "0" * fplaces)[:fplaces]
    iszero = m == 0
    es = str(abs(e)).rjust(expt[2], "0")
    esign = "-" if e < 0 else ("+" if expt[1] == "+" else "")
    mant_int = ip.rjust(req_int, "0")
    # drop optional trailing fraction zeros for '#'
    fl = list(fp)
    for idx in range(len(frac_slots) - 1, -1, -1):
        if frac_slots[idx][1] == "#" and fl and fl[idx] == "0" and all(c == "0" for c in fl[idx:]):
            fl = fl[:idx]
    out = []
    placed_int = False
    for t in toks:
        if t[0] == "dig" and not placed_int:
            out.append(mant_int)
            placed_int = True
        elif t[0] in ("dig", "comma"):
            pass
        elif t[0] == "dot":
            out.append(dec if fl else "")
        elif t[0] == "exp":
            out.append(t[1][0] + esign + es)
        elif t[0] == "pct":
            out.append("%")
        elif t[0] == "pml":
            out.append("‰")
        else:
            out.append(t[1])
    s = "".join(out)
    if fl:
        s = s.replace(dec, dec + "".join(fl), 1)
    return s, iszero


# ------------------------------------------------------------------ Number.FromText(text, culture)

def parse_culture_text(text: str, nfi: dict) -> Optional[float]:
    """Number.FromText for the culture: a double, None for a text of spaces only, NumError when it is not a number.

    Rule (measured): .NET Double.Parse with Float, AllowThousands, AllowCurrencySymbol, AllowParentheses and
    AllowTrailingSign. A group separator is accepted anywhere in the digits (1,5 -> 15), a trailing % divides by 100,
    the symbol infinity and the culture's NaN text are read. A group or decimal separator of the currency pattern is
    tried when the number separators do not match."""
    s = text.strip(" ")
    if s == "":
        return None
    if s == nfi["nan"]:
        return float("nan")
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip(" ")
    cur = nfi["cur_pos"].replace("n", "").strip(" ")
    pct = False
    if s.endswith("%"):
        pct = True
        s = s[:-1].strip(" ")
    signed = False
    if s and s[0] in "+-":
        signed = True
        if s[0] == "-":
            neg = True
        s = s[1:].strip(" ")
    if cur and s.startswith(cur):
        s = s[len(cur):].strip("  ")
    if cur and s.endswith(cur):
        s = s[:-len(cur)].strip("  ")
    if not signed and s and s[0] in "+-":
        if s[0] == "-":
            neg = True
        s = s[1:].strip(" ")
    if s.endswith("-"):
        neg = True
        s = s[:-1].strip(" ")
    elif s.endswith("+"):
        s = s[:-1].strip(" ")
    if s == _INFINITY:
        return -math.inf if neg else math.inf

    def attempt(grp: str, dec: str):
        grpset = grp + (" " if grp == " " else "")
        if grpset:
            m = re.fullmatch(r"((?:[0-9][0-9" + re.escape(grpset) + r"]*)?)(?:" + re.escape(dec)
                             + r"([0-9]*))?(?:[eE]([+-]?[0-9]+))?", s)
        else:
            m = re.fullmatch(r"([0-9]*)(?:" + re.escape(dec) + r"([0-9]*))?(?:[eE]([+-]?[0-9]+))?", s)
        if not m:
            return None
        ip = re.sub("[" + re.escape(grpset) + "]", "", m.group(1) or "") if grpset else (m.group(1) or "")
        fp = m.group(2) or ""
        if ip == "" and fp == "":
            return None
        return ip, fp, m.group(3)

    got = attempt(nfi["grp"], nfi["dec"]) or attempt(nfi["cur_grp"], nfi["cur_dec"])
    if got is None:
        raise NumError(NOT_A_NUMBER)
    ip, fp, ex = got
    value = float(f"{ip or '0'}.{fp or '0'}e{ex or 0}")
    if pct:
        value /= 100
    return -value if neg else value


# ------------------------------------------------------------------ legacy en-US text restyled for a culture

# The 43 formats measured for every one of the 28 cultures (Power BI's answers). A measured format that the legacy
# en-US code does not answer (the scientific and per-mille custom forms, quoted literals, the currency symbol in a
# custom format) is answered by the measured rules above, never refused, so the measured cells stay equal.
MEASURED_FORMATS = frozenset([
    "C", "C0", "C3", "P", "P1", "P0", "N", "N2", "N0", "N5", "E", "E3", "E0", "F", "F2", "F0", "G", "G3", "G10", "D",
    "D5", "X", "x4", "R", "#,0.00", "0.00", "#,##0", "0.###", "0%", "0.0%", "0.0E+0", "0.###E+0", "00000",
    "#.##;(#.##)", "(0.00)", "$#,0.00", "0.00 'u'", "#,##0;-#,##0;zero", "#,#", "0,", "0.0\u2030", "\u00a4#,0.00",
    "#,0.00 \u00a4"])

_TOKEN = re.compile(r"[0-9.,]*[0-9][0-9.,]*")  # the digits of one number, with its separators
_LETTER = re.compile(r"([A-Za-z])(\d{0,2})")


def _restyle_token(token: str, dec: str, grp: str, sizes) -> str:
    """One number token of legacy en-US text (digits, a '.', and ',' group marks) in the culture's separators."""
    ip, sep, fp = token.partition(".")
    digits = ip.replace(",", "")
    body = _group(digits, sizes, grp) if "," in ip else digits
    return body + (dec + fp if sep else "")


def transform_en(en: str, fmt, nfi: dict) -> str:
    """The culture's text for a legacy en-US text of the same format: the digits, rounding and refusals come from
    the legacy code (the authority); only the separators and the currency / percent / negative patterns change."""
    if en == "NaN":
        return nfi["nan"]
    if en in (_INFINITY, "-" + _INFINITY):
        return en
    m = _LETTER.fullmatch(fmt) if fmt else None
    letter = m.group(1).upper() if m else None
    if letter == "N":
        neg = en.startswith("-")
        token = _TOKEN.search(en).group(0)
        body = _restyle_token(token, nfi["dec"], nfi["grp"], nfi["sizes"])
        return nfi["neg_pat"].replace("n", body) if neg else body
    if letter == "C":
        neg = en.startswith("(")
        token = _TOKEN.search(en).group(0)
        body = _restyle_token(token, nfi["cur_dec"], nfi["cur_grp"], nfi["cur_sizes"])
        return (nfi["cur_neg"] if neg else nfi["cur_pos"]).replace("n", body)
    if letter == "P":
        neg = en.startswith("-")
        token = _TOKEN.search(en).group(0)
        body = _restyle_token(token, nfi["pct_dec"], nfi["pct_grp"], nfi["pct_sizes"])
        return (nfi["pct_neg"] if neg else nfi["pct_pos"]).replace("n", body)
    grp = "" if letter == "F" else nfi["grp"]
    return _TOKEN.sub(lambda t: _restyle_token(t.group(0), nfi["dec"], grp, nfi["sizes"]), en)
