"""UX27.A4: the large table (OI-703, OI-725)."""

from __future__ import annotations

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.power_query_values import cell_to_text
from store_convert_types_support import convert, make_controller, qapp, store_cells, wait_for_job, write_csv  # noqa: F401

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


# OI-725: the expected text is the in-memory engine's sentence for a cell that is no number; under a new import
# (power_bi_numbers) "1_000" and a full-width digit are no numbers (OI-570).
@pytest.mark.parametrize("odd", ["1_000", "\uff15"])
def test_numeric_filter_of_a_new_import_names_the_cell_like_the_small_table(qapp, tmp_path, odd):
    path = write_csv(tmp_path / "sales.csv", ["n", "v"], [["a", "5"], ["b", odd], ["c", "7"]])
    (tmp_path / "appdata").mkdir()
    controller = StudioController()
    controller._store_async = False
    controller._effective_app_data_dir = lambda: str(tmp_path / "appdata")  # type: ignore[method-assign]
    try:
        assert controller._import_large(path, {"kind": "csv", "options": {"power_bi_numbers": True}}) is True
        wait_for_job(controller)
        source_id = controller._active_store_candidate.source_id
        if controller.filterStoreRows(source_id, "v", "greater_than", "6"):
            wait_for_job(controller)
        assert controller.statusMessage == f"Value '{odd}' in row 2 of column 'v' is not a valid number."
        assert [cell_to_text(row[1]) for row in store_cells(controller)] == ["5", odd, "7"]
    finally:
        controller._close_project_store()
