"""UX21.A2 OI-036: Fill Down and Fill Up of a large table.

Expected cells are plain Python on the synthetic rows (the measured rule of briefs/UX19_pbi_answers.md, oi036: a blank
number, date or True/False cell takes the last value above it, a blank text cell stays), and the same rows are compared
with the in-memory `transformations._fill_values`."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio import transformations
from analytics_studio.controller import StudioController
from test_controller_store_remove_column import make_controller, record, wait_for_job

HEADERS = ["name", "qty", "amount", "day", "flag", "id"]


def _row(i: int) -> list[str]:
    blank = lambda k: i < 3 or (i * 7 + k) % 5 in (0, 1)  # leading blanks and runs of blanks  # noqa: E731
    return [
        "" if blank(0) else f"n{i}",
        "" if blank(1) else str(i),
        "" if blank(2) else f"{i}.5",
        "" if blank(3) else f"2026-01-{i % 28 + 1:02d}",
        "" if blank(4) else ("true" if i % 2 else "false"),
        str(i),  # never blank: the import drops a row with no cell at all
    ]


ROWS = [_row(i) for i in range(300)]


def _plain(rows: list[list[str]], column: str, down: bool) -> list[str]:
    index = HEADERS.index(column)
    cells = [row[index] for row in rows]
    if column == "name":
        return cells  # text blanks stay
    order = cells if down else cells[::-1]
    out, last = [], ""
    for cell in order:
        last = cell or last
        out.append(last)
    return out if down else out[::-1]


def _cells(controller: StudioController, column: str) -> list[str]:
    table = record(controller)["table"]
    with controller._project_store.read_lease() as store:
        query = f'SELECT CAST("{column}" AS VARCHAR) FROM "{table}" ORDER BY "__rn"'
        return ["" if row[0] is None else str(row[0]) for row in store.execute(query)]


@pytest.fixture(autouse=True)
def _app():
    yield QApplication.instance() or QApplication(["a2"])


def _run(controller: StudioController, slot: str, *args: str) -> None:
    assert getattr(controller, slot)(*args) is True, controller.statusMessage
    wait_for_job(controller)


@pytest.mark.parametrize("down", [True, False], ids=["down", "up"])
def test_fill_of_a_large_table(tmp_path, down):
    controller, sid = make_controller(tmp_path, HEADERS, ROWS)
    types = dict(controller._active_store_candidate.model_types)
    assert types["name"] == "text" and types["qty"] == "whole_number" and types["day"] == "date", types
    verb = "Down" if down else "Up"
    before = {column: _cells(controller, column) for column in HEADERS}
    for column in HEADERS[:-1]:
        memory = SimpleNamespace(headers=[column], rows=[{column: cell} for cell in before[column]])
        transformations._fill_values(memory, [column], fill_down=down, blank_is_null=set() if column == "name" else {column})
        _run(controller, f"fill{verb}StoreColumn", sid, column)
        got = _cells(controller, column)
        assert got == [row[column] for row in memory.rows], column
        want = _plain(ROWS, column, down)
        assert [bool(cell) for cell in got] == [bool(cell) for cell in want], column
        if column == "amount":  # the store prints a number in its own way: compare the numbers
            assert [float(c) if c else None for c in got] == [float(c) if c else None for c in want], column
        else:
            assert got == want, column
        assert record(controller)["derived"]["steps"][-1] == {"op": f"fill_{verb.lower()}", "columns": [column]}
    assert controller.statusMessage.startswith(f"Filled {verb.lower()} column 'flag'"), controller.statusMessage
    after = {column: _cells(controller, column) for column in HEADERS}

    assert controller.undoActiveStoreStep(), controller.statusMessage
    wait_for_job(controller)
    assert _cells(controller, "flag") == before["flag"] and _cells(controller, "qty") == after["qty"]

    project = tmp_path / "filled.npa"
    assert controller._save_to(project), controller.statusMessage
    reopened = StudioController()
    reopened._store_async = False
    reopened._effective_app_data_dir = controller._effective_app_data_dir
    controller._close_project_store()
    assert reopened.open_project_path(project), reopened.statusMessage
    assert {c: _cells(reopened, c) for c in ("qty", "day")} == {c: after[c] for c in ("qty", "day")}
    reopened._close_project_store()


def test_the_header_menu_runs_fill_on_the_grid_table(tmp_path):
    controller, _sid = make_controller(tmp_path, HEADERS, ROWS)
    _run(controller, "fillDownActiveStoreColumn", "qty")
    assert _cells(controller, "qty") == _plain(ROWS, "qty", True)
    _run(controller, "fillUpActiveStoreColumn", "day")
    assert _cells(controller, "day") == _plain(ROWS, "day", False)
    controller._close_project_store()
