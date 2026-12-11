"""FIX31: Text.Contains / StartsWith / EndsWith / PositionOf with Comparer.FromCulture("en-US"[, ignoreCase]) on ASCII text,
Text.Range / Repeat / BetweenDelimiters argument order, Record.RenameFields error order, Text.Format with failing items.

The rows of tests/pq_text_answers.json and tests/pq_record2_answers.json are Power BI's answers (`pbi`). A row must equal
`evaluate_to_text(expr)`, except: a cm1 row with a culture other than en-US or with non-ASCII text (the predicate below)
must be equal or refused; the ALLOWED_REFUSED ids are out of scope and must stay refusals."""
import json
import random
import re
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

TEXT_ROWS = json.loads((Path(__file__).parent / "pq_text_answers.json").read_text(encoding="utf-8"))
RECORD_ROWS = json.loads((Path(__file__).parent / "pq_record2_answers.json").read_text(encoding="utf-8"))
ROWS = TEXT_ROWS + RECORD_ROWS
BY_ID = {row["id"]: row for row in ROWS}

# Out of scope (FIX31): tx1_64 (lone surrogates in the answer), tx1_92 (non-ASCII text), rc4_186..188 (Power BI's own
# parse error for the escaped quotes), and the rc5 AddField rows whose answer is unjson for a function value.
ALLOWED_REFUSED = [
    "tx1_64", "tx1_92", "rc4_186", "rc4_187", "rc4_188",
    "rc5_117", "rc5_168", "rc5_206", "rc5_244", "rc5_312", "rc5_424", "rc5_462", "rc5_584",
]


def _escaped_non_ascii(expr: str) -> bool:
    """A #(hhhh) escape of a code point above 127 is non-ASCII text in the M value."""
    return any(int(code, 16) > 127 for code in re.findall(r"#\(([0-9A-Fa-f]{4})\)", expr))


def in_culture_refusal_predicate(expr: str) -> bool:
    """A culture comparison that must be equal or refused: a culture other than en-US, or non-ASCII text."""
    cultures = re.findall(r'Comparer\.FromCulture\("([^"]*)"', expr)
    other_culture = any(name.lower() != "en-us" for name in cultures)
    return other_culture or any(ord(ch) > 127 for ch in expr) or _escaped_non_ascii(expr)


def _refused(got: str) -> bool:
    return got.startswith("ERR:") and "not supported by this engine yet" in got


@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_row_equals_power_bi_or_is_a_measured_refusal(row_id):
    row = BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    if row_id in ALLOWED_REFUSED:
        assert got.startswith("ERR:"), (row_id, got[:120])
    elif row_id.startswith("cm1") and in_culture_refusal_predicate(row["expr"]):
        assert got == row["pbi"] or _refused(got), (row_id, got[:120])
    else:
        assert got == row["pbi"], (row_id, got[:120])


# ---- property test: ASCII text under en-US comparers equals the ordinal comparers -------------------------

PAIRS = [
    ("FromCulture(\"en-US\")", "Ordinal"),
    ("FromCulture(\"en-US\", false)", "Ordinal"),
    ("FromCulture(\"en-US\", true)", "OrdinalIgnoreCase"),
]


def _ascii(rng, alphabet, size):
    return "".join(rng.choice(alphabet) for _ in range(size))


def _m_text(text):
    """An M text literal of plain ASCII (no quotes to escape here: the alphabet has none)."""
    return '"' + text + '"'


@pytest.mark.parametrize("seed", range(300))
def test_ascii_culture_comparer_equals_its_ordinal_comparer(seed):
    rng = random.Random(31000 + seed)
    alphabet = "aAbBzZ09 -_.#:!" + "Ee"  # letters of both cases, digits and punctuation (ASCII, no quote, no NUL)
    hay = _ascii(rng, alphabet, rng.randint(0, 12))
    needle = _ascii(rng, alphabet, rng.randint(0, 4))
    function = rng.choice(["Text.Contains", "Text.StartsWith", "Text.EndsWith", "Text.PositionOf"])
    occurrence = ", Occurrence.All" if function == "Text.PositionOf" else ""
    for culture, ordinal in PAIRS:
        via_culture = evaluate_to_text(f"{function}({_m_text(hay)}, {_m_text(needle)}{occurrence}, Comparer.{culture})")
        via_ordinal = evaluate_to_text(f"{function}({_m_text(hay)}, {_m_text(needle)}{occurrence}, Comparer.{ordinal})")
        assert via_culture == via_ordinal, (function, hay, needle, culture)
