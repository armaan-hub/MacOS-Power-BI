"""UX25.B2 OI-616 (in memory): a sort or duplicate step added or edited now, whose key holds failed cells, is refused in
words (Power BI gives errors: tests/pq_error_cells_answers.json ep1_8, ep1_55; a key without that column works, ep1_12).
A saved step replays as before."""
from __future__ import annotations

import pytest

from tests.test_ux25_b2_writers import IMPORTS, app, column, edit, open_fixture, source_of, studio  # noqa: F401

TAIL = ": it holds cells that could not be converted. Replace or remove the errors first."
SORT = "Sorting is not available for 'V'" + TAIL
DUPLICATES = "Removing duplicates is not available for 'V'" + TAIL


@pytest.mark.parametrize("which", IMPORTS)
@pytest.mark.parametrize("step,sentence", [
    ({"op": "sort_rows", "column": "V", "direction": "desc"}, SORT),
    ({"op": "sort_rows_by_columns", "sorts": [{"column": "id", "direction": "asc"}, {"column": "V", "direction": "asc"}]},
     SORT),
    ({"op": "remove_duplicates", "columns": ["V"]}, DUPLICATES),
    ({"op": "remove_duplicates"}, DUPLICATES),
    ({"op": "keep_duplicates", "columns": ["id", "V"]}, DUPLICATES),
], ids=["sort", "sort-two", "remove-duplicates", "remove-duplicates-row", "keep-duplicates"])
def test_a_step_over_failed_cells_is_refused_when_added(studio, tmp_path, which, step, sentence) -> None:
    controller = source_of(which, studio, tmp_path)
    rows = column(controller, "id")

    def refused(dialog):
        steps = list(dialog._steps)
        assert not dialog._add_step(dict(step))
        assert dialog.error_label.text() == sentence
        assert dialog._steps == steps

    edit(controller, refused)
    assert column(controller, "id") == rows


@pytest.mark.parametrize("which", IMPORTS)
def test_a_key_without_that_column_works(studio, tmp_path, which) -> None:
    controller = source_of(which, studio, tmp_path)

    def then(dialog):
        for step in ({"op": "sort_rows", "column": "id", "direction": "desc"},
                     {"op": "remove_duplicates", "columns": ["id"]}):
            assert dialog._add_step(step), dialog.error_label.text()

    edit(controller, then)
    assert column(controller, "id") == ["4", "3", "2", "1"]


def test_a_saved_step_replays_but_is_refused_when_edited(studio, tmp_path) -> None:
    controller = open_fixture(studio, tmp_path)
    assert column(controller, "id") == ["1", "3", "4", "2"]  # the saved sort over the failed cell
    controller.refresh_all_sources()
    assert column(controller, "id") == ["1", "3", "4", "2"]

    def then(dialog):
        at = next(i for i, step in enumerate(dialog._steps) if step["op"] == "sort_rows")
        dialog._select_step_row(at)
        dialog.formula_bar.setText(dialog.formula_bar.text().replace("Order.Ascending", "Order.Descending"))
        dialog._apply_formula_bar()
        assert dialog.error_label.text() == SORT, dialog.formula_bar.text()
        assert dialog._steps[at]["direction"] == "asc"

    edit(controller, then)
    assert column(controller, "id") == ["1", "3", "4", "2"]
