"""UX25.A2 OI-616 (large half): Sort and Remove Duplicates on a column with failed cells are refused in words
(Power BI gives errors: tests/pq_error_cells_answers.json ep1_8, ep1_55); other columns work (ep1_12)."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.store_value_menu_support import make_controller, record, table_rows, wait_for_job


@pytest.fixture(autouse=True)
def _qt():
    from PySide6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication(["a2"])


SORT = "Sorting is not available for 'V': it holds cells that could not be converted. Replace or remove the errors first."
DEDUPE = ("Removing duplicates is not available for 'V': it holds cells that could not be converted. "
          "Replace or remove the errors first.")


def start(tmp_path, cells):
    controller, sid = make_controller(tmp_path, ["K", "V"], [["a", c] for c in cells])
    assert controller.convertStoreColumnType(sid, "V", "whole_number"), controller.statusMessage
    wait_for_job(controller)
    return controller, sid


@pytest.mark.parametrize("slot,args,sentence", [
    ("sortStoreRows", ("V", "asc"), SORT + " The first one is in row 2."),
    ("sortStoreRows", ("V", "desc"), SORT + " The first one is in row 2."),
    ("removeStoreDuplicates", (["V"],), DEDUPE), ("removeStoreDuplicates", (["K", "V"],), DEDUPE),
    ("removeStoreDuplicates", ([],), DEDUPE),
])
def test_refused_in_words_and_nothing_changes(tmp_path: Path, slot, args, sentence) -> None:
    controller, sid = start(tmp_path, ["5", "x", "7", "9"])
    try:
        before = (record(controller)["table"], table_rows(controller))
        getattr(controller, slot)(sid, *args)
        wait_for_job(controller)
        assert controller.statusMessage == sentence
        assert (record(controller)["table"], table_rows(controller)) == before
    finally:
        controller._close_project_store()


def test_a_key_without_the_failed_column_works(tmp_path: Path) -> None:
    controller, sid = start(tmp_path, ["5", "x", "7", "9"])
    try:
        assert controller.removeStoreDuplicates(sid, ["K"]), controller.statusMessage
        wait_for_job(controller)
        assert [row[0] for row in table_rows(controller)] == ["a"]
    finally:
        controller._close_project_store()


def test_sort_works_once_the_failed_rows_are_gone(tmp_path: Path) -> None:
    controller, sid = start(tmp_path, ["9", "5", "7", "x"])
    try:
        assert controller.removeStoreBlankRows(sid), controller.statusMessage
        wait_for_job(controller)
        assert controller.keepTopStoreRows(sid, 3), controller.statusMessage
        wait_for_job(controller)
        assert controller.sortStoreRows(sid, "V", "asc"), controller.statusMessage
        wait_for_job(controller)
        assert [row[1] for row in table_rows(controller)] == ["5", "7", "9"], controller.statusMessage
    finally:
        controller._close_project_store()
