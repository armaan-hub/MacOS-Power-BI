"""MATH1: Number.* math functions against Power BI's saved answers (math corpus, 287 batch answers = 6,068 rows).

tests/pq_math1_answers.json holds one row per batch: "id" (function, input set, batch number), "m" (the M expression
Power BI evaluated) and "answer" (Power BI's answer text, a list of rows: inputs, then the result or an error).
Each batch is evaluated with evaluate_to_text. A row must either equal Power BI's answer, or be an explicit refusal
("cannot be reproduced exactly by the local engine"). A row that differs is a bug, and none is allowed. The ln and
log10 guard (number.py, _guarded) refuses values within 0.001 ulp of a rounding midpoint (fitted to the two measured
1-ulp misses, ln(930.35007141079302) at 0.00024 and log10(70.510000000000005) at 0.00052 ulp). No saved answer is refused:
the nearest correct saved answers sit at 0.00118 ulp (ln 0.13129757843454862) and 0.00128 (log10 372.28564).
Residual risk: a Power BI ln or log10 within 0.005 ulp of a midpoint may still differ in the last digit (guess).

The equal and gap counts per function are pinned in EXPECTED below. A count that drops is a regression; a count that
rises means a refusal was lifted and must be backed by a rule.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter, defaultdict

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_math1_answers.json")
GAP = "cannot be reproduced exactly by the local engine"

# batch id -> (first input text of the row, reason). Empty: the ln and log10 guard refuses the rows that Power BI's ln
# and log10 round the other way (measured 1-ulp misses) instead of answering them wrongly.
KNOWN_DIFFERENT: dict = {}

# function -> (equal rows, explicit refusal rows) over all batches of that function (fin + inf sets).
EXPECTED: dict = {
    "acos": (10, 310), "asin": (10, 310), "atan": (5, 338), "atan2": (21, 328), "cos": (10, 327),
    "cosh": (17, 330), "exp": (329, 0), "ln": (329, 1), "log10": (329, 1), "log1": (329, 1),
    "log2": (78, 313), "power": (76, 564), "sin": (10, 327), "sinh": (16, 331), "sqrt": (330, 0),
    "tan": (7, 330), "tanh": (28, 323),
}


def _split_rows(text: str):
    """Row strings of a V:list:[...] answer, e.g. 'list:[text:"1",text:"2"]'. None when the text is not a list."""
    if not text.startswith("V:list:["):
        return None
    body = text[len("V:list:["):-1]
    rows, depth, current, in_text = [], 0, "", False
    for ch in body:
        if ch == '"':
            in_text = not in_text
        if not in_text:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
            elif ch == "," and depth == 0:
                rows.append(current)
                current = ""
                continue
        current += ch
    if current:
        rows.append(current)
    return rows


def _first_input(row: str) -> str:
    start = row.index('text:"') + len('text:"')
    return row[start:row.index('"', start)]


def _function(batch_id: str) -> str:
    return batch_id.rsplit("_", 2)[0]


_ROW_CALL = re.compile(r"let r = try (Number\.\w+\(p\{0\}(?:, p\{1\})?\)) in")
_ARGS = re.compile(r"else \{((?:G\(p\{\d\}\), )*G\(p\{\d\}\)), G\(r\[Value\]\)\}")


def _parts(batch: dict):
    """Split a batch into its shared prefix (the G and H helpers), its row items, its call and its argument tuple.
    No try is kept: each row is evaluated on its own, so a refusal can never be hidden by the batch."""
    text = batch["m"]
    head, _, rest = text.partition("List.Transform(")
    body_start = rest.index("{{") + 2
    body_end = rest.index("}}, (p) =>")
    items = rest[body_start:body_end].split("}, {")
    call = _ROW_CALL.search(rest).group(1)
    args = _ARGS.search(rest).group(1)
    return head, items, call, args


def _classify():
    with open(ANSWERS, encoding="utf-8") as handle:
        batches = json.load(handle)
    counts = defaultdict(Counter)
    differs = []      # (batch id, first input, engine text, Power BI text)
    errors = []       # batch-level or non-refusal error texts
    for batch in batches:
        function = _function(batch["id"])
        want_rows = _split_rows(batch["answer"])
        head, items, call, args = _parts(batch)
        if want_rows is None or len(want_rows) != len(items):
            errors.append((batch["id"], "row count", batch["answer"][:200]))
            continue
        for item, want in zip(items, want_rows):
            row_expr = f"{head}List.Transform({{{{{item}}}}}, (p) => {{{args}, G({call})}})"
            got = evaluate_to_text(row_expr)
            if got.startswith("V:list:["):  # a value row: Power BI's row is list:[inputs, value]
                have = got[len("V:list:["):-1]
            elif GAP in got:  # an explicit refusal (the row is never answered)
                counts[function]["gap"] += 1
                continue
            elif got.startswith("ERR:"):  # a genuine Power BI error: the row keeps its inputs and the error text
                inputs = evaluate_to_text(f"{head}List.Transform({{{{{item}}}}}, (p) => {{{args}}})")
                have = inputs[len("V:list:["):-2] + ',text:"E:' + got[len("ERR:"):] + '"]'
            else:
                errors.append((batch["id"], got[:200], want[:200]))
                continue
            if have == want:
                counts[function]["equal"] += 1
            elif have.startswith("list:"):
                counts[function]["different"] += 1
                differs.append((batch["id"], _first_input(want), have, want))
            else:
                errors.append((batch["id"], have[:200], want[:200]))
    return batches, counts, differs, errors


_BATCHES, _COUNTS, _DIFFERS, _ERRORS = _classify()


def test_all_rows_are_present() -> None:
    assert len(_BATCHES) == 287
    assert sum(sum(c.values()) for c in _COUNTS.values()) == 6068


@pytest.mark.parametrize("batch_id", [b["id"] for b in _BATCHES])
def test_batch_has_no_unexplained_error(batch_id: str) -> None:
    assert not [e for e in _ERRORS if e[0] == batch_id]


def test_no_row_differs() -> None:
    assert _DIFFERS == []


@pytest.mark.parametrize("function", sorted(EXPECTED))
def test_counts_per_function_are_pinned(function: str) -> None:
    counts = _COUNTS[function]
    equal, gap = EXPECTED[function]
    assert counts["equal"] == equal, f"{function}: equal {counts['equal']} != {equal}"
    assert counts["gap"] == gap, f"{function}: gap {counts['gap']} != {gap}"


def test_expected_totals() -> None:
    assert sum(e for e, _ in EXPECTED.values()) == 1934
    assert sum(g for _, g in EXPECTED.values()) == 4134
    assert sum(c["different"] for c in _COUNTS.values()) == 0


def _eval(expression: str) -> str:
    return evaluate_to_text(expression)


def _refused(name: str) -> str:
    return f"ERR:Expression.Error: The result of Number.{name} for this input {GAP}."


# ---- focused special cases (rule measured in Power BI; see analytics_studio/m_engine/number.py) -----------------

@pytest.mark.parametrize("expression, want", [
    ("Number.Power(0,-1)", "V:number:+Infinity"),
    ("Number.Power(0,0.5)", "V:number:0"),
    ("Number.Power(0,0)", "V:number:NaN"),
    ("Number.Power(1/0,0)", "V:number:NaN"),
    ("Number.Power(2,-1074)", "V:number:0"),        # flushed below 2^-1022
    ("Number.Power(10,-308)", "V:number:0"),
    ("Number.Power(1,0/0)", "V:number:NaN"),
    ("Number.Power(1,1/0)", "V:number:NaN"),
    ("Number.Power(-1,1/0)", "V:number:NaN"),
    ("Number.Power(-8,1/3)", "V:number:NaN"),
    ("Number.Power(-1/0,3)", "V:number:-Infinity"),
    ("Number.Power(10,400)", "V:number:+Infinity"),
    ("Number.Power(-10,401)", "V:number:-Infinity"),
    ("Number.Power(2,10)", "V:number:1024"),
])
def test_power_special_and_exact_cases(expression: str, want: str) -> None:
    assert _eval(expression) == want


@pytest.mark.parametrize("expression, want", [
    ("Number.Log(0,2)", "V:number:-Infinity"),
    ("Number.Log(1/0,2)", "V:number:+Infinity"),
    ("Number.Log(10,10)", "V:number:1"),
    ("Number.Log(100,10)", "V:number:2"),
    ("Number.Log(1,5)", "V:number:0"),
    ("Number.Log(2,1)", "V:number:NaN"),
    ("Number.Log(2,0)", "V:number:NaN"),
    ("Number.Log(2,1/0)", "V:number:NaN"),
    ("Number.Log(0/0,2)", "V:number:NaN"),
    ("Number.Log(-1,2)", "V:number:NaN"),
])
def test_log_with_base_rule(expression: str, want: str) -> None:
    assert _eval(expression) == want


@pytest.mark.parametrize("expression, want", [
    ("Number.Exp(-745)", "V:number:4.94065645841247E-324"),   # denormal, not flushed
    ("Number.Exp(710)", "V:number:+Infinity"),
    ("Number.Exp(-1/0)", "V:number:0"),
    ("Number.Sqrt(-1)", "V:number:NaN"),
    ("Number.Sin(0)", "V:number:0"),
    ("Number.Cos(0)", "V:number:1"),
    ("Number.Tan(1/0)", "V:number:NaN"),
    ("Number.Sin(2147483648*2147483648)", "V:number:0"),     # 2^62: 0 for 2^30 < |x| < 2^63
    ("Number.Tan(2147483648*2147483648)", "V:number:0"),
    ("Number.Asin(2)", "V:number:NaN"),
    ("Number.Asin(0)", "V:number:0"),
    ("Number.Acos(1)", "V:number:0"),
    ("Number.Acos(2)", "V:number:NaN"),
    ("Number.Atan(0)", "V:number:0"),
    ("Number.Atan(1/0)", "V:number:1.5707963267948966"),
    ("Number.Atan(-1/0)", "V:number:-1.5707963267948966"),
    ("Number.Atan2(1/0,1/0)", "V:number:NaN"),
    ("Number.Atan2(0,0)", "V:number:0"),
    ("Number.Atan2(0/0,1)", "V:number:NaN"),
    ("Number.Sinh(0)", "V:number:0"),
    ("Number.Sinh(800)", "V:number:+Infinity"),
    ("Number.Sinh(-800)", "V:number:-Infinity"),
    ("Number.Power(2,-1/0)", "V:number:0"),
    ("Number.Power(0.5,1/0)", "V:number:0"),
    ("Number.Power(2,-1074)", "V:number:0"),
    ("Number.Power(10,-323)", "V:number:0"),
    ("Number.Power(0.1,400)", "V:number:0"),    # underflow to zero (measured 0)
    ("Number.Log(1/0,0.5)", "V:number:-Infinity"),
    ("Number.Log10(561)", "V:number:2.7489628612561616"),         # saved probe answer, 0.0032 ulp from a midpoint
    ("Number.Ln(0.13129757843454862)", "V:number:-2.0302889408400442"),  # saved, 0.00118 ulp
    ("Number.Log10(372.28564)", "V:number:2.5708762847033864"),   # saved, 0.00128 ulp
    ("Number.Ln(2)", "V:number:0.69314718055994529"),
    ("Number.Cosh(0)", "V:number:1"),
    ("Number.Cosh(800)", "V:number:+Infinity"),
    ("Number.Tanh(20)", "V:number:1"),
    ("Number.Tanh(-25)", "V:number:-1"),
])
def test_exact_special_cases(expression: str, want: str) -> None:
    assert _eval(expression) == want


@pytest.mark.parametrize("expression, name", [
    ("Number.Power(0.1,2)", "Power"),          # not exact: 1 ulp off math.pow for some inputs
    ("Number.Sin(1)", "Sin"),                  # |x| <= 2^30 is not measured
    ("Number.Atan(9.55)", "Atan"),
    ("Number.Sinh(1)", "Sinh"),
    ("Number.Cosh(1)", "Cosh"),
    ("Number.Tanh(19.9)", "Tanh"),             # |x| >= 20 only
    ("Number.Tan(2147483648*4294967296*2147483648)", "Tan"),   # tan above 2^63 is refused
    ("Number.Acos(-1)", "Acos"),
    ("Number.Asin(0.5)", "Asin"),
    ("Number.Atan2(1,2)", "Atan2"),
    ("Number.Power(-1000,1/0)", "Power"),       # negative finite base, infinite exponent (not -1)
    ("Number.Power(-745,-1/0)", "Power"),
    ("Number.Power(-3,1/0)", "Power"),
    ("Number.Power(-3,-1/0)", "Power"),
    ("Number.Power(-0.5,1/0)", "Power"),
    ("Number.Power(1e19,-16.24)", "Power"),     # result in (0, 2^-1022), base not 2 or 10
    ("Number.Power(0.5,1023)", "Power"),
    ("Number.Power(-0,3)", "Power"),            # sign of a zero is not measured
    ("Number.Power(-0.5,2001)", "Power"),       # underflow to a negative zero (odd exponent)
    ("Number.Log(0,0.5)", "Log"),               # only Log(Infinity, 0.5) is measured
    ("Number.Ln(930.35007141079302)", "Ln"),    # 1-ulp miss: 0.00024 ulp from a midpoint
    ("Number.Log10(70.510000000000005)", "Log10"),
    ("Number.Log(930.35007141079302)", "Log"),
])
def test_refused_neighbours(expression: str, name: str) -> None:
    assert _eval(expression) == _refused(name)
