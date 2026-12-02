"""List.LastN, Table.LastN and Table.Join with JoinAlgorithm.Dynamic, checked against Power BI's saved answers
(tests/pq_lastn_answers.json; TASK 117 rounds F and A).

Each probe is an M expression. For each one:
- the engine refuses it (its text says "is not supported by this engine yet"), or
- the engine's answer equals the saved Power BI answer and no engine gap was noted.

A probe that is neither is "dangerous": the engine would store a value (or an error) that differs from Power BI. The
count of dangerous probes must stay 0, except for the KNOWN_GAPS listed below, which are strict expected failures so
they stay visible in the test report. Answers are never edited here; a mismatch is fixed in the engine.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP_PHRASE = "is not supported by this engine yet"
PROBES = json.loads((Path(__file__).parent / "pq_lastn_answers.json").read_text(encoding="utf-8"))["probes"]

# id -> reason. The engine builds list literal items eagerly (the same general gap as t064 in the small-functions
# tests), so List.LastN cannot skip an item that raises. Power BI keeps the item lazy and returns {3}.
KNOWN_GAPS = {
    "F-f228": "List literal items are built eagerly: an item that raises is now a refused engine gap (LAZY1a), so the "
              "probe is refused; Power BI gives the record with HasError false and Value {3} (general list-literal gap).",
    "F-f229": "LAZY1a: the list literal with an item that raises is an engine gap, so the probe is refused (the gap has "
              "no message text, so this classifier does not count it as refused); Power BI gives the error x.",
}


def _classify(probe: dict) -> tuple:
    """refused: the engine refuses with an engine-gap text. equal: the engine answer is the saved Power BI answer and no
    gap was noted. dangerous: anything else."""
    before = V.engine_gap_count()
    text = evaluate_to_text(probe["expression"])
    gapped = V.engine_gap_count() != before
    if gapped and GAP_PHRASE in (V.last_engine_gap_message() or ""):
        return ("refused", text)
    if text == probe["power_bi_answer"] and not gapped:
        return ("equal", text)
    return ("dangerous", text)


@pytest.mark.parametrize(
    "probe",
    [pytest.param(probe, id=probe["id"], marks=(pytest.mark.xfail(strict=True, reason=KNOWN_GAPS[probe["id"]]),)
                  if probe["id"] in KNOWN_GAPS else ())
     for probe in PROBES],
)
def test_lastn_probe_equals_power_bi_or_is_refused(probe: dict) -> None:
    outcome, detail = _classify(probe)
    assert outcome != "dangerous", (
        f"{probe['id']} gives {detail!r} but Power BI answers {probe['power_bi_answer']!r}: {probe['expression']}")


def test_lastn_probe_counts_and_no_dangerous_answer() -> None:
    counts = {"equal": 0, "refused": 0, "dangerous": 0, "known_gap": 0}
    for probe in PROBES:
        if probe["id"] in KNOWN_GAPS:
            counts["known_gap"] += 1
            continue
        counts[_classify(probe)[0]] += 1
    print(f"\nLastN/Join probes: equal {counts['equal']} refused {counts['refused']} dangerous {counts['dangerous']} "
          f"known gap {counts['known_gap']} of {len(PROBES)}")
    assert counts["dangerous"] == 0
    assert counts["equal"] + counts["refused"] + counts["known_gap"] == len(PROBES)
    assert counts["equal"] > 0


# ---- own checks for the rules where the saved rows do not cover the exact text (texts measured in round A) ----

@pytest.mark.parametrize(("expression", "answer"), [
    ("List.LastN({1,2,3})", "ERR:Expression.Error: We expected a CountOrCondition value."),
    ("List.LastN()", "ERR:Expression.Error: 0 arguments were passed to a function which expects between 1 and 2."),
    ("List.LastN({1,2,3},null,null)", "ERR:Expression.Error: 3 arguments were passed to a function which expects "
                                       "between 1 and 2."),
    ("List.LastN({1,2,3},null,error \"extra\")", "ERR:Expression.Error: extra"),
    ("try List.LastN({1,2,3},null,null) otherwise \"ERR\"", 'V:text:"ERR"'),
    ("List.LastN({1,2,3},2)", "V:list:[number:2,number:3]"),
    ("List.LastN({1,2,3},null)", "ERR:Expression.Error: We expected a CountOrCondition value."),
    ("Table.LastN(#table({\"a\"},{{1},{2}}),null,null)", "ERR:Expression.Error: 3 arguments were passed to a function "
                                                          "which expects between 1 and 2."),
])
def test_arity_and_omitted_count_match_measured_text(expression: str, answer: str) -> None:
    assert evaluate_to_text(expression) == answer


def test_arity_error_record_fields_match_measured_row() -> None:
    expression = ("let e=(try List.LastN({1,2,3},null,null))[Error] in [M=e[Message],"
                  "MF=e[#\"Message.Format\"],C=e[ErrorCode]]")
    assert evaluate_to_text(expression) == (
        'V:record:["M"=text:"3 arguments were passed to a function which expects between 1 and 2.",'
        '"MF"=text:"#{0} arguments were passed to a function which expects between #{1} and #{2}.",'
        '"C"=text:"10067"]')


@pytest.mark.parametrize("expression", [
    "List.LastN({1,2,3},1e30)",
    "Table.LastN(#table({\"a\"},{{1},{2}}),1e30)",
])
def test_count_beyond_64_bit_range_is_refused_not_guessed(expression: str) -> None:
    before = V.engine_gap_count()
    evaluate_to_text(expression)
    assert V.engine_gap_count() > before, expression
    assert GAP_PHRASE in (V.last_engine_gap_message() or "")


def test_count_out_of_range_message_parameters_are_count() -> None:
    # The brief's rule 2 (Message.Parameters {"count"}); no saved row covers this field.
    expression = "let e=(try List.LastN({1,2,3},-1))[Error] in e[#\"Message.Parameters\"]"
    assert evaluate_to_text(expression) == 'V:list:[text:"count"]'


def test_join_dynamic_with_key_comparers_is_refused() -> None:
    expression = ('Table.Join(#table({"a","b"},{{1,"x"}}),{"a"},#table({"a","c"},{{1,"p"}}),{"a"},JoinKind.Inner,'
                  'JoinAlgorithm.Dynamic,{1})')
    before = V.engine_gap_count()
    evaluate_to_text(expression)
    assert V.engine_gap_count() > before
    assert GAP_PHRASE in (V.last_engine_gap_message() or "")


def test_join_dynamic_equals_default_join() -> None:
    default = evaluate_to_text('Table.Join(#table({"a","b"},{{1,"x"},{2,"y"}}),{"a"},#table({"a","c"},{{1,"p"}}),{"a"})')
    dynamic = evaluate_to_text('Table.Join(#table({"a","b"},{{1,"x"},{2,"y"}}),{"a"},#table({"a","c"},{{1,"p"}}),{"a"},'
                               'JoinKind.Inner,JoinAlgorithm.Dynamic)')
    assert dynamic == default


def test_last_n_does_not_force_items_it_does_not_return() -> None:
    # Unit-level laziness: the item that is not returned is a Thunk that raises; List.LastN must not evaluate it.
    # (The list literal gap in KNOWN_GAPS is separate: the literal itself is built eagerly.)
    from analytics_studio.m_engine import list_fns

    def boom():
        raise V.MError("Expression.Error", "x")

    lst = V.List((V.Number(1.0), V.Thunk(boom), V.Number(3.0)))
    out = list_fns._last_n(lst, V.Number(1.0))
    assert [V.force(item).value for item in out.items] == [3.0]
