"""Library function argument counts (minimum and maximum) against Power BI, and the Power BI answers of the 60 signature
probes (brief SIG1; Team-Thinker TASK 107, evidence m_t107x).

tests/pq_signature_answers.json holds the 44 library functions whose minimum or maximum argument count differed from
Power BI's (Type.FunctionRequiredParameters and the parameter count), with the Power BI counts, and the 60 probe rows
(sigcall and sigcallF: 30 calls, each as a value and as its error record) with the Power BI answer text.

(a) Each function: calling with one argument fewer than the minimum, and one more than the maximum, gives Power BI's
arity error text; calling with the minimum and with the maximum number of null arguments gives no arity error.
(b) Each probe row: the engine gives Power BI's answer, or refuses with "is not supported by this engine yet" (an
engine gap noted by the error); a concrete value that differs from Power BI is a failure.

STOPPED lists the items this brief stopped (behaviour beyond a signature change): List.LastN with the count omitted
needs Power BI's error Detail, Message.Format and ErrorCode 10013, which this engine does not set yet. These are
expected failures (strict xfail), so they are visible in the test report.
"""
import json
import os
from collections import Counter

import pytest

from analytics_studio.m_engine import evaluate_to_text
from analytics_studio.m_engine import values as V

DATA = os.path.join(os.path.dirname(__file__), "pq_signature_answers.json")
REFUSAL = "is not supported by this engine yet"

with open(DATA, encoding="utf-8") as handle:
    DOC = json.load(handle)
FUNCTIONS = DOC["functions"]
ROWS = DOC["rows"]

STOPPED = {
    "List.LastN": "count omitted: Power BI's error record carries Detail (the list), Message.Format and ErrorCode "
                  "10013; this engine raises a bare error (stopped: needs more than a signature change).",
}
STOPPED_ROWS = {
    "y0054": "List.LastN with the count omitted (see STOPPED): the arity error is raised instead of the "
             "CountOrCondition error record.",
}


def _arity_text(passed: int, low: int, high: int) -> str:
    if low == high:
        return f"{passed} arguments were passed to a function which expects {high}."
    return f"{passed} arguments were passed to a function which expects between {low} and {high}."


def _nulls(count: int) -> str:
    return "(" + ",".join(["null"] * count) + ")"


def _function_params():
    for item in FUNCTIONS:
        marks = ()
        if item["name"] in STOPPED:
            marks = (pytest.mark.xfail(strict=True, reason=STOPPED[item["name"]]),)
        yield pytest.param(item, id=item["name"], marks=marks)


@pytest.mark.parametrize("item", list(_function_params()))
def test_argument_counts_match_power_bi(item):
    name, low, high = item["name"], item["min"], item["max"]
    if low > 0:
        below = evaluate_to_text(name + _nulls(low - 1))
        assert below == "ERR:Expression.Error: " + _arity_text(low - 1, low, high), below
    above = evaluate_to_text(name + _nulls(high + 1))
    assert above == "ERR:Expression.Error: " + _arity_text(high + 1, low, high), above
    for count in sorted({low, high}):
        assert "arguments were passed" not in evaluate_to_text(name + _nulls(count)), (name, count)


def test_function_table_covers_the_44_mismatches():
    names = [item["name"] for item in FUNCTIONS]
    assert len(names) == 44 and len(set(names)) == 44
    for item in FUNCTIONS:
        assert item["min"] <= item["max"], item["name"]


def _outcome(row) -> str:
    before = V.engine_gap_count()
    got = evaluate_to_text(row["expr"])
    refused = V.engine_gap_count() > before and REFUSAL in (V.last_engine_gap_message() or "")
    if row["answer"] == "UNREPRESENTABLE":
        return "unrepresentable" if got == "UNREPRESENTABLE" or refused else "different"
    if got == row["answer"]:
        return "equal"
    if refused:
        return "refused"
    return "different"


@pytest.mark.parametrize("row", [pytest.param(r, id=r["id"],
                                              marks=(pytest.mark.xfail(strict=True, reason=STOPPED_ROWS[r["id"]]),)
                                              if r["id"] in STOPPED_ROWS else ())
                                 for r in ROWS])
def test_probe_row_matches_power_bi_or_is_refused(row):
    assert _outcome(row) in ("equal", "refused", "unrepresentable"), (row["id"], evaluate_to_text(row["expr"]))


def test_probe_outcome_counts():
    counts = Counter(_outcome(row) for row in ROWS)
    print("signature probe rows:", dict(counts))
    assert counts["equal"] + counts["refused"] + counts["unrepresentable"] + counts["different"] == len(ROWS) == 60
    assert counts["different"] == len(STOPPED_ROWS)


# ---- own checks on the non-null optional arguments (refused) and the null / omitted behaviour (today's) -------------

@pytest.mark.parametrize("expr, expected", [
    ("List.Skip({1,2,3})", "V:list:[number:2,number:3]"),
    ("List.RemoveFirstN({1,2,3})", "V:list:[number:2,number:3]"),
    ("List.RemoveLastN({1,2,3})", "V:list:[number:1,number:2]"),
    ("Number.Mod(5,3,null)", "V:number:2"),
    ("Table.Buffer(#table({\"a\"},{{1}}),null)", "V:table:cols=[\"a\":\"any\"];rows=[list:[number:1]]"),
    ("Value.Add(1,2,null)", "V:number:3"),
    ("Date.ToText(#date(2024,1,2),null,null)", "V:text:\"1/2/2024\""),
    ("Record.FromTable(#table({\"Name\",\"Value\"},{{\"a\",1}}),null)", None),
])
def test_null_or_omitted_optional_argument_is_todays_behaviour(expr, expected):
    text = evaluate_to_text(expr)
    if expected is None:
        assert "arguments were passed" in text
    else:
        assert text == expected


@pytest.mark.parametrize("expr", [
    "Number.Mod(5,3,0)",
    "Number.IntegerDivide(7,2,0)",
    "Value.Add(1,2,0)",
    "List.Min({1,2},null,null,0)",
    "Date.ToText(#date(2024,1,2),null,\"en-US\")",
    "Table.Transpose(#table({\"a\"},{{1}}),\"x\")",
    "Table.Buffer(#table({\"a\"},{{1}}),5)",
])
def test_non_null_optional_argument_is_refused_not_ignored(expr):
    before = V.engine_gap_count()
    text = evaluate_to_text(expr)
    assert REFUSAL in text or REFUSAL in (V.last_engine_gap_message() or "")
    assert V.engine_gap_count() > before


def test_list_transform_many_needs_three_arguments():
    assert "2 arguments were passed to a function which expects 3." in evaluate_to_text(
        "List.TransformMany({1},each {1})")


def test_record_from_list_takes_two_arguments():
    assert "3 arguments were passed to a function which expects 2." in evaluate_to_text(
        "Record.FromList({1},{\"a\"},null)")
