"""FIX12: a math refusal (Number.Power, Number.Sin, Number.Log, ...) is an engine gap, so try / otherwise / catch and
the Table error-value functions cannot hide it. Genuine Power BI errors still return the otherwise value.
"""
from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP = "is not supported by this engine yet"
MATH = "cannot be reproduced exactly by the local engine"


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


def _refused(expr: str) -> bool:
    got = _run(expr)
    return got.startswith("ERR:") and (MATH in got or GAP in got)


def _app(body: str) -> str:
    return f'let R = #table({{"V"}}, {{{{{body}}}}}) in R'


def test_try_power_otherwise_refuses_not_zero():
    expr = _app("try Number.Power(1.05, 10) otherwise 0")
    assert _refused(expr), _run(expr)


def test_try_log_otherwise_refuses():
    expr = _app("try Number.Log(7.3, 3.3) otherwise 0")
    assert _refused(expr), _run(expr)


def test_try_atan2_otherwise_refuses():
    expr = _app("try Number.Atan2(0.3, 0.7) otherwise 0")
    assert _refused(expr), _run(expr)


def test_try_sin_otherwise_refuses():
    expr = _app("try Number.Sin(0.3) otherwise 0")
    assert _refused(expr), _run(expr)


def test_try_catch_forms_refuse():
    for expr in (_app("try Number.Power(1.05, 10) catch (e) => 0"),
                 _app("try Number.Tan(1.3) catch (e) => 0"),
                 _app("try Number.Sin(0.3) catch (e) => 0")):
        assert _refused(expr), _run(expr)


def test_replace_error_values_refuses_math_refusal():
    expr = ('let T = Table.AddColumn(#table({"A"}, {{1}, {2}}), "B", each Number.Power(1.05, [A] * 10)) in '
            'Table.ReplaceErrorValues(T, {{"B", 0}})')
    assert _refused(expr), _run(expr)


def test_engine_computable_value_inside_try_still_works():
    got = _run("try Number.Power(2, 10) otherwise 0")
    assert got == "V:number:1024", got


def test_genuine_error_still_uses_otherwise():
    got = _run('try Number.FromText("abc") otherwise 7')
    assert got == "V:number:7", got
    assert _run('try error "x" otherwise 5') == "V:number:5"
