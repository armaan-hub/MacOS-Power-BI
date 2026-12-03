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

class ReviewFixTests(unittest.TestCase):
    """Reviewer cases: duplicate steps keep their names; hand renumbering never lands a description on other content."""

    def test_duplicate_steps_keep_names_after_a_trailing_newline(self) -> None:
        old = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column2", "#\"Removed Columns\"")),
            last="Removed Columns1")
        meta = [{"name": "Trim A", "description": "a"}, {"name": "Trim B", "description": "b"}]
        self.assertEqual(carry(old, meta, old + "\n"), meta)

    def test_duplicate_steps_keep_names_after_adding_a_step_elsewhere(self) -> None:
        old = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column2", "#\"Removed Columns\"")),
            last="Removed Columns1")
        new = script(
            step_line("Extra", remove("Column4", "Source")),
            step_line("Removed Columns", remove("Column2", "#\"Extra\"")),
            step_line("Removed Columns1", remove("Column2", "#\"Removed Columns\"")),
            last="Removed Columns1")
        meta = [{"name": "Trim A", "description": "a"}, {"name": "Trim B", "description": "b"}]
        self.assertEqual(carry(old, meta, new), [{}, meta[0], meta[1]])

    def test_delete_a_renumber_add_at_end_never_moves_a_description_to_the_new_step(self) -> None:
        old = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column3", "#\"Removed Columns\"")),
            last="Removed Columns1")
        new = script(
            step_line("Removed Columns", remove("Column3", "Source")),
            step_line("Removed Columns1", remove("Column4", "#\"Removed Columns\"")),
            last="Removed Columns1")
        meta = [{"description": "a"}, {"description": "b"}]
        result = carry(old, meta, new)
        self.assertEqual(result, [{}, {}])
        self.assert_no_wrong_landing(old, meta, new, result)

    def test_insert_on_top_renumber_delete_last_never_moves_a_description_to_another_step(self) -> None:
        old = script(
            step_line("Removed Columns", remove("Column2", "Source")),
            step_line("Removed Columns1", remove("Column3", "#\"Removed Columns\"")),
            last="Removed Columns1")
        new = script(
            step_line("Removed Columns", remove("Column4", "Source")),
            step_line("Removed Columns1", remove("Column2", "#\"Removed Columns\"")),
            last="Removed Columns1")
        meta = [{"description": "a"}, {"description": "b"}]
        result = carry(old, meta, new)
        self.assertEqual(result, [{}, {}])
        self.assert_no_wrong_landing(old, meta, new, result)

    def assert_no_wrong_landing(self, old_text, old_meta, new_text, new_meta) -> None:
        old_steps, new_steps = parsed(old_text), parsed(new_text)
        old_names, new_names = bindings_of(old_text), bindings_of(new_text)
        for j, item in enumerate(new_meta):
            text = item.get("description")
            if text:
                i = [k for k, meta in enumerate(old_meta) if meta.get("description") == text][0]
                self.assertTrue(
                    canonical_step_content(old_steps[i]) == canonical_step_content(new_steps[j])
                    or (old_names[i].casefold() == new_names[j].casefold()), (text, j))


EXHAUSTIVE_POOL = ["Removed Columns", "Removed Columns1", "Removed Columns2", "Removed Columns3"]
EXHAUSTIVE_COLUMNS = ["C2", "C3", "C4"]


def _content(column: str) -> dict:
    return {"op": "remove_column", "column": column}


def _single_edits(names: list[str], columns: list[str]):
    """Every one-change edit of a state: delete, insert, rename one step, change one value, renumber all."""
    count = len(names)
    for index in range(count):
        yield names[:index] + names[index + 1:], columns[:index] + columns[index + 1:]
    for index in range(count + 1):
        for column in EXHAUSTIVE_COLUMNS:
            for name in EXHAUSTIVE_POOL:
                yield names[:index] + [name] + names[index:], columns[:index] + [column] + columns[index:]
    for index in range(count):
        for name in EXHAUSTIVE_POOL:
            yield names[:index] + [name] + names[index + 1:], list(columns)
    for index in range(count):
        for column in EXHAUSTIVE_COLUMNS:
            yield list(names), columns[:index] + [column] + columns[index + 1:]
    yield EXHAUSTIVE_POOL[:count], list(columns)


def exhaustive_cases():
    """Every old state of 1-3 steps, and every result of up to two edits, with unique names."""
    import itertools

    for count in (1, 2, 3):
        for columns in itertools.product(["C2", "C3"], repeat=count):
            old_names, old_columns = EXHAUSTIVE_POOL[:count], list(columns)
            for names, cols in _single_edits(old_names, old_columns):
                for names2, cols2 in [(names, cols)] + list(_single_edits(names, cols)):
                    if len(set(names2)) == len(names2) and names2:
                        yield old_names, old_columns, names2, cols2


class ExhaustiveNoDriftTests(unittest.TestCase):
    def test_no_description_lands_on_different_content_over_all_hand_edits(self) -> None:
        checked = 0
        for old_names, old_columns, new_names, new_columns in exhaustive_cases():
            old_meta = [{"description": f"d{i}"} for i in range(len(old_names))]
            old_contents = [_content(c) for c in old_columns]
            new_contents = [_content(c) for c in new_columns]
            result = carry_step_metadata(
                old_names, ["remove_column"] * len(old_names), old_meta,
                new_names, ["remove_column"] * len(new_names),
                old_contents=old_contents, new_contents=new_contents)
            checked += 1
            for j, item in enumerate(result):
                text = item.get("description")
                if not text:
                    continue
                i = [k for k, meta in enumerate(old_meta) if meta["description"] == text][0]
                same_content = old_contents[i] == new_contents[j]
                in_place = (
                    old_names[i].casefold() == new_names[j].casefold() and i == j
                    and len(old_names) == len(new_names)
                    and all(
                        k == i or (old_names[k].casefold() == new_names[k].casefold()
                                   and old_contents[k] == new_contents[k])
                        for k in range(len(old_names))))
                self.assertTrue(same_content or in_place, (old_names, old_columns, new_names, new_columns, text, j))
                if not same_content:
                    self.assertNotIn(new_contents[j], old_contents, (old_names, new_names, text, j))
        self.assertGreaterEqual(checked, 1000)


if __name__ == "__main__":
    unittest.main()
