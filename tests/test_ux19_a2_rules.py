"""UX19.A2: the subtotal rule for values the app refused. Every expected value is a saved Power BI answer on the default Facts table of
tools/dax_oracle_diff.py, in the tools/parity battery named beside it."""
from __future__ import annotations

import pytest

from analytics_studio.measures import MeasureError, evaluate_measures
from tools.dax_oracle_diff import HEADERS, LOCAL_ROWS, local

ROLLUP_BY_REGION = 'SUMMARIZE(Facts,ROLLUP(Facts[Region]),"s",{})'
# dax_battery_hunt_w244.json
SUBTOTAL_IS_OUTER_VALUE = [
    ("12", "SUMX", "COUNTROWS(VALUES(Facts[Quantity]))", "[s]"),
    ("6", "MAXX", "COUNTROWS(VALUES(Facts[Quantity]))", "[s]"),
    ("18", "SUMX", 'CALCULATE(SUM(Facts[Sales]),Facts[Note]="Paid")', "[s]"),
    ("26", "SUMX", "CALCULATE(MAX(Facts[Quantity]),Facts[Sales]>1)", "[s]*2"),
    ("5", "MAXX", "CALCULATE(MAX(Facts[Quantity]),ALL(Facts[Sales]))", "[s]"),
    ("1.5", "AVERAGEX", 'CALCULATE(COUNTROWS(Facts),Facts[Note]<>"Paid")', "[s]"),
]
# outside the measured limits: the subtotal does not always equal the outer value
OUTSIDE_THE_LIMITS = [
    "CALCULATE(COUNTROWS(Facts),Facts[Region]=\"East\")",  # names the rolled-up column
    "IF(ISFILTERED(Facts[Note]),1,COUNTROWS(VALUES(Facts[Note])))",
    "CALCULATE(COUNTROWS(Facts),ALL(Facts))",
    "CALCULATE(COUNTROWS(Facts),REMOVEFILTERS())",
    "CALCULATE(CALCULATE(COUNTROWS(Facts),Facts[Sales]>1),Facts[Quantity]>1)",
]


@pytest.mark.parametrize("expected,iterator,added,body", SUBTOTAL_IS_OUTER_VALUE)
def test_one_column_subtotal_is_the_value_outside_the_group(expected, iterator, added, body):
    assert local(f"{iterator}({ROLLUP_BY_REGION.format(added)},{body})") == expected


@pytest.mark.parametrize("added", OUTSIDE_THE_LIMITS)
def test_subtotals_outside_the_limits_stay_refused(added):
    assert local(f"SUMX({ROLLUP_BY_REGION.format(added)},[s])").startswith("LOCAL-REJECT:")


def test_a_filtered_column_from_outside_or_a_measure_stays_refused():
    inner = ROLLUP_BY_REGION.format('CALCULATE(SUM(Facts[Sales]),Facts[Note]="Paid")')
    assert local(f'CALCULATE(SUMX({inner},[s]),Facts[Note]="Late")').startswith("LOCAL-REJECT:")
    measures = [
        {"name": "M", "expression": "IF(ISFILTERED(Facts[Region]),1,2)"},
        {"name": "P", "expression": f"SUMX({ROLLUP_BY_REGION.format('[M]')},[s])"},
    ]
    with pytest.raises(MeasureError):
        evaluate_measures(measures, LOCAL_ROWS, HEADERS, "Facts", measure_names=["P"])
