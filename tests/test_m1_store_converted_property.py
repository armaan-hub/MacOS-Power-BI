"""M1: the read-only property ``storeConvertedColumns`` tells the menu which columns of the open large-data table hold
converted cells, and its notify signal fires when that list changes.

The list comes from the saved step log of the table (never stored anywhere else), so it is empty for a small table, for
a Parquet table and when no project is open. Each test runs a real StudioController on a real imported CSV store project.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tests.store_column_step_support import write_csv
from tests.store_convert_step_support import (
    HEADERS_C,
    ROWS_C,
    convert,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    run,
    wait_for_job,
)
from tests.store_undo_support import undo

USED_FIXTURES = (qapp, no_blocking_dialogs)


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, HEADERS_C, ROWS_C)
    return controller, sid


def _bury(controller: StudioController, sid: str) -> None:
    """A later step that changes no cell: the Change Type before it is no longer the last one, so it stays locked
    (OI-762: while it is the last one a second Change Type is answered, as a small table replaces the step)."""
    assert run(controller, "keepTopStoreRows", sid, len(ROWS_C)) is True, controller.statusMessage


def _counter(controller: StudioController) -> list[int]:
    emitted: list[int] = []
    controller.storeConvertedChanged.connect(lambda: emitted.append(1))
    return emitted


def _reopen(project_path: Path) -> StudioController:
    reopened = StudioController()
    reopened._store_async = False
    assert reopened.open_project_path(project_path) is True
    assert reopened._source_load_errors == {}
    return reopened


def _say_yes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)


def test_empty_before_any_convert_and_filled_after_one(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller.storeConvertedColumns == []
        emitted = _counter(controller)
        assert convert(controller, sid, "amount", "whole_number") is True
        wait_for_job(controller)
        assert controller.storeConvertedColumns == [] and emitted == []  # the last step: open
        _bury(controller, sid)
        assert controller.storeConvertedColumns == ["amount"]
        assert len(emitted) == 1, "the signal fires once for the change"
    finally:
        controller._close_project_store()


def test_a_second_convert_adds_the_column_and_a_step_that_changes_no_converted_set_is_silent(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount", "whole_number") is True
        emitted = _counter(controller)
        assert convert(controller, sid, "day", "date") is True
        assert controller.storeConvertedColumns == ["amount"]  # day is the last step: open
        _bury(controller, sid)
        assert sorted(controller.storeConvertedColumns) == ["amount", "day"]
        assert len(emitted) == 2
        # a trim of a text column keeps the converted set: no signal
        assert run(controller, "trimStoreColumn", sid, "word") is True
        assert sorted(controller.storeConvertedColumns) == ["amount", "day"]
        assert len(emitted) == 2
    finally:
        controller._close_project_store()


def test_after_an_undo_the_property_is_empty_again_and_the_signal_fires(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount", "whole_number") is True
        _bury(controller, sid)
        emitted = _counter(controller)
        assert undo(controller, sid) is True
        assert controller.storeConvertedColumns == []
        assert len(emitted) == 1
    finally:
        controller._close_project_store()


def test_after_reload_the_property_is_empty_and_the_signal_fires(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount", "whole_number") is True
        _bury(controller, sid)
        _say_yes(monkeypatch)
        emitted = _counter(controller)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert "derived" not in record(controller)
        assert controller.storeConvertedColumns == []
        assert len(emitted) >= 1
    finally:
        controller._close_project_store()


def test_after_save_and_reopen_the_property_is_filled_again(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount", "whole_number") is True
        assert convert(controller, sid, "flag", "boolean") is True
        project_path = tmp_path / "m1.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = _reopen(project_path)
        try:
            assert sorted(reopened.storeConvertedColumns) == ["amount", "flag"]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_a_small_table_always_gives_an_empty_list(tmp_path: Path) -> None:
    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    assert controller._commit_import(source, parse_file(source)) is True
    try:
        assert controller.storeConvertedColumns == []
    finally:
        controller._close_project_store()


def test_no_project_open_gives_an_empty_list_and_a_new_project_clears_it(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount", "whole_number") is True
        _bury(controller, sid)
        assert controller.storeConvertedColumns == ["amount"]
        emitted = _counter(controller)
        controller._replace_with_new_project()
        assert controller.storeConvertedColumns == []
        assert len(emitted) == 1
    finally:
        controller._close_project_store()
