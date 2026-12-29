"""E2a-2 S3, Part 0: two test gaps of S2 (Team-Thinker TASK 49).

1. The facts reader of a numeric filter gets the REAL run cap (100,000 unusual cells in a row) through the controller:
   the facts query asks for one more cell than the cap and the reader is told the cap explicitly. Four tables of
   100,000 or 100,001 unusual cells, with and without a bad cell behind them, give four different answers.
2. The sentence "A grid filter is still on ..." depends on an actual row change, not on the kind of step.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from analytics_studio.store import pq_facts, pq_plan
from tests.store_numeric_step_support import (
    FIXTURES,
    make_controller,
    no_blocking_dialogs,
    numeric,
    qapp,
    run,
    wait_for_job,
)
from tests.test_controller_store_keep_rows import keep_top, remove_top

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
GRID_FILTER_NOTE = "A grid filter is still on; use Clear filter on the filtered column to see all rows."
UNUSUAL = "1e5"  # not in the plain form, but a number for the engine


def _column_rows(unusual: int, last: str | None) -> list[list[str]]:
    rows = [[f"r{i}", UNUSUAL] for i in range(unusual)]
    if last is not None:
        rows.append([f"r{unusual}", last])
    return rows


def _filter_text(tmp_path: Path, rows: list[list[str]]) -> str:
    controller, sid = make_controller(tmp_path, ["id", "w"], rows)
    try:
        assert numeric(controller, sid, "w", "greater_than", "0") is True, controller.statusMessage
        wait_for_job(controller)
        return controller.statusMessage
    finally:
        controller._close_project_store()


def test_the_real_cap_is_one_hundred_thousand():
    assert pq_facts.RUN_CAP == 100_000


def test_100000_unusual_cells_then_a_bad_cell_give_the_engine_text_with_its_row(tmp_path: Path) -> None:
    text = _filter_text(tmp_path, _column_rows(100_000, "oops"))
    assert text == "Value 'oops' in row 100001 of column 'w' is not a valid number."


def test_100001_unusual_cells_then_a_bad_cell_give_the_run_cap_refusal(tmp_path: Path) -> None:
    text = _filter_text(tmp_path, _column_rows(100_001, "oops"))
    assert text == pq_plan.RUN_CAP_TEXT


def test_100000_unusual_cells_and_no_bad_cell_give_the_unusual_form_refusal(tmp_path: Path) -> None:
    text = _filter_text(tmp_path, _column_rows(100_000, None))
    assert text == pq_plan.EXOTIC_NUMBER_TEXT + " Column 'w', row 1 holds '1e5': remove or replace it first."


def test_100001_unusual_cells_and_no_bad_cell_give_the_run_cap_refusal(tmp_path: Path) -> None:
    text = _filter_text(tmp_path, _column_rows(100_001, None))
    assert text == pq_plan.RUN_CAP_TEXT


def test_the_facts_reader_is_given_the_cap_explicitly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that moves the constant moves the reader too (the default of ``read`` is bound when it is defined)."""
    seen: list[object] = []
    real = pq_facts.NumericFactsQuery.read

    def spy(self, counts_rows, odd_rows, *, run_cap=pq_facts.RUN_CAP):
        seen.append(run_cap)
        return real(self, counts_rows, odd_rows, run_cap=run_cap)

    monkeypatch.setattr(pq_facts.NumericFactsQuery, "read", spy)
    monkeypatch.setattr(pq_facts, "RUN_CAP", 3)
    rows = [["r1", "1e5"], ["r2", "1e6"], ["r3", "1e7"], ["r4", "1e8"], ["r5", "5"]]
    controller, sid = make_controller(tmp_path, ["id", "w"], rows)
    try:
        assert numeric(controller, sid, "w", "greater_than", "0") is True
        wait_for_job(controller)
        assert controller.statusMessage == pq_plan.RUN_CAP_TEXT
        assert seen == [3]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ 2. the grid's quick filter sentence

HEADERS = ["k", "v"]
ROWS = [["a", "1"], ["b", "2"], ["b", "3"], ["c", "4"]]


def _with_grid_filter(tmp_path: Path):
    controller, sid = make_controller(tmp_path, HEADERS, ROWS)
    grid = controller._store_table_model
    grid.setColumnFilter("v", "equals", "1")
    assert list(grid.activeFilterColumns) == ["v"]
    return controller, sid


STEPS = {
    "filter": lambda c, sid: run(c, "filterStoreRows", sid, "k", "not_equals", "a"),
    "numeric": lambda c, sid: numeric(c, sid, "v", "greater_than", "1"),
    "duplicates": lambda c, sid: run(c, "removeStoreDuplicates", sid, ["k"]),
    "keep": lambda c, sid: keep_top(c, sid, 2),
    "remove_top": lambda c, sid: remove_top(c, sid, 1),
}
STEPS_REMOVING_NOTHING = {
    "filter": lambda c, sid: run(c, "filterStoreRows", sid, "k", "is_not_null", ""),
    "numeric": lambda c, sid: numeric(c, sid, "v", "greater_than", "0"),
    "duplicates": lambda c, sid: run(c, "removeStoreDuplicates", sid, ["k", "v"]),
    "blank": lambda c, sid: run(c, "removeStoreBlankRows", sid),
    "keep": lambda c, sid: keep_top(c, sid, 10),
    "keep_all": lambda c, sid: keep_top(c, sid, 4),
    "remove_top": lambda c, sid: remove_top(c, sid, 0),
}


@pytest.mark.parametrize("step", list(STEPS_REMOVING_NOTHING))
def test_a_step_that_removed_no_row_does_not_say_a_grid_filter_is_on(tmp_path: Path, step: str) -> None:
    controller, sid = _with_grid_filter(tmp_path)
    try:
        assert STEPS_REMOVING_NOTHING[step](controller, sid) is True, controller.statusMessage
        assert "grid filter" not in controller.statusMessage, controller.statusMessage
        assert list(controller._store_table_model.activeFilterColumns) == ["v"], "the grid filter itself is unchanged"
    finally:
        controller._close_project_store()


def test_the_duplicate_step_that_removed_nothing_has_the_exact_status_text(tmp_path: Path) -> None:
    controller, sid = _with_grid_filter(tmp_path)
    try:
        assert STEPS_REMOVING_NOTHING["duplicates"](controller, sid) is True
        assert controller.statusMessage.startswith("Removed 0 duplicate rows; 4 rows left.")
        assert "grid filter" not in controller.statusMessage
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("step", list(STEPS))
def test_a_step_that_removed_rows_says_a_grid_filter_is_on(tmp_path: Path, step: str) -> None:
    controller, sid = _with_grid_filter(tmp_path)
    try:
        assert STEPS[step](controller, sid) is True, controller.statusMessage
        assert GRID_FILTER_NOTE in controller.statusMessage, controller.statusMessage
    finally:
        controller._close_project_store()


def test_without_a_grid_filter_a_step_that_removed_rows_does_not_say_it(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS, ROWS)
    try:
        assert list(controller._store_table_model.activeFilterColumns) == []
        assert STEPS["duplicates"](controller, sid) is True
        assert controller.statusMessage.startswith("Removed 1 duplicate row; 3 rows left.")
        assert "grid filter" not in controller.statusMessage
    finally:
        controller._close_project_store()


def _with_two_blank_rows(tmp_path: Path):
    """The CSV import drops blank lines, so two fully blank rows are made by replacing their values with nothing."""
    rows = [["a", "1"], ["x", "y"], ["b", "2"], ["x", "y"], ["c", "4"]]
    controller, sid = make_controller(tmp_path, HEADERS, rows)
    assert run(controller, "replaceStoreValue", sid, "k", "x", "") is True, controller.statusMessage
    assert run(controller, "replaceStoreValue", sid, "v", "y", "") is True, controller.statusMessage
    return controller, sid


def test_remove_blank_rows_that_removed_rows_says_a_grid_filter_is_on(tmp_path: Path) -> None:
    controller, sid = _with_two_blank_rows(tmp_path)
    try:
        controller._store_table_model.setColumnFilter("v", "equals", "1")
        assert list(controller._store_table_model.activeFilterColumns) == ["v"]
        assert run(controller, "removeStoreBlankRows", sid) is True, controller.statusMessage
        assert "Removed 2 blank rows; 3 rows left." in controller.statusMessage, controller.statusMessage
        assert GRID_FILTER_NOTE in controller.statusMessage, controller.statusMessage
    finally:
        controller._close_project_store()


def test_remove_blank_rows_that_removed_rows_without_a_grid_filter_does_not_say_it(tmp_path: Path) -> None:
    controller, sid = _with_two_blank_rows(tmp_path)
    try:
        assert list(controller._store_table_model.activeFilterColumns) == []
        assert run(controller, "removeStoreBlankRows", sid) is True, controller.statusMessage
        assert "Removed 2 blank rows; 3 rows left." in controller.statusMessage, controller.statusMessage
        assert "grid filter" not in controller.statusMessage, controller.statusMessage
    finally:
        controller._close_project_store()
