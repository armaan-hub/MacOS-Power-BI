"""UX27.A4: Change Type on a large table (OI-703)."""

from __future__ import annotations

import pytest

from analytics_studio.power_query_values import cell_to_text
from store_convert_types_support import convert, make_controller, model_table, qapp, store_cells  # noqa: F401

# The values are the saved answers of tests/pq_convert_answers.json, key (target "whole_number", text):
# "2.5" -> "2" (half to even), "-2.5" -> "-2", "1e3" and "1E3" -> "1000", "abc" -> error (blank in the store).
CASES = [
    (["2.5", "1e3", "abc"], ["2", "1000", ""]),
    (["2.5", "abc"], ["2", ""]),
    (["1e3", "abc", "7", "1E3"], ["1000", "", "7", "1000"]),
    (["-2.5", "abc"], ["-2", ""]),
]


@pytest.mark.parametrize("cells,expected", CASES)
def test_whole_number_beside_a_non_number_cell(qapp, tmp_path, cells, expected):
    controller, source_id = make_controller(tmp_path, ["n", "v"], [[f"r{i}", v] for i, v in enumerate(cells)])
    try:
        convert(controller, source_id, "v", "whole_number")
        assert controller.statusMessage.startswith("Changed the type of 'v' to Whole number"), controller.statusMessage
        got = [cell_to_text(row[1]) for row in store_cells(controller)]
        assert got == expected
    finally:
        controller._close_project_store()
