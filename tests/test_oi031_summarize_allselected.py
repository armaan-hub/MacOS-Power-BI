"""OI-031: ALLSELECTED / ALL inside the added column of SUMMARIZE (briefs/UX18_OI031_design.md, rules A1 / A2). Expected answers are the saved Power BI answers of the batteries."""

from __future__ import annotations

import functools
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import parity_check  # noqa: E402


@functools.lru_cache(maxsize=None)
def battery(name):
    return json.loads((parity_check.PARITY / f"{name}.json").read_text())


def saved(case):
    """(expression, Facts rows, saved Power BI answer) of a case id "battery:facts|expression"."""
    name, rest = case.split(":", 1)
    facts, expression = rest.split("|", 1)
    held = battery(name)
    item = next(i for i in held["items"] if i["expr"] == expression and i.get("facts") == (facts or None))
    return expression, held["facts_tables"][facts] if facts else None, item["powerbi"]


def check(case):
    expression, facts, powerbi = saved(case)
    answer = parity_check.dax.local(expression, facts) if facts is not None else parity_check.dax.local(expression)
    assert parity_check.dax.same(powerbi, answer), (powerbi, answer)


ALLSELECTED_CASES = [
    'dax_battery_hunt_review246:2|CALCULATE(AVERAGEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),REMOVEFILTERS(Facts[Quantity],Facts[Note]))),[s]),KEEPFILTERS(Facts[Note]<>"North"))',
    'dax_battery_hunt_review246:2|CALCULATE(CONCATENATEX(SUMMARIZE(Facts,Facts[Sales],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),ALLSELECTED(Facts[Region]))),IF(ISBLANK([s]),"b",[s]),"|",[s],ASC,Facts[Sales],ASC),KEEPFILTERS(Facts[Note]<>"North"))',
    'dax_battery_hunt_review246:2|CALCULATE(MAXX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Note],Facts[Sales],"s",CALCULATE(CALCULATE(SUM(Facts[Quantity]),ALLSELECTED(Facts[Sales],Facts[Note])),Facts[Note]<>"North")),[s]),ALL(Facts[Sales]))',
    'dax_battery_hunt_review246:2|CALCULATE(MAXX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),Facts[Note]="East")),[s]),ALL(Facts[Sales]))',
    'dax_battery_hunt_review246:2|CALCULATE(SUMX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Note],"s",CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Sales],Facts[Note]))),[s]),KEEPFILTERS(Facts[Note]<>"North"))',
    'dax_battery_hunt_review246:2|CALCULATE(SUMX(SUMMARIZE(FILTER(Facts,Facts[Quantity]>1),Facts[Note],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),ALLEXCEPT(Facts,Facts[Region]))),[s]),Facts[Quantity]>1)',
    'dax_battery_hunt_review246:2|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Sales],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),VALUES(Facts[Sales]))),[s]),Facts[Quantity]>1,Facts[Sales]<5)',
    'dax_battery_hunt_review246:2|SUMX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Note],"s",CALCULATE(DISTINCTCOUNT(Facts[Region]),ALLSELECTED(Facts[Sales],Facts[Note]))),[s])',
    'dax_battery_hunt_review246:3|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Region],Facts[Quantity],Facts[Note],"s",SUMX(VALUES(Facts[Region]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Quantity])))),[s]),Facts[Quantity]>1)',
    'dax_battery_hunt_review246:3|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Region],Facts[Quantity],Facts[Note],"s",SUMX(VALUES(Facts[Region]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Quantity],Facts[Note])))),[s]),Facts[Quantity]>1)',
    'dax_battery_hunt_review246:5|CALCULATE(AVERAGEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),REMOVEFILTERS(Facts[Quantity],Facts[Note]))),[s]),KEEPFILTERS(Facts[Note]<>"North"))',
    'dax_battery_hunt_review246:5|CALCULATE(AVERAGEX(SUMMARIZE(Facts,Facts[Region],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Note])),FILTER(ALL(Facts[Sales]),Facts[Sales]>1))),[s]),Facts[Sales]>1)',
    'dax_battery_hunt_review246:5|CALCULATE(CONCATENATEX(SUMMARIZE(Facts,Facts[Sales],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),ALLSELECTED(Facts[Region]))),IF(ISBLANK([s]),"b",[s]),"|",[s],ASC,Facts[Sales],ASC),KEEPFILTERS(Facts[Note]<>"North"))',
    'dax_battery_hunt_review246:5|CALCULATE(MAXX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Note],Facts[Sales],"s",CALCULATE(CALCULATE(SUM(Facts[Quantity]),ALLSELECTED(Facts[Sales],Facts[Note])),Facts[Note]<>"North")),[s]),ALL(Facts[Sales]))',
    'dax_battery_hunt_review246:5|CALCULATE(MAXX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Sales],"s",SUMX(VALUES(Facts[Region]),CALCULATE(SUM(Facts[Quantity]),ALLSELECTED(Facts)))),[s]),ALL(Facts[Sales]))',
    'dax_battery_hunt_review246:5|CALCULATE(MAXX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),Facts[Note]="East")),[s]),ALL(Facts[Sales]))',
    'dax_battery_hunt_review246:5|CALCULATE(SUMX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Note],"s",CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Sales],Facts[Note]))),[s]),KEEPFILTERS(Facts[Note]<>"North"))',
    'dax_battery_hunt_review246:5|CALCULATE(SUMX(SUMMARIZE(FILTER(Facts,Facts[Quantity]>1),Facts[Note],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),ALLEXCEPT(Facts,Facts[Region]))),[s]),Facts[Quantity]>1)',
    'dax_battery_hunt_review246:5|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Sales]))),"t",COUNTROWS(Facts)),[s]),Facts[Sales]>1)',
    'dax_battery_hunt_review246:5|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Sales],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),VALUES(Facts[Sales]))),[s]),Facts[Quantity]>1,Facts[Sales]<5)',
    'dax_battery_hunt_review246:5|SUMX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Note],"s",CALCULATE(DISTINCTCOUNT(Facts[Region]),ALLSELECTED(Facts[Sales],Facts[Note]))),[s])',
    'dax_battery_hunt_review246:6|CALCULATE(AVERAGEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),REMOVEFILTERS(Facts[Quantity],Facts[Note]))),[s]),KEEPFILTERS(Facts[Note]<>"North"))',
    'dax_battery_hunt_review246:6|CALCULATE(AVERAGEX(SUMMARIZE(Facts,Facts[Region],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Note])),FILTER(ALL(Facts[Sales]),Facts[Sales]>1))),[s]),Facts[Sales]>1)',
    'dax_battery_hunt_review246:6|CALCULATE(CONCATENATEX(SUMMARIZE(Facts,Facts[Sales],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),ALLSELECTED(Facts[Region]))),IF(ISBLANK([s]),"b",[s]),"|",[s],ASC,Facts[Sales],ASC),KEEPFILTERS(Facts[Note]<>"North"))',
    'dax_battery_hunt_review246:6|CALCULATE(MAXX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Note],Facts[Sales],"s",CALCULATE(CALCULATE(SUM(Facts[Quantity]),ALLSELECTED(Facts[Sales],Facts[Note])),Facts[Note]<>"North")),[s]),ALL(Facts[Sales]))',
    'dax_battery_hunt_review246:6|CALCULATE(MAXX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Sales],"s",SUMX(VALUES(Facts[Region]),CALCULATE(SUM(Facts[Quantity]),ALLSELECTED(Facts)))),[s]),ALL(Facts[Sales]))',
    'dax_battery_hunt_review246:6|CALCULATE(MAXX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),Facts[Note]="East")),[s]),ALL(Facts[Sales]))',
    'dax_battery_hunt_review246:6|CALCULATE(SUMX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Note],"s",CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Sales],Facts[Note]))),[s]),KEEPFILTERS(Facts[Note]<>"North"))',
    'dax_battery_hunt_review246:6|CALCULATE(SUMX(SUMMARIZE(FILTER(Facts,Facts[Quantity]>1),Facts[Note],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),ALLEXCEPT(Facts,Facts[Region]))),[s]),Facts[Quantity]>1)',
    'dax_battery_hunt_review246:6|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Sales]))),"t",COUNTROWS(Facts)),[s]),Facts[Sales]>1)',
    'dax_battery_hunt_review246:6|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Sales],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Region])),VALUES(Facts[Sales]))),[s]),Facts[Quantity]>1,Facts[Sales]<5)',
    'dax_battery_hunt_review246:6|SUMX(SUMMARIZE(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),"u",1),Facts[Note],"s",CALCULATE(DISTINCTCOUNT(Facts[Region]),ALLSELECTED(Facts[Sales],Facts[Note]))),[s])',
]


@pytest.mark.parametrize("case", ALLSELECTED_CASES)
def test_allselected_in_a_summarize_column(case):
    check(case)


# Rule B1: a loop over VALUES(column) beside a CALCULATE that clears or replaces a group key walks the values without that key's filter
LOOP_CASES = [
    'dax_battery_hunt_review246:5|CONCATENATEX(SUMMARIZE(Facts,Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Sales])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Note],ASC,Facts[Sales],ASC)',
    'dax_battery_hunt_review246:5|CONCATENATEX(SUMMARIZE(Facts,Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),Facts[Sales]>1))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Note],ASC,Facts[Sales],ASC)',
    'dax_battery_hunt_review246:5|CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Sales],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(SUM(Facts[Quantity]),ALL(Facts[Sales])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Region],ASC,Facts[Sales],ASC)',
    'dax_battery_hunt_review246:6|CONCATENATEX(SUMMARIZE(Facts,Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Sales])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Note],ASC,Facts[Sales],ASC)',
    'dax_battery_hunt_review246:6|CONCATENATEX(SUMMARIZE(Facts,Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),Facts[Sales]>1))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Note],ASC,Facts[Sales],ASC)',
    'dax_battery_hunt_review246:6|CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Sales],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(SUM(Facts[Quantity]),ALL(Facts[Sales])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Region],ASC,Facts[Sales],ASC)',
    'dax_battery_hunt_ux173:21|CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Note],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Note])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Region],ASC,Facts[Note],ASC)',
    'dax_battery_hunt_ux173:22|CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Sales],"s",SUMX(VALUES(Facts[Note]),CALCULATE(SUM(Facts[Sales]),ALL(Facts[Sales])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Region],ASC,Facts[Sales],ASC)',
    'dax_battery_hunt_ux173:22|CALCULATE(CONCATENATEX(SUMMARIZE(Facts,Facts[Quantity],"s",SUMX(VALUES(Facts[Sales]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Quantity])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Quantity],ASC),KEEPFILTERS(Facts[Region]<>"East"))',
    'dax_battery_hunt_ux173:23|CONCATENATEX(SUMMARIZE(Facts,Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Region]),CALCULATE(DISTINCTCOUNT(Facts[Region]),ALL(Facts[Sales])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Note],ASC,Facts[Sales],ASC)',
]


@pytest.mark.parametrize("case", LOOP_CASES)
def test_loop_beside_a_cleared_group_key(case):
    check(case)


# Saved answers that already matched before OI-031, one group per structure the rebuild must not disturb
STILL_RIGHT = {
    'allexcept_in_loop': [
        'dax_battery_hunt_review246:2|CALCULATE(CONCATENATEX(SUMMARIZE(CALCULATETABLE(Facts,ALL(Facts[Note])),Facts[Sales],Facts[Region],"s",COUNTX(VALUES(Facts[Region]),CALCULATE(SUM(Facts[Sales]),ALLEXCEPT(Facts,Facts[Note])))),[s],"|",[s],ASC,Facts[Sales],ASC),Facts[Sales]>1,Facts[Quantity]<5)',
        'dax_battery_hunt_review246:2|CALCULATE(CONCATENATEX(ADDCOLUMNS(VALUES(Facts[Region]),"s",COUNTX(VALUES(Facts[Region]),CALCULATE(SUM(Facts[Sales]),ALLEXCEPT(Facts,Facts[Note])))),[s],"|",[s],ASC,Facts[Region],ASC),Facts[Quantity]>1)',
        'dax_battery_hunt_review246:5|CALCULATE(CONCATENATEX(SUMMARIZE(CALCULATETABLE(Facts,ALL(Facts[Note])),Facts[Sales],Facts[Region],"s",COUNTX(VALUES(Facts[Region]),CALCULATE(SUM(Facts[Sales]),ALLEXCEPT(Facts,Facts[Note])))),[s],"|",[s],ASC,Facts[Sales],ASC),Facts[Sales]>1,Facts[Quantity]<5)',
    ],
    'allselected_with_remove': [
        'dax_battery_hunt_ux173:21|CALCULATE(CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",SUMX(VALUES(Facts[Region]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Region]),REMOVEFILTERS(Facts[Note])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Note],ASC),KEEPFILTERS(Facts[Region]<>"North"),ALL(Facts[Sales]))',
        'dax_battery_hunt_ux173:23|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Sales]),REMOVEFILTERS(Facts[Note]))),[s]),Facts[Sales]>3,Facts[Note]<>"z")',
        'dax_battery_hunt_ux173:23|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Region],"s",CALCULATE(SUM(Facts[Sales]),ALL(Facts[Quantity]),ALLSELECTED(Facts[Region]))),[s]),Facts[Quantity]=2)',
    ],
    'calculatetable_input': [
        'dax_battery_hunt_review246:2|SUMX(SUMMARIZE(CALCULATETABLE(Facts,Facts[Region]<>"North"),Facts[Sales],"s",CALCULATE(AVERAGE(Facts[Sales]),ALLSELECTED(Facts[Region]),Facts[Quantity]>1)),[s])',
        'dax_battery_hunt_review246:2|CALCULATE(MAXX(ADDCOLUMNS(SUMMARIZE(CALCULATETABLE(Facts,ALL(Facts[Note])),Facts[Region],Facts[Note]),"s",SUMX(VALUES(Facts[Note]),CALCULATE(SUM(Facts[Sales]),ALLSELECTED(Facts[Quantity])))),[s]),KEEPFILTERS(Facts[Note]<>"Late"))',
        'dax_battery_hunt_review246:2|CALCULATE(AVERAGEX(ADDCOLUMNS(SUMMARIZE(CALCULATETABLE(Facts,Facts[Region]<>"North"),Facts[Region]),"s",COUNTROWS(CALCULATETABLE(Facts,ALLSELECTED(Facts[Quantity])))),[s]),Facts[Region]="East")',
    ],
    'filter_all_input': [
        'dax_battery_hunt_review246:2|CONCATENATEX(SUMMARIZE(FILTER(ALL(Facts),Facts[Sales]>=0),Facts[Quantity],"s",CALCULATE(AVERAGE(Facts[Sales]),ALLSELECTED(Facts[Region]),Facts[Quantity]>1)),[s],"|",[s],ASC,Facts[Quantity],ASC)',
        'dax_battery_hunt_review246:2|CALCULATE(CONCATENATEX(SUMMARIZE(FILTER(ALL(Facts),Facts[Sales]>=0),Facts[Quantity],"s",CALCULATE(AVERAGE(Facts[Sales]),ALLSELECTED(Facts[Region]),Facts[Quantity]>1)),[s],"|",[s],ASC,Facts[Quantity],ASC),Facts[Quantity]>1)',
        'dax_battery_hunt_review246:2|COUNTROWS(SUMMARIZE(FILTER(ALL(Facts),Facts[Sales]>=0),Facts[Quantity],Facts[Note],"s",CALCULATE(CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Note])),Facts[Sales]>1)))',
    ],
    'keepfilters_inside': [
        'dax_battery_hunt_review246:2|CALCULATE(SUMX(SUMMARIZE(SUMMARIZE(Facts,Facts[Note],Facts[Quantity]),Facts[Note],"s",SUMX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts),KEEPFILTERS(Facts[Quantity]>1)))),[s]),Facts[Quantity]>1)',
        'dax_battery_hunt_review246:2|CALCULATE(SUMX(SUMMARIZE(SUMMARIZE(Facts,Facts[Region],Facts[Sales]),Facts[Region],"s",SUMX(VALUES(Facts[Region]),CALCULATE(COUNTROWS(Facts),KEEPFILTERS(Facts[Sales]>1)))),[s]*2),KEEPFILTERS(Facts[Region]<>"North"))',
        'dax_battery_hunt_review246:5|CALCULATE(SUMX(SUMMARIZE(SUMMARIZE(Facts,Facts[Note],Facts[Quantity]),Facts[Note],"s",SUMX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts),KEEPFILTERS(Facts[Quantity]>1)))),[s]),Facts[Quantity]>1)',
    ],
    'loop_over_cleared': [
        'dax_battery_hunt_ux173:21|CALCULATE(CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",SUMX(VALUES(Facts[Region]),CALCULATE(MAX(Facts[Quantity]),ALL(Facts[Region])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Note],ASC),Facts[Quantity]>1)',
        'dax_battery_hunt_w244:2|CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Region],Facts[Quantity],"s",SUMX(VALUES(Facts[Note]),CALCULATE(SUM(Facts[Sales]),REMOVEFILTERS(Facts[Note])))),[s]),ALL(Facts[Quantity]))',
        'dax_battery_hunt_w244:2|CALCULATE(AVERAGEX(SUMMARIZE(Facts,Facts[Region],Facts[Quantity],"s",SUMX(VALUES(Facts[Note]),CALCULATE(SUM(Facts[Sales]),REMOVEFILTERS(Facts[Note])))),[s]),KEEPFILTERS(Facts[Region]<>"North"))',
    ],
    'shadow': [
        'dax_battery_allselected_shadow:|SUMX(Facts,COUNTROWS(ALLSELECTED(Facts)))',
        'dax_battery_allselected_shadow:|SUMX(FILTER(Facts,Facts[Quantity]>2),COUNTROWS(ALLSELECTED(Facts)))',
        'dax_battery_allselected_shadow:|SUMX(FILTER(Facts,Facts[Quantity]>2),COUNTROWS(ALLSELECTED(Facts[Quantity])))',
    ],
    'summarize_of_summarize': [
        'dax_battery_hunt_review246:2|CALCULATE(SUMX(SUMMARIZE(SUMMARIZE(Facts,Facts[Note],Facts[Quantity]),Facts[Note],"s",SUMX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts),KEEPFILTERS(Facts[Quantity]>1)))),[s]),Facts[Quantity]>1)',
        'dax_battery_hunt_review246:2|CALCULATE(AVERAGEX(SUMMARIZE(SUMMARIZE(Facts,Facts[Note],Facts[Sales]),Facts[Note],"s",SUMX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts),Facts[Quantity]>1))),[s]),KEEPFILTERS(Facts[Note]<>"North"))',
        'dax_battery_hunt_review246:2|CALCULATE(SUMX(SUMMARIZE(SUMMARIZE(Facts,Facts[Note],Facts[Quantity]),Facts[Note],"s",SUMX(VALUES(Facts[Region]),CALCULATE(SUM(Facts[Sales]),ALLSELECTED(Facts[Quantity],Facts[Note])))),[s]),Facts[Quantity]>1)',
    ],
    'topn_input': [
        'dax_battery_hunt_review246:2|CALCULATE(CONCATENATEX(SUMMARIZE(TOPN(3,Facts,Facts[Quantity],DESC),Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Sales])))),IF(ISBLANK([s]),"b",[s]),"|",[s],ASC,Facts[Sales],ASC),Facts[Note]="East")',
        'dax_battery_hunt_review246:2|CALCULATE(SUMX(SUMMARIZE(TOPN(3,Facts,Facts[Quantity],DESC),Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Region]),CALCULATE(SUM(Facts[Quantity]),ALLSELECTED(Facts[Sales],Facts[Note])))),[s]),ALL(Facts[Sales]))',
        'dax_battery_hunt_review246:5|CALCULATE(CONCATENATEX(SUMMARIZE(TOPN(3,Facts,Facts[Quantity],DESC),Facts[Note],Facts[Sales],"s",SUMX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Sales])))),IF(ISBLANK([s]),"b",[s]),"|",[s],ASC,Facts[Sales],ASC),Facts[Note]="East")',
    ],
    'two_loops': [
        'dax_battery_hunt_w246:2|MAXX(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note]),"s",CONCATENATEX(VALUES(Facts[Region]),Facts[Region],"-")),FORMAT(MAXX(VALUES(Facts[Quantity]),Facts[Quantity]),"0.##"))',
        'dax_battery_hunt_w246:3|MAXX(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note]),"s",CONCATENATEX(VALUES(Facts[Region]),Facts[Region],"-")),FORMAT(MAXX(VALUES(Facts[Quantity]),Facts[Quantity]),"0.##"))',
        'dax_battery_hunt_w246:4|MAXX(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note]),"s",CONCATENATEX(VALUES(Facts[Region]),Facts[Region],"-")),FORMAT(MAXX(VALUES(Facts[Quantity]),Facts[Quantity]),"0.##"))',
    ],
}


@pytest.mark.parametrize("case", [case for cases in STILL_RIGHT.values() for case in cases])
def test_saved_answers_that_already_matched(case):
    check(case)


# Rule B1 needs every cleared or compared column to be a group key. Power BI answers: briefs/UX18_pbi_answers.md, section UX18.B4 (P1 to P7), built-in Facts table
NOT_ONLY_KEYS = [
    pytest.param('CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Note],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),REMOVEFILTERS(Facts[Note],Facts[Sales])))),[s],"|",Facts[Region],ASC,Facts[Note],ASC)', '1|2|1|1|1', id="P1"),
    pytest.param('CALCULATE(CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Note],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(SUM(Facts[Quantity]),ALL(Facts[Sales],Facts[Note])))),[s],"|",Facts[Region],ASC,Facts[Note],ASC),Facts[Quantity]>1)', '5|2|4|3', id="P2"),
    pytest.param('CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Note],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Note]),Facts[Sales]>1))),[s],"|",Facts[Region],ASC,Facts[Note],ASC)', '1|1||1|', id="P3"),
    pytest.param('CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Note],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Note]),ALL(Facts[Sales])))),[s],"|",Facts[Region],ASC,Facts[Note],ASC)', '1|2|1|1|1', id="P4"),
    pytest.param('CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Note],"s",AVERAGEX(VALUES(Facts[Quantity]),CALCULATE(SUM(Facts[Sales]),ALL(Facts[Sales],Facts[Region])))),[s],"|",Facts[Region],ASC,Facts[Note],ASC)', '2.5|4.5||20|0', id="P5"),
    pytest.param('CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Note],"s",MAXX(VALUES(Facts[Quantity]),CALCULATE(SUM(Facts[Sales]),REMOVEFILTERS(Facts[Note]),Facts[Sales]>0))),[s],"|",Facts[Region],ASC,Facts[Note],ASC)', '2.5|10.5||20|', id="P6"),
    pytest.param('CONCATENATEX(SUMMARIZE(Facts,Facts[Region],Facts[Note],"s",COUNTX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Note])))),[s],"|",Facts[Region],ASC,Facts[Note],ASC)', '1|2|1|1|1', id="P7"),
]


@pytest.mark.parametrize("expression, powerbi", NOT_ONLY_KEYS)
def test_loop_beside_a_cleared_column_that_is_no_group_key(expression, powerbi):
    answer = parity_check.dax.local(expression)
    assert parity_check.dax.same(powerbi, answer), (powerbi, answer)
