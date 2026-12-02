"""Table key probes checked against Power BI's saved answers (tests/pq_type_keys_answers.json).

Each probe is an M expression about table keys (Type.AddTableKey, Type.ReplaceTableKeys, Type.TableKeys, Table.Keys on
keyed tables, nullability of keyed table types, Table.FromRecords with a table type). For each one:
- the script step refuses it (its text says "is not supported by this engine yet"), or
- the engine's answer equals the saved Power BI answer and no engine gap was noted (a gap noted during evaluation,
  or a gap text stored by ``try``, counts as refused).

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
from analytics_studio.m_script_step import run_m_script

GAP_PHRASE = "is not supported by this engine yet"
PROBES = json.loads((Path(__file__).parent / "pq_type_keys_answers.json").read_text(encoding="utf-8"))["probes"]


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
    if kind == "refused" and GAP_PHRASE in (message or ""):
        return ("refused", message)
    before = V.engine_gap_count()
    text = evaluate_to_text(probe["expression"])
    gapped = V.engine_gap_count() != before
    if gapped or GAP_PHRASE in text:
        # a gap noted during evaluation, or a gap text stored by try: the engine refused, it did not answer
        return ("refused", text)
    if text == probe["power_bi_answer"]:
        return ("equal", text)
    return ("dangerous", text)


@pytest.mark.parametrize("probe", PROBES, ids=[probe["id"] for probe in PROBES])
def test_type_keys_probe_equals_power_bi_or_is_refused(probe: dict) -> None:
    outcome, detail = _classify(probe)
    assert outcome != "dangerous", (
        f"{probe['id']} stores {detail!r} but Power BI answers {probe['power_bi_answer']!r}: {probe['expression']}")


def test_type_keys_probe_counts_and_no_dangerous_answer() -> None:
    counts = {"equal": 0, "refused": 0, "dangerous": 0}
    for probe in PROBES:
        outcome, _ = _classify(probe)
        counts[outcome] += 1
    print(f"\nType table key probes: equal {counts['equal']} refused {counts['refused']} dangerous {counts['dangerous']} "
          f"of {len(PROBES)}")
    assert counts["dangerous"] == 0
    assert counts["equal"] + counts["refused"] == len(PROBES)
    assert counts["equal"] > 0


# Own checks for the measured rules where the saved rows are thin: the primary-key error of Type.AddTableKey keeps the
# message only (its Detail and ErrorCode are unmeasured, so they stay null), and a second primary key with an unknown
# column refuses (the order of those two errors is unmeasured).
def test_add_table_key_primary_error_fields_not_claimed() -> None:
    expr = ('let e=(try Type.AddTableKey(Type.AddTableKey(type table [ID=number,Name=text],{"ID"},true),{"Name"},true))'
            "[Error] in [M=e[Message],D=e[Detail],C=e[ErrorCode]]")
    assert evaluate_to_text(expr) == (
        'V:record:["M"=text:"A primary key already exists on the given table type.","D"=null,"C"=null]')


def test_replace_second_primary_with_unknown_column_refuses() -> None:
    expr = 'Type.ReplaceTableKeys(type table [ID=number,Name=text],{[Columns={"ID"},Primary=true],[Columns={"Zed"},Primary=true]})'
    before = V.engine_gap_count()
    evaluate_to_text(expr)
    assert V.engine_gap_count() > before
    assert _script_outcome(expr)[0] == "refused"


def test_replace_key_with_unknown_column_and_bad_primary_refuses() -> None:
    expr = 'Type.ReplaceTableKeys(type table [ID=number,Name=text],{[Columns={"Zed"},Primary=1]})'
    before = V.engine_gap_count()
    evaluate_to_text(expr)
    assert V.engine_gap_count() > before
    assert _script_outcome(expr)[0] == "refused"
