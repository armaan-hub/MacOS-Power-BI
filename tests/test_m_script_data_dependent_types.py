"""A script step must not store values under types the data run did not give (S0).

The app types a script's output columns twice: once from the data run (the rows the script returns) and once from a
zero-row run (``output_types``). When a script's column types or names depend on the rows, the two runs disagree and
the stored cells would be converted to a type the data run did not give. Such a step is refused; no value is stored.
Every script runs through the app path: ``parse_m_query_script`` then ``apply_transformations`` with ``initial_types``.
"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import parse_m_query_script
from analytics_studio.transformations import (
    TransformationError,
    apply_transformations,
    column_types_after_steps,
)

HEADERS = ["Name", "Qty"]
INITIAL_TYPES = {"Name": "text", "Qty": "whole_number"}
ROWS = [["alpha", "1"], ["beta", "2"]]


def two_row_candidate() -> ImportCandidate:
    return ImportCandidate("inline", list(HEADERS), [dict(zip(HEADERS, row)) for row in ROWS], {}, [])


def run_script(script: str):
    """The app path: parse the local query, then replay its steps over the two-row source."""
    _names, steps = parse_m_query_script(script, "Sales", initial_column_types=INITIAL_TYPES)
    return apply_transformations(two_row_candidate(), steps, initial_types=INITIAL_TYPES)


# UX7.3: Table.ReverseRows alone is now the Reverse Rows step, so these scripts wrap it in Table.Buffer to stay one m_script step
# (expectation change, same values).
TEXT_IN_DATA_RUN = (
    'let Source = #"Sales", R = Table.Buffer(Table.ReverseRows(Source)), '
    'T = Table.AddColumn(R, "n", each "07", if Table.RowCount(R) > 0 then type text else Int64.Type) in T'
)
WHOLE_IN_DATA_RUN = (
    'let Source = #"Sales", R = Table.Buffer(Table.ReverseRows(Source)), '
    'T = Table.AddColumn(R, "n", each 7, if Table.RowCount(R) > 0 then Int64.Type else type text) in T'
)
NAME_DEPENDS_ON_ROWS = (
    'let Source = #"Sales", '
    'T = Table.TransformColumnNames(Source, each if Table.RowCount(Source) > 0 then "X" else "Y") in T'
)
REVERSE_ONLY = 'let Source = #"Sales", R = Table.Buffer(Table.ReverseRows(Source)) in R'
TYPED_COLUMN = 'let Source = #"Sales", T = Table.AddColumn(Source, "Label", each [Name] & "!", type text) in T'


class DataDependentTypesRefusedTests(unittest.TestCase):
    """A script whose output type or column name depends on the rows is refused, never stored."""

    def test_text_in_data_run_and_whole_in_zero_row_run_is_refused(self) -> None:
        with self.assertRaises(TransformationError) as ctx:
            run_script(TEXT_IN_DATA_RUN)
        self.assertIn("depend on the data", str(ctx.exception))

    def test_whole_in_data_run_and_text_in_zero_row_run_is_refused(self) -> None:
        with self.assertRaises(TransformationError) as ctx:
            run_script(WHOLE_IN_DATA_RUN)
        self.assertIn("depend on the data", str(ctx.exception))

    def test_column_name_that_depends_on_rows_is_refused(self) -> None:
        with self.assertRaises(TransformationError) as ctx:
            run_script(NAME_DEPENDS_ON_ROWS)
        self.assertIn("depend on the data", str(ctx.exception))


class NormalScriptStepsUnchangedTests(unittest.TestCase):
    """Scripts whose output does not depend on the rows keep their rows and types."""

    def test_reverse_rows_alone_gives_the_reversed_rows(self) -> None:
        result = run_script(REVERSE_ONLY)
        self.assertEqual(result.headers, HEADERS)
        self.assertEqual(
            [[row[header] for header in HEADERS] for row in result.rows],
            [["beta", 2], ["alpha", 1]],
        )
        steps = parse_m_query_script(REVERSE_ONLY, "Sales", initial_column_types=INITIAL_TYPES)[1]
        types = column_types_after_steps(HEADERS, steps, initial_types=INITIAL_TYPES, output_headers=result.headers)
        self.assertEqual(types, INITIAL_TYPES)

    def test_added_typed_column_keeps_rows_and_types(self) -> None:
        result = run_script(TYPED_COLUMN)
        self.assertEqual(result.headers, HEADERS + ["Label"])
        self.assertEqual(
            [[row[header] for header in result.headers] for row in result.rows],
            # the values as HEAD (before this change) stores them: the Qty cells keep the candidate's text
            [["alpha", "1", "alpha!"], ["beta", "2", "beta!"]],
        )
        steps = parse_m_query_script(TYPED_COLUMN, "Sales", initial_column_types=INITIAL_TYPES)[1]
        types = column_types_after_steps(HEADERS, steps, initial_types=INITIAL_TYPES, output_headers=result.headers)
        self.assertEqual(types, {"Name": "text", "Qty": "whole_number", "Label": "text"})



CONTAINS_COLUMN1_SCRIPT = (
    'let Source = #"Sales", C = List.Contains(Table.ColumnNames(Source), "Column1"), '
    'R = Table.AddColumn(Source, "k", each "07", if C then type text else Int64.Type) in R'
)
LABEL_SCRIPT = 'let Source = #"Sales", T = Table.AddColumn(Source, "Label", each [Name] & "!", type text) in T'
SCRIPT_STEP = {"op": "m_script", "script": CONTAINS_COLUMN1_SCRIPT, "source_binding": "Source"}
NAME_CHANGING_PREFIXES = [[{"op": "demote_headers"}], [{"op": "transpose_table"}], [{"op": "promote_headers"}]]


def run_steps(steps):
    return apply_transformations(two_row_candidate(), steps, initial_types=INITIAL_TYPES)


class ScriptAfterUnknownNamesRefusedTests(unittest.TestCase):
    """A script step after a step that changes the column names is refused: the names are not known in advance."""

    def test_each_name_changing_prefix_refuses_the_script_step(self) -> None:
        for prefix in NAME_CHANGING_PREFIXES:
            with self.subTest(prefix=prefix[0]["op"]):
                with self.assertRaises(TransformationError) as ctx:
                    run_steps(prefix + [SCRIPT_STEP])
                self.assertIn("column names are not known in advance", str(ctx.exception))


class ScriptAfterKnownNamesUnchangedTests(unittest.TestCase):
    """A script step after a step that keeps the column names known, and a single script step, are unchanged."""

    def test_script_after_a_rename_runs_with_the_renamed_columns(self) -> None:
        result = run_steps([
            {"op": "rename_column", "column": "Qty", "new_name": "Count"},
            {"op": "m_script", "script": LABEL_SCRIPT, "source_binding": "Source"},
        ])
        self.assertEqual(result.headers, ["Name", "Count", "Label"])
        self.assertEqual(
            [[row[header] for header in result.headers] for row in result.rows],
            [["alpha", 1, "alpha!"], ["beta", 2, "beta!"]],
        )

    def test_single_script_step_is_unchanged(self) -> None:
        result = run_steps([{"op": "m_script", "script": LABEL_SCRIPT, "source_binding": "Source"}])
        self.assertEqual(result.headers, ["Name", "Qty", "Label"])
        self.assertEqual(
            [[row[header] for header in result.headers] for row in result.rows],
            [["alpha", 1, "alpha!"], ["beta", 2, "beta!"]],
        )


if __name__ == "__main__":
    unittest.main()
