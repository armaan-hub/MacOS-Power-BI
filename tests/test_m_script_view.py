"""Step preview of a whole M script (Applied Steps for scripts, backend only; analytics_studio/m_script_view.py).

A preview shows the value of one binding of the script. It is checked against the script's own step run (the rows
``run_m_script`` stores) and against the refusals the step itself makes. The preview is never stored.
"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_script_step import run_m_script
from analytics_studio.m_script_view import (
    PREVIEW_LIMIT,
    ScriptPreview,
    binding_expression,
    preview_step,
    step_names,
)
from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.transformations import TransformationError

HEADERS = ["Region", "Product", "Units", "Price", "Day"]
INITIAL_TYPES = {
    "Region": "text", "Product": "text", "Units": "whole_number", "Price": "decimal_number", "Day": "date",
}
RAW_ROWS = [
    ["North", "Pen", "2", "1.5", "2024-01-15"],
    ["South", "Pen", "5", "1.5", "2024-01-20"],
    ["North", "Ink", "1", "12", "2024-02-03"],
    ["East", "Pad", "10", "0.75", "2024-02-29"],
    ["South", "Ink", "3", "12", "2024-03-01"],
]


def _candidate(raw_rows: list[list[str]] = RAW_ROWS) -> ImportCandidate:
    return ImportCandidate("inline", list(HEADERS), [dict(zip(HEADERS, row)) for row in raw_rows], {}, [])


def _preview(script: str, name: str, raw_rows: list[list[str]] = RAW_ROWS) -> ScriptPreview:
    return preview_step(_candidate(raw_rows), script, "Source", INITIAL_TYPES, name)


class StepNamesTests(unittest.TestCase):
    def test_names_are_unquoted_and_in_written_order(self):
        script = (
            'let Source = Source, #"Changed Type" = Table.TransformColumnTypes(Source, {{"Units", Int64.Type}}), '
            '#"Next Step" = Table.FirstN(#"Changed Type", 2) in #"Next Step"'
        )
        self.assertEqual(step_names(script, "Source"), ["Source", "Changed Type", "Next Step"])

    def test_first_binding_must_be_the_source(self):
        with self.assertRaises(TransformationError):
            step_names("let Other = Source, A = Other in A", "Source")

    def test_script_that_does_not_parse_is_refused(self):
        with self.assertRaises(TransformationError):
            step_names("let Source = Source, A = ( in A", "Source")


class PreviewShapeTests(unittest.TestCase):
    def test_source_preview_is_the_input_table(self):
        preview = _preview("let Source = Source in Source", "Source")
        self.assertEqual(preview.shape, "table")
        self.assertEqual(preview.headers, HEADERS)
        self.assertEqual(len(preview.rows), 5)
        self.assertEqual(preview.rows[0]["Region"], "North")
        self.assertEqual(preview.rows[0]["Units"], 2)

    def test_middle_table_step_shows_its_own_rows(self):
        script = "let Source = Source, Big = Table.SelectRows(Source, each [Units] > 2), Last = Big in Last"
        preview = _preview(script, "Big")
        self.assertEqual(preview.shape, "table")
        self.assertEqual([row["Units"] for row in preview.rows], [5, 10, 3])

    def test_binding_can_use_a_later_binding(self):
        script = "let Source = Source, First = Table.FirstN(Later, 2), Later = Table.SelectRows(Source, each [Units] > 1) in First"
        self.assertEqual(step_names(script, "Source"), ["Source", "First", "Later"])
        preview = _preview(script, "First")
        self.assertEqual([row["Units"] for row in preview.rows], [2, 5])
        self.assertEqual(preview.shape, "table")

    def test_list_step_has_one_column_named_list(self):
        preview = _preview("let Source = Source, Regions = Table.Column(Source, \"Region\") in Regions", "Regions")
        self.assertEqual(preview.shape, "list")
        self.assertEqual(preview.headers, ["List"])
        self.assertEqual([row["List"] for row in preview.rows], ["North", "South", "North", "East", "South"])

    def test_record_step_has_name_and_value_columns(self):
        script = 'let Source = Source, Info = [Count = Table.RowCount(Source), Label = "x"] in Info'
        preview = _preview(script, "Info")
        self.assertEqual(preview.shape, "record")
        self.assertEqual(preview.headers, ["Name", "Value"])
        self.assertEqual([(row["Name"], row["Value"]) for row in preview.rows], [("Count", 5), ("Label", "x")])

    def test_scalar_step_has_one_value_row(self):
        preview = _preview("let Source = Source, Count = Table.RowCount(Source) in Count", "Count")
        self.assertEqual(preview.shape, "value")
        self.assertEqual(preview.headers, ["Value"])
        self.assertEqual(preview.rows, [{"Value": 5}])

    def test_nested_table_cell_shows_table_text(self):
        script = 'let Source = Source, Grouped = Table.Group(Source, {"Region"}, {{"Rows", each _, type table}}) in Grouped'
        preview = _preview(script, "Grouped")
        self.assertEqual(preview.headers, ["Region", "Rows"])
        self.assertEqual([row["Rows"] for row in preview.rows], ["[Table]"] * 3)
        self.assertEqual([row["Region"] for row in preview.rows], ["North", "South", "East"])


class PreviewErrorTests(unittest.TestCase):
    def test_cell_error_is_an_error_cell(self):
        script = (
            'let Source = Source, Marked = Table.AddColumn(Source, "Mark", '
            'each if [Units] = 5 then error "boom" else [Units]) in Marked'
        )
        preview = _preview(script, "Marked")
        cell = preview.rows[1]["Mark"]
        self.assertIsInstance(cell, PowerQueryCellError)
        self.assertEqual(cell.message, "boom")
        self.assertEqual(preview.rows[0]["Mark"], 2)

    def test_earlier_step_still_previews_when_a_later_step_errors(self):
        script = (
            'let Source = Source, Good = Table.SelectRows(Source, each [Units] > 1), Bad = error "boom" in Good'
        )
        preview = _preview(script, "Good")
        self.assertEqual(len(preview.rows), 4)

    def test_whole_value_error_is_refused_with_the_engine_message(self):
        script = 'let Source = Source, Bad = error "boom" in Bad'
        with self.assertRaises(TransformationError) as ctx:
            _preview(script, "Bad")
        self.assertIn("boom", str(ctx.exception))

    def test_engine_gap_hidden_by_try_in_a_lazy_cell_is_refused(self):
        # Identity.From is a refused library function (m_engine/refused_fns.py); try ... otherwise hides its error
        script = (
            'let Source = Source, Marked = Table.AddColumn(Source, "Mark", '
            "each try Identity.From(1) otherwise 0) in Marked"
        )
        with self.assertRaises(TransformationError) as ctx:
            _preview(script, "Marked")
        self.assertIn("not supported by this engine yet", str(ctx.exception))

    def test_engine_gap_hidden_by_try_in_a_list_item_is_refused(self):
        script = "let Source = Source, Items = {try Identity.From(1) otherwise 0} in Items"
        with self.assertRaises(TransformationError) as ctx:
            _preview(script, "Items")
        self.assertIn("not supported by this engine yet", str(ctx.exception))

    def test_unbound_name_is_refused(self):
        with self.assertRaises(TransformationError):
            _preview("let Source = Source, Bad = Foo in Bad", "Bad")

    def test_unknown_step_name_is_refused(self):
        with self.assertRaises(TransformationError):
            _preview("let Source = Source, A = Source in A", "Missing")


class PreviewLimitAndAgreementTests(unittest.TestCase):
    def test_at_most_the_first_rows_are_returned(self):
        many = RAW_ROWS * ((PREVIEW_LIMIT // len(RAW_ROWS)) + 2)
        preview = _preview("let Source = Source in Source", "Source", raw_rows=many)
        self.assertEqual(len(preview.rows), PREVIEW_LIMIT)

    def test_final_step_preview_equals_run_m_script_rows(self):
        script = (
            "let Source = Source, Filtered = Table.SelectRows(Source, each [Units] > 1), "
            "Sorted = Table.Sort(Filtered, {{\"Units\", Order.Descending}}) in Sorted"
        )
        stored = run_m_script(_candidate(), script, "Source", INITIAL_TYPES)
        preview = _preview(script, "Sorted")
        self.assertEqual(preview.headers, stored.headers)
        self.assertEqual(preview.rows, stored.rows)


class ReachableBindingTests(unittest.TestCase):
    """A step is checked and run only with the bindings it reaches; a bad name elsewhere does not refuse it."""

    def test_later_binding_with_unknown_name_does_not_refuse_earlier_steps(self):
        script = (
            'let Source = Source, Good = Table.SelectRows(Source, each [Units] > 1), '
            'Bad = Table.AddColumn(Source, "X", each NoSuchName) in Good'
        )
        self.assertEqual(len(_preview(script, "Source").rows), 5)
        self.assertEqual(len(_preview(script, "Good").rows), 4)

    def test_the_bad_step_and_any_step_reaching_it_are_refused(self):
        script = (
            'let Source = Source, Good = Table.SelectRows(Source, each [Units] > 1), '
            'Bad = Table.AddColumn(Source, "X", each NoSuchName), Last = Table.FirstN(Bad, 2) in Last'
        )
        for name in ("Bad", "Last"):
            with self.subTest(name=name), self.assertRaises(TransformationError) as ctx:
                _preview(script, name)
            self.assertIn("NoSuchName", str(ctx.exception))
        self.assertEqual(len(_preview(script, "Good").rows), 4)

    def test_misspelled_library_function_in_unreached_binding_does_not_refuse_others(self):
        script = 'let Source = Source, Good = Table.FirstN(Source, 2), Typo = Table.SelcetRows(Source, each true) in Good'
        self.assertEqual(len(_preview(script, "Good").rows), 2)
        with self.assertRaises(TransformationError):
            _preview(script, "Typo")

    def test_another_query_name_is_refused_only_where_reached(self):
        script = 'let Source = Source, Good = Table.FirstN(Source, 2), Other = Sales in Good'
        self.assertEqual(len(_preview(script, "Good").rows), 2)
        with self.assertRaises(TransformationError) as ctx:
            _preview(script, "Other")
        self.assertIn("Sales", str(ctx.exception))

    def test_bad_name_hidden_by_try_in_a_reachable_binding_is_refused(self):
        script = (
            'let Source = Source, Marked = Table.AddColumn(Source, "X", each try NoSuchName otherwise 0), '
            "Last = Table.FirstN(Marked, 1) in Last"
        )
        with self.assertRaises(TransformationError):
            _preview(script, "Last")
        with self.assertRaises(TransformationError):
            _preview(script, "Marked")
        self.assertEqual(len(_preview(script, "Source").rows), 5)

    def test_step_names_does_not_refuse_an_unbound_name(self):
        script = 'let Source = Source, Other = Sales, Good = Table.FirstN(Source, 2) in Good'
        self.assertEqual(step_names(script, "Source"), ["Source", "Other", "Good"])

    def test_syntax_error_refuses_everything(self):
        script = "let Source = Source, Good = ( in Good"
        with self.assertRaises(TransformationError):
            step_names(script, "Source")
        with self.assertRaises(TransformationError):
            _preview(script, "Source")
        with self.assertRaises(TransformationError):
            binding_expression(script, "Source", "Source")


class BindingExpressionTests(unittest.TestCase):
    SCRIPT = (
        "let\n"
        "    Source = Source,  // the input rows\n"
        '    #"Changed Type" = Table.SelectRows(\n'
        "        Source,\n"
        "        each [Units] > 1 // keep big ones\n"
        "    ),\n"
        '    Last = Table.FirstN(#"Changed Type", 2)\n'
        "in\n"
        "    Last"
    )

    @staticmethod
    def _lines(text: str) -> str:
        return "\n".join(line.rstrip() for line in text.split("\n"))

    def test_plain_binding_expression(self):
        self.assertEqual(binding_expression(self.SCRIPT, "Source", "Source"), "Source")
        self.assertEqual(binding_expression(self.SCRIPT, "Source", "Last"), 'Table.FirstN(#"Changed Type", 2)')

    def test_quoted_multi_line_expression_without_comments(self):
        text = binding_expression(self.SCRIPT, "Source", "Changed Type")
        self.assertNotIn("//", text)
        self.assertEqual(self._lines(text), "Table.SelectRows(\n        Source,\n        each [Units] > 1\n    )")

    def test_unknown_name_is_refused(self):
        with self.assertRaises(TransformationError):
            binding_expression(self.SCRIPT, "Source", "Missing")


if __name__ == "__main__":
    unittest.main()
