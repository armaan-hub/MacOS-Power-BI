"""Number.FromText rules for ten cultures (FIX10 item 1), each rule backed by a measured Power BI answer.

Measured on 2026-12-09 (Number.FromText and Table.TransformColumnTypes give the same answers for every text).
Sources: the 136 texts per culture in the saved answers (tests/pq_fix10_answers.json) and the rules of
CULT1 section 1 (decimal and group separators, negative forms, percent, currency, exponent, white space,
special values).

``scan`` returns one of:

* ``("null",)`` for an empty or white-space-only text (Power BI gives null),
* ``("nan",)`` / ``("inf", sign)`` for the culture's NaN text and the infinity symbol,
* ``("num", negative, body, percent)`` where body is a plain literal such as ``1234.5`` or ``1.5e+3``,
* ``None`` when the text is not a number (DataFormat.Error),
* raises ``Unmeasured`` for a shape whose combination was never measured (the caller refuses it).

Group separators are accepted between digits (and after the last digit), never before the first digit and never
after the decimal separator. ``.5`` is the same as ``0.5`` where the culture's decimal separator is ``.``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

TRIM = ("\t\n\x0b\x0c\r\x85 \xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
        "\u2028\u2029\u202f\u205f\u3000")  # FIX10c: every Unicode white space that Power BI trims (measured in probes_4);
# U+001C..U+001F and U+200B are not trimmed (DataFormat.Error)
PERCENT_GAP = " \xa0\u202f\u2009"  # measured before the percent sign: space, NBSP, NNBSP, THIN SPACE
_DIGITS = frozenset("0123456789")


class Unmeasured(Exception):
    """A shape whose combination of parts Power BI was never measured on: refused, never guessed."""


@dataclass(frozen=True)
class Rules:
    dec: str
    groups: str
    currency: str
    nan_texts: Tuple[str, ...]


RULES = {
    # ar-AE: en-US number rules with Latin digits; currency symbol is "د.إ." followed by RLM U+200F.
    "ar-AE": Rules(".", ",", "د.إ.‏", ("ليس رقمًا",)),
    "en-AE": Rules(".", ",", "AED", ("NaN",)),  # FIX18: the text "AED", case sensitive (not the dirham sign)
    "en-GB": Rules(".", ",", "£", ("NaN",)),  # FIX18: the pound sign only
    "en-IN": Rules(".", ",", "₹", ("NaN",)),
    "fr-FR": Rules(",", " ", "€", ("NaN",)),  # the group separator is U+202F only
    "es-ES": Rules(",", ".", "€", ("NaN",)),
    "it-IT": Rules(",", ".", "€", ("NaN",)),
    "pt-BR": Rules(",", ".", "R$", ("NaN",)),
    "ru-RU": Rules(",", "  ", "₽", ("не число",)),  # group: NBSP and an ordinary space (not U+202F)
    "tr-TR": Rules(",", ".", "₺", ("NaN",)),
    "ja-JP": Rules(".", ",", "¥", ("NaN",)),
    "zh-CN": Rules(".", ",", "¥", ("NaN",)),
}

def is_ruled(culture: str) -> bool:
    return culture in RULES


def is_blank(text: str) -> bool:
    return text.strip(TRIM) == ""


_EXP = re.compile(r"[eE]([+-]?)([0-9]+)")

# Measured skeletons (see _skeleton): N number body, L lead sign, M sign between parts, T trailing sign, P percent,
# C currency, S space run, O open parenthesis, X close parenthesis. Each entry names the cultures where Power BI
# was measured on that shape (fr-FR, pt-BR, zh-CN, tr-TR, ar-AE from probes_1..3 of FIX10b; the rest from the battery).
_ALL = frozenset(RULES)
_CUR_SIGNED = frozenset({"fr-FR", "pt-BR", "zh-CN", "tr-TR", "ar-AE"})
_FOUR = frozenset({"es-ES", "ja-JP", "ru-RU", "en-IN", "en-GB", "en-AE"})  # FIX10c: probes_4 answered these shapes for these cultures
ALLOWED = {
    "N": _ALL, "LN": _ALL, "NT": _ALL, "NST": _ALL, "ONX": _ALL,
    "NP": _ALL, "NSP": _ALL, "PN": _ALL,
    "ONSX": frozenset({"fr-FR"}) | _FOUR,
    "NC": _ALL, "NSC": _ALL, "CN": _ALL, "CSN": _ALL,
    "PSN": frozenset({"tr-TR"}), "PMN": frozenset({"fr-FR", "tr-TR"}) | _FOUR, "LPN": frozenset({"fr-FR", "tr-TR"}) | _FOUR,
    "LNP": frozenset({"fr-FR"}) | _FOUR, "NPT": frozenset({"fr-FR"}) | _FOUR, "CNP": frozenset({"fr-FR", "ar-AE", "en-GB"}), "CSNP": frozenset({"en-AE"}),
    "CNT": frozenset({"en-GB"}), "NMSC": frozenset({"en-AE"}),
    "NTP": frozenset({"fr-FR"}),
    "CMN": _CUR_SIGNED | _FOUR, "CSMN": frozenset({"fr-FR", "pt-BR", "zh-CN", "ar-AE", "en-AE"}),
    "LCN": _CUR_SIGNED | _FOUR, "LCSN": frozenset({"fr-FR", "pt-BR", "ar-AE", "en-AE"}),
    "LNC": frozenset({"fr-FR"}) | _FOUR, "LNSC": frozenset({"fr-FR", "ar-AE", "en-AE"}),
    "CSNT": frozenset({"ar-AE", "en-AE"}), "CSNSP": frozenset({"ar-AE"}),
    "NCT": frozenset({"fr-FR", "tr-TR"}), "NSCT": frozenset({"fr-FR", "pt-BR", "ar-AE"}),
    "NMC": frozenset({"pt-BR", "zh-CN", "ar-AE"}), "NSMC": frozenset({"fr-FR"}),
    "OCNX": frozenset({"fr-FR", "pt-BR", "zh-CN", "ar-AE", "en-GB"}), "ONSCX": frozenset({"fr-FR", "ar-AE"}) | _FOUR,
    "OCSNX": frozenset({"ar-AE", "en-AE"}),
    "CONX": frozenset({"pt-BR", "ar-AE"}), "NSCST": frozenset({"ar-AE"}),
}
# Exponent (E3, E-2) allowed after the skeleton only where measured.
EXP_ALLOWED = {
    "N": _ALL, "NP": frozenset({"fr-FR"}) | _FOUR, "LN": frozenset({"fr-FR"}) | _FOUR,
    "NT": frozenset({"fr-FR"}) | _FOUR, "ONX": frozenset({"fr-FR"}) | _FOUR, "CSN": frozenset({"ar-AE", "en-AE"}),
    "NSC": frozenset({"ar-AE"}), "LNSC": frozenset({"ar-AE"}),
    "NSP": frozenset({"fr-FR"}), "LNP": frozenset({"fr-FR"}), "NPT": frozenset({"fr-FR"}),
    "CN": frozenset({"fr-FR"}), "NC": frozenset({"fr-FR"}), "PN": frozenset({"fr-FR"}), "NTP": frozenset({"fr-FR"}),
}
# Measured errors (DataFormat.Error): a skeleton listed here is an error, never a value.
ERROR_SKELETONS = frozenset({"LS", "OS", "NX", "NSX", "ON", "NPC", "ONPX", "OPN", "CNPX"})


# FIX18b/FIX19: measured shape verdicts per culture (number_shape_verdicts.py, generated from the Power BI answers).
# The key is the shape with its sign characters ("L+" lead plus, "T-" trailing minus, "P" percent, "S" space,
# "N" number, "C" symbol, "O"/"X" parentheses). A shape in ERROR_SHAPES is DataFormat.Error; one in VALUE_SHAPES is a
# value with the sign and percent of its tokens. Any other shape keeps the rules below.
from .number_shape_verdicts import ERROR_SHAPES as _MEASURED_ERROR_SHAPES, VALUE_SHAPES as _MEASURED_VALUE_SHAPES

# FIX18b/FIX19: TAB between tokens reads as one space (measured for these fourteen cultures)
_TAB_CULTURES = ("en-GB", "en-AE", "en-US", "de-DE", "en-IN", "fr-FR", "es-ES", "it-IT", "pt-BR", "ru-RU", "tr-TR",
                 "ja-JP", "zh-CN", "ar-AE")

def _gap_before_percent(seg: str, i: int) -> bool:
    """A non-ASCII gap (NBSP, NNBSP, THIN SPACE) is measured only directly before a percent sign."""
    k = i
    while k < len(seg) and (seg[k] == " " or seg[k] in PERCENT_GAP):
        k += 1
    return k < len(seg) and seg[k] == "%"


def _prefix_symbols(seg: str, cur: str):
    """Symbols of the text before the number body: lead sign, opening parenthesis, percent, currency, spaces."""
    out, chars, i = [], [], 0
    while i < len(seg):
        ch = seg[i]
        if cur and seg.startswith(cur, i):
            out.append(("C", cur)); i += len(cur); continue
        if ch in "+-":
            out.append(("L" if i == 0 else "M", ch)); i += 1; continue
        if ch == "(":
            out.append(("O", ch)); i += 1; continue
        if ch == "%":
            out.append(("P", ch)); i += 1; continue
        if ch == " " or (ch in PERCENT_GAP and _gap_before_percent(seg, i)):
            out.append(("S", ch)); i += 1; continue
        return None
    return out


def _suffix_symbols(seg: str, cur: str):
    """Symbols of the text after the number body: percent, currency, trailing sign, closing parenthesis, spaces."""
    out, i = [], 0
    while i < len(seg):
        ch = seg[i]
        if cur and seg.startswith(cur, i):
            out.append(("C", cur)); i += len(cur); continue
        if ch in "+-":
            out.append(("T", ch)); i += 1; continue
        if ch == ")":
            out.append(("X", ch)); i += 1; continue
        if ch == "%":
            out.append(("P", ch)); i += 1; continue
        if ch == " " or (ch in PERCENT_GAP and _gap_before_percent(seg, i)):
            out.append(("S", ch)); i += 1; continue
        return None
    return out


def _body_start(s: str, rules: Rules):
    """Index of the first digit or decimal separator outside the currency symbol (ar-AE's symbol has dots)."""
    k = 0
    while k < len(s):
        if rules.currency and s.startswith(rules.currency, k):
            k += len(rules.currency)
            continue
        if s[k] in _DIGITS or s[k] == rules.dec:
            return k
        k += 1
    return None


def _sign_before_currency(symbols):
    """A trailing sign followed (after spaces) by the currency symbol is a middle sign: "5 -€", "5-R$"."""
    out = list(symbols)
    for idx, sym in enumerate(out):
        if sym[0] == "T":
            nxt = [x[0] for x in out[idx + 1:] if x[0] != "S"]
            if nxt[:1] == ["C"]:
                out[idx] = ("M", sym[1])
    return out


def _merge_spaces(symbols):
    merged = []
    for sym in symbols:
        if sym[0] == "S" and merged and merged[-1][0] == "S":
            continue
        merged.append(sym)
    return merged


def _measured_value(ints, frac, symbols, exp_sign="", exp_digits=""):
    negative = any(sym in (("L", "-"), ("M", "-"), ("T", "-"), ("O", "(")) for sym in symbols)
    percent = any(sym[0] == "P" for sym in symbols)
    body = ("".join(ints) or "0") + ("." + "".join(frac) if frac else "")
    if exp_digits:
        body += "e" + exp_sign + exp_digits  # FIX18c: an exponent number keeps its plain shape's verdict
    return ("num", negative, body, percent)


# FIX19: the legacy cultures (en-US, de-DE) are read here for their measured shapes only; any other text is left to
# the legacy parser in number.py (MISS).
_LEGACY_RULES = {"en-US": Rules(".", ",", "$", ("NaN",)), "de-DE": Rules(",", ".", "€", ("NaN",))}
MISS = object()


def _parts(text: str, culture: str):
    """The shape of a number text: None when there is no number body or the parts are not a shape, else
    (key, symbols, ints, frac, exp_sign, exp_digits, has_exp, skeleton). key keeps the sign characters."""
    rules = RULES.get(culture) or _LEGACY_RULES[culture]
    s = text.strip(TRIM)
    if culture in _TAB_CULTURES:
        s = s.replace("\t", " ")  # FIX18b: a TAB between tokens reads as one space (measured)
    start = _body_start(s, rules)
    if start is None:
        return None
    n = len(s)
    ints, frac, seen_dec, k = [], [], False, start
    while k < n:
        ch = s[k]
        if ch in _DIGITS:
            (frac if seen_dec else ints).append(ch)
        elif ch == rules.dec and not seen_dec:
            seen_dec = True
        elif ch in rules.groups and not seen_dec and ints and (
                k + 1 == n or s[k + 1] in _DIGITS or s[k + 1] in (rules.dec, "e", "E", "+", "-") or s[k + 1] in rules.groups):
            pass  # group separator between digits or before the decimal separator (FIX10c: not before a symbol)
        else:
            break
        k += 1
    if not ints and not frac:
        return None
    exp = _EXP.match(s, k)
    exp_sign, exp_digits = "", ""
    if exp:
        exp_sign, exp_digits = exp.group(1), exp.group(2)
        k = exp.end()
    pre = _prefix_symbols(s[:start], rules.currency)
    suf = _suffix_symbols(s[k:], rules.currency)
    if pre is None or suf is None:
        return None  # a character that is not part of any measured shape: DataFormat.Error
    pre, suf = _merge_spaces(pre), _sign_before_currency(_merge_spaces(suf))
    symbols = pre + [("N", "")] + suf
    if exp:
        # FIX19b: an exponent number takes the shape of its plain number (the same digits without the exponent)
        plain = _parts(s[:exp.start()] + s[exp.end():], culture)
        if plain is None:
            return None
        return (plain[0], plain[1], ints, frac, exp_sign, exp_digits, True, plain[7])
    at = len(pre)  # the number token; the space right after it, before a trailing sign, is a group space for ru-RU
    if " " in rules.groups and frac and len(symbols) > at + 2 and symbols[at + 1][0] == "S" and symbols[at + 2][0] in ("T", "M"):
        del symbols[at + 1]  # FIX19b (ru-RU, measured): read as the integer body does ("5 +" and "12,5 +" share a shape)
    skel = "".join(sym[0] for sym in symbols)
    key = " ".join(sym[0] + (sym[1] if sym[0] in "LMT" else "") for sym in symbols)
    return (key, symbols, ints, frac, exp_sign, exp_digits, bool(exp), skel)


def measured_value(text: str, culture: str):
    """FIX19: en-US and de-DE. The Power BI answer for a text whose shape was measured (None is DataFormat.Error),
    or MISS when the shape was not measured and the legacy parser decides."""
    p = _parts(text, culture)
    if p is None:
        return MISS
    key, symbols, ints, frac, exp_sign, exp_digits = p[:6]
    if key in _MEASURED_ERROR_SHAPES.get(culture, ()):
        return None
    if key in _MEASURED_VALUE_SHAPES.get(culture, ()):
        return _measured_value(ints, frac, symbols, exp_sign, exp_digits)
    return MISS


def scan(text: str, culture: str):
    rules = RULES[culture]
    s = text.strip(TRIM)
    if s == "":
        return ("null",)
    if s in rules.nan_texts:
        return ("nan",)
    if s == "∞":
        return ("inf", 1)
    if s == "-∞":
        return ("inf", -1)
    p = _parts(text, culture)
    if p is None:
        return None
    key, symbols, ints, frac, exp_sign, exp_digits, exp, skel = p
    if key in _MEASURED_ERROR_SHAPES.get(culture, ()):  # FIX18b/18c: measured DataFormat.Error (an exponent keeps it)
        return None
    if key in _MEASURED_VALUE_SHAPES.get(culture, ()):  # FIX18b/18c: measured value
        return _measured_value(ints, frac, symbols, exp_sign, exp_digits)
    if symbols[0] == ("L", "+") and len(symbols) > 1 and symbols[1][0] == "P":
        return None  # FIX18b (measured): "+%5" is DataFormat.Error in every rule culture
    signs = [sym for sym in symbols if sym[0] in "LMT"]
    if len(signs) > 1:
        return None  # two signs: measured error ("1+-", "+1+")
    if skel in ERROR_SKELETONS or ("O" in skel and signs) or ("X" in skel and "O" not in skel):
        return None
    if skel.startswith("LS") or skel.startswith("OS"):
        return None
    if "O" in skel and "X" not in skel:
        return None
    if "PC" in skel.replace("S", ""):
        return None  # measured: "12%€" and "5 % ar" are errors
    if skel == "NTP" and not exp:
        raise Unmeasured("trailing sign before a percent sign without an exponent")
    if skel.count("C") > 1 and culture in ("en-GB", "en-AE"):
        return None  # FIX18 (measured): "AED AED 5" is DataFormat.Error
    if skel.count("O") > 1 or skel.count("X") > 1:
        return None  # measured: "((1))" is an error
    if skel.count("P") > 1:
        return None  # measured: "%%12" and "12%%" are errors
    if "P" in skel and "O" in skel:
        return None  # measured: "(12%)" is an error
    trailing_plus = any(sym == ("T", "+") for sym in symbols)
    if trailing_plus and "P" in skel:
        return None  # measured: "12%+" is an error
    if trailing_plus and "C" in skel:
        raise Unmeasured("trailing plus with a currency symbol")
    gate = ALLOWED.get(skel)
    if gate is None or culture not in gate:
        raise Unmeasured("number text shape " + skel)
    if exp:
        egate = EXP_ALLOWED.get(skel)
        if egate is None or culture not in egate:
            raise Unmeasured("exponent with the shape " + skel)
    negative = any(sym == ("L", "-") or sym == ("M", "-") or sym == ("T", "-") for sym in symbols) or "O" in skel
    percent = "P" in skel
    int_part = "".join(ints) or "0"
    body = int_part + ("." + "".join(frac) if frac else "")
    if exp:
        body += "e" + exp_sign + exp_digits
    return ("num", negative, body, percent)
