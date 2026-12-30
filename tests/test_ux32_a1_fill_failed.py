"""UX32.A1 OI-794: a fill over a failed cell keeps it failed, on a small and on a large table.

The rule is saved answer tests/pq_error_cells_answers.json ep2_32 (5, x, null, 9 gives 5, Error, Error, 9; also
ep2_38): an error is not a blank, so it is not filled over and it is what the blanks beside it take. Which rows are
failed is asserted (error values of the small replay, the stored failed mark of the large table), not what is shown.
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from analytics_studio import transformations as engine
from analytics_studio.power_query_values import is_cell_error
from analytics_studio.store import pq_plan
from ux28_b4_large_pair import pair, settle

FAILED = "failed"


def _filled(cells: list[str], op: str) -> list[str | None]:
    """Plain Python: '' is null, a cell that is no number is an error, and only a null is filled."""
    values = [None if c == "" else FAILED if not c.isdigit() else c for c in cells]
    order = range(len(values)) if op == "fill_down" else range(len(values) - 1, -1, -1)
    last = None
    for i in order:
        if values[i] is None:
            values[i] = last
        else:
            last = values[i]
    return values


def _small(app, controller, kind: str, op: str) -> list[str | None]:
    source_id = controller._active_source_id
    assert controller.setColumnType("c", kind), controller.statusMessage
    settle(app, controller)
    source = next(s for s in controller._project["data_sources"] if s["id"] == source_id)
    raw = controller._raw_candidate_for_edit(source)
    steps = [*source["transform_steps"], {"op": op, "columns": ["c"]}]
    replay = engine.apply_transformations(raw, steps)
    assert controller._commit_transform_steps(source_id, steps, replay, previewed_source=raw), controller.statusMessage
    settle(app, controller)
    return [FAILED if is_cell_error(r["c"]) else None if r["c"] in (None, "") else str(int(r["c"]))
            for r in replay.rows]


def _large(app, controller, kind: str, op: str) -> list[str | None]:
    assert controller.setColumnType("c", kind), controller.statusMessage
    settle(app, controller)
    fill = controller.fillDownActiveStoreColumn if op == "fill_down" else controller.fillUpActiveStoreColumn
    assert fill("c"), controller.statusMessage
    settle(app, controller)
    candidate = controller._loaded_candidates[controller._active_source_id]
    with candidate.session.read_lease() as reader:
        rows = reader.execute(
            f'SELECT "c", "{pq_plan.failed_mark_name("c")}" FROM "{candidate.store_table}" ORDER BY "__rn"')
    return [FAILED if failed else None if cell is None or str(cell) == "" else str(int(float(cell)))
            for cell, failed in rows]


@pytest.mark.parametrize("cells", [["5", "abc", "", "5"], ["5", "", "abc", "", "7"]])
@pytest.mark.parametrize("kind", ["whole_number", "decimal_number"])
@pytest.mark.parametrize("op", ["fill_down", "fill_up"])
def test_a_fill_keeps_the_failed_cells_failed(cells, kind, op):
    app, small, large = pair("q,c\n" + "".join(f"{i},{c}\n" for i, c in enumerate(cells)))
    expected = _filled(cells, op)
    assert _small(app, small, kind, op) == expected
    assert _large(app, large, kind, op) == expected


def test_the_rule_in_the_saved_answer():
    assert _filled(["5", "abc", "", "9"], "fill_down") == ["5", FAILED, FAILED, "9"]
    assert [i + 1 for i, v in enumerate(_filled(["5", "abc", "", "5"], "fill_down")) if v == FAILED] == [2, 3]
