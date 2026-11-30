"""E2b-2b-2 (F4): Cancel while the convert facts are really being read stops the statement and leaves nothing.

The queries are made slow with a user function that tells the test the statement is really executing (no sleeping to
guess). An interrupted scan ends at once; a scan that is not interrupted keeps the job busy for minutes, so the bounded
wait fails ("the job did not finish") instead of the test passing by luck.
"""

from __future__ import annotations

import dataclasses
import threading
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.store import pq_facts
from tests.store_convert_types_support import (
    CANCELED,
    FIXTURES,
    assert_unchanged,
    convert,
    count_ctas,
    engine_text_rows,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    register_signal,
    slow,
    snapshot,
    store_cells,
    wait_for_job,
)

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
HEADERS_C = ["id", "day", "whole", "junk"]
ROWS_C: list[list[Any]] = [[f"r{i}", f"2026-01-{i + 1:02d}", str(i), "x" if i == 3 else str(i)] for i in range(1, 9)]


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    return make_controller(tmp_path, HEADERS_C, ROWS_C)


@pytest.mark.parametrize("which,column,type_name", [
    ("counts_sql", "day", "date"),             # the counts scan on a clean column (without the cancel the convert builds the table)
    ("odd_sql", "junk", "whole_number"),      # the scan of the odd cells (it runs only for a column that holds some)
])
def test_cancel_during_a_really_running_convert_facts_query_stops_it_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str, column: str, type_name: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller._active_store_candidate.model_types["junk"] == "text", "the premise: the junk column has odd cells"
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        old_types = dict(controller._active_store_candidate.model_types)
        undo_before = dict(controller._store_undo)
        running = threading.Event()
        register_signal(controller, running)
        real_query = pq_facts.convert_facts_query

        def slow_query(table_name: str, column_name: str, target: str):
            query = real_query(table_name, column_name, target)
            return dataclasses.replace(query, **{which: slow(getattr(query, which))})

        built = count_ctas(monkeypatch)
        with monkeypatch.context() as patched:
            patched.setattr(pq_facts, "convert_facts_query", slow_query)
            assert controller.convertStoreColumnType(sid, column, type_name) is True
            assert running.wait(60), "the facts query never started executing"
            controller._large_import_job.cancel()
            wait_for_job(controller, timeout=20)
        assert controller.statusMessage == CANCELED
        assert built == [], "the cancel did not stop the query: the CREATE TABLE AS SELECT was reached"
        assert_unchanged(controller, before)
        assert controller._store_undo == undo_before
        assert "derived" not in record(controller)
        assert controller._active_store_candidate.model_types == old_types, "the type changed"
        # the job is released and a retry works
        assert convert(controller, sid, "whole", "whole_number") is True, controller.statusMessage
        assert store_cells(controller) == engine_text_rows(ROWS_C, [
            {"op": "convert_type", "column": "whole", "type": "whole_number"}], HEADERS_C)
        assert record(controller)["derived"]["steps"] == [
            {"op": "convert_type", "column": "whole", "type": "whole_number"}]
    finally:
        controller._close_project_store()


def test_cancel_before_the_convert_facts_query_runs_no_query(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store.duck_store import DuckStore

    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        real_columns = DuckStore.columns
        fired: list[int] = []
        asked: list[str] = []
        real_query = pq_facts.convert_facts_query

        def spy(*args: Any):
            asked.append("asked")
            return real_query(*args)

        def cancelling(self, table_name):
            if not fired:
                fired.append(1)
                controller._project_store.request_cancel()  # the job reads the headers first, then asks for the facts
            return real_columns(self, table_name)

        monkeypatch.setattr(DuckStore, "columns", cancelling)
        monkeypatch.setattr(pq_facts, "convert_facts_query", spy)
        built = count_ctas(monkeypatch)
        assert controller.convertStoreColumnType(sid, "day", "date") is True
        wait_for_job(controller)
        assert controller.statusMessage == CANCELED
        assert fired == [1] and asked == [] and built == []
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_cancel_during_the_python_loop_over_the_odd_cells_stops_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [[f"r{i}", f"word {i}"] for i in range(400)] + [["rz", "5"]]
    controller, sid = make_controller(tmp_path, ["id", "w"], rows)
    try:
        before = snapshot(controller)
        real = pq_facts.ConvertFactsQuery.read
        consumed: list[int] = []

        def hooked(self, counts_rows, odd_rows, **kwargs):
            def watching_rows():
                for position, row in enumerate(odd_rows()):
                    consumed.append(position)
                    if position == 10:
                        controller._project_store.request_cancel()  # set from inside the loop, no sleeping
                    yield row

            return real(self, counts_rows, watching_rows, **kwargs)

        monkeypatch.setattr(pq_facts.ConvertFactsQuery, "read", hooked)
        built = count_ctas(monkeypatch)
        assert controller.convertStoreColumnType(sid, "w", "whole_number") is True
        wait_for_job(controller)
        assert controller.statusMessage == CANCELED
        assert built == []
        assert consumed and max(consumed) <= 12, f"the loop went on after the cancel: {max(consumed)} of 400"
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()
