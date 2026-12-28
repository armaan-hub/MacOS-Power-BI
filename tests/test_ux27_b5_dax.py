"""UX27.B5 OI-567: a type test of SUMX over IF(cond, text, whole number) whose text branch is never taken."""
import pytest

from tools.dax_oracle_diff import local


@pytest.mark.parametrize("expression", [
    'ISINTEGER(SUMX(Facts,IF(Facts[Quantity]>100,"a",1)))',  # dax_out.json 567-8
])
def test_the_answer_is_power_bis(expression):
    assert local(expression) == "True"
