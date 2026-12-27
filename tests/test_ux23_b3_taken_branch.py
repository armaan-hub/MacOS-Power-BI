"""UX23.B3 (OI-416): a number-type test of IF / SWITCH / COALESCE / IFERROR is answered by the branch that is taken (rule of UX19.A2), and stays
refused where the branch types could join. Expected values: saved Power BI answers on the default Facts table of tools/dax_oracle_diff.py."""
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

# a branch whose type the app cannot work out, beside two number types: it could be a text or True/False, so the test stays refused
UNKNOWN_BRANCHES = ['CONTAINSSTRING("a","a")', 'CALCULATE(CONTAINSSTRING("a","a"))', 'COMBINEVALUES(",","a","b")', 'PATHITEM("a|b",1)']
NESTINGS = [
    "IF(TRUE(),1,IF(TRUE(),{},0.5))",
    "IF(TRUE(),1,IF(TRUE(),0.5,{}))",
    "IF(TRUE(),{},IF(TRUE(),1,0.5))",
    "SWITCH(1,1,1,2,0.5,{})",
    "COALESCE(1,IF(TRUE(),0.5,IF(TRUE(),2,{})))",
    "IFERROR(IF(TRUE(),1,0.5),{})",
]


@pytest.mark.parametrize("function", ["ISINTEGER", "ISINT64", "ISDOUBLE", "ISDECIMAL", "ISCURRENCY"])
@pytest.mark.parametrize("shape", NESTINGS)
@pytest.mark.parametrize("branch", UNKNOWN_BRANCHES)
def test_an_unknown_branch_beside_two_number_types_stays_refused(function, shape, branch):
    assert local(f"{function}({shape.format(branch)})").startswith("LOCAL-")


# review 1: a failing condition or result of a nested conditional keeps the refusal, at every depth
FAILING_NESTED_PARTS = [
    'ISINTEGER(IF(TRUE(),1,IF(ERROR("c")>0,"a",3)))',
    'ISINTEGER(SWITCH(1,1,1,ERROR("c"),"a",3))',
    'ISINTEGER(IF(TRUE(),"a",IF(ERROR("c")>0,2,3)))',
    'ISDOUBLE(IF(TRUE(),"a",IF(TRUE(),1,COALESCE(1,SWITCH(ERROR("c"),1,2,3)))))',
    'ISINTEGER(IF(TRUE(),"a",CALCULATE(IF(TRUE(),2,IF(ERROR("c")>0,3,4)))))',
    'CALCULATE(ISINT64(IF(TRUE(),"a",IFERROR(2,IF(ERROR("c")>0,3,4)))),ALL(Facts))',
    'ISINTEGER(IF(TRUE(),"a",2+IF(TRUE(),3,IF(ERROR("c")>0,4,5))))',
    'ISINTEGER(IF(TRUE(),"a",2+IF(TRUE(),3,ERROR("c"))))',
]


@pytest.mark.parametrize("expression", FAILING_NESTED_PARTS)
def test_a_failing_part_of_a_nested_conditional_stays_refused(expression):
    assert local(expression).startswith("LOCAL-")


def test_nested_conditions_that_do_not_fail_are_still_answered():
    assert local('ISINTEGER(IF(TRUE(),1,CALCULATE(IF(HASONEVALUE(Facts[Region]),2,3),Facts[Region]="East")))') == "True"
    assert local('ISINTEGER(SWITCH(1,1,1,2,"a",3))') == "True"


# review 2: a condition that does not convert to True/False keeps the refusal, as the value of a nested IF or SWITCH(TRUE(),...)
UNCONVERTIBLE_CONDITIONS = [
    f"ISINTEGER(IF(TRUE(),1,{inner}))"
    for condition in ('MAX(Facts[Region])', '"abc"', '{"abc"}')
    for inner in (f'IF({condition},"a",3)', f'IF.EAGER({condition},"a",3)', f'SWITCH(TRUE(),{condition},"a",3)',
                  f'IF(TRUE(),3,IF({condition},"a",3))', f'CALCULATE(IF({condition},"a",3))',
                  f'IF(SWITCH(TRUE(),{condition},TRUE(),FALSE()),"a",3)')
]


@pytest.mark.parametrize("expression", UNCONVERTIBLE_CONDITIONS)
def test_an_unconvertible_condition_of_a_nested_conditional_stays_refused(expression):
    assert local(expression).startswith("LOCAL-")
