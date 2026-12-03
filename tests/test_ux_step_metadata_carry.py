"""B2c: a step name or description never moves to a step with different content (no drift on edit)."""

from __future__ import annotations

import os
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from analytics_studio.power_query_m import (
    canonical_step_content,
    canonical_step_op,
    carry_metadata_after_edit,
    parse_m_query_script,
)
from analytics_studio.power_query_step_names import carry_step_metadata

HEAD = 'let\n    Source = #"Sheet_1",\n'


def step_line(binding: str, body: str) -> str:
    return f'    #"{binding}" = {body},\n'


def remove(column: str, source: str) -> str:
    return f'Table.RemoveColumns({source}, {{"{column}"}})'


def script(*lines: str, last: str) -> str:
    return HEAD + "".join(lines) + f'in\n    #"{last}"'


def bindings_of(text: str) -> list[str]:
    """Step binding names of a generated let script (the Source binding excluded)."""
    body = text.strip()[3:].split("\nin")[0]
    names = re.findall(r'^\s*(#"[^"]+"|\w+)\s*=', body, re.M)
    return [name[2:-1] if name.startswith('#"') else name for name in names][1:]


def parsed(text: str):
    return parse_m_query_script(text, "Sheet_1")[1]


def carry(old_text: str, old_meta: list[dict], new_text: str) -> list[dict]:
    """The Advanced Editor entry point (controller and Power Query editor both call this)."""
    return carry_metadata_after_edit(
        parsed(old_text), old_meta, bindings_of(old_text), parsed(new_text), bindings_of(new_text))


def carry_direct(old_text: str, old_meta: list[dict], new_text: str) -> list[dict]:
    """The step-identity function itself, fed the same canonical contents the entry point uses."""
    old_steps, new_steps = parsed(old_text), parsed(new_text)
    return carry_step_metadata(
        bindings_of(old_text), [canonical_step_op(s) for s in old_steps], old_meta,
        bindings_of(new_text), [canonical_step_op(s) for s in new_steps],
        old_contents=[canonical_step_content(s) for s in old_steps],
        new_contents=[canonical_step_content(s) for s in new_steps],
    )


def filter_body(region: str, source: str = "Source") -> str:
    return f'Table.SelectRows({source}, each [Region] = "{region}")'


class NoDescriptionDriftTests(unittest.TestCase):
    def assert_no_wrong_landing(self, old_text, old_meta, new_text, new_meta) -> None:
        """A description only lands on a step with the same content, or on the same binding name."""
        old_steps, new_steps = parsed(old_text), parsed(new_text)
        old_names, new_names = bindings_of(old_text), bindings_of(new_text)
        for j, item in enumerate(new_meta):
            text = item.get("description")
            if not text:
                continue
            sources = [i for i, meta in enumerate(old_meta) if meta.get("description") == text]
            self.assertTrue(sources, f"unknown description {text!r} on step {j}")
            i = sources[0]
            same_content = canonical_step_content(old_steps[i]) == canonical_step_content(new_steps[j])
            same_name = old_names[i].casefold() == new_names[j].casefold()
            self.assertTrue(same_content or same_name, (text, j))

    # (a) replace a binding with a new one in the same place: same op, different content
    def test_a_new_binding_over_changed_content_gets_no_description(self) -> None:
        old = script(step_line("Filtered Rows", filter_body("East")), last="Filtered Rows")
        new = script(step_line("Filtered Rows2", filter_body("West")), last="Filtered Rows2")
        meta = [{"description": "why East"}]
        self.assertEqual(carry(old, meta, new), [{}])
        self.assertEqual(carry_direct(old, meta, new), [{}])

    # (a) plain rename of a binding keeps the metadata and takes the new name
    def test_a_plain_rename_keeps_the_metadata(self) -> None:
        old = script(step_line("Removed Columns", remove("Column2", "Source")), last="Removed Columns")
        new = script(step_line("Dropped Two", remove("Column2", "Source")), last="Dropped Two")
        meta = [{"description": "why Column2"}]
        self.assertEqual(carry(old, meta, new), [{"description": "why Column2", "name": "Dropped Two"}])
        self.assertEqual(carry_direct(old, meta, new), [{"description": "why Column2", "name": "Dropped Two"}])

    # (a) same name, edited value keeps the metadata
    def test_an_edited_value_with_the_same_name_keeps_the_metadata(self) -> None:
        old = script(step_line("Filtered Rows", filter_body("East")), last="Filtered Rows")
        new = script(step_line("Filtered Rows", filter_body("West")), last="Filtered Rows")
        meta = [{"description": "why East"}]
        self.assertEqual(carry(old, meta, new), [{"description": "why East"}])
        self.assertEqual(carry_direct(old, meta, new), [{"description": "why East"}])

    # (b) delete a step and renumber by hand: Filtered Rows1 becomes Filtered Rows
    def test_b_renumbering_after_a_delete_does_not_shift_the_description(self) -> None:
        old = script(
            step_line("Filtered Rows", filter_body("East")),
            step_line("Filtered Rows1", filter_body("West", '#"Filtered Rows"')),
            last="Filtered Rows1")
        new = script(step_line("Filtered Rows", filter_body("West")), last="Filtered Rows")
        meta = [{"description": "why East"}, {"description": "why West"}]
        self.assertEqual(carry(old, meta, new), [{}])
        self.assertEqual(carry_direct(old, meta, new), [{}])

    # (b) insert a step and renumber by hand: the new step takes an old name, the old step is renumbered
    def test_b_insert_and_renumber_never_moves_a_description_onto_other_content(self) -> None:
        old = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column3", "#\"Removed Columns\"")),
            last="Removed Columns1")
        new = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column4", "#\"Removed Columns\"")),
            step_line("Removed Columns2", remove("Column3", "#\"Removed Columns1\"")),
            last="Removed Columns2")
        meta = [{"description": "why Column2"}, {"description": "why Column3"}]
        result = carry(old, meta, new)
        self.assertEqual(result, [{"description": "why Column2"}, {}, {}])
        self.assert_no_wrong_landing(old, meta, new, result)

    # delete a middle step, others keep their names: each description stays on its own step
    def test_delete_keeps_the_other_descriptions_on_their_own_steps(self) -> None:
        old = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column3", "#\"Removed Columns\"")),
            step_line("Removed Columns2", remove("Column4", "#\"Removed Columns1\"")),
            last="Removed Columns2")
        new = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns2", remove("Column4", "#\"Removed Columns\"")),
            last="Removed Columns2")
        meta = [{"description": "why Column2"}, {"description": "why Column3"}, {"description": "why Column4"}]
        self.assertEqual(carry(old, meta, new), [{"description": "why Column2"}, {"description": "why Column4"}])

    # delete one step and renumber the rest: the survivor with the same content keeps its description only
    def test_delete_and_renumber_never_moves_a_description_onto_other_content(self) -> None:
        old = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column3", "#\"Removed Columns\"")),
            step_line("Removed Columns2", remove("Column4", "#\"Removed Columns1\"")),
            last="Removed Columns2")
        new = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column4", "#\"Removed Columns\"")),
            last="Removed Columns1")
        meta = [{"description": "why Column2"}, {"description": "why Column3"}, {"description": "why Column4"}]
        result = carry(old, meta, new)
        self.assertEqual(result[0], {"description": "why Column2"})
        self.assertEqual(result[1], {})
        self.assert_no_wrong_landing(old, meta, new, result)

    # duplicate a step: the step with the same name and content is ambiguous, so it drops its description
    def test_duplicate_step_never_gives_the_description_to_the_copy(self) -> None:
        old = script(step_line("Removed Columns", remove("Column2", "Source")), last="Removed Columns")
        new = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column2", "#\"Removed Columns\"")),
            last="Removed Columns1")
        meta = [{"description": "why Column2"}]
        result = carry(old, meta, new)
        self.assertEqual(result, [{}, {}])
        self.assert_no_wrong_landing(old, meta, new, result)

    # reorder: a description only lands on the step with the same content
    def test_reorder_never_lands_a_description_on_other_content(self) -> None:
        old = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column3", "#\"Removed Columns\"")),
            last="Removed Columns1")
        new = script(
            step_line("Removed Columns1", remove("Column3", "Source")),
            step_line("Removed Columns", remove("Column2", "#\"Removed Columns1\"")),
            last="Removed Columns")
        meta = [{"description": "why Column2"}, {"description": "why Column3"}]
        result = carry(old, meta, new)
        self.assert_no_wrong_landing(old, meta, new, result)
        self.assertIn(result[0], ({}, {"description": "why Column3"}))
        self.assertIn(result[1], ({}, {"description": "why Column2"}))

    # the sort spellings are one operation: the same name with an equivalent sort keeps the description
    def test_equivalent_sort_spelling_with_the_same_name_keeps_the_description(self) -> None:
        old_steps = [{"op": "sort_rows", "column": "Column2", "direction": "asc"}]
        new_text = script(step_line("Sorted Rows", 'Table.Sort(Source, {{"Column2", Order.Ascending}})'),
                          last="Sorted Rows")
        self.assertEqual(
            carry_metadata_after_edit(old_steps, [{"description": "why"}], ["Sorted Rows"],
                                      parsed(new_text), bindings_of(new_text)),
            [{"description": "why"}],
        )

if __name__ == "__main__":
    unittest.main()
