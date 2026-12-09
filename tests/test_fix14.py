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
