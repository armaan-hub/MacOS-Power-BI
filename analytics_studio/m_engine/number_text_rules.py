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

WHITE = " \t\n\r  　"  # trimmed around the text (measured: space, NBSP, NNBSP, ideographic, tab, LF)
PERCENT_GAP = "   "  # measured before the percent sign: space, NBSP, NNBSP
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

_EXP = re.compile(r"[eE]([+-]?)([0-9]+)")


def is_ruled(culture: str) -> bool:
    return culture in RULES


def is_blank(text: str) -> bool:
    return text.strip(WHITE) == ""


def scan(text: str, culture: str):
    rules = RULES[culture]
    s = text.strip(WHITE)
    if s == "":
        return ("null",)
    if s in rules.nan_texts:
        return ("nan",)
    if s == "∞":
        return ("inf", 1)
    if s == "-∞":
        return ("inf", -1)
    n = len(s)
    pos = 0
    lead_sign = paren = pct_before = cur_before = False
    negative = False
    if s[0] in "+-":
        lead_sign, negative, pos = True, s[0] == "-", 1
    elif s[0] == "(":
        paren, negative, pos = True, True, 1
    if pos < n and s[pos] == "%":
        if lead_sign or paren:
            raise Unmeasured("percent sign before the number with a sign or parenthesis")
        pct_before, pos = True, pos + 1
    if rules.currency and s.startswith(rules.currency, pos):
        cur_before = True
        pos += len(rules.currency)
        if pos < n and s[pos] == " ":
            pos += 1
    # body: digits with group separators (between digits), at most one decimal separator
    ints, frac, seen_dec, ndig = [], [], False, 0
    k = pos
    while k < n:
        ch = s[k]
        if ch in _DIGITS:
            (frac if seen_dec else ints).append(ch)
            ndig += 1
        elif ch == rules.dec and not seen_dec:
            seen_dec = True
        elif ch in rules.groups and not seen_dec and ints:
            pass
        else:
            break
        k += 1
    if not ints and not frac:
        return None
    exp_sign, exp_digits = "", ""
    m = _EXP.match(s, k)
    if m:
        exp_sign, exp_digits = m.group(1), m.group(2)
        k = m.end()
    # suffix, in this order: percent (space, NBSP or NNBSP allowed before it), currency (one ASCII space allowed),
    # trailing sign (one ASCII space allowed), closing parenthesis
    rest = s[k:]
    pct_after = cur_after = trail_sign = closed = False
    sign_char = ""
    t = rest.lstrip(PERCENT_GAP)
    if rest and t.startswith("%"):
        pct_after, rest = True, t[1:]
    if not pct_after:
        t = rest[1:] if rest.startswith(" ") else rest
        if rules.currency and t.startswith(rules.currency):
            cur_after, rest = True, t[len(rules.currency):]
    t = rest[1:] if rest.startswith(" ") else rest
    if t[:1] in ("+", "-") and not (lead_sign or paren):
        trail_sign, sign_char, rest = True, t[0], t[1:]
    if paren and rest.startswith(")"):
        closed, rest = True, rest[1:]
    if rest:
        return None  # not a number: measured errors such as "12%%", "(1.5)" in fr-FR, "5<NBSP>€"
    if paren and not closed:
        return None
    if (lead_sign or paren) and trail_sign:
        return None
    if cur_before and cur_after:
        return None
    if pct_before and pct_after:
        return None  # measured: "12%%" is an error
    percent = pct_before or pct_after
    exponent = bool(m)
    if percent and (lead_sign or paren or trail_sign or cur_before or cur_after or exponent):
        raise Unmeasured("percent with a sign, parenthesis, currency or exponent")
    if (cur_before or cur_after) and (lead_sign or paren or trail_sign) and culture != "ar-AE":
        raise Unmeasured("currency symbol with a sign or parenthesis (measured for ar-AE only)")
    if exponent and (lead_sign or paren or trail_sign or cur_before or cur_after):
        raise Unmeasured("exponent with a sign, parenthesis or currency")
    if seen_dec and not ints and not frac:
        return None
    int_part = "".join(ints) or "0"
    body = int_part + ("." + "".join(frac) if frac else "")
    if exponent:
        body += "e" + exp_sign + exp_digits
    return ("num", negative or (trail_sign and sign_char == "-"), body, percent)
