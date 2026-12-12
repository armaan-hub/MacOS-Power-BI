"""S3.1 T1: engine-side query reads in evaluate_m_query and query_reads helper."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import unittest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine.parser import parse
from analytics_studio.m_query_source import evaluate_m_query, query_reads
from analytics_studio.m_script_step import DurationDays, run_m_script
from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.query_parameters import validate_query_parameters
from analytics_studio.transformations import TransformationError


def make_candidate(headers: list[str], rows: list[dict], name: str = "Source") -> ImportCandidate:
    return ImportCandidate(
        kind="csv",
        headers=headers,
        rows=rows,
        options={"name": name},
        notices=[],
        source_id=f"src-{name}",
    )


def provider_for(candidate: ImportCandidate, column_types: dict[str, str]):
    calls = 0

    def provide():
        nonlocal calls
        calls += 1
        return candidate, column_types

    return provide, lambda: calls


class QueryReadsHelperTests(unittest.TestCase):
    def test_reads_plain_quoted_and_ignores_shadowed_names(self) -> None:
        script = (
            'let\n'
            '    Shadowed = 1,\n'
            '    Joined = Table.Combine({Alpha, #"My Query", Shadowed}),\n'
            '    Fn = (Unused) => Beta,\n'
            '    Rec = [Beta = 1, Ref = Beta]\n'
            'in\n'
            '    Joined'
        )
        names = {"Alpha", "Beta", "My Query", "Shadowed", "Unused", "Gamma"}
        self.assertEqual(query_reads(script, names), ("Alpha", "Beta", "My Query"))
        self.assertEqual(query_reads(parse(script), names), ("Alpha", "Beta", "My Query"))

    def test_reads_inside_uncalled_function_are_static_and_invalid_script_returns_empty(self) -> None:
        script = 'let Fn = (x) => if false then HiddenQuery else x, Out = #table(type table [A = number], {{1}}) in Out'
        self.assertEqual(query_reads(script, {"HiddenQuery", "Other"}), ("HiddenQuery",))
        self.assertEqual(query_reads("let x = ", {"HiddenQuery"}), ())
        self.assertEqual(query_reads(script, ()), ())


class EvaluateMQueryReadsTests(unittest.TestCase):
    def test_merge_two_queries_with_numeric_key_and_date_column(self) -> None:
        orders = make_candidate(
            ["OrderId", "CustomerId", "OrderDate"],
            [
                {"OrderId": "10", "CustomerId": "1", "OrderDate": "2024-01-15"},
                {"OrderId": "11", "CustomerId": "2", "OrderDate": "2024-02-20"},
            ],
            "Orders",
        )
        customers = make_candidate(
            ["CustomerId", "CustomerName"],
            [
                {"CustomerId": 1, "CustomerName": "Ada"},
                {"CustomerId": 2, "CustomerName": "Grace"},
            ],
            "Customers",
        )
        p_orders, _ = provider_for(orders, {"OrderId": "whole_number", "CustomerId": "whole_number", "OrderDate": "date"})
        p_customers, _ = provider_for(customers, {"CustomerId": "whole_number", "CustomerName": "text"})

        script = (
            "let\n"
            '    Joined = Table.NestedJoin(Orders, {"CustomerId"}, Customers, {"CustomerId"}, "Cust", JoinKind.Inner),\n'
            '    Expanded = Table.ExpandTableColumn(Joined, "Cust", {"CustomerName"}),\n'
            '    Typed = Table.SelectRows(Expanded, each [OrderDate] >= #date(2024, 2, 1) and [OrderId] > 10)\n'
            "in\n"
            "    Typed"
        )
        result = evaluate_m_query(
            script, "m1", "Merged",
            query_tables={"Orders": p_orders, "Customers": p_customers},
        )
        self.assertEqual(result.headers, ["OrderId", "CustomerId", "OrderDate", "CustomerName"])
        self.assertEqual(result.column_types, {
            "OrderId": "whole_number",
            "CustomerId": "whole_number",
            "OrderDate": "date",
            "CustomerName": "text",
        })
        self.assertEqual(len(result.rows), 1)
        self.assertEqual(result.rows[0]["OrderId"], 11)
        self.assertEqual(result.rows[0]["OrderDate"], date(2024, 2, 20))
        self.assertEqual(result.rows[0]["CustomerName"], "Grace")

    def test_text_typed_key_does_not_match_numeric_key_silently(self) -> None:
        left = make_candidate(["Id"], [{"Id": "1"}], "Left")
        right = make_candidate(["Id", "Tag"], [{"Id": "1", "Tag": "ok"}], "Right")
        p_left, _ = provider_for(left, {"Id": "whole_number"})
        p_right, _ = provider_for(right, {"Id": "text", "Tag": "text"})

        script = (
            "let\n"
            '    Joined = Table.NestedJoin(Left, {"Id"}, Right, {"Id"}, "R", JoinKind.Inner),\n'
            '    Expanded = Table.ExpandTableColumn(Joined, "R", {"Tag"})\n'
            "in\n"
            "    Expanded"
        )
        result = evaluate_m_query(script, "m1", "Out", query_tables={"Left": p_left, "Right": p_right})
        self.assertEqual(result.rows, [])

    def test_combine_two_and_three_queries(self) -> None:
        a = make_candidate(["K", "V"], [{"K": 1, "V": Decimal("1.5")}], "A")
        b = make_candidate(["K", "V"], [{"K": 2, "V": Decimal("2.5")}], "B")
        c = make_candidate(["K", "V"], [{"K": 3, "V": Decimal("3.5")}], "C")
        pa, _ = provider_for(a, {"K": "whole_number", "V": "decimal_number"})
        pb, _ = provider_for(b, {"K": "whole_number", "V": "decimal_number"})
        pc, _ = provider_for(c, {"K": "whole_number", "V": "decimal_number"})

        two = evaluate_m_query("let Out = Table.Combine({A, B}) in Out", "m1", "Two", query_tables={"A": pa, "B": pb})
        self.assertEqual([row["K"] for row in two.rows], [1, 2])

        three = evaluate_m_query(
            "let Out = Table.Combine({A, B, C}) in Out", "m1", "Three",
            query_tables={"A": pa, "B": pb, "C": pc},
        )
        self.assertEqual([row["K"] for row in three.rows], [1, 2, 3])
        self.assertEqual([row["V"] for row in three.rows], [Decimal("1.5"), Decimal("2.5"), Decimal("3.5")])

    def test_lookup_inside_each_and_function(self) -> None:
        a = make_candidate(["Id"], [{"Id": 1}, {"Id": 2}], "A")
        b = make_candidate(["Id", "Label"], [{"Id": 1, "Label": "One"}, {"Id": 2, "Label": "Two"}], "B")
        pa, _ = provider_for(a, {"Id": "whole_number"})
        pb, _ = provider_for(b, {"Id": "whole_number", "Label": "text"})

        script = (
            "let\n"
            '    Lookup = (key as number) => Table.SelectRows(B, each [Id] = key){0}[Label],\n'
            '    Out = Table.AddColumn(A, "Label", each Lookup([Id]), type text)\n'
            "in\n"
            "    Out"
        )
        result = evaluate_m_query(script, "m1", "WithLabel", query_tables={"A": pa, "B": pb})
        self.assertEqual([row["Label"] for row in result.rows], ["One", "Two"])

    def test_same_query_read_twice_memoized_and_unread_provider_never_called(self) -> None:
        a = make_candidate(["X"], [{"X": 1}], "A")
        unused = make_candidate(["X"], [{"X": 99}], "Unused")
        pa, a_calls = provider_for(a, {"X": "whole_number"})
        pu, unused_calls = provider_for(unused, {"X": "whole_number"})

        script = "let Out = Table.Combine({A, A}) in Out"
        result = evaluate_m_query(script, "m1", "Doubled", query_tables={"A": pa, "Unused": pu})
        self.assertEqual([row["X"] for row in result.rows], [1, 1])
        self.assertEqual(a_calls(), 1)
        self.assertEqual(unused_calls(), 0)

    def test_parameter_and_query_with_spaces_in_one_script(self) -> None:
        sales = make_candidate(["Amount"], [{"Amount": 5}, {"Amount": 15}], "My Query")
        ps, _ = provider_for(sales, {"Amount": "whole_number"})
        params = validate_query_parameters([{"name": "MinAmount", "type": "whole_number", "current_value": "10"}])

        script = 'let Out = Table.SelectRows(#"My Query", each [Amount] >= MinAmount) in Out'
        result = evaluate_m_query(
            script, "m1", "Filtered", parameters=params, query_tables={"My Query": ps},
        )
        self.assertEqual([row["Amount"] for row in result.rows], [15])

    def test_let_binding_shadows_query_name(self) -> None:
        real = make_candidate(["X"], [{"X": 99}], "Other")
        p_real, real_calls = provider_for(real, {"X": "whole_number"})

        script = "let Other = #table(type table [X = number], {{7}}) in Other"
        result = evaluate_m_query(script, "m1", "Shadowed", query_tables={"Other": p_real})
        self.assertEqual([row["X"] for row in result.rows], [7])
        self.assertEqual(real_calls(), 0)

    def test_failing_provider_and_bad_column_types_are_uncatchable_by_try(self) -> None:
        def failing_provider():
            raise RuntimeError("missing large store")

        for script in (
            "let R = try Other otherwise 0, Out = #table(type table [A = number], {{R}}) in Out",
            'let Out = Table.AddColumn(#table(type table [A = number], {{1}}), "B", each try Table.RowCount(Other) otherwise 0, type number) in Out',
        ):
            with self.assertRaisesRegex(TransformationError, "The query Other could not be read: missing large store"):
                evaluate_m_query(script, "m1", "Q", query_tables={"Other": failing_provider})

        bad_types_cand = make_candidate(["A"], [{"A": "1"}], "Other")
        p_bad, _ = provider_for(bad_types_cand, {})
        with self.assertRaisesRegex(TransformationError, "The query Other could not be read:"):
            evaluate_m_query("let Out = try Other otherwise #table(type table [A = number], {{0}}) in Out", "m1", "Q", query_tables={"Other": p_bad})

    def test_mixed_file_and_query_read_is_refused(self) -> None:
        a = make_candidate(["A"], [{"A": 1}], "A")
        pa, calls = provider_for(a, {"A": "whole_number"})
        script = 'let F = Csv.Document(File.Contents("data.csv"), [Delimiter=","]), Out = Table.Combine({A, F}) in Out'
        with self.assertRaisesRegex(TransformationError, "cannot also read a file yet"):
            evaluate_m_query(script, "m1", "Mixed", query_tables={"A": pa})
        self.assertEqual(calls(), 0)

    def test_shared_and_value_metadata_refused_when_reading_query(self) -> None:
        a = make_candidate(["A"], [{"A": 1}], "A")
        pa, _ = provider_for(a, {"A": "whole_number"})
        with self.assertRaisesRegex(TransformationError, "#shared"):
            evaluate_m_query(
                "let N = Table.ColumnNames(#shared), Out = A in Out", "m1", "Q", query_tables={"A": pa},
            )
        with self.assertRaisesRegex(TransformationError, "Value.Metadata"):
            evaluate_m_query(
                "let M = Value.Metadata(A), Out = A in Out", "m1", "Q", query_tables={"A": pa},
            )

    def test_same_name_parameter_keeps_ref1a_refusal(self) -> None:
        a = make_candidate(["A"], [{"A": 1}], "Other")
        pa, _ = provider_for(a, {"A": "whole_number"})
        params = validate_query_parameters([{"name": "Other", "type": "whole_number", "current_value": "5"}])
        with self.assertRaisesRegex(TransformationError, "same name as a query"):
            evaluate_m_query(
                "let Out = #table(type table [A = number], {{Other}}) in Out",
                "m1", "Q", parameters=params, query_tables={"Other": pa},
            )
        with self.assertRaisesRegex(TransformationError, "same name as a query"):
            evaluate_m_query(
                "let Out = #table(type table [A = number], {{Other}}) in Out",
                "m1", "Q", parameters=params, query_names=("Other",), query_tables={"Other": pa},
            )

    def test_error_cells_in_referenced_query_match_run_m_script(self) -> None:
        raw = make_candidate(
            ["Id", "Val", "Misc"],
            [
                {"Id": 1, "Val": PowerQueryCellError("Expression.Error", "boom"), "Misc": PowerQueryCellError("DataFormat.Error", "bad")},
                {"Id": 2, "Val": 10, "Misc": "ok"},
            ],
            "Raw",
        )
        types = {"Id": "whole_number", "Val": "whole_number", "Misc": "any"}
        p_raw, _ = provider_for(raw, types)

        filtered = evaluate_m_query(
            "let Out = Table.SelectRows(Raw, each [Id] = 2) in Out", "m1", "Filtered", query_tables={"Raw": p_raw},
        )
        step_filtered = run_m_script(
            raw, "let Source = Raw, Out = Table.SelectRows(Source, each [Id] = 2) in Out", "Source", types,
        )
        self.assertEqual(filtered.rows, [{"Id": 2, "Val": 10, "Misc": "ok"}])
        self.assertEqual(filtered.rows, step_filtered.rows)

        caught = evaluate_m_query(
            'let Out = Table.AddColumn(Raw, "Safe", each try [Val] + 1 otherwise -1, type number), '
            'Out2 = Table.AddColumn(Out, "SafeMisc", each try [Misc] otherwise "fallback", type text) in Out2',
            "m1", "Caught", query_tables={"Raw": p_raw},
        )
        step_caught = run_m_script(
            raw,
            'let Source = Raw, Out = Table.AddColumn(Source, "Safe", each try [Val] + 1 otherwise -1, type number), '
            'Out2 = Table.AddColumn(Out, "SafeMisc", each try [Misc] otherwise "fallback", type text) in Out2',
            "Source", types,
        )
        self.assertEqual([r["Safe"] for r in caught.rows], [Decimal("-1"), Decimal("11")])
        self.assertEqual([r["SafeMisc"] for r in caught.rows], ["fallback", "ok"])
        self.assertEqual(caught.rows[0]["Safe"], step_caught.rows[0]["Safe"])
        self.assertEqual(caught.rows[0]["SafeMisc"], step_caught.rows[0]["SafeMisc"])

        kept = evaluate_m_query("let Out = Raw in Out", "m1", "Kept", query_tables={"Raw": p_raw})
        step_kept = run_m_script(raw, "let Source = Raw in Source", "Source", types)
        for col, reason in (("Val", "Expression.Error"), ("Misc", "DataFormat.Error")):
            self.assertIsInstance(kept.rows[0][col], PowerQueryCellError)
            self.assertIsInstance(step_kept.rows[0][col], PowerQueryCellError)
            self.assertEqual((kept.rows[0][col].reason, kept.rows[0][col].message), (reason, step_kept.rows[0][col].message))
        self.assertEqual(kept.rows[1]["Val"], 10)
        self.assertEqual(kept.rows[1]["Misc"], "ok")

        for predicate, msg in (("[Val] > 0", "boom"), ('[Misc] = "ok"', "bad")):
            with self.assertRaisesRegex(TransformationError, msg):
                evaluate_m_query(
                    f"let Out = Table.SelectRows(Raw, each {predicate}) in Out", "m1", "Fail", query_tables={"Raw": p_raw},
                )
            with self.assertRaisesRegex(TransformationError, msg):
                run_m_script(raw, f"let Source = Raw, Out = Table.SelectRows(Source, each {predicate}) in Out", "Source", types)

    def test_duration_columns_in_referenced_query_are_refused(self) -> None:
        marked = ImportCandidate(
            kind="m_query",
            headers=["Id", "D"],
            rows=[{"Id": 1, "D": DurationDays("1.5")}, {"Id": 2, "D": DurationDays("2.0")}],
            options={"name": "B"},
            notices=[],
            source_id="src-B",
            column_types={"Id": "whole_number", "D": "decimal_number"},
            duration_headers=("D",),
        )
        p_marked, marked_calls = provider_for(marked, {"Id": "whole_number", "D": "decimal_number"})
        for script in (
            'let Out = Table.AddColumn(B, "x", each [D] > 1) in Out',
            'let Out = try Table.AddColumn(B, "x", each [D] > 1) otherwise #table(type table [x = logical], {{false}}) in Out',
        ):
            with self.assertRaisesRegex(
                TransformationError, r"A query that reads a duration column of the query B is not supported yet\. Column: D\.",
            ):
                evaluate_m_query(script, "m1", "A", query_tables={"B": p_marked})

        unmarked_cells = make_candidate(["D"], [{"D": DurationDays("1.5")}], "B")
        p_cells, _ = provider_for(unmarked_cells, {"D": "decimal_number"})
        with self.assertRaisesRegex(
            TransformationError, r"A query that reads a duration column of the query B is not supported yet\. Column: D\.",
        ):
            evaluate_m_query("let Out = B in Out", "m1", "A", query_tables={"B": p_cells})

        empty_marked = ImportCandidate(
            kind="m_query",
            headers=["Id", "D"],
            rows=[],
            options={"name": "B"},
            notices=[],
            source_id="src-B-empty",
            column_types={"Id": "whole_number", "D": "decimal_number"},
            duration_headers=("D",),
        )
        p_empty, _ = provider_for(empty_marked, {"Id": "whole_number", "D": "decimal_number"})
        with self.assertRaisesRegex(
            TransformationError, r"A query that reads a duration column of the query B is not supported yet\. Column: D\.",
        ):
            evaluate_m_query("let Out = B in Out", "m1", "A", query_tables={"B": p_empty})

        calls_before = marked_calls()
        shadowed = evaluate_m_query(
            "let B = #table(type table [X = number], {{1}}) in B", "m1", "A", query_tables={"B": p_marked},
        )
        self.assertEqual(shadowed.rows, [{"X": Decimal("1")}])
        self.assertEqual(marked_calls(), calls_before)

    def test_query_cannot_read_itself(self) -> None:
        me = make_candidate(["X"], [{"X": 1}], "Me")
        other = make_candidate(["X"], [{"X": 2}], "Other")
        p_me, me_calls = provider_for(me, {"X": "whole_number"})
        p_other, _ = provider_for(other, {"X": "whole_number"})

        with self.assertRaisesRegex(TransformationError, r"^The query Me cannot read itself\.$"):
            evaluate_m_query("let A = Me in A", "m1", "Me", query_tables={"Me": p_me, "Other": p_other})
        self.assertEqual(me_calls(), 0)

        reads_other = evaluate_m_query("let A = Other in A", "m1", "Me", query_tables={"Me": p_me, "Other": p_other})
        self.assertEqual(reads_other.rows, [{"X": 2}])
        self.assertEqual(me_calls(), 0)

        shadowed = evaluate_m_query(
            "let Me = #table(type table [X = number], {{7}}) in Me", "m1", "Me", query_tables={"Me": p_me},
        )
        self.assertEqual(shadowed.rows, [{"X": Decimal("7")}])
        self.assertEqual(me_calls(), 0)

        with self.assertRaisesRegex(TransformationError, "The M script refers to Me"):
            evaluate_m_query("let A = Me in A", "m1", "Me", query_tables={})

    def test_query_tables_none_and_empty_match_todays_behaviour_and_refusal(self) -> None:
        good_script = "let S = #table(type table [A = number], {{1}}) in S"
        base = evaluate_m_query(good_script, "m1", "Q")
        self.assertEqual(evaluate_m_query(good_script, "m1", "Q", query_tables=None), base)
        self.assertEqual(evaluate_m_query(good_script, "m1", "Q", query_tables={}), base)

        unknown_script = "let S = MissingQuery in S"
        with self.assertRaises(TransformationError) as exc_none:
            evaluate_m_query(unknown_script, "m1", "Q")
        with self.assertRaises(TransformationError) as exc_explicit_none:
            evaluate_m_query(unknown_script, "m1", "Q", query_tables=None)
        with self.assertRaises(TransformationError) as exc_empty:
            evaluate_m_query(unknown_script, "m1", "Q", query_tables={})
        self.assertEqual(str(exc_explicit_none.exception), str(exc_none.exception))
        self.assertEqual(str(exc_empty.exception), str(exc_none.exception))


if __name__ == "__main__":
    unittest.main()
