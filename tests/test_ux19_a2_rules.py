"""UX19.A2: derived rules for values the app refused. Every expected value is a saved Power BI answer on the default Facts table of
tools/dax_oracle_diff.py, in the tools/parity battery named beside it."""
from __future__ import annotations

import pytest

from tools.dax_oracle_diff import local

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
