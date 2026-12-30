"""Shared helpers for the store column command tests (E1a-1 gaps and E1a-2).

The helpers run the real StudioController against a real imported CSV store project. Nothing here replaces a
rule of the code under test.
"""

from __future__ import annotations

import csv
import threading
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.store.duck_store import DuckStore
from tests.test_controller_store_remove_column import (  # re-exported for the test files (see __all__)
    BUSY_TEXT,
    HEADERS,
    ROWS,
    assert_unchanged,
    derived_name,
    file_hash,
    make_controller,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    remove,
    set_measure,
    snapshot,
    table_rows,
    tables,
    wait_for_job,
    write_csv,
)

FIXTURES = (qapp, no_blocking_dialogs)

__all__ = [
    "BUSY_TEXT", "FIXTURES", "HEADERS", "ROWS", "assert_unchanged", "derived_name", "duplicate", "expected_cells",
    "export_rows", "file_hash", "loaded_cells", "make_controller", "move", "no_blocking_dialogs", "qapp",
    "raw_name", "record",
    "remove", "rename", "run", "set_measure", "slow_ctas", "snapshot", "table_rows", "tables", "wait_for_job",
    "write_csv",
]


def run(controller: StudioController, method: str, *args: Any) -> bool:
    """Call a controller command by name; when the job started, wait for it to end."""
    started = getattr(controller, method)(*args)
    if started:
        wait_for_job(controller)
    return started


def rename(controller: StudioController, source_id: str, column: str, new_name: str) -> bool:
    return run(controller, "renameStoreColumn", source_id, column, new_name)


def duplicate(controller: StudioController, source_id: str, column: str, new_name: str) -> bool:
    return run(controller, "duplicateStoreColumn", source_id, column, new_name)


def move(controller: StudioController, source_id: str, column: str, direction: str) -> bool:
    return run(controller, "moveStoreColumn", source_id, column, direction)


def export_rows(controller: StudioController, target: Path) -> list[list[str]]:
    """The CSV the Export data command writes for the open table (header row first)."""
    assert controller.export_data_path(target) is True, controller.statusMessage
    with open(target, encoding="utf-8-sig", newline="") as handle:
        return [list(r) for r in csv.reader(handle)]


def loaded_cells(cells: list[list[str]]) -> list[list[str]]:
    """What an export writes for these stored cells: the loaded text (Power BI, Iteration 66). Trailing spaces and
    control characters are dropped, and in one column an ASCII letter-case variant takes the first row's spelling."""
    trailing = "".join(map(chr, range(33)))
    first: dict[tuple[int, bytes], str] = {}
    trimmed = [[value.rstrip(trailing) for value in row] for row in cells]
    # bytes.lower() folds ASCII letters only, so "Äpfel" and "äpfel" stay two texts.
    return [[first.setdefault((n, value.encode().lower()), value) for n, value in enumerate(row)] for row in trimmed]


def expected_cells(headers: list[str], rows: list[list[Any]], columns: list[str],
                   source_of: dict[str, str] | None = None) -> list[list[str]]:
    """The cells a table with ``columns`` must show, read from the source rows through the source column names.

    ``source_of`` maps a new column name to the source header it was copied or renamed from.
    """
    source_of = source_of or {}
    index = {h: i for i, h in enumerate(headers)}
    return [[str(row[index[source_of.get(c, c)]]) for c in columns] for row in rows]


def slow_ctas(monkeypatch: pytest.MonkeyPatch, running: threading.Event, rows: int = 50_000_000) -> list[str]:
    """Make the real CREATE TABLE AS SELECT of the next store command slow, so Cancel lands while it executes.

    The planned SELECT is wrapped with a scalar sub-query that aggregates ``rows`` generated rows. A user function
    in that sub-query sets ``running`` as soon as the first batch is processed, so the test knows the statement is
    executing. The store, the job, the cancel watcher and the interrupt are all the real ones.

    Returns the list of tables the statistics step was started for. A cancel that really interrupts the running
    statement leaves it empty; a cancel that is only noticed after the table is built would reach the statistics.
    """
    import pyarrow as pa

    from analytics_studio.store import pq_plan
    from analytics_studio.store import stats as store_stats

    real_plan = pq_plan.plan_step
    real_ctas = DuckStore.create_table_as_select

    def slow_plan(table_name: str, headers: Any, step: dict[str, Any], **kwargs: Any) -> Any:
        plan = real_plan(table_name, headers, step, **kwargs)
        if isinstance(plan, pq_plan.PlanRefusal):
            return plan
        slow = (
            f"SELECT sum(hash(a)::HUGEINT) + sum(pbi_signal(a % 2)) FROM range({int(rows)}) r(a)"
        )
        return pq_plan.PlanSql(
            select_sql=f'SELECT t.* FROM ({plan.select_sql}) t WHERE ({slow}) IS NOT NULL ORDER BY "__rn"',
            out_headers=plan.out_headers,
        )

    def signal(values: "pa.Array") -> "pa.Array":
        running.set()
        return values

    def registering(self: DuckStore, name: str, select_sql: str, *, expected_headers: Any, cancel_event: Any = None) -> None:
        connection = self._check_open()
        try:
            connection.create_function("pbi_signal", signal, ["BIGINT"], "BIGINT", type="arrow")
        except Exception:
            pass  # already registered by an earlier slow statement on this connection
        real_ctas(self, name, select_sql, expected_headers=expected_headers, cancel_event=cancel_event)

    stats_started: list[str] = []
    real_stats = store_stats.compute_table_stats

    def counting_stats(store: Any, table: str, column_types: Any, **kwargs: Any) -> Any:
        stats_started.append(table)
        return real_stats(store, table, column_types, **kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", slow_plan)
    monkeypatch.setattr(DuckStore, "create_table_as_select", registering)
    monkeypatch.setattr(store_stats, "compute_table_stats", counting_stats)
    return stats_started
