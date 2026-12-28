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
