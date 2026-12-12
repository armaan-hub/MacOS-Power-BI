"""FIX29: Date/Time ToText with a positional format, the Parameter.Error reason of the record form, Number.From of a
duration, Time.From of a DateTime. The rows of tests/pq_datetime_answers.json are Power BI's answers (`pbi`), evaluated
by evaluate_to_text. Rows in EQUAL_IDS must equal Power BI's text. Every other d1 row must be equal or give the same
kind of refusal (an ERR: text or a measured E1: error), so no row that was refused becomes a wrong value."""
import json
import os
import time
from datetime import date
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ROWS = json.loads((Path(__file__).parent / "pq_datetime_answers.json").read_text(encoding="utf-8"))
BY_ID = {row["id"]: row for row in ROWS}

# d2 rows with the format as the second argument (positional): FIX29a
POSITIONAL_D2 = [row["id"] for row in ROWS if row["id"].startswith("d2_") and "Format" not in row["expr"]]
# d2 rows with the options record: FIX29b adds these (Parameter.Error reason)
RECORD_D2 = [row["id"] for row in ROWS if row["id"].startswith("d2_") and "Format" in row["expr"]]

# d1 rows the brief names: FIX29b (three Parameter.Error rows), FIX29c (d1_392), FIX29d (d1_341)
NAMED_B = ["d1_172", "d1_231", "d1_356"]

NAMED_C = ["d1_392"]
NAMED_D = ["d1_341"]

# FIX29e: the record-form classification, positional zone/empty formats and Time.FromText of the plain tokens
FIX29E_EQUAL = [row["id"] for row in ROWS if row["id"][:2] in ("d4", "d5")]

EQUAL_IDS = list(POSITIONAL_D2) + RECORD_D2 + NAMED_B + NAMED_C + NAMED_D + FIX29E_EQUAL

# d3 and d6 rows that stay open (none after FIX29g)
KNOWN_OPEN_D3 = set()  # FIX29g: Number.Round rows now equal
D3 = [row["id"] for row in ROWS if row["id"][:2] in ("d3", "d6")]


@pytest.mark.parametrize("row_id", EQUAL_IDS)
def test_named_row_equals_power_bi(row_id):
    row = BY_ID[row_id]
    assert evaluate_to_text(row["expr"]) == row["pbi"], row_id


# FIX29f: the refusals of the d3 and d6 rows (ids, not values): a row here must be refused as not supported; any
# other row must equal Power BI. A row that starts giving a value, or another refusal, fails the test.
ALLOWED_REFUSED = {
    'd3_111', 'd3_113', 'd3_114', 'd3_115', 'd3_116', 'd3_128', 'd3_13', 'd3_131', 'd3_139', 'd3_142',
    'd3_166', 'd3_181', 'd3_187', 'd3_19', 'd3_210', 'd3_228', 'd3_234', 'd3_236', 'd3_239', 'd3_242',
    'd3_265', 'd3_267', 'd3_27', 'd3_279', 'd3_32', 'd3_33', 'd3_37', 'd3_46', 'd3_51', 'd3_55', 'd3_56',
    'd3_63', 'd3_81', 'd3_82', 'd3_83', 'd3_84', 'd3_9', 'd3_97', 'd6_116', 'd6_117', 'd6_118', 'd6_120',
    'd6_121', 'd6_137', 'd6_143', 'd6_156', 'd6_158', 'd6_162', 'd6_182', 'd6_193', 'd6_194', 'd6_210',
    'd6_212', 'd6_22', 'd6_236', 'd6_243', 'd6_248', 'd6_251', 'd6_256', 'd6_259', 'd6_266', 'd6_277',
    'd6_278', 'd6_284', 'd6_286', 'd6_287', 'd6_292', 'd6_38', 'd6_43', 'd6_44', 'd6_46', 'd6_61', 'd6_66',
    'd6_67', 'd6_68', 'd6_72', 'd6_77', 'd6_78', 'd6_86',
}

# The d1 rows that differ from Power BI, with the exact text the engine gives now (refusals and the older DataFormat
# rows, out of scope for FIX29): a change of text fails the test.
D1_PINNED = {
    'd1_123': 'V:text:"E1:DataFormat.Error|We couldn\'t parse the input provided as a Date value."',
    'd1_140': 'ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.',
    'd1_149': 'ERR:Expression.Error: The hours argument that is not a whole number is not supported by this engine yet.',
    'd1_156': 'ERR:Expression.Error: The JSON time zone that is not measured is not supported by this engine yet.',
    'd1_157': 'ERR:Expression.Error: The duration text is not supported by this engine yet.',
    'd1_161': 'ERR:Expression.Error: The duration text is not supported by this engine yet.',
    'd1_162': 'V:text:"E1:DataFormat.Error|We couldn\'t parse the input provided as a Date value."',
    'd1_166': 'ERR:Expression.Error: The Duration.ToText format argument is not supported by this engine yet.',
    'd1_173': 'ERR:Expression.Error: The duration text is not supported by this engine yet.',
    'd1_184': 'ERR:Expression.Error: The duration text is not supported by this engine yet.',
    'd1_192': 'ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.',
    'd1_20': 'ERR:Expression.Error: The duration text is not supported by this engine yet.',
    'd1_210': "ERR:Expression.Error: The Date text '10:20 AM' is not supported by this engine yet.",
    'd1_219': 'ERR:Expression.Error: The Time.ToText format (time zone token in a positional format) is not supported by this engine yet.',
    'd1_232': 'ERR:Expression.Error: The result of Number.Power for this input cannot be reproduced exactly by the local engine.',
    'd1_238': 'ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.',
    'd1_24': 'ERR:Expression.Error: The JSON date or time with a fraction is not supported by this engine yet.',
    'd1_25': 'ERR:Expression.Error: The JSON date or time with a fraction is not supported by this engine yet.',
    'd1_254': 'ERR:Expression.Error: The duration outside the clock ranges is not supported by this engine yet.',
    'd1_279': 'ERR:Expression.Error: The duration text is not supported by this engine yet.',
    'd1_288': 'ERR:Expression.Error: The Duration.ToText format argument is not supported by this engine yet.',
    'd1_29': 'ERR:Expression.Error: The JSON time zone that is not measured is not supported by this engine yet.',
    'd1_293': 'ERR:Expression.Error: The hours argument that is not a whole number is not supported by this engine yet.',
    'd1_295': 'ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.',
    'd1_300': 'ERR:Expression.Error: The JSON number in exponent form is not supported by this engine yet.',
    'd1_309': 'ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.',
    'd1_313': 'ERR:Expression.Error: The JSON number that is not finite is not supported by this engine yet.',
    'd1_323': 'ERR:Expression.Error: The duration text is not supported by this engine yet.',
    'd1_33': 'ERR:Expression.Error: The Duration.ToText format argument is not supported by this engine yet.',
    'd1_333': 'ERR:Expression.Error: The result of Number.Power for this input cannot be reproduced exactly by the local engine.',
    'd1_340': 'ERR:Expression.Error: The result of Number.Power for this input cannot be reproduced exactly by the local engine.',
    'd1_360': 'ERR:Expression.Error: The Duration.ToText format argument is not supported by this engine yet.',
    'd1_364': 'ERR:Expression.Error: The JSON number in exponent form is not supported by this engine yet.',
    'd1_62': 'ERR:Expression.Error: The duration text is not supported by this engine yet.',
    'd1_69': "ERR:Expression.Error: The Date text 'Jan 5, 2026' is not supported by this engine yet.",
}

OTHER_D1 = [row["id"] for row in ROWS
            if row["id"].startswith("d1_") and row["id"] not in EQUAL_IDS]


# The saved answer of a row that gives today's date (DateTime.From of a time-only text) carries the date it was measured
# on; the engine gives the date of the run, so the measured date is replaced by today's local date in the expectation
# (the saved JSON is never edited).
MEASURED_DATE = "2026-12-11"


def _expected_for(row):
    if MEASURED_DATE in row["pbi"] and MEASURED_DATE not in row["expr"]:
        return row["pbi"].replace(MEASURED_DATE, date.today().isoformat())
    return row["pbi"]


@pytest.mark.parametrize("row_id", OTHER_D1)
def test_other_d1_row_keeps_its_exact_answer(row_id):
    row = BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    expected = D1_PINNED.get(row_id, _expected_for(row))
    assert got == expected, (row_id, got[:120])


@pytest.fixture
def asia_kolkata_tz():
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is required to pin Asia/Kolkata")
    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = "Asia/Kolkata"
    time.tzset()
    try:
        yield
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        time.tzset()


@pytest.mark.parametrize("row_id", [row_id for row_id in D3 if row_id not in KNOWN_OPEN_D3])
def test_d3_row_equal_or_refused(row_id, request):
    """A d3 row (random format probe) equals Power BI, or the engine refuses it as not supported (never another value)."""
    if row_id == "d6_142":
        request.getfixturevalue("asia_kolkata_tz")
    row = BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    if row_id in ALLOWED_REFUSED:
        assert got.startswith("ERR:") and "not supported by this engine yet" in got, (row_id, got[:120])
    else:
        assert got == row["pbi"], (row_id, got[:120])


# ---- FIX29g: Number.Round and the directed roundings (pq_round_answers.json holds the Power BI answers) ----
import decimal as _decimal  # noqa: E402
import math  # noqa: E402
import random  # noqa: E402
import re  # noqa: E402

ROUND_ROWS = json.loads((Path(__file__).parent / "pq_round_answers.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("row", ROUND_ROWS, ids=[row["id"] for row in ROUND_ROWS])
def test_round_row_equals_power_bi(row):
    assert evaluate_to_text(row["expr"]) == row["pbi"], row["id"]


LARGE = [1e15 + 0.5, 2.0 ** 52 + 0.5, 4503599627370495.5, 9007199254740991.0, -1e15 - 0.5]


@pytest.mark.parametrize("value", LARGE)
@pytest.mark.parametrize("name, rule", [
    ("RoundUp", _decimal.ROUND_CEILING),
    ("RoundDown", _decimal.ROUND_FLOOR),
    ("RoundTowardZero", _decimal.ROUND_DOWN),
    ("RoundAwayFromZero", _decimal.ROUND_UP),
])
def test_directed_rounding_is_exact_for_large_doubles(value, name, rule):
    """The integer part of the exact double (up to 2^53), rounded by the rule (the same as math.ceil / floor / trunc)."""
    expected = int(_decimal.Decimal(value).to_integral_value(rounding=rule))
    assert evaluate_to_text(f"Text.From(Decimal.From(Number.{name}({value!r})))") == f'V:text:"{expected}"'


def test_round_of_large_double_follows_power_bi():
    assert evaluate_to_text("Text.From(Number.Round(1e15+0.5,1))") == 'V:text:"1000000000000000"'


def test_round_result_never_ends_in_zero_after_the_point():
    rng = random.Random(29)
    modes = ["ToEven", "AwayFromZero", "Up", "Down", "TowardZero"]
    for _ in range(300):
        magnitude = rng.choice([1, 10, 1000, 1e9, 1e14])
        value = round(rng.uniform(-1, 1) * magnitude, rng.randint(0, 9))
        digits = rng.randint(0, 6)
        mode = rng.choice(modes)
        discarded = _decimal.Decimal(repr(value)).scaleb(digits).remainder_near(1)
        if abs(discarded) == _decimal.Decimal("0.5"):
            continue  # a tie keeps the input's scale (measured: 2.675 Up is 2.680), so the property is for the others
        text = evaluate_to_text(f"Text.From(Number.Round({value!r},{digits},RoundingMode.{mode}))")
        assert not re.search(r"\.\d*0\"$", text) and "E" not in text, (value, digits, mode, text)
