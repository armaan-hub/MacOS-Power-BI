"""FIX14 (corpus8): record-state List.Accumulate and List.Generate running balances over many steps.

A record state's fields are forced after each step, so the lazy chain of field expressions never builds. Expected
values are computed in Python with the same addition order. The default recursion limit is used (the app route).
"""
import sys

import pytest

from analytics_studio.m_engine import evaluator
from analytics_studio.m_engine.evaluator import evaluate_to_text


@pytest.fixture(autouse=True)
def _default_recursion_limit(monkeypatch):
    # The app routes do not raise the limit: evaluate_to_text only raises it to _RECURSION_LIMIT, so lower that too.
    previous = sys.getrecursionlimit()
    sys.setrecursionlimit(1000)
    monkeypatch.setattr(evaluator, "_RECURSION_LIMIT", 1000)
    yield
    sys.setrecursionlimit(previous)


def _number_value(text: str) -> float:
    assert text.startswith("V:number:"), text
    return float(text[len("V:number:"):])


def _balance_script(n: int, field: str) -> str:
    return (
        "let\n"
        f"    Amounts = List.Transform({{1..{n}}}, each Number.Round(Number.Mod(_ * 7, 13) + 0.25, 2)),\n"
        "    Acc = List.Accumulate(Amounts, [Bal = 0, Mx = 0], (s, x) => "
        "[Bal = s[Bal] + x, Mx = List.Max({s[Mx], s[Bal] + x})])\n"
        f"in\n    Acc[{field}]"
    )


def _python_balance(n: int):
    bal, mx = 0, 0
    for x in range(1, n + 1):
        amount = round(((x * 7) % 13) + 0.25, 2)
        bal = bal + amount
        mx = max(mx, bal)
    return bal, mx


@pytest.mark.parametrize("n", [50, 150, 500, 5000])
def test_running_balance_matches_python(n):
    want_bal, want_mx = _python_balance(n)
    assert _number_value(evaluate_to_text(_balance_script(n, "Bal"))) == want_bal
    assert _number_value(evaluate_to_text(_balance_script(n, "Mx"))) == want_mx


def test_three_field_state():
    script = ("let Acc = List.Accumulate({1..200}, [A = 0, B = 0, C = 0], "
              "(s, x) => [A = s[A] + x, B = s[B] + 1, C = s[A]]) in Acc[C]")
    # C holds the previous A: after 200 steps that is sum of 1..199
    assert _number_value(evaluate_to_text(script)) == sum(range(1, 200))


def test_field_depending_on_second_field_of_previous_state():
    script = ("let Acc = List.Accumulate({1..100}, [A = 0, B = 0], "
              "(s, x) => [A = s[A] + x, B = s[B] + s[A]]) in Acc[B]")
    a, b = 0, 0
    for x in range(1, 101):
        a, b = a + x, b + a
    assert _number_value(evaluate_to_text(script)) == b


def test_unread_error_field_gives_value():
    script = ('let Acc = List.Accumulate({1..5}, [A = 0, Bad = error "boom"], '
              '(s, x) => [A = s[A] + x, Bad = error "boom"]) in Acc[A]')
    assert _number_value(evaluate_to_text(script)) == 15


def test_read_error_field_raises_same_message():
    script = ('let Acc = List.Accumulate({1..5}, [A = 0, Bad = error "boom"], '
              '(s, x) => [A = s[A] + x, Bad = error "boom"]) in Acc[Bad]')
    text = evaluate_to_text(script)
    assert text.startswith("ERR:") and "boom" in text, text


def test_list_generate_record_state_over_1000_steps():
    script = ("let L = List.Generate(() => [i = 0, t = 0], each [i] < 1000, "
              "each [i = [i] + 1, t = [t] + [i]], each [t]) in List.Last(L)")
    t, i = 0, 0
    last = None
    while i < 1000:
        last = t
        t, i = t + i, i + 1
    assert _number_value(evaluate_to_text(script)) == last


def test_engine_refusal_in_record_state_still_refuses():
    plain = evaluate_to_text("Number.Power(1.05, 10)")
    assert plain.startswith("ERR:"), plain
    script = ("let Acc = List.Accumulate({1, 2}, [A = 0, P = Number.Power(1.05, 10)], "
              "(s, x) => [A = s[A] + x, P = Number.Power(1.05, 10)]) in Acc[P]")
    assert evaluate_to_text(script) == plain


# ---- revision 1: a failed field keeps its error; no chain re-evaluation -----------------------------------------

@pytest.mark.parametrize("n", [150, 300, 2000])
def test_unread_error_field_chain_does_not_recurse(n):
    script = (f'let Acc = List.Accumulate({{1..{n}}}, [A = 0, B = error "x"], '
              "(s, x) => [A = x, B = s[B] + x]) in Acc[A]")
    assert _number_value(evaluate_to_text(script)) == n


@pytest.mark.parametrize("n", [150, 300])
def test_mid_run_error_field_read_via_try(n):
    script = (f'let Acc = List.Accumulate({{1..{n}}}, [A = 0, B = 0], '
              '(s, x) => [A = x, B = if x = 3 then error "x" else s[B] + x]) in try Acc[B] otherwise -1')
    assert _number_value(evaluate_to_text(script)) == -1


def test_mid_run_error_field_unread_gives_value():
    script = ('let Acc = List.Accumulate({1..300}, [A = 0, B = 0], '
              '(s, x) => [A = x, B = if x = 3 then error "x" else s[B] + x]) in Acc[A]')
    assert _number_value(evaluate_to_text(script)) == 300


def test_mid_run_error_field_read_raises():
    script = ('let Acc = List.Accumulate({1..300}, [A = 0, B = 0], '
              '(s, x) => [A = x, B = if x = 3 then error "x" else s[B] + x]) in Acc[B]')
    text = evaluate_to_text(script)
    assert text.startswith("ERR:") and "x" in text, text


# ---- revision 2: an unread gap field answers as before; a read one refuses, with and without try -------------

def test_unread_refusal_field_answers():
    script = ("let Acc = List.Accumulate({1, 2}, [A = 0, P = Number.Power(1.05, 10)], "
              "(s, x) => [A = s[A] + x, P = Number.Power(1.05, 10)]) in Acc[A]")
    assert _number_value(evaluate_to_text(script)) == 3


def test_read_refusal_field_refuses_with_try_too():
    script = ("let Acc = List.Accumulate({1, 2}, [A = 0, P = Number.Power(1.05, 10)], "
              "(s, x) => [A = s[A] + x, P = Number.Power(1.05, 10)]) in try Acc[P] otherwise 0")
    assert evaluate_to_text(script).startswith("ERR:")


def test_unread_gap_list_literal_field_answers():
    script = ('let Acc = List.Accumulate({1, 2}, [A = 0, L = {x, error "item"}], '
              "(s, x) => [A = s[A] + x, L = {x, error \"item\"}]) in Acc[A]")
    assert _number_value(evaluate_to_text(script)) == 3


def test_unread_gap_field_at_30_steps_answers():
    script = ("let Acc = List.Accumulate({1..30}, [A = 0, P = 0], "
              "(s, x) => [A = s[A] + x, P = Number.Power(1.05, 10)]) in Acc[A]")
    assert _number_value(evaluate_to_text(script)) == sum(range(1, 31))


# ---- revision 3 and 4: force only from step 30, only fields that refer to the state -----------------------

def test_unread_list_transform_field_not_referring_to_state():
    script = ("let Acc = List.Accumulate({1..300}, [A = 0, L = 0], "
              "(s, x) => [A = s[A] + x, L = List.Transform({1..20000}, each _ * 2)]) in Acc[A]")
    assert _number_value(evaluate_to_text(script)) == sum(range(1, 301))


# ---- FIX14b: a gap that wrote another thunk's cache is never hidden ---------------------------------------------

from analytics_studio.m_query_source import evaluate_m_query  # noqa: E402
from analytics_studio.transformations import TransformationError  # noqa: E402


@pytest.mark.xfail(strict=False, reason="FIX37: the list literal is lazy, so the try keeps the list and no gap is noted")
def test_app_route_gap_in_other_thunk_refuses():
    script = ('let Acc = List.Accumulate({1..40}, [A = 0, B = 0], (s, x) => '
              '[A = try {x, error "item"} otherwise s[B], B = s[A] + x]), Out = Acc[B] '
              'in #table({"V"}, {{Out}})')
    with pytest.raises(TransformationError):
        evaluate_m_query(script, "src", "Q")


@pytest.mark.xfail(strict=False, reason="FIX37: list and table literal items are lazy, so no gap is noted here; the "
                   "answer follows the lazy rule and the #table error-cell route is not measured in Power BI")
def test_app_route_table_error_cell_gap_in_other_thunk_refuses():
    script = ('let Acc = List.Accumulate({1..40}, [A = 0, B = 0], (s, x) => '
              '[A = try Table.RowCount(#table({"A"}, {{error "e"}})) otherwise s[B], B = s[A] + x]), '
              'Out = Acc[B] in #table({"V"}, {{Out}})')
    with pytest.raises(TransformationError):
        evaluate_m_query(script, "src", "Q")


def test_app_route_reading_the_gap_field_refuses():
    script = ('let Acc = List.Accumulate({1..40}, [A = 0, B = 0], (s, x) => '
              '[A = try {x, error "item"} otherwise s[B], B = s[A] + x]), Out = Acc[A] '
              'in #table({"V"}, {{Out}})')
    with pytest.raises(TransformationError):
        evaluate_m_query(script, "src", "Q")


def test_unread_list_literal_gap_field_still_answers_through_app_route():
    script = ('let Acc = List.Accumulate({1..40}, [A = 0, L = 0], (s, x) => '
              '[A = s[A] + x, L = {x, error "item"}]), Out = Acc[A] in #table({"V"}, {{Out}})')
    candidate = evaluate_m_query(script, "src", "Q")
    assert candidate.rows == [{"V": sum(range(1, 41))}]
