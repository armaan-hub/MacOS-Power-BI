"""Number.ToText and Number.FromText with 28 cultures against Power BI's answers (FIX3c2).

tests/pq_fix3c2_answers.json holds the measured answers: Number.ToText for 28 cultures x 43 formats x 14 values, the
en-US format grid (26 formats x 25 values) and Number.FromText for 28 cultures x 53 texts. The 26 cultures other than
en-US and de-DE are answered by analytics_studio/m_engine/number_format.py from the per-culture data in
number_culture_data.py. en-US and de-DE keep the measured code in number.py (locked by other saved answers). For those two cultures
(and the 26 others) the measured-format model answers only the 43 measured formats that the legacy code refuses
(FIX3c3); it refuses, as an explicit gap, values with more than 15 significant digits or a magnitude above 1e15.

Every replayed cell must be either equal to the Power BI answer or the explicit gap "is not supported by this engine
yet". All 28 cultures replay with 0 different cells; the en-US and de-DE cells that the existing code used to get wrong
(integer format of NaN or infinity, the literal zero section, trailing-comma scaling) are now equal and checked.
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

with open(ANSWERS, encoding="utf-8") as handle:
    DOC = json.load(handle)

# Counts pinned from the replay (see the module docstring).
TO_TEXT_CELLS = 16856
TO_TEXT_EQUAL = 16856
TO_TEXT_GAP = 0              # FIX3c3: the 136 en-US/de-DE cells are answered by the measured model now
GRID_CELLS = 650
GRID_EQUAL = 550            # FIX3c3: 25 more en-US grid cells answered (measured formats only)
GRID_GAP = 100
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
    if got.startswith("ERR:") and GAP in got:  # FIX8: try no longer catches an engine refusal; the refusal is the outcome
        return got
    match = re.fullmatch(r'V:text:"(.*)"', got, re.S)
    assert match, got
    return match.group(1).replace('""', '"')


def _as_float(text):
    special = {"∞": math.inf, "-∞": -math.inf, "+Infinity": math.inf, "-Infinity": -math.inf,
               "NaN": math.nan}
    if text in special:
        return special[text]
    return float(text)


def _measured(culture, fmt, value):
    index = DOC["values"].index(value)
    return DOC["to_text"][culture][fmt][index]


def _replay_to_text():
    counts = {"equal": 0, "gap": 0, "different": 0}
    bad = []
    for culture, formats in DOC["to_text"].items():
        for fmt, outs in formats.items():
            for value, expected in zip(DOC["values"], outs):
                got = _outcome(f"Number.ToText({value}, {_q(fmt)}, {_q(culture)})")
                if GAP in got:
                    counts["gap"] += 1
                elif got == expected:
                    counts["equal"] += 1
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
    assert sum(counts.values()) == TO_TEXT_CELLS


def test_new_cultures_have_no_gap_and_no_difference():
    for culture in DOC["to_text"]:
        if culture in LEGACY:
            continue
        for fmt, outs in DOC["to_text"][culture].items():
            for value, expected in zip(DOC["values"], outs):
                got = _outcome(f"Number.ToText({value}, {_q(fmt)}, {_q(culture)})")
                assert got == expected, (culture, fmt, value, expected, got)


FAMILY_CELLS = [
    # (family, format, value) with the saved Power BI answer checked for en-US and de-DE (FIX3c3)
    ("E+0", "0.0E+0", "1234567.891"),
    ("E+0", "0.###E+0", "0.000123"),
    ("quoted literal", "0.00 'u'", "-1234.5"),
    ("per-mille", "0.0\u2030", "0.5"),
    ("currency symbol", "\u00a4#,0.00", "1234567.891"),
    ("currency symbol", "#,0.00 \u00a4", "0.000123"),
    ("hash-comma", "#,#", "1234567.891"),
]


@pytest.mark.parametrize("culture", ["en-US", "de-DE"])
@pytest.mark.parametrize("family, fmt, value", FAMILY_CELLS)
def test_fix3c3_measured_families_for_en_us_and_de_de(family, fmt, value, culture):
    expected = _measured(culture, fmt, value)
    assert GAP not in expected
    assert _outcome(f"Number.ToText({value}, {_q(fmt)}, {_q(culture)})") == expected


def test_fix3c3_unmeasured_custom_format_stays_a_gap():
    assert GAP in _outcome('Number.ToText(1234.5, "0.00 \'v\'", "en-US")')
    assert GAP in _outcome('Number.ToText(1234.5, "0.0E+00", "de-DE")')


def test_en_us_and_de_de_fixed_cells_equal_power_bi():
    assert _outcome('Number.ToText(Number.NaN, "D", "en-US")') == "ERR:We expected an integer value."
    assert _outcome('Number.ToText(1/0, "X", "de-DE")') == "ERR:We expected an integer value."
    assert _outcome('Number.ToText(0.000123, "#,##0;-#,##0;zero", "en-US")') == "zero"
    assert _outcome('Number.ToText(0.000123, "#,##0;-#,##0;zero", "de-DE")') == _measured(
        "de-DE", "#,##0;-#,##0;zero", "0.000123")
    assert _outcome('Number.ToText(1234567.891, "0,", "en-US")') == "1235"
    assert _outcome('Number.ToText(-1234.5, "0,", "de-DE")') == "-1"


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


# ---- legacy authority: the en-US / de-DE code decides every shape the measured grid did not cover ----

from analytics_studio.m_engine import number as _N  # noqa: E402
from analytics_studio.m_engine import number_format as _nf  # noqa: E402
from analytics_studio.m_engine import values as _V  # noqa: E402
from analytics_studio.m_engine.number_culture_data import CULTURE_NFI  # noqa: E402

_INVARIANT_VALUES = [
    0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.5, 2.675, 1.005, 0.125, 0.001, -0.001, -0.004, 99999.995, 12.0, -12.5, 255.0,
    1234.5, -1234.5, 1234567.891, 12345678.0, 1e10, 1e15, 1e16, 1e20, 123456789012345678.0, 123456789.123456789,
    1 / 3, -1 / 3, 0.1 + 0.2, math.sqrt(2), math.pi, 1e-7, 7e-5, 1.7976931348623157e308, 5e-324, math.nan, math.inf,
    -math.inf,
]
_INVARIANT_FORMATS = [
    "N", "N0", "N2", "N5", "N15", "N16", "N17", "N20", "N100", "F", "F0", "F2", "F15", "F20", "F-1", "C", "C0", "C3",
    "C17", "P", "P1", "P15", "P17", "E", "E0", "E3", "E16", "E20", "G", "G0", "G3", "G5", "G15", "G16", "G17", "R",
    "D", "D4", "D5", "X", "x4", "g5", "e", "x", "0.00", "#,##0.0", "#.##", "0.###", "0%", "0.0%", "#,#", "0,", "0.0,",
    "0.0,,", "#,,,0", ".00", ".0", "00-00", "(000) 000", "0.0.0", "0.0 \"kg\"", "\\#0.0", "'#'0",
    "0.00;;\"nil\"", "0.00;-0.00;zero", "#,##0;-#,##0;zero", "#.##;(#.##)", "0.00 'u'", "0.0E+0", "0.00E+00",
    "#,##0.00 \"AED\"", "0.0000000000000000E+0", "#.################", "0.0000000000000000000",
]


def _legacy(value, fmt, culture):
    try:
        return ("V", _N._format_number(_V.Number(value), fmt, culture))
    except _N.MError as error:
        return ("E", str(error))


def _new(value, fmt, nfi):
    try:
        return ("V", _N._culture_text(_V.Number(value), fmt, nfi))
    except _N.MError as error:
        return ("E", str(error))


_RANDOM = __import__("random").Random(7)  # fresh values with 1 to 16 significant digits, seeded
_INVARIANT_VALUES += [float(f"{_RANDOM.uniform(-1e6, 1e6):.{_RANDOM.randint(1, 16)}g}") * 10 ** _RANDOM.randint(-8, 14)
                      for _ in range(60)]


def test_invariant_with_en_us_and_de_de_format_info_reproduces_legacy():
    """Fresh (value, format) combinations (formats the measured grid did not cover): the restyled text with the
    en-US and de-DE format info equals the legacy answer; where legacy refuses, the new text refuses the same way."""
    combos = [(value, fmt) for value in _INVARIANT_VALUES for fmt in _INVARIANT_FORMATS
              if fmt not in _nf.MEASURED_FORMATS]
    assert len(combos) >= 2000, len(combos)
    checked = 0
    for value, fmt in combos:
        for culture, nfi in (("en-US", CULTURE_NFI["en-US"]), ("de-DE", CULTURE_NFI["de-DE"])):
            legacy = _legacy(value, fmt, culture)
            new = _new(value, fmt, nfi)
            assert new == legacy, (culture, value, fmt, legacy, new)
            checked += 1
    assert checked == 2 * len(combos)


def test_review_shapes_are_refused_or_match_legacy():
    for fmt in (".00", ".0", "00-00", "(000) 000", "0.0.0", "0.0,", "0.00;;\"nil\"", "0.0 \"kg\"", "'#'0"):
        assert _legacy(1234.5, fmt, "en-US")[0] == "E", fmt
        assert _new(1234.5, fmt, CULTURE_NFI["fr-FR"])[0] == "E", fmt
    assert _new(1e20, "D", CULTURE_NFI["fr-FR"]) == _legacy(1e20, "D", "en-US")
    assert _new(1e16, "G", CULTURE_NFI["fr-FR"]) == _legacy(1e16, "G", "en-US")
    assert _new(0.1 + 0.2, "G", CULTURE_NFI["en-GB"]) == ("V", "0.3")


def test_exact_digits_and_percent_as_legacy_en_us():
    assert _outcome('Number.FromText("123456789012345678", "en-GB")') == "123456789012345678"
    assert _outcome('Number.FromText("1234567.123456789012345", "en-GB")') == "1234567.123456789012345"
    assert _outcome('Number.FromText("0.07%", "en-GB")') == _outcome('Number.FromText("0.07%", "en-US")') == "0.0007"
    assert _outcome('Number.ToText(123456789012345678, "N0", "fr-FR")') == _outcome(
        'Number.ToText(123456789012345678, "N0", "en-US")').replace(",", "\u202f").replace(".", ",")
    # FIX18 (CULT2, measured): en-GB "- 1,5" is DataFormat.Error and a leading TAB is trimmed (was the refusal)
    assert _outcome('Number.FromText("- 1.5", "en-GB")') == "ERR:We couldn't convert to Number."
    assert _outcome('Number.FromText("\t1.5", "en-GB")') == "1.5"


GUARD_GAPS = [
    ('Number.ToText(123456789012345678, "0.00 \'u\'", "en-US")'),
    ('Number.ToText(99999999999999.99, "0.00 \'u\'", "de-DE")'),
    ('Number.ToText(12345678901234567890, "#,0.00 \u00a4", "en-US")'),
    ('Number.ToText(1.7976931348623157E+308, "0.0\u2030", "en-US")'),
    ('Number.ToText(1.7976931348623157E+308, "0.0\u2030", "fr-FR")'),
    ('Number.ToText(12345678901234567890, "#,0.00 \u00a4", "fr-FR")'),
]


@pytest.mark.parametrize("expr", GUARD_GAPS)
def test_fix3c3_guard_refuses_values_beyond_15_digits_or_1e15(expr):
    assert GAP in _outcome(expr)


@pytest.mark.parametrize("expr, expected", [
    ('Number.ToText(1E+10, "0.00 \'u\'", "en-US")', "10000000000.00 u"),
    ('Number.ToText(123456789012, "0.00 \'u\'", "en-US")', "123456789012.00 u"),
    ('Number.ToText(0.0001234, "0.00 \'u\'", "en-US")', "0.00 u"),
    ('Number.ToText(Number.NaN, "0.00 \'u\'", "en-US")', "NaN"),
    ('Number.ToText(Number.PositiveInfinity, "0.00 \'u\'", "de-DE")', "\u221e"),
    ('Number.ToText(1E+15, "0.00 \'u\'", "en-US")', None),
])
def test_fix3c3_guard_keeps_small_special_and_exact_values_answering(expr, expected):
    got = _outcome(expr)
    assert GAP not in got
    if expected is not None:
        assert got == expected
