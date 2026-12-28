"""UX27.B5 OI-567: a type test of SUMX over IF(cond, text, whole number) whose text branch is never taken."""
import pytest

from analytics_studio.measures import MeasureError
from tools.dax_oracle_diff import local


@pytest.mark.parametrize("expression", [
    'ISINTEGER(SUMX(Facts,IF(Facts[Quantity]>100,"a",1)))',  # dax_out.json 567-8
    'ISINTEGER(SUMX(Facts,IF(Facts[Quantity]<=100,1,"a")))',  # the same with the branches swapped
])
def test_the_answer_is_power_bis(expression):
    assert local(expression) == "True"


@pytest.mark.parametrize("expression", [
    'ISINTEGER(SUMX(Facts,IF(Facts[Quantity]>0,"a",1)))',  # the text branch is taken
    'ISINTEGER(SUMX(Facts,IF(Facts[Quantity]>0,1,"a")))',
    'ISINTEGER(SUMX(FILTER(Facts,Facts[Quantity]>100000),IF(Facts[Quantity]>0,"a",1)))',  # no rows
    'ISINTEGER(SUMX(FILTER(Facts,Facts[Quantity]>100000),IF(Facts[Quantity]>0,1,"a")))',
])
def test_what_power_bi_was_not_asked_stays_refused(expression):
    try:
        answer = local(expression)
    except MeasureError as refusal:
        answer = str(refusal)
    assert "Cannot determine static type" in answer, answer
