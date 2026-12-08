"""#shared probes checked against Power BI's saved answers (tests/pq_shared_answers.json).

Each probe is an M expression that reads #shared (Record functions, field access, Expression.Evaluate). For each one:
- the script step refuses it (its text says "is not supported by this engine yet"), or
- the engine's answer equals the saved Power BI answer and no engine gap was noted.

A probe that is neither is "dangerous": the engine would store a value that differs from Power BI. The count of
dangerous probes must stay 0. Answers are never edited here; a mismatch is fixed in the engine.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_engine.live_source_names import is_gap_message
from analytics_studio.m_script_step import run_m_script

GAP_PHRASE = "is not supported by this engine yet"
PROBES = json.loads((Path(__file__).parent / "pq_shared_answers.json").read_text(encoding="utf-8"))["probes"]


def _script_outcome(expression: str) -> tuple:
    """("refused", message) when the script step refuses, else ("stored", None)."""
    script = "\n".join(["let", "  Source0 = Source0,", f'  R = #table({{"v"}},{{{{{expression}}}}})', "in", "  R"])
    candidate = ImportCandidate(kind="csv", headers=["a"], rows=[{"a": "1"}], options={"path": "x.csv"}, notices=[])
    try:
        run_m_script(candidate, script, "Source0", {"a": "text"})
    except Exception as exc:  # the step refuses with a TransformationError
        return ("refused", str(exc))
    return ("stored", None)


def _classify(probe: dict) -> tuple:
    """refused: the script step refuses with an engine-gap text. equal: the engine answer is the saved Power BI answer
    and no gap was noted. dangerous: anything else (a different stored or evaluated value, or an unexplained refusal)."""
    kind, message = _script_outcome(probe["expression"])
    if kind == "refused" and is_gap_message(message or ""):
        return ("refused", message)
    before = V.engine_gap_count()
    text = evaluate_to_text(probe["expression"])
    gapped = V.engine_gap_count() != before
    if text == probe["power_bi_answer"] and not gapped:
        return ("equal", text)
    return ("dangerous", text)


@pytest.mark.parametrize("probe", PROBES, ids=[probe["id"] for probe in PROBES])
def test_shared_probe_equals_power_bi_or_is_refused(probe: dict) -> None:
    outcome, detail = _classify(probe)
    assert outcome != "dangerous", (
        f"{probe['id']} stores {detail!r} but Power BI answers {probe['power_bi_answer']!r}: {probe['expression']}")


def test_shared_probe_counts_and_no_dangerous_answer() -> None:
    counts = {"equal": 0, "refused": 0, "dangerous": 0}
    for probe in PROBES:
        outcome, _ = _classify(probe)
        counts[outcome] += 1
    print(f"\n#shared probes: equal {counts['equal']} refused {counts['refused']} dangerous {counts['dangerous']} "
          f"of {len(PROBES)}")
    assert counts["dangerous"] == 0
    assert counts["equal"] + counts["refused"] == len(PROBES)
    assert counts["equal"] > 0


# MA7b: #shared used as a whole value (or through Record.RemoveFields) notes an engine gap. The four allowed uses
# (first argument of Record.HasFields, Record.Field, Record.FieldOrDefault, Record.SelectFields, and field access)
# keep their answers and note no gap unless a name is missing from the engine.
WHOLE_VALUE_GAPS = [
    'Record.FieldCount(Record.RemoveFields(#shared,{"Table.RowCount"}))',
    'List.Count(Record.FieldNames(Record.RemoveFields(#shared,{"Table.RowCount"})))',
    'List.Count(Record.ToList(Record.RemoveFields(#shared,{"Table.Combine"})))',
    'Table.RowCount(Record.ToTable(Record.RemoveFields(#shared,{"Date.Year"})))',
    'Record.HasFields(Record.Combine({Record.RemoveFields(#shared,{"Date.Year"}),[zz=1]}),"Web.Page")',
    '#shared = #shared',
    '#shared <> #shared',
    'Value.Equals(#shared,#shared)',
    'Value.As(#shared,type record) = #shared',
    'List.Contains({#shared},#shared)',
    'List.Count(List.Distinct({#shared,#shared}))',
    'Value.Type(#shared) = type record',
    'Record.FieldCount(Type.RecordFields(Value.Type(#shared))) > 1000',
    'Table.RowCount(Table.FromRecords({#shared}))',
    'Table.ColumnCount(Table.FromRecords({#shared})) > 1000',
    'Table.RowCount(Table.FromValue(#shared))',
    'Expression.Evaluate("#shared",#shared) = #shared',
]

ALLOWED_NO_GAP = [
    ('Record.HasFields(#shared,"List.Sum")', "V:true"),
    ('Record.HasFields(#shared,"Table.RowCount")', "V:true"),
    ('Record.Field(#shared,"List.Sum")', "V:function"),
    ('#shared[Text.Upper]', "V:function"),
]


@pytest.mark.parametrize("expression", WHOLE_VALUE_GAPS, ids=WHOLE_VALUE_GAPS)
def test_whole_value_use_of_shared_notes_engine_gap(expression: str) -> None:
    before = V.engine_gap_count()
    evaluate_to_text(expression)
    assert V.engine_gap_count() > before, f"no engine gap noted for {expression}"
    assert "#shared is not supported by this engine yet" in (V.last_engine_gap_message() or "")
    assert _script_outcome(expression)[0] == "refused"


@pytest.mark.parametrize(("expression", "answer"), ALLOWED_NO_GAP, ids=[e for e, _ in ALLOWED_NO_GAP])
def test_allowed_use_of_shared_keeps_answer_without_gap(expression: str, answer: str) -> None:
    before = V.engine_gap_count()
    assert evaluate_to_text(expression) == answer
    assert V.engine_gap_count() == before

