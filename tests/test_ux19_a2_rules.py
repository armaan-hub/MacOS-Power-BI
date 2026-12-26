"""UX19.A2: derived rules for values the app refused. Every expected value is a saved Power BI answer on the default Facts table of
tools/dax_oracle_diff.py, in the tools/parity battery named beside it."""
from __future__ import annotations

import pytest

from analytics_studio.measures import MeasureError, evaluate_measures
from tools.dax_oracle_diff import HEADERS, LOCAL_ROWS, local

VARIANT = 'IFERROR(1/SUM(Facts[Quantity]),"d0")'
TAKEN_BRANCH = [
    # dax_battery_hunt_w240.json
    ("True", "ISINTEGER(COALESCE(3,TRUE()))"),
    ("False", "ISDOUBLE(COALESCE(1,FALSE()))"),
    ("False", "ISINT64(IF(CURRENCY(1)>0,TRUE(),1))"),
    ("False", "ISINT64(IF(TRUE(),MAX(Facts[Region]),1))"),
    ("False", "ISINTEGER(SWITCH(TRUE(),TRUE(),MAX(Facts[Sales]),TRUE()))"),
    # dax_battery_hunt_w239.json, w242.json
    ("True", "ISDOUBLE(IF(TRUE(),MIN(Facts[Sales]),TRUE()))"),
    ("False", "ISINT64(COALESCE(MAX(Facts[Region]),1))"),
    # dax_battery_hunt_w244.json: a branch that iterates a Variant column
    ("True", f'ISDOUBLE(SWITCH(TRUE(),TRUE(),0.5,MAXX(ADDCOLUMNS(Facts,"v",{VARIANT}),[v])))'),
    ("True", 'ISDECIMAL(COALESCE(MAXX(SUMMARIZE(Facts,Facts[Note],"v",IF(MAX(Facts[Quantity])>2,CURRENCY(3),7)),[v]),TRUE()))'),
    ("False", f'CALCULATE(ISINTEGER(COALESCE(0.5,MINX(ADDCOLUMNS(Facts,"v",{VARIANT}),[v]))),ALL(Facts))'),
    ("True", f'CALCULATE(ISCURRENCY(COALESCE(CURRENCY(3),MAXX(ADDCOLUMNS(VALUES(Facts[Region]),"v",{VARIANT}),[v]))),ALL(Facts))'),
]
# Power BI's answer differs from "the taken branch decides" (dax_battery_hunt_w239.json, hunt_review244.json): these stay refused
JOINED_TYPES = [
    "ISINTEGER(IF(FALSE(),(CURRENCY(5))=MAX(Facts[Sales]),IF((SUM(Facts[Sales])^0.5)>1,COUNT(Facts[Sales]),SUM(Facts[Sales]))))",
    "ISINT64(COALESCE(SWITCH(1,1,(1),CURRENCY(FALSE())),(IF(FALSE(),MAX(Facts[Quantity])^0.3,COUNT(Facts[Sales])))&1))",
    'ISDOUBLE(COALESCE(IF(1=2,MAXX(SELECTCOLUMNS(SUMMARIZE(Facts,Facts[Note],Facts[Region]),"v",'
    "SWITCH(TRUE(),SUM(Facts[Quantity])>9,1,SUM(Facts[Quantity])>3,2.5,3)),[v]),BLANK()),CURRENCY(3)))",
    # AVERAGEX / VALUE in an untaken branch
    'ISINTEGER(IF(TRUE(),1,AVERAGEX(Facts,Facts[Sales])&""))',
    'ISINTEGER(IF(TRUE(),1,VALUE(MAX(Facts[Note]))&""))',
]


@pytest.mark.parametrize("expected,expression", TAKEN_BRANCH)
def test_the_taken_branch_decides_a_number_type_test(expected, expression):
    assert local(expression) == expected


@pytest.mark.parametrize("expression", JOINED_TYPES)
def test_joined_branch_types_are_not_answered_by_the_taken_branch(expression):
    assert local(expression).startswith("LOCAL-REJECT:")


# a text or True/False result beside numbers of two number types (BLANK ignored): the taken branch does not decide
TEXT_BESIDE_TWO_NUMBER_TYPES = [
    'ISINTEGER(SWITCH(5,3,"t",5,11,2.25))',
    'ISINT64(COALESCE(11,2.25,"t"))',
    'ISDOUBLE(IF(TRUE(),IF(TRUE(),2.25,FALSE()),7))',
    'ISCURRENCY(IFERROR(CURRENCY(2),SWITCH(1,1,"t",2,7)))',
    'ISINTEGER(IF(TRUE(),11,IF(FALSE(),TRUE(),CURRENCY(2))))',
]


@pytest.mark.parametrize("expression", TEXT_BESIDE_TWO_NUMBER_TYPES)
def test_text_beside_two_number_types_stays_refused(expression):
    assert local(expression).startswith("LOCAL-REJECT:")


def test_one_number_type_beside_text_or_blank_is_still_answered():
    assert local('ISINTEGER(SWITCH(5,3,"t",5,11,12))') == "True"
    assert local('ISINTEGER(SWITCH(5,3,"t",5,11,BLANK()))') == "True"


@pytest.mark.parametrize("branch", ["[J]", 'IF(TRUE(),[J],"")', "COALESCE(MAXX(Facts,[J]),2)"])
def test_a_measure_named_in_a_branch_stays_refused(branch):
    measures = [
        {"name": "J", "expression": 'VALUE("12")&""'},
        {"name": "P", "expression": f"ISINTEGER(IF(TRUE(),1,{branch}))"},
    ]
    with pytest.raises(MeasureError):
        evaluate_measures(measures, LOCAL_ROWS, HEADERS, "Facts", measure_names=["P"])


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


# the full replay: Power BI gives an error or another answer than the taken branch's (dax_battery_typeerr31_extra, typeerr54_extra,
# hunt_w240 to w242, hunt_review242). The reasons: a failing branch, a mixed conditional under an operator, a table read as a value.
TAKEN_BRANCH_IS_NOT_ENOUGH = [
    'ISCURRENCY(IF(1=0,"t",ROUND("c",1)))',
    'ISDECIMAL(IF(1=0,TRUE(),"a"+0))',
    'ISDOUBLE(SWITCH(1,1,"a"+0,TRUE()))',
    "ISINT64(IF(TRUE(),ABS(IF(TRUE(),FALSE(),AVERAGE(Facts[Quantity]))),2.5))",
    'ISDOUBLE(IF(MIN(Facts[Quantity])=0,INT(COALESCE(TRUE(),"12")),2.5))',
    "CALCULATE(ISINT64(IF(HASONEVALUE(Facts[Region]),VALUES(Facts[Region]),COALESCE(BLANK(),3,AVERAGE(Facts[Quantity])))),ALL(Facts))",
]


@pytest.mark.parametrize("expression", TAKEN_BRANCH_IS_NOT_ENOUGH)
def test_a_branch_that_changes_the_whole_type_keeps_the_refusal(expression):
    assert local(expression).startswith("LOCAL-REJECT:")
