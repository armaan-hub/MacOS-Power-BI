"""#shared leaks, MA7c: the two rules that the MA7b mutants M2 and M4 showed were unguarded.

Shadow rule: a user binding named like a Power BI library function (here Record.HasFields) must not let a read of
#shared slip through quietly. The engine refuses (notes an engine gap) and stores no value on the script-step and
custom-column paths.

Argument-index rule: only the first argument of Record.HasFields, Record.Field, Record.FieldOrDefault and
Record.SelectFields may be #shared without a gap. A #shared in any later argument is a whole-value use and refuses.

Each killer probe runs through the three paths the MA7b tests use (plain evaluator, script step, custom column).
Positive controls keep the rules from passing by refusing everything.
"""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_custom_column import MFormulaRefused, compile_m_formula, evaluate_m_formula
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_script_step import run_m_script

GAP_PHRASE = "is not supported by this engine yet"

SHADOW_KILLER = 'let Record.HasFields=(r,f)=>r = r in Record.HasFields(#shared,"x")'
ARG_INDEX_KILLER = 'Record.FieldOrDefault(#shared,"zzNope",#shared) = Record.FieldOrDefault(#shared,"zzNope",#shared)'

KILLERS = {"shadow": SHADOW_KILLER, "arg_index": ARG_INDEX_KILLER}

# Positive controls: first-argument #shared stays allowed, quietly, with the Power BI answer.
CONTROLS = {
    "HasFields_list_sum": ('Record.HasFields(#shared,"List.Sum")', "V:true"),
    "Text_Upper_index": ("#shared[Text.Upper]", "V:function"),
}


def _script(expression: str) -> str:
    return "\n".join(["let", "  Source0 = Source0,", f'  R = #table({{"v"}},{{{{{expression}}}}})', "in", "  R"])


def _candidate() -> ImportCandidate:
    return ImportCandidate(kind="csv", headers=["a"], rows=[{"a": "1"}], options={"path": "x.csv"}, notices=[])


def _refusal(script: str) -> str:
    with pytest.raises(Exception) as raised:
        run_m_script(_candidate(), script, "Source0", {"a": "text"})
    return str(raised.value)


def _gap_moved_by(expression: str) -> tuple:
    before = V.engine_gap_count()
    text = evaluate_to_text(expression)
    return text, V.engine_gap_count() - before


def _custom_column_refuses(expression: str) -> str:
    compiled = compile_m_formula(expression)
    with pytest.raises(MFormulaRefused) as raised:
        evaluate_m_formula(compiled, {"a": "1"})
    return str(raised.value)


# ---- killer probes: refused, a named gap, no stored value -------------------------------------------------------

@pytest.mark.parametrize("name", sorted(KILLERS))
def test_killer_probe_plain_evaluator_notes_a_named_gap(name: str) -> None:
    text, moved = _gap_moved_by(KILLERS[name])
    assert moved >= 1, f"{name} probe stored {text} with no engine gap"
    assert GAP_PHRASE in V.last_engine_gap_message()
    assert "#shared" in V.last_engine_gap_message()


@pytest.mark.parametrize("name", sorted(KILLERS))
def test_killer_probe_script_step_refuses(name: str) -> None:
    message = _refusal(_script(KILLERS[name]))
    assert GAP_PHRASE in message


@pytest.mark.parametrize("name", sorted(KILLERS))
def test_killer_probe_custom_column_refuses(name: str) -> None:
    message = _custom_column_refuses(KILLERS[name])
    assert GAP_PHRASE in message


# ---- positive controls: the allowed reads still answer, with no gap ---------------------------------------------

@pytest.mark.parametrize("name", sorted(CONTROLS))
def test_positive_control_plain_evaluator_answers_without_gap(name: str) -> None:
    expression, expected = CONTROLS[name]
    text, moved = _gap_moved_by(expression)
    assert text == expected
    assert moved == 0


def test_positive_control_script_step_keeps_has_fields_answer() -> None:
    out = run_m_script(_candidate(), _script('Record.HasFields(#shared,"List.Sum")'), "Source0", {"a": "text"})
    assert out.headers == ["v"]
    assert out.rows == [{"v": True}]


def test_positive_control_custom_column_keeps_has_fields_answer() -> None:
    compiled = compile_m_formula('Record.HasFields(#shared,"List.Sum")')
    assert evaluate_m_formula(compiled, {"a": "1"}) is True
