"""#shared leaks, MA7d: the name #shared written quoted, or bound by a let or a parameter, refuses.

The keyword #shared is the Power BI shared-library record. Three spellings must not reach that fast path or store a
value: the quoted name #"#shared", a let binding named #shared or #"#shared", and a function parameter named
#shared or #"#shared". Power BI's answer for these forms is not measured, so the engine notes an engine gap and
stores nothing on the plain-evaluator, script-step and custom-column paths.

Positive controls keep the plain #shared uses (first-argument Record.HasFields, the function field access) and a
plain let binding answering as before.
"""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_custom_column import MFormulaRefused, compile_m_formula, evaluate_m_formula
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_script_step import run_m_script

GAP_PHRASE = "is not supported by this engine yet"

PROBES = {
    "quoted_arg": 'Record.HasFields(#"#shared","List.Sum")',
    "quoted_let_field": 'let #"#shared"=[a=1] in #shared[a]?',
    "keyword_let": "let #shared = 1 in #shared",
    "quoted_let_use": 'let #"#shared" = 1 in #"#shared"',
    "param_keyword": "(#shared)=>1",
    "param_quoted": '(#"#shared")=>1',
}

# Positive controls: the allowed reads still answer, with no gap.
CONTROLS = {
    "HasFields_list_sum": ('Record.HasFields(#shared,"List.Sum")', "V:true"),
    "Text_Upper_index": ("#shared[Text.Upper]", "V:function"),
    "let_plain": ("let x = 1 in x", "V:number:1"),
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


def _custom_column_refusal(expression: str) -> str:
    with pytest.raises(MFormulaRefused) as raised:
        evaluate_m_formula(compile_m_formula(expression), {"a": "1"})
    return str(raised.value)


# ---- refused probes: a named gap, no stored value ---------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(PROBES))
def test_probe_plain_evaluator_notes_a_gap(name: str) -> None:
    text, moved = _gap_moved_by(PROBES[name])
    assert moved >= 1, f"{name} stored {text} with no engine gap"
    assert GAP_PHRASE in V.last_engine_gap_message()


@pytest.mark.parametrize("name", sorted(PROBES))
def test_probe_script_step_refuses(name: str) -> None:
    message = _refusal(_script(PROBES[name]))
    assert GAP_PHRASE in message


@pytest.mark.parametrize("name", sorted(PROBES))
def test_probe_custom_column_refuses(name: str) -> None:
    message = _custom_column_refusal(PROBES[name])
    assert GAP_PHRASE in message


def test_quoted_name_gap_message_names_the_quoted_form() -> None:
    _, moved = _gap_moved_by('#"#shared"')
    assert moved >= 1
    assert V.last_engine_gap_message() == (
        'The name #"#shared" is not supported by this engine yet (its meaning in Power BI is not measured).')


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
