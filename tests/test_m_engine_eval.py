"""Tests for the Power Query M evaluator (analytics_studio.m_engine), Part B.

The 174 battery cases are Power BI Desktop's live answers. Each expression must give
exactly the same answer text from ``evaluate_to_text``. A case that Power BI rejected
with ERR:PARTITION must be a syntax error here (ERR:SYNTAX). The battery JSON is read
here in the test only; the app code never reads it.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import unittest
from pathlib import Path

from analytics_studio.m_engine import clock as C
from analytics_studio.m_engine import evaluate_to_text

PLANS = Path(__file__).resolve().parent.parent / "docs" / "plans"
BATTERY = PLANS / "2026-11-08-m-core-battery.json"
HELDOUT = PLANS / "2026-11-09-m-core-heldout.json"
PROBES = PLANS / "2026-11-09-m-eval-probes.json"
HELDOUT2 = PLANS / "2026-11-09-m-core-heldout2.json"
ERROR_PROBES = PLANS / "2026-11-09-m-error-probes.json"
TEXT_SPEC = PLANS / "2026-11-09-m-text-92-spec.json"
TEXT_HOLDOUT = PLANS / "2026-11-09-m-text-92-holdout.json"
TEXT_PROBES = PLANS / "2026-11-09-m-text-92-probes.json"
TEXT_UNMODELLED = PLANS / "2026-11-09-m-text-92-unmodelled.json"
NUMBER_SPEC = PLANS / "2026-11-09-m-number-93-spec.json"
NUMBER_HOLDOUT = PLANS / "2026-11-09-m-number-93-holdout.json"
NUMBER_PROBES = PLANS / "2026-11-09-m-number-93-probes.json"
LIST_SPEC = PLANS / "2026-11-09-m-list-94-spec.json"
LIST_PROBES = PLANS / "2026-11-09-m-list-94-probes.json"
RECORD_SPEC = PLANS / "2026-11-09-m-record-95-spec.json"
PARTITION_PREFIX = "ERR:PARTITION"
SYNTAX_PREFIX = "ERR:SYNTAX"


def _cases(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)["cases"]


def _battery_cases() -> list[dict]:
    return _cases(BATTERY)


def _differences(cases: list[dict]) -> list[str]:
    """Every case whose answer text is not exactly Power BI's (ERR:PARTITION means a syntax error here)."""
    failures = []
    for index, case in enumerate(cases):
        expression = case["expression"]
        expected = case["power_bi"]
        actual = evaluate_to_text(expression)
        if expected.startswith(PARTITION_PREFIX):
            ok = actual.startswith(SYNTAX_PREFIX)
        else:
            ok = actual == expected
        if not ok:
            failures.append(f"[{index}] {expression!r}: power bi {expected!r} / ours {actual!r}")
    return failures


class BatteryTests(unittest.TestCase):
    def test_all_battery_cases_match_power_bi(self):
        cases = _battery_cases()
        self.assertEqual(len(cases), 174)
        failures = _differences(cases)
        self.assertEqual(failures, [], "\n".join(failures))

    def test_all_held_out_cases_match_power_bi(self):
        """124 further live answers, written after the first battery and never used while writing the code."""
        cases = _cases(HELDOUT)
        self.assertEqual(len(cases), 124)
        failures = _differences(cases)
        self.assertEqual(failures, [], "\n".join(failures))


class HeldOut2Tests(unittest.TestCase):
    def test_second_held_out_cases_match_power_bi(self):
        """110 further live answers, never used while writing the code (escape #(#), error detail records)."""
        cases = _cases(HELDOUT2)
        self.assertEqual(len(cases), 110)
        failures = _differences(cases)
        self.assertEqual(failures, [], "\n".join(failures))

    def test_error_record_probes_match_power_bi(self):
        """Live answers for ``try`` of built-in errors: Detail, Message.Format, Message.Parameters, ErrorCode."""
        cases = _cases(ERROR_PROBES)
        self.assertGreater(len(cases), 250)
        failures = _differences(cases)
        self.assertEqual(failures, [], "\n".join(failures))


class TextFunctionSpecTests(unittest.TestCase):
    def test_text_function_family_matches_power_bi(self):
        """272 live answers for the 41 Power Query Text.* functions (Task 102, m-text-92)."""
        cases = _cases(TEXT_SPEC)
        self.assertEqual(len(cases), 272)
        failures = _differences(cases)
        self.assertEqual(failures, [], "\n".join(failures))

    def test_text_function_held_out_matches_power_bi(self):
        """68 live answers the coder never saw (Task 102)."""
        cases = _cases(TEXT_HOLDOUT)
        self.assertEqual(len(cases), 68)
        failures = _differences(cases)
        self.assertEqual(failures, [], "\n".join(failures))

    def test_text_function_probes_match_power_bi(self):
        """Live answers measured while fixing the held-out misses: null first arguments, delimiter indexes,
        argument errors and their order, text encodings, Text.Clean, Text.InferNumberType, Text.Format."""
        cases = _cases(TEXT_PROBES)
        self.assertEqual(len(cases), 942)
        failures = _differences(cases)
        self.assertEqual(failures, [], "\n".join(failures))

    def test_unmodelled_text_cases_are_explicit_errors_never_other_values(self):
        """Measured answers the evaluator does not reproduce (best-fit code pages, other cultures,
        Comparer.FromCulture): each must stay an explicit ERR, never a different value. The two cases that the
        number family (Task 103) now models (NaN and infinity inside Text.Format) must equal Power BI exactly."""
        modelled = {'Text.Format("#{0}",{Number.NaN})', 'Text.Format("#{0}",{Number.PositiveInfinity})',
                    'Text.Format("#{0}",{#table({"a"},{})})',
                    'Text.Format("#{0}",{#table({"a"},{})},"zz")',
                    'Text.Format("#{0}",{#date(2020,1,2)},"de-DE")',
                    'Text.Format("#{0}",{#date(2020,1,2)},"fr-FR")',
                    # FIX31: a FromCulture("en-US") comparer on ASCII text is Ordinal (measured)
                    'Text.Contains("abc","b",Comparer.FromCulture("en-US"))'}
        cases = _cases(TEXT_UNMODELLED)
        self.assertEqual(len(cases), 25)
        self.assertEqual({case["expression"] for case in cases} & modelled, modelled)
        wrong = []
        for case in cases:
            actual = evaluate_to_text(case["expression"])
            if case["expression"] in modelled:
                if actual != case["power_bi"]:
                    wrong.append(f"{case['expression']!r}: power bi {case['power_bi']!r} / ours {actual!r}")
            elif not actual.startswith("ERR:"):
                wrong.append(f"{case['expression']!r}: {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))


REFUSAL = re.compile(r"ERR:Expression\.Error: The result of (Number\.\w+) for this input cannot be reproduced exactly by the local engine\.")
NUMBER_REFUSALS = PLANS / "2026-11-09-m-number-93-refusals.json"


def _refusal_allowed() -> dict:
    """The spec / holdout cases (by set) whose Power BI answer is an inexact transcendental result the engine
    refuses on purpose (see the reason in the JSON)."""
    with NUMBER_REFUSALS.open(encoding="utf-8") as handle:
        document = json.load(handle)
    assert "inexact" in document["reason"]
    allowed: dict = {}
    for case in document["cases"]:
        allowed.setdefault(case["set"], {})[case["expression"]] = case["function"]
    return allowed


def _outcomes(cases: list, allowed: dict) -> tuple:
    """(exact, refused, wrong): exact equals Power BI; refused is the listed explicit refusal; wrong is anything else."""
    exact, refused, wrong = 0, 0, []
    for index, case in enumerate(cases):
        expression, expected = case["expression"], case["power_bi"]
        actual = evaluate_to_text(expression)
        if (actual.startswith(SYNTAX_PREFIX) if expected.startswith(PARTITION_PREFIX) else actual == expected):
            exact += 1
            continue
        match = REFUSAL.fullmatch(actual)
        if match and allowed.get(expression) == match.group(1) and f"{match.group(1)}(" in expression:
            refused += 1
            continue
        wrong.append(f"[{index}] {expression!r}: power bi {expected!r} / ours {actual!r}")
    return exact, refused, wrong


class NumberFunctionSpecTests(unittest.TestCase):
    def test_number_function_family_matches_power_bi(self):
        """683 live answers for the Power Query Number.* functions and converters (Task 103, m-number-93): each is
        exact, or an explicit refusal of an inexact transcendental result (never a wrong value)."""
        cases = _cases(NUMBER_SPEC)
        self.assertEqual(len(cases), 683)
        exact, refused, wrong = _outcomes(cases, _refusal_allowed()["spec"])
        self.assertEqual(wrong, [], "\n".join(wrong))
        # MATH1: Number.Power(-8,1/3) is NaN (saved Power BI answer, docs/plans/2026-11-09-m-number-93-spec.json) and is now
        # answered; this is the only moved count. Was (612, 71).
        self.assertEqual((exact, refused), (613, 70))

    def test_number_held_out_cases_match_power_bi(self):
        """170 further live answers, never seen while writing the number code."""
        cases = _cases(NUMBER_HOLDOUT)
        self.assertEqual(len(cases), 170)
        exact, refused, wrong = _outcomes(cases, _refusal_allowed()["holdout"])
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertEqual((exact, refused), (159, 11))

    def test_refusal_list_only_names_refusing_functions_with_inexact_answers(self):
        """Every listed refusal is one of the twelve inexact functions, and an exact-by-mathematics input is never in it."""
        functions = {"Number.Sin", "Number.Cos", "Number.Tan", "Number.Asin", "Number.Acos", "Number.Atan",
                     "Number.Atan2", "Number.Sinh", "Number.Cosh", "Number.Tanh", "Number.Power", "Number.Log"}
        for name, listed in _refusal_allowed().items():
            for expression, function in listed.items():
                self.assertIn(function, functions)
                self.assertIn(function + "(", expression)

    def test_number_probes_match_power_bi(self):
        """Live answers measured while fixing the number misses: Decimal-typed results (Abs, Int64.From, FromText),
        FromText percent / currency / parenthesis / sign forms, every Number.ToText standard format, Sin / Cos / Tan
        beyond 2**30 and 2**63, Tanh / Sinh / Cosh at large arguments, Power with integer exponents."""
        cases = _cases(NUMBER_PROBES)
        self.assertGreater(len(cases), 650)
        failures = _differences(cases)
        self.assertEqual(failures, [], "\n".join(failures))

    def test_number_residual_is_refused_or_an_explicit_error(self):
        """Measured answers the engine does not return (inexact transcendental results, the tangent beyond 2**63,
        formats and cultures not modelled): each must be an explicit ERR, or the Power BI answer itself (FIX3c2
        models Number.FromText for 26 more cultures, so a measured answer may now be matched), never a value."""
        with NUMBER_PROBES.open(encoding="utf-8") as handle:
            cases = json.load(handle)["residual"]
        self.assertGreater(len(cases), 150)
        wrong = []
        for case in cases:
            got = evaluate_to_text(case["expression"])
            if not got.startswith("ERR:") and got != case["power_bi"]:
                wrong.append(f"{case['expression']!r}: {got!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))


class ListFunctionSpecTests(unittest.TestCase):
    def test_list_function_family_matches_power_bi(self):
        """484 live answers for the Power Query List.* functions (Task 104, m-list-94): each is exact, or an
        explicit ERR (never a value that differs from Power BI)."""
        cases = _cases(LIST_SPEC)
        self.assertEqual(len(cases), 484)
        wrong = []
        for index, case in enumerate(cases):
            expected = case["power_bi"]
            actual = evaluate_to_text(case["expression"])
            if actual == expected or actual.startswith("ERR:"):
                continue
            wrong.append(f"[{index}] {case['expression']!r}: power bi {expected!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))

    def test_list_probes_match_power_bi(self):
        """224 live answers measured while fixing the held-out list differences: List.Covariance (running means of
        x*y, x and y; nulls dropped; the two lists walked in step), List.StandardDeviation (Welford), List.Average,
        Replacer.ReplaceText, List.ReplaceValue (a failing replacer call keeps the item), List.Intersect (multiset).
        Each is exact or an explicit ERR; all but five are exact."""
        cases = _cases(LIST_PROBES)
        self.assertEqual(len(cases), 224)
        wrong, exact = [], 0
        for case in cases:
            actual = evaluate_to_text(case["expression"])
            if actual == case["power_bi"]:
                exact += 1
            elif not actual.startswith("ERR:"):
                wrong.append(f"{case['expression']!r}: power bi {case['power_bi']!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertGreaterEqual(exact, 219)


class RecordFunctionSpecTests(unittest.TestCase):
    def test_record_function_family_matches_power_bi(self):
        """284 live answers for the Power Query Record.* functions, MissingField, Type.RecordFields and record
        syntax (Task 105, m-record-95): each is exact or an explicit ERR (never a value that differs from Power BI).
        The four cases that use the #table literal are refused until that literal is modelled."""
        cases = _cases(RECORD_SPEC)
        self.assertEqual(len(cases), 284)
        wrong, exact = [], 0
        for case in cases:
            actual = evaluate_to_text(case["expression"])
            if actual == case["power_bi"]:
                exact += 1
            elif not actual.startswith("ERR:"):
                wrong.append(f"{case['expression']!r}: power bi {case['power_bi']!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertGreaterEqual(exact, 280)


class ProbeTests(unittest.TestCase):
    def test_probe_answers_match_power_bi(self):
        """Live answers measured while fixing the held-out differences: number text and representation,
        date/time/duration ranges, argument counts, error values, metadata, Text.Upper/Text.From, ranges,
        Table.FromRecords, List.Sum, conversions, lazy scoping."""
        cases = _cases(PROBES)
        self.assertGreater(len(cases), 900)
        failures = _differences(cases)
        self.assertEqual(failures, [], "\n".join(failures))


class NumberRuleTests(unittest.TestCase):
    """The number representation rule measured against Power BI (see the docstring of values.py)."""

    CASES = {
        # a literal a double cannot hold in 15 digits keeps its exact text until an operator touches it
        "123456789012345678": "123456789012345678",
        "-123456789012345678": "-123456789012345678",
        "3.14159265358979323846": "3.14159265358979323846",
        "100000000000000000000.0": "100000000000000000000.0",
        "1.2345678901234567e20": "123456789012345670000",
        "1e21": "1000000000000000000000",
        "1e-16": "0.0000000000000001",
        "1.5e-15": "0.0000000000000015",
        "1.000000000000000000": "1",
        "0.1234567890123456789012345678": "0.1234567890123456789012345678",
        "79228162514264337593543950336": "7.9228162514264338E+28",
        "1e29": "1E+29",
        # a double: 15 digits if they round-trip, else 17; scientific outside 1e-5 <= |v| < 1e15 for fractions
        "1e-15": "1E-15",
        "0.000001": "1E-06",
        "0.0001": "0.0001",
        "1/3": "0.33333333333333331",
        "2/3": "0.66666666666666663",
        "0.1 + 0.2": "0.30000000000000004",
        "0.1 + 0.2 - 0.3": "5.5511151231257827E-17",
        "1e15 + 0.3": "1000000000000000.3",
        "5e-324 * 1": "4.94065645841247E-324",
        # integral doubles: exact digits below 2^63, 15 digits then zeros up to the Decimal limit
        "123456789012345678 + 1": "123456789012345680",
        "123456789012345678 * 10": "1234567890123456768",
        "9223372036854775807 + 0": "9223372036854780000",
        "2147483647 * 2147483647": "4611686014132420608",
        "4294967296 * 4294967296": "18446744073709600000",
        "1e21 + 1": "1000000000000000000000",
        "8e28 + 0": "8E+28",
        "-0.0": "0",
        "0 * -1": "0",
        "1e308 * 10": "+Infinity",
    }

    def test_number_text(self):
        for expression, text in self.CASES.items():
            with self.subTest(expression=expression):
                self.assertEqual(evaluate_to_text(expression), f"V:number:{text}")

    def test_comparisons_use_the_double(self):
        for expression, expected in {
            "123456789012345678 = 123456789012345679": "true",
            "1e21 = 1e21 + 1": "true",
            "0.1 + 0.2 = 0.3": "false",
            "3.14159265358979323846 = 3.14159265358979323847": "true",
            "#nan = #nan": "false",
            "#nan < 1": "true",
        }.items():
            with self.subTest(expression=expression):
                self.assertEqual(evaluate_to_text(expression), f"V:{expected}")

    def test_text_from_number(self):
        self.assertEqual(evaluate_to_text("Text.From(1e21)"), 'V:text:"1000000000000000000000"')
        self.assertEqual(evaluate_to_text("Text.From(1/3)"), 'V:text:"0.33333333333333331"')
        self.assertEqual(evaluate_to_text("Text.From(-#infinity)"), 'V:text:"-\u221e"')


class NoPythonExceptionTests(unittest.TestCase):
    def test_hostile_expressions_always_give_an_answer_text(self):
        for expression in [
            "#date(9999,12,31) + #duration(1,0,0,0)", "#date(1,1,1) - #duration(1,0,0,0)",
            "#duration(1,0,0,0) * #nan", "#duration(1,0,0,0) / 0", "{1..#nan}", "{0..2147483647}",
            "#time(0,0,#infinity)", "#datetimezone(2024,1,1,0,0,0,99999,0)", "{1}{1e300}",
            "let f = (n) => @f(n + 1) in f(0)", "Text.Upper(#nan)", "-#duration(-9223372036854775808 / 1e0, 0, 0, 0)",
            "List.Sum({#nan, 1e308})", "#binary({1e300})",
        ]:
            with self.subTest(expression=expression):
                text = evaluate_to_text(expression)
                self.assertIsInstance(text, str)
                self.assertTrue(text.startswith(("V:", "ERR:", "UNREPRESENTABLE")), text)


class LazinessAndScopeTests(unittest.TestCase):
    def test_unused_let_binding_is_never_evaluated(self):
        self.assertEqual(evaluate_to_text('let a = error "x", b = 1 in b'), "V:number:1")

    def test_recursive_let_function(self):
        self.assertEqual(evaluate_to_text("let f = (n) => if n = 0 then 1 else n * @f(n - 1) in f(4)"), "V:number:24")

    def test_record_field_refers_to_sibling(self):
        self.assertEqual(evaluate_to_text("[a = 2, b = a * 3][b]"), "V:number:6")

    def test_record_field_error_only_when_read(self):
        self.assertEqual(evaluate_to_text('[a = error "boom", b = 2][b]'), "V:number:2")

    def test_duplicate_let_name_is_error(self):
        self.assertEqual(evaluate_to_text("let x = 1, x = 2 in x"), "ERR:Expression.Error: Duplicate initializer named 'x'.")


class TryShapeTests(unittest.TestCase):
    def test_try_success_record(self):
        self.assertEqual(evaluate_to_text("try 5"), "V:record:[\"HasError\"=false,\"Value\"=number:5]")

    def test_try_error_record_has_six_error_fields(self):
        text = evaluate_to_text('try error "x"')
        self.assertTrue(text.startswith('V:record:["HasError"=true,"Error"=record:["Reason"=text:"Expression.Error"'))
        self.assertIn('"ErrorCode"=null]]', text)

    def test_try_otherwise_returns_fallback(self):
        self.assertEqual(evaluate_to_text("try 1 / 0 otherwise 9"), "V:number:+Infinity")
        self.assertEqual(evaluate_to_text('try error "x" otherwise 9'), "V:number:9")


class MetadataTests(unittest.TestCase):
    def test_metadata_does_not_change_value(self):
        self.assertEqual(evaluate_to_text('"a" meta [k = 2]'), 'V:text:"a"')

    def test_value_metadata_returns_record(self):
        self.assertEqual(evaluate_to_text('Value.Metadata(null meta [k = "v"])'), 'V:record:["k"=text:"v"]')
        self.assertEqual(evaluate_to_text("Value.Metadata(1)"), "V:record:[]")


class SyntaxErrorTests(unittest.TestCase):
    def test_syntax_error_reports_syntax(self):
        self.assertTrue(evaluate_to_text("1 +").startswith(SYNTAX_PREFIX))


DATE_SPEC = PLANS / "2026-11-09-m-date-96-spec.json"


class DateFunctionSpecTests(unittest.TestCase):
    def test_date_time_function_family_matches_power_bi(self):
        """622 live answers for the Power Query Date, DateTime, DateTimeZone, Time and Duration functions, the Day
        constants and the clock refusals (Task 106, m-date-96). Each is exact, or an explicit ERR (never a value that
        differs from Power BI). At least 615 are exact; the others are refusals: the machine's time zone, today's
        date, and forms not measured."""
        cases = _cases(DATE_SPEC)
        self.assertEqual(len(cases), 622)
        wrong, exact = [], 0
        # saved answers measured 2026-11-09 on a +04:00 guest: replay them under that clock (CLK1 freeze)
        with C.freeze(dt.datetime(2026, 11, 9, 12, 0), 240):
            for case in cases:
                expected = case["power_bi"]
                actual = evaluate_to_text(case["expression"])
                if actual == expected:
                    exact += 1
                elif not actual.startswith("ERR:"):
                    wrong.append(f"{case['expression']!r}: power bi {expected!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertGreaterEqual(exact, 615)


TABLE_SPEC = PLANS / "2026-11-09-m-table-97-spec.json"
TABLE_PROBES = PLANS / "2026-11-09-m-table-97-probes.json"


class TableFunctionSpecTests(unittest.TestCase):
    def test_table_function_family_matches_power_bi(self):
        """326 live answers for the Power Query #table literal and Table.* functions, table access and the table
        type (Task 107, m-table-97). Each is exact, or an explicit ERR (never a value that differs from Power BI).
        At least 317 are exact; the others are refusals: forms not measured, and lazy cells that Power BI cannot
        print (UNREPRESENTABLE)."""
        cases = _cases(TABLE_SPEC)
        self.assertEqual(len(cases), 326)
        wrong, exact = [], 0
        for case in cases:
            expected = case["power_bi"]
            actual = evaluate_to_text(case["expression"])
            if actual == expected:
                exact += 1
            elif not actual.startswith("ERR:"):
                wrong.append(f"{case['expression']!r}: power bi {expected!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertGreaterEqual(exact, 317)

    def test_table_probes_match_power_bi(self):
        """Answers measured live while fixing the held-out misses of Task 107: the type of a column made by
        Table.TransformColumns, AddColumn, DuplicateColumn, AddIndexColumn, TransformColumnTypes, Group,
        ReplaceValue, CombineColumns, Pivot, Unpivot, FromColumns, FromValue and Combine (the declared return type of
        every library function, read back through Table.Schema), the order of Table.Join, ties in Table.Min and
        Table.Max, Table.Range past the end, & on tables, Table.ToList and the quoting of
        Combiner.CombineTextByDelimiter, and Table.SplitColumn (column count from the first row, number or names, default, ExtraValues). Each is exact or an explicit ERR; none may differ from Power BI."""
        cases = _cases(TABLE_PROBES)
        self.assertEqual(len(cases), 1626)
        wrong, exact = [], 0
        for case in cases:
            expected = case["power_bi"]
            actual = evaluate_to_text(case["expression"])
            if actual == expected:
                exact += 1
            elif not actual.startswith("ERR:"):
                wrong.append(f"{case['expression']!r}: power bi {expected!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertGreaterEqual(exact, 1343)


VALUE_SPEC = PLANS / "2026-11-09-m-value-98-spec.json"


class ValueFamilySpecTests(unittest.TestCase):
    def test_value_family_matches_power_bi(self):
        """450 live answers for the Power Query Splitter, Combiner, Comparer, Value and Type functions and the small
        families (Function, Expression, Logical, Character, Binary, Uri, Json, Lines, Occurrence, the Type constants)
        (Task 108, m-value-98). Each is exact, or an explicit ERR (never a value that differs from Power BI). A case
        that Power BI rejected with ERR:PARTITION must be a syntax error here. At least 447 are exact; the others are
        refusals: cultures and clock values not measured, and forms not measured (Culture.Current, Type.ForFunction,
        Type.AddTableKey)."""
        cases = _cases(VALUE_SPEC)
        self.assertEqual(len(cases), 450)
        wrong, exact = [], 0
        for case in cases:
            expected = case["power_bi"]
            actual = evaluate_to_text(case["expression"])
            if expected.startswith(PARTITION_PREFIX):
                matched = actual.startswith(SYNTAX_PREFIX)
            else:
                matched = actual == expected
            if matched:
                exact += 1
            elif not actual.startswith("ERR:"):
                wrong.append(f"{case['expression']!r}: power bi {expected!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertGreaterEqual(exact, 447)


VALUE_PROBES = PLANS / "2026-11-09-m-value-98-probes.json"


class ValueFamilyProbeTests(unittest.TestCase):
    def test_value_family_probes_match_power_bi(self):
        """Fix-round probes (Task 108): behaviour measured on Power BI Desktop for the Splitter and Combiner
        functions (quote styles, CsvStyle, white-space runs, startAtEnd, lengths, positions, ranges, templates,
        each-delimiter quoting), Lines, Comparer.Ordinal and Value.Compare/Equals (kind order, Precision),
        Logical.From, the Type functions (Type.Is, ListItem, ForRecord, FunctionParameters, ReplaceFacets,
        Facets), Function.From/InvokeAfter, Binary.Combine/From/FromText, Value.FromText, Uri.Combine/Parts and
        Json.Document. Each is exact or an explicit ERR; a different value is wrong and must be zero. A case that
        Power BI rejected with ERR:PARTITION must be a syntax error here."""
        cases = _cases(VALUE_PROBES)
        wrong, exact = [], 0
        for case in cases:
            expected = case["power_bi"]
            actual = evaluate_to_text(case["expression"])
            if expected.startswith(PARTITION_PREFIX):
                matched = actual.startswith(SYNTAX_PREFIX)
            else:
                matched = actual == expected
            if matched:
                exact += 1
            elif not actual.startswith("ERR:"):
                wrong.append(f"{case['expression']!r}: power bi {expected!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertGreaterEqual(exact, 1690)


RESIDUAL_102_SPEC = PLANS / "2026-11-09-m-residual-102-spec.json"


class Residual102SpecTests(unittest.TestCase):
    def test_residual_102_spec_matches_power_bi(self):
        """Task 112 (m-residual-102): 76 live Power BI answers the M engine still refused.
        Cases are exact or an explicit refusal; wrong must be 0."""
        cases = _cases(RESIDUAL_102_SPEC)
        self.assertEqual(len(cases), 76)
        wrong, exact = [], 0
        # saved answers measured 2026-11-09 on a +04:00 guest: evaluate under that clock (CLK1 freeze)
        with C.freeze(dt.datetime(2026, 11, 9, 12, 0), 240):
            for case in cases:
                expected = case["power_bi"]
                actual = evaluate_to_text(case["expression"])
                if actual == expected:
                    exact += 1
                elif not actual.startswith("ERR:"):
                    wrong.append(f"{case['expression']!r}: power bi {expected!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertGreaterEqual(exact, 28)


SCRIPT_STEP_SPEC = PLANS / "2026-11-09-m-script-101-spec.json"
SCRIPT_STEP_REFUSAL = "is not supported by this engine yet."


class ScriptStepEngineCaseTests(unittest.TestCase):
    """Task 111 (m-script-101): Table.TransformColumnTypes conversions and Table.Pivot aggregations, checked against
    Power BI's live answers. Each case is exact, or an explicit refusal; a wrong answer fails the test."""

    MINIMUM_EXACT = 166  # 169 measured cases; the three refused are today's-date and separated-date shapes

    def test_every_engine_case_is_exact_or_refused_and_none_is_wrong(self) -> None:
        with SCRIPT_STEP_SPEC.open(encoding="utf-8") as handle:
            cases = json.load(handle)["engine_cases"]
        exact, refused, wrong = 0, [], []
        for case in cases:
            actual = evaluate_to_text(case["expression"])
            if actual == case["power_bi"]:
                exact += 1
            elif actual.startswith("ERR:") and SCRIPT_STEP_REFUSAL in actual:
                refused.append(case["expression"])
            else:
                wrong.append(f"{case['expression']!r}: power bi {case['power_bi']!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))
        self.assertGreaterEqual(exact, self.MINIMUM_EXACT)
        self.assertEqual(exact + len(refused), len(cases))

    def test_unmeasured_culture_and_column_type_are_refused(self) -> None:
        self.assertIn(SCRIPT_STEP_REFUSAL, evaluate_to_text(
            'Table.TransformColumnTypes(#table({"c"}, {{"1,5"}}), {{"c", type number}}, "es-MX"){0}[c]'))
        self.assertIn(SCRIPT_STEP_REFUSAL, evaluate_to_text(
            'Table.TransformColumnTypes(#table({"c"}, {{"12"}}), {{"c", type binary}}){0}[c]'))
        self.assertEqual(evaluate_to_text(
            'Table.TransformColumnTypes(#table({"c"}, {{"12"}}), {{"c", Int64.Type}}){0}[c]'), "V:number:12")

    def test_pivot_aggregation_orders_rows_by_key_and_counts_missing_values_as_zero(self) -> None:
        self.assertEqual(
            evaluate_to_text(
                'Table.Pivot(#table({"r","k","v"}, {{"b","y",3},{"a","x",1}}), {"x","y"}, "k", "v", List.Count){0}[r]'),
            "V:text:\"a\"",
        )
        self.assertEqual(
            evaluate_to_text(
                'Table.Pivot(#table({"r","k","v"}, {{"a","x",1},{"b","y",3}}), {"x","y"}, "k", "v", List.Count){1}[y]'),
            "V:number:1",
        )
        self.assertEqual(
            evaluate_to_text(
                'Table.Pivot(#table({"r","k","v"}, {{"a","x",1},{"b","y",3}}), {"x","y"}, "k", "v", List.Count){0}[y]'),
            "V:number:0",
        )


SCRIPT_STEP_PROBES = PLANS / "2026-11-09-m-script-101-probes.json"


class ScriptStepConversionProbeTests(unittest.TestCase):
    """Task 111: Table.TransformColumnTypes of 130 varied texts to each of 10 target types, measured with the live
    Power BI oracle after the first fit (see the probes file). Exact, or an explicit refusal; never a wrong answer."""

    MINIMUM_EXACT = 970

    def test_every_probe_is_exact_or_refused_and_none_is_wrong(self) -> None:
        with SCRIPT_STEP_PROBES.open(encoding="utf-8") as handle:
            cases = json.load(handle)["cases"]
        exact, refused, wrong = 0, 0, []
        for case in cases:
            actual = evaluate_to_text(case["expression"])
            if actual == case["power_bi"]:
                exact += 1
            elif actual.startswith("ERR:") and SCRIPT_STEP_REFUSAL in actual:
                refused += 1
            else:
                wrong.append(f"{case['expression']!r}: power bi {case['power_bi']!r} / ours {actual!r}")
        self.assertEqual(wrong, [], "\n".join(wrong[:20]))
        self.assertGreaterEqual(exact, self.MINIMUM_EXACT)
        self.assertEqual(exact + refused, len(cases))

    def test_the_first_fit_mistakes_are_fixed(self) -> None:
        # two digits are an hour of the day; an empty text stays an empty text for a text column
        self.assertEqual(evaluate_to_text(
            'Table.TransformColumnTypes(#table({"c"}, {{"12"}}), {{"c", type time}}){0}[c]'), "V:time:12:00:00.0000000")
        self.assertEqual(evaluate_to_text(
            'Table.TransformColumnTypes(#table({"c"}, {{""}}), {{"c", type text}}){0}[c]'), 'V:text:""')

    def test_unmeasured_shapes_are_refused_not_guessed(self) -> None:
        for source, target in (("2400", "type time"), ("1,23", "type date"), ("12:30", "type datetime")):
            actual = evaluate_to_text(
                f'Table.TransformColumnTypes(#table({{"c"}}, {{{{"{source}"}}}}), {{{{"c", {target}}}}}){{0}}[c]')
            self.assertTrue(actual.startswith("ERR:") and SCRIPT_STEP_REFUSAL in actual, f"{source} {target}: {actual}")
        # FIX3d: a day that is not in the month is the FromText port's Power BI parse error (not a saved Power BI answer
        # of Change Type; it was a refusal before)
        for source in ("2024-02-30", "Feb 30, 2024"):
            actual = evaluate_to_text(
                f'Table.TransformColumnTypes(#table({{"c"}}, {{{{"{source}"}}}}), {{{{"c", type date}}}}){{0}}[c]')
            self.assertEqual(actual, "ERR:DataFormat.Error: We couldn't parse the input provided as a Date value.")

    def test_pivot_rows_follow_the_sorted_key_order(self) -> None:
        # SORT2 pass 1 (was a refusal): the key columns r, s are sorted first, so the row for a comes first
        self.assertEqual(evaluate_to_text(
            'Table.Pivot(#table({"r","s","k","v"}, {{"b",1,"y",3},{"a",2,"x",1}}), {"x","y"}, "k", "v", List.Count)'),
            'V:table:cols=["r":"any","s":"any","x":"number","y":"number"];'
            'rows=[list:[text:"a",number:2,number:1,number:0],list:[text:"b",number:1,number:0,number:1]]')


if __name__ == "__main__":
    unittest.main()
