"""FIX15 (corpus8 c8_069): running balances through Table.FromColumns, and the Date.Add* count errors.

Part A: a list joined with & is literal (item type any) only when both operands are literal, so a running balance
built by List.Accumulate from literal seeds reaches Table.FromColumns as any. Typed-column lists stay unproven.
Part B: a non-integer or out-of-32-bit count of AddDays and AddMonths (and non-integer counts of AddWeeks, AddQuarters,
AddYears) raises the 32 bit range error with the count as Detail; a non-number count raises the conversion error.
Expected values are computed in Python with the same addition order. Synthetic data only.
"""
import math
import sys

import pytest

from analytics_studio.m_engine import evaluator
from analytics_studio.m_engine.evaluator import evaluate_to_text

RANGE_MESSAGE = "The number is out of range of a 32 bit integer value."


@pytest.fixture(autouse=True)
def _default_recursion_limit(monkeypatch):
    # The app routes do not raise the limit: evaluate_to_text only raises it to _RECURSION_LIMIT, so lower that too.
    previous = sys.getrecursionlimit()
    sys.setrecursionlimit(1000)
    monkeypatch.setattr(evaluator, "_RECURSION_LIMIT", 1000)
    yield
    sys.setrecursionlimit(previous)


def _nets(n: int) -> list:
    """Deterministic amounts with two decimals (synthetic)."""
    return [round(((i * 37) % 101 - 50) * 0.37 + 0.25, 2) for i in range(n)]


def _table_script(nets: list) -> str:
    rows = ",".join(f'{{"V{i + 1:03d}", {x!r}}}' for i, x in enumerate(nets))
    return (
        "let\n"
        f'    A = Table.TransformColumnTypes(#table({{"Voucher", "Net"}}, {{{rows}}}), '
        '{{"Voucher", type text}, {"Net", type number}}),\n'
        '    Nets = Table.Column(A, "Net"),\n'
        '    Vouchers = Table.Column(A, "Voucher"),\n'
    )


def _python_prefix_after(nets: list) -> list:
    """Running balance after each row, the same addition order as the M script."""
    acc, out = 0, []
    for x in nets:
        acc = acc + x
        out.append(acc)
    return out


def _m_list(values: list) -> str:
    return "{" + ", ".join(repr(float(v)) for v in values) + "}"


def _text(expr: str) -> str:
    """The Python string of a text result (V:text:"...")."""
    out = evaluate_to_text(expr)
    assert out.startswith('V:text:"') and out.endswith('"'), out
    return out[len('V:text:"'):-1].encode().decode("unicode_escape")


def _error_text(expr: str) -> str:
    """Reason, Message and Detail of the error raised by expr, joined with |."""
    return _text(f'try ({expr}) catch (e) => e[Reason] & "|" & e[Message] & "|" & Text.From(e[Detail])')


def _message_of(expr: str) -> str:
    return _text(f"try ({expr}) catch (e) => e[Message]")


D = "#date(2026,1,15)"
DT = "#datetime(2026,1,15,10,0,0)"


# ---- Part A: running balance through Table.FromColumns ----------------------------------------------------------

def test_running_balance_accumulate_on_typed_table_is_any_and_exact():
    nets = _nets(60)
    script = _table_script(nets) + (
        '    Bal = List.Skip(List.Accumulate(Nets, {0}, (s, x) => s & {List.Last(s) + x}), 1),\n'
        '    R = Table.FromColumns({Vouchers, Nets, Bal}, {"Voucher", "Net", "Bal"})\n'
        "in\n    R"
    )
    text = evaluate_to_text(script)
    assert text.startswith('V:table:cols=["Voucher":"text","Net":"number","Bal":"any"]'), text[:200]
    check = evaluate_to_text(script.replace("in\n    R", f"in\n    Table.Column(R, \"Bal\") = {_m_list(_python_prefix_after(nets))}"))
    assert check == "V:true", check


def test_running_balance_through_list_generate_record_state_is_exact():
    nets = _nets(60)
    script = _table_script(nets) + (
        '    Bal = List.Transform(List.Generate(() => [i = 0, b = 0], each [i] < 60, '
        "each [i = [i] + 1, b = [b] + Nets{[i]}]), each [b]),\n"
        '    R = Table.FromColumns({Vouchers, Nets, Bal}, {"Voucher", "Net", "Bal"})\n'
        "in\n    R"
    )
    # the states before each step: 0, then the running total of the earlier rows
    expected = [0.0] + _python_prefix_after(nets)[:-1]
    text = evaluate_to_text(script.replace("in\n    R", f'in\n    Table.Column(R, "Bal") = {_m_list(expected)}'))
    assert text == "V:true", text


def test_running_sum_through_list_transform_is_exact():
    nets = _nets(60)
    script = _table_script(nets) + (
        "    Bal = List.Transform({0..59}, each List.Sum(List.FirstN(Nets, _ + 1))),\n"
        '    R = Table.FromColumns({Vouchers, Nets, Bal}, {"Voucher", "Net", "Bal"})\n'
        "in\n    R"
    )
    text = evaluate_to_text(script.replace("in\n    R", f'in\n    Table.Column(R, "Bal") = {_m_list(_python_prefix_after(nets))}'))
    assert text == "V:true", text


def test_literal_join_of_two_literal_lists_is_any():
    assert evaluate_to_text('Table.FromColumns({{1} & {2}}, {"c"})') == \
        'V:table:cols=["c":"any"];rows=[list:[number:1],list:[number:2]]'


def test_scalar_accumulate_into_from_columns_keeps_its_error():
    message = evaluate_to_text(
        'let L = List.Accumulate({1..3}, 0, (s, x) => s + x) in Table.FromColumns({L}, {"c"})')
    assert message == ("ERR:Expression.Error: The column that is not a list for Table.FromColumns is not supported "
                       "by this engine yet."), message


# ---- Part B: Date.Add* counts ------------------------------------------------------------------------------------

@pytest.mark.parametrize("expr, detail", [
    (f"Date.AddMonths({D}, 1.9)", "1.9"),
    (f"Date.AddMonths({D}, 1.5)", "1.5"),
    (f"Date.AddMonths({D}, -1.5)", "-1.5"),
    (f"Date.AddMonths({D}, 0.5)", "0.5"),
    (f"Date.AddYears({D}, 1.5)", "1.5"),
    (f"Date.AddQuarters({D}, 1.5)", "1.5"),
    (f"Date.AddWeeks({D}, 0.5)", "0.5"),
    (f"Date.AddDays({D}, 1.5)", "1.5"),
    (f"Date.AddMonths({DT}, 1.9)", "1.9"),
    (f"Date.AddDays({DT}, 1.5)", "1.5"),
])
def test_non_integer_count_is_the_32_bit_range_error_with_the_count_as_detail(expr, detail):
    assert _error_text(expr) == f"Expression.Error|{RANGE_MESSAGE}|{detail}"


@pytest.mark.parametrize("expr, detail", [
    (f"Date.AddDays({D}, 2147483648)", "2147483648"),
    (f"Date.AddDays({D}, -2147483649)", "-2147483649"),
    (f"Date.AddMonths({D}, 3000000000)", "3000000000"),
])
def test_out_of_int32_count_of_days_and_months_is_the_range_error(expr, detail):
    assert _error_text(expr) == f"Expression.Error|{RANGE_MESSAGE}|{detail}"


def test_int32_count_outside_the_date_range_keeps_the_date_message():
    assert _message_of(f"Date.AddMonths({D}, 120000)") == \
        "The Date operation failed because the resulting value falls outside the range of allowed values."


@pytest.mark.parametrize("expr", [f'Date.AddMonths({D}, "1")', f"Date.AddMonths({D}, null)"])
def test_non_number_count_is_the_conversion_error(expr):
    message = _message_of(expr)
    shown = '"1"' if '"1"' in expr else "null"
    assert message == f"We cannot convert the value {shown} to type Number.", message


def test_text_count_detail_is_value_and_type_number():
    assert _text(f'try Date.AddMonths({D}, "1") catch (e) => e[Detail][Value]') == "1"


def test_integer_counts_are_unchanged():
    assert evaluate_to_text(f"Date.AddMonths(#date(2026,1,31), 1)") == "V:date:2026-02-28"
    assert evaluate_to_text(f"Date.AddMonths({D}, -13)") == "V:date:2024-12-15"
    assert evaluate_to_text(f"Date.AddDays({D}, 10)") == "V:date:2026-01-25"
    assert evaluate_to_text(f"Date.AddWeeks({D}, 2)") == "V:date:2026-01-29"


# ---- FIX15 second pass: typed lists through & , T[Col] and List.Skip (measured in Power BI) ----------------------

import re

TYPED = ('let T = Table.TransformColumnTypes(#table({"a", "t"}, {{1, "x"}, {2, "y"}}), '
         '{{"a", type number}, {"t", type text}}) in ')


def _kind(expr: str) -> str:
    """The column kind Table.FromColumns gives a column made from expr (Table.Schema TypeName, as measured)."""
    out = evaluate_to_text(f'Table.FromColumns({{{expr}}}, {{"c"}})')
    match = re.search(r'cols=\["c":"(\w+)"', out)
    assert match, out
    return match.group(1)


@pytest.mark.parametrize("expr, kind", [
    (TYPED + 'Table.Column(T, "a") & {1}', "any"),
    (TYPED + '{1} & Table.Column(T, "a")', "any"),
    (TYPED + 'Table.Column(T, "a") & Table.Column(T, "a")', "number"),
    (TYPED + 'Table.Column(T, "t") & {1}', "any"),
    (TYPED + 'T[a] & {1}', "any"),
    (TYPED + 'List.Skip(Table.Column(T, "a"), 1)', "number"),
    (TYPED + 'T[a]', "number"),
    (TYPED + 'T[t]', "text"),
    (TYPED + 'Table.Column(T, "a")', "number"),
])
def test_measured_column_kinds_of_typed_lists(expr, kind):
    assert _kind(expr) == kind


def _refusal(expr: str) -> str:
    """The engine's answer when the expression is evaluated (not inside a try): an ERR line, or the value text."""
    return evaluate_to_text(expr)


def test_typed_lists_of_different_types_refuse():
    out = _refusal('Table.FromColumns({' + TYPED + 'Table.Column(T, "a") & Table.Column(T, "t")}, {"c"})')
    assert out.startswith("ERR:") and "The column type of a list that is computed" in out, out


def test_unproven_operand_refuses():
    out = _refusal('Table.FromColumns({' + TYPED + 'List.Transform(Table.Column(T, "a"), each _ + 1) & {1}}, {"c"})')
    assert out.startswith("ERR:") and "The column type of a list that is computed" in out, out


def test_missing_column_error_is_unchanged():
    message = _message_of(TYPED + 'T[zzz]')
    assert message == "The column 'zzz' of the table wasn't found.", message


def test_c8_069_shaped_running_balance_with_add_column_is_exact():
    # Voucher text, Net number (A[Net]), Bal any: the balance is a running sum of exact halves (no float drift)
    n = 60
    vouchers = [f"V{i + 1:03d}" for i in range(n)]
    nets = [((i * 7) % 23) * 0.5 - 3 for i in range(n)]
    rows = ",".join(f'{{"{v}", {i * 7 % 23}}}' for i, v in enumerate(vouchers))
    script = (
        f'let T = #table({{"Voucher", "a"}}, {{{rows}}}), '
        'A = Table.AddColumn(Table.TransformColumnTypes(T, {{"Voucher", type text}, {"a", type number}}), '
        '"Net", each [a] * 0.5 - 3, type number), '
        "Bal = List.Skip(List.Accumulate(A[Net], {0}, (s, x) => s & {List.Last(s) + x}), 1), "
        'R = Table.FromColumns({A[Voucher], A[Net], Bal}, {"Voucher", "Net", "Bal"}) in R'
    )
    text = evaluate_to_text(script)
    assert text.startswith('V:table:cols=["Voucher":"text","Net":"number","Bal":"any"]'), text[:200]
    prefix = []
    acc = 0
    for x in nets:
        acc = acc + x
        prefix.append(acc)
    check = evaluate_to_text(script[:-len(" in R")].replace(
        ', R = Table.FromColumns', ', R = Table.FromColumns') + " in " + "Table.Column(R, \"Bal\") = " + _m_list(prefix))
    assert check == "V:true", check
