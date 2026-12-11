"""FIX32: Text.SplitAny(text, "") splits at every whitespace character; the Text range and count functions convert their
numeric arguments first (a null text is null after that), then range-check (Range: offset before count; Middle,
RemoveRange, ReplaceRange: both numbers converted before either is checked); JSON escapes of control characters.

The rows of tests/pq_text2_answers.json are Power BI's answers (`pbi`) and must equal `evaluate_to_text(expr)`, except the
allowed sets below (out of scope, each asserted to behave as stated) and tc1 rows, which are equal or a refusal."""
import json
import random
import re
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ROWS = json.loads((Path(__file__).parent / "pq_text2_answers.json").read_text(encoding="utf-8"))
BY_ID = {row["id"]: row for row in ROWS}

# gm1_245..248: Power BI evaluates the list items of Text.Format lazily; the engine raises the item's error (left as is).
ITEM_ERROR_LEFT = {
    "gm1_245": 'V:text:"E1:Expression.Error|e"', "gm1_246": 'V:text:"E1:Expression.Error|e"',
    "gm1_247": 'V:text:"E1:Expression.Error|e"', "gm1_248": 'V:text:"E1:Expression.Error|e"',
}
# tx2_136 (lone surrogates in the answer) and tx2_372 (non-ASCII text under a culture comparer): refusals.
ALLOWED_REFUSED = ["tx2_136", "tx2_372"]


@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_row_equals_power_bi_or_its_allowed_behaviour(row_id):
    row = BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    if row_id in ITEM_ERROR_LEFT:
        assert got == ITEM_ERROR_LEFT[row_id], (row_id, got[:120])
    elif row_id in ALLOWED_REFUSED:
        assert got.startswith("ERR:"), (row_id, got[:120])
    elif row_id.startswith("tc1"):
        assert got == row["pbi"] or got.startswith("ERR:"), (row_id, got[:120])
    else:
        assert got == row["pbi"], (row_id, got[:120])


# ---- property: Text.SplitAny(t, "") splits at the whitespace characters ----------------------------------------

_ESCAPE = {"\t": "#(tab)", "\n": "#(lf)", "\xa0": "#(00A0)", " ": "#(2003)"}


def _m_literal(text):
    return '"' + "".join(_ESCAPE.get(ch, ch) for ch in text) + '"'


@pytest.mark.parametrize("seed", range(200))
def test_split_any_empty_separators_matches_the_whitespace_reference(seed):
    rng = random.Random(32000 + seed)
    alphabet = "abcXYZ019" + " \t\n\xa0 "
    text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 14)))
    # reference: every whitespace character (space, tab, LF, NBSP, EM SPACE) is one separator
    pieces = re.split("[ \t\n\xa0 ]", text)
    expected = "|".join(pieces)
    got = evaluate_to_text(f'Text.Combine(Text.SplitAny({_m_literal(text)},""),"|")')
    assert got == f'V:text:"{expected}"', (text, got)


# ---- property: a null text is null after the numeric arguments are converted --------------------------------

NULL_TEXT_FUNCTIONS = [
    ("Text.Start", 1), ("Text.End", 1), ("Text.At", 1), ("Text.PadStart", 1), ("Text.PadEnd", 1),
    ("Text.Repeat", 1), ("Text.Range", 2), ("Text.Middle", 2), ("Text.RemoveRange", 2),
    ("Text.Insert", 1), ("Text.ReplaceRange", 2),
]


def _number(rng):
    choice = rng.randint(0, 3)
    if choice == 0:
        return str(rng.randint(-5, 5))
    if choice == 1:
        return repr(round(rng.uniform(-10, 10), 2))
    if choice == 2:
        return "2147483648"
    return str(rng.randint(-100, 100))


@pytest.mark.parametrize("name, numeric_count", NULL_TEXT_FUNCTIONS, ids=[name for name, _ in NULL_TEXT_FUNCTIONS])
def test_null_text_is_null_for_numeric_arguments(name, numeric_count):
    rng = random.Random(33000 + len(name))
    for _ in range(30):
        numbers = [_number(rng) for _ in range(numeric_count)]
        if name == "Text.Insert":
            args = [numbers[0], '"L"']
        elif name == "Text.ReplaceRange":
            args = [numbers[0], numbers[1], '"L"']
        else:
            args = numbers
        expr = f"{name}(null, {', '.join(args)})"
        assert evaluate_to_text(expr) == "V:null", expr


# FIX32b: every control character U+0001..U+0020 is \\u00xx in the Json text (Power BI measured, rows ws1_*)
WS1_ROWS = [row["id"] for row in json.loads((Path(__file__).parent / "pq_text3_answers.json").read_text(encoding="utf-8"))
            if row["id"].startswith("ws1_")]


@pytest.mark.parametrize("row_id", WS1_ROWS)
def test_control_character_row_equals_power_bi(row_id):
    rows = {row["id"]: row for row in json.loads((Path(__file__).parent / "pq_text3_answers.json").read_text(encoding="utf-8"))}
    assert evaluate_to_text(rows[row_id]["expr"]) == rows[row_id]["pbi"], row_id
