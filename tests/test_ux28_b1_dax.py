"""UX28.B1 OI-512. Expected: Power BI answers 512o-*, 512p-* (ux28_data/pbi_answers/UX28_B1_1.json, _2.json) and
512-1..5, 512-8 (briefs/ux27_pbi/dax_out.json), copied here."""
import pytest

from tools.dax_oracle_diff import local

ASKED = [
    ('512o-1', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '8-4-3|8-4-3|8-4-3'),
    ('512o-2', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",SUM(Facts[Quantity])),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '8-4-3|8-4-3|8-4-3'),
    ('512o-3', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(ADDCOLUMNS(SUMMARIZE(Facts,Facts[Note]),"s",CALCULATE(SUM(Facts[Quantity]))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '5--3|-4-|3--0'),
    ('512o-4', 'CONCATENATEX(VALUES(Facts[Note]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]))),[s],"-",Facts[Note],ASC),"|",Facts[Note],ASC)',
     '8-4-3|8-4-3|8-4-3'),
    ('512o-5', 'CONCATENATEX(VALUES(Facts[Region]),CALCULATE(CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]))),[s],"-",Facts[Note],ASC)),"|",Facts[Region],ASC)',
     '5-3|4|3-0'),
    ('512o-6', 'SUMX(Facts,SUMX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]))),[s]))',
     '90'),
    ('512o-7', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(COUNTROWS(Facts),ALL(Facts[Sales]))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '2-1-3|2-1-3|2-1-3'),
    ('512o-8', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",SUMX(Facts,Facts[Quantity])),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '8-4-3|8-4-3|8-4-3'),
    ('512o-9', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(FILTER(Facts,Facts[Quantity]>1),Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '8-4-2|8-4-2|8-4-2'),
    ('512p-1', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]),ALL(Facts[Note]))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '8-4-3|8-4-3|8-4-3'),
    ('512p-2', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(SUM(Facts[Quantity])))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '8-4-3|8-4-3|8-4-3'),
    ('512p-3', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(COUNTROWS(Facts),ALL(Facts[Note]))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '2-1-3|2-1-3|2-1-3'),
    ('512p-4', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]),ALL(Facts))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '15-15-15|15-15-15|15-15-15'),
    ('512p-5', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]),ALL(Facts[Sales]))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '8-4-3|8-4-3|8-4-3'),
    ('512p-6', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Note])))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '2-1-3|2-1-3|2-1-3'),
    ('512p-7', 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]),REMOVEFILTERS(Facts[Note]))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     '8-4-3|8-4-3|8-4-3'),
    ('512p-8', 'SUMX(VALUES(Facts[Region]),SUMX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]),ALL(Facts[Note]))),[s]))',
     '45'),
    ("512-8", 'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(SUM(Facts[Quantity]),ALL(Facts[Note])))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)',
     "8-4-3|8-4-3|8-4-3"),
]


@pytest.mark.parametrize("expression,expected", [case[1:] for case in ASKED], ids=[case[0] for case in ASKED])
def test_the_answer_is_power_bis(expression, expected):
    assert local(expression) == expected


ONE = 'CONCATENATEX(SUMMARIZE(Facts,Facts[Note],Facts[Sales],"s",%s(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Sales])))),IF(ISBLANK([s]),"b",[s]),"|",Facts[Note],ASC,Facts[Sales],ASC)'
ROWS = [["10.5", "2", "East", "Paid"], ["20", "3", "West", "Free"], ["-1.5", "1", "East", "Paid"],
        ["3", "4", "North", "Late"], ["0", "0", "West", "Paid"], ["2.5", "5", "East", "Free"]]


def test_countax_beside_all_is_refused_in_words():
    """Power BI gives 1|1|1|2|1|2 (512-1) and no rule is known."""
    answer = local(ONE % "COUNTAX", ROWS)
    assert answer.startswith("LOCAL-REJECT:COUNTAX over VALUES"), answer


@pytest.mark.parametrize("function", ["PRODUCTX", "MEDIANX", "GEOMEANX", "CONCATENATEX"])
def test_the_other_iterators_beside_all_keep_answering(function):
    assert local(ONE % function, ROWS) == "1|1|1|1|1|1"
