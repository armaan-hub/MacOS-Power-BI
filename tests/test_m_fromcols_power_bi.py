"""Table.FromColumns and type identity, checked against Power BI's saved answers (tests/pq_fromcols_answers.json;
TASK 117 rounds E and H).

Each probe is an M expression. For each one:
- the engine refuses it (its text says "is not supported by this engine yet"), or
- the engine's answer equals the saved Power BI answer and no engine gap was noted.

A probe that is neither is "dangerous": the engine would store a value (or an error) that differs from Power BI. The
count of dangerous probes must stay 0. Answers are never edited here; a mismatch is fixed in the engine.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP_PHRASE = "is not supported by this engine yet"
PROBES = json.loads((Path(__file__).parent / "pq_fromcols_answers.json").read_text(encoding="utf-8"))["probes"]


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


@pytest.mark.parametrize("probe", [pytest.param(probe, id=probe["id"]) for probe in PROBES])
def test_fromcols_probe_equals_power_bi_or_is_refused(probe: dict) -> None:
    outcome, detail = _classify(probe)
    assert outcome != "dangerous", (
        f"{probe['id']} gives {detail!r} but Power BI answers {probe['power_bi_answer']!r}: {probe['expression']}")


def test_fromcols_probe_counts_and_no_dangerous_answer() -> None:
    counts = {"equal": 0, "refused": 0, "dangerous": 0}
    for probe in PROBES:
        counts[_classify(probe)[0]] += 1
    print(f"\nFromColumns/identity probes: equal {counts['equal']} refused {counts['refused']} "
          f"dangerous {counts['dangerous']} of {len(PROBES)}")
    assert counts["dangerous"] == 0
    assert counts["equal"] + counts["refused"] == len(PROBES)
    assert counts["equal"] > 0


# ---- own checks for the rules whose saved rows do not cover the shape (not measured in Power BI: refused) ----

@pytest.mark.parametrize("expression", [
    # ragged lists with a names list or a number: only the table type form was measured
    "Table.RowCount(Table.FromColumns({{1,2,3},{\"x\"}},{\"p\",\"q\"}))",
    "Table.RowCount(Table.FromColumns({{1,2,3},{\"x\"}},2))",
    # a cell error with a names list or a number: the error is raised eagerly today, not measured
    "Table.ColumnNames(Table.FromColumns({{1,error \"e\"},{\"x\",\"y\"}},{\"p\",\"q\"}))",
])
def test_unmeasured_fromcols_shapes_are_refused_not_stored(expression: str) -> None:
    text = evaluate_to_text(expression)
    assert GAP_PHRASE in text or text.startswith("ERR:"), text
    assert not text.startswith("V:"), f"stored a value for an unmeasured shape: {text}"


def test_same_table_type_gives_same_row_type_and_literals_do_not() -> None:
    # Power BI answer check (round H): one type value gives one row type; two literals give two.
    assert evaluate_to_text("let t = type table [a=number] in Type.TableRow(t) = Type.TableRow(t)") == "V:true"
    assert evaluate_to_text("Type.TableRow(type table [a=number]) = Type.TableRow(type table [a=number])") == "V:false"


def test_same_function_value_has_same_type_and_separate_functions_do_not() -> None:
    assert evaluate_to_text("let f=(x)=>x in Value.Type(f)=Value.Type(f)") == "V:true"
    assert evaluate_to_text("Value.Type((x)=>x)=Value.Type((x)=>x)") == "V:false"
