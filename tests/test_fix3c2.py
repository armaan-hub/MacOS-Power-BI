"""Number.ToText and Number.FromText with 28 cultures against Power BI's answers (FIX3c2).

tests/pq_fix3c2_answers.json holds the measured answers: Number.ToText for 28 cultures x 43 formats x 14 values, the
en-US format grid (26 formats x 25 values) and Number.FromText for 28 cultures x 53 texts. The 26 cultures other than
en-US and de-DE are answered by analytics_studio/m_engine/number_format.py from the per-culture data in
number_culture_data.py. en-US and de-DE keep the measured code in number.py (locked by other saved answers).

Every replayed cell must be either equal to the Power BI answer or the explicit gap "is not supported by this engine
yet". The 26 new cultures have no gaps and no differences. Two groups of cells in en-US and de-DE are measured
differently by the existing code; they are listed by name in KNOWN_LEGACY_DIFFERENCES and pinned, not hidden.
"""
import json
import math
import os
import re

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_fix3c2_answers.json")
GAP = "is not supported by this engine yet"
LEGACY = ("en-US", "de-DE")
NAN_VALUES = ("Number.NaN", "(1/0)", "(-1/0)")

with open(ANSWERS, encoding="utf-8") as handle:
    DOC = json.load(handle)

# Counts pinned from the replay (see the module docstring).
TO_TEXT_CELLS = 16856
TO_TEXT_EQUAL = 16678
TO_TEXT_GAP = 136            # en-US and de-DE custom formats the legacy code refuses (68 each)
TO_TEXT_KNOWN_DIFFERENT = 42  # en-US and de-DE, see KNOWN_LEGACY_DIFFERENCES (21 each)
GRID_CELLS = 650
GRID_EQUAL = 525
GRID_GAP = 125
FROM_TEXT_CELLS = 1484
FROM_TEXT_EQUAL = 1484

_WRAP = 'let r = try (%s) in if r[HasError] then "ERR:" & r[Error][Message] else Text.From(r[Value], "en-US")'


def _q(text):
    return '"' + text.replace('"', '""') + '"'


def _outcome(expr):
    """The text the engine gives for the expression: the value text, 'NULL', or 'ERR:' + the message."""
    got = evaluate_to_text(_WRAP % expr)
    if got == "V:null":
        return "NULL"
    match = re.fullmatch(r'V:text:"(.*)"', got, re.S)
    assert match, got
    return match.group(1).replace('""', '"')


def _as_float(text):
    special = {"∞": math.inf, "-∞": -math.inf, "+Infinity": math.inf, "-Infinity": -math.inf,
               "NaN": math.nan}
    if text in special:
        return special[text]
    return float(text)


def _known_legacy_difference(culture, fmt, value):
    """Why the existing en-US / de-DE code differs from the measured answer, or None."""
    if culture in LEGACY and fmt in ("D", "D5", "X", "x4") and value in NAN_VALUES:
        return "measured: an integer format of NaN or infinity is an error; the legacy code writes NaN or the symbol"
    if culture in LEGACY and fmt == "#,##0;-#,##0;zero" and value == "0.000123":
        return "measured: a value that rounds to zero takes the third section; the legacy code does not"
    if culture in LEGACY and fmt == "0,":
        return "measured: each trailing comma divides by 1000; the legacy code does not scale"
    return None


def _measured(culture, fmt, value):
    index = DOC["values"].index(value)
    return DOC["to_text"][culture][fmt][index]


def _replay_to_text():
    counts = {"equal": 0, "gap": 0, "different": 0, "known": 0}
    bad = []
    for culture, formats in DOC["to_text"].items():
        for fmt, outs in formats.items():
            for value, expected in zip(DOC["values"], outs):
                got = _outcome(f"Number.ToText({value}, {_q(fmt)}, {_q(culture)})")
                if GAP in got:
                    counts["gap"] += 1
                elif got == expected:
                    counts["equal"] += 1
                elif _known_legacy_difference(culture, fmt, value):
                    counts["known"] += 1
                else:
                    counts["different"] += 1
                    bad.append((culture, fmt, value, expected, got))
    return counts, bad


def test_replay_to_text_equal_or_gap_and_counts_pinned():
    counts, bad = _replay_to_text()
    assert bad == [], bad[:20]
    assert counts["different"] == 0
    assert counts["equal"] == TO_TEXT_EQUAL
    assert counts["gap"] == TO_TEXT_GAP
    assert counts["known"] == TO_TEXT_KNOWN_DIFFERENT
    assert sum(counts.values()) == TO_TEXT_CELLS


def test_new_cultures_have_no_gap_and_no_difference():
    for culture in DOC["to_text"]:
        if culture in LEGACY:
            continue
        for fmt, outs in DOC["to_text"][culture].items():
            for value, expected in zip(DOC["values"], outs):
                got = _outcome(f"Number.ToText({value}, {_q(fmt)}, {_q(culture)})")
                assert got == expected, (culture, fmt, value, expected, got)


def test_known_legacy_differences_are_exactly_the_listed_cells():
    observed = set()
    for culture in LEGACY:
        for fmt, outs in DOC["to_text"][culture].items():
            for value, expected in zip(DOC["values"], outs):
                got = _outcome(f"Number.ToText({value}, {_q(fmt)}, {_q(culture)})")
                if GAP not in got and got != expected:
                    observed.add((culture, fmt, value))
                    assert _known_legacy_difference(culture, fmt, value), (culture, fmt, value, expected, got)
    assert len(observed) == TO_TEXT_KNOWN_DIFFERENT


def test_en_us_format_grid_equal_or_gap_only():
    grid = DOC["en_us_grid"]
    equal = gap = 0
    for fmt, outs in zip(grid["formats"], grid["results"]):
        for value, expected in zip(grid["values"], outs):
            got = _outcome(f"Number.ToText({value}, {_q(fmt)}, \"en-US\")")
            if GAP in got:
                gap += 1
            else:
                assert got == expected, (fmt, value, expected, got)
                equal += 1
    assert (equal, gap) == (GRID_EQUAL, GRID_GAP)
    assert equal + gap == GRID_CELLS


def test_replay_from_text_equal_with_counts_pinned():
    equal = 0
    for culture, text, expected in DOC["from_text"]:
        got = _outcome(f"Number.FromText({_q(text)}, {_q(culture)})")
        assert GAP not in got, (culture, text)
        if expected == "NULL":
            assert got == "NULL", (culture, text, got)
        elif expected.startswith("ERR:"):
            assert got == expected, (culture, text, expected, got)
        else:
            assert not got.startswith("ERR:") and got != "NULL", (culture, text, expected, got)
            want, have = _as_float(expected), _as_float(got)
            assert have == want or (math.isnan(want) and math.isnan(have)), (culture, text, expected, got)
        equal += 1
    assert equal == FROM_TEXT_EQUAL == FROM_TEXT_CELLS


@pytest.mark.parametrize("value, fmt, culture", [
    ("1234567.891", "N2", "hi-IN"),
    ("1234567.891", "C", "hi-IN"),
    ("1234567.891", "N2", "en-IN"),
])
def test_hi_in_and_en_in_group_as_lakh(value, fmt, culture):
    expected = _measured(culture, fmt, value)
    assert _outcome(f"Number.ToText({value}, {_q(fmt)}, {_q(culture)})") == expected
    assert "12,34,567" in expected  # lakh grouping: 3 digits, then 2 digits per group


def test_ar_sa_percent_matches_measured():
    assert _outcome('Number.ToText(0.5, "P1", "ar-SA")') == _measured("ar-SA", "P1", "0.5")


def test_fr_fr_group_separator_is_narrow_no_break_space():
    got = _outcome('Number.ToText(1234.5, "N2", "fr-FR")')
    assert got == "1\u202f234,50"  # U+202F NARROW NO-BREAK SPACE, as measured
    assert _measured("fr-FR", "N2", "1234") == "1\u202f234,00"
    assert _outcome('Number.FromText("1\u202f234,56", "fr-FR")') == "1234.56"
    # the ordinary no-break space (U+00A0) is not read as the fr-FR group separator (measured error)
    assert _outcome('Number.FromText("1\u00a0234,56", "fr-FR")').startswith("ERR:")


def test_de_ch_apostrophe_group_separator():
    got = _outcome('Number.ToText(-1234.5, "N2", "de-CH")')
    assert got == "-1’234.50"
    assert got == _measured("de-CH", "N2", "-1234.5")


def test_nan_and_infinity_per_culture():
    assert _outcome('Number.ToText(Number.NaN, "N2", "fr-FR")') == "NaN"
    assert _outcome('Number.ToText(1/0, "N2", "pt-BR")') == "∞"
    assert _outcome('Number.ToText(-1/0, "N2", "pt-BR")') == "-∞"
    measured = [e for c, t, e in DOC["from_text"] if c == "pt-BR" and t == "∞"][0]
    assert measured == "+Infinity"  # the measured answer is the .NET value, read here as +infinity
    assert _as_float(_outcome('Number.FromText("∞", "pt-BR")')) == math.inf
    assert _outcome('Number.ToText(Number.NaN, "D", "fr-FR")') == "ERR:We expected an integer value."


def test_null_culture_is_en_us():
    assert _outcome('Number.ToText(1234.5, "N2")') == "1,234.50"
    assert _outcome('Number.ToText(1234.5, "N2")') == _outcome('Number.ToText(1234.5, "N2", "en-US")')


def test_culture_names_are_case_insensitive():
    assert _outcome('Number.ToText(1234.5, "N2", "FR-fr")') == _outcome('Number.ToText(1234.5, "N2", "fr-FR")')


def test_unknown_culture_is_an_explicit_gap():
    assert GAP in _outcome('Number.ToText(1234.5, "N2", "xx-YY")')
    assert GAP in _outcome('Number.FromText("1,5", "xx-YY")')


def test_positional_non_text_culture_is_not_a_culture_name():
    got = _outcome('Number.ToText(1234.5, "N2", 1036)')
    assert got.startswith("ERR:") and GAP not in got


def test_legacy_en_us_and_de_de_unchanged_for_plain_formats():
    assert _outcome('Number.ToText(1234.5, "N2", "de-DE")') == "1.234,50"
    assert _outcome('Number.ToText(1234.5, "N2", "en-US")') == "1,234.50"
    assert _outcome('Number.FromText("1.234,5", "de-DE")') == "1234.5"


def test_new_culture_text_reaches_decimal_from_without_a_gap():
    # Decimal.From is not measured for these cultures; the text goes through the same reader as Number.FromText
    got = _outcome('Decimal.From("1 234,5", "fr-FR")')
    assert GAP not in got
    assert got == _outcome('Number.FromText("1 234,5", "fr-FR")')
