"""OI-417: ISINT64 / ISDOUBLE of COALESCE(IFERROR(<whole number>, ...), ...); every expected value is a saved Power BI answer."""
import json
from pathlib import Path

import pytest

from tools.dax_oracle_diff import local

ANSWERS = json.loads((Path(__file__).parent / "ux27_a3_oi417_answers.json").read_text())


def test_all_answers_are_here():
    assert len(ANSWERS) == 13


@pytest.mark.parametrize("expression", list(ANSWERS))
def test_type_test_matches_power_bi(expression):
    assert local(expression) == ANSWERS[expression]


# Outside the 13 answers: unchanged from fix37, unmeasured (no saved Power BI answer). The number is always 5.
UNCHANGED = {
    ("ISINT64", "1/0"): "False",
    ("ISINT64", "MAX(Facts[Sales])"): "False",
    ("ISINT64", 'CALCULATE(MAX(Facts[Sales]), Facts[Region] = "zzz")'): "False",
    ("ISDOUBLE", "1/0"): "True",
    ("ISDOUBLE", "MAX(Facts[Sales])"): "True",
    ("ISDOUBLE", 'CALCULATE(MAX(Facts[Sales]), Facts[Region] = "zzz")'): "True",
    ("ISINTEGER", "0.5"): "False",
    ("ISINTEGER", "2.5"): "False",
}


@pytest.mark.parametrize("function, fallback", list(UNCHANGED))
def test_shapes_outside_the_answers_are_unchanged(function, fallback):
    assert local(f'{function}(COALESCE(IFERROR(5, "x"), {fallback}))') == UNCHANGED[(function, fallback)]
