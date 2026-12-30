"""OI-785: only a new Decimal Number step (``cells: pbi_decimal``) writes "1e3" as 1000 (tests/pq_convert_answers.json
"1e3"). A step saved by fix37, with no mark, ``power_bi`` or ``pbi_text``, keeps fix37's 1E+3. Small and large."""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import cell_to_text
from analytics_studio.transformations import apply_transformations, mark_new_steps
from test_pq_plan_convert_types import make_store, run

SHAPES = [({}, "1E+3"), ({"cells": "power_bi"}, "1E+3"), ({"cells": "pbi_text"}, "1E+3"),
          ({"cells": "pbi_decimal"}, "1000")]
CELLS = ["1e3", "2.5", "x"]


def step(mark):
    return {"op": "convert_type", "column": "v", "type": "decimal_number", **mark}


@pytest.mark.parametrize("mark,thousand", SHAPES)
def test_small_table(mark, thousand):
    candidate = ImportCandidate("csv", ["v"], [{"v": cell} for cell in CELLS], {"power_bi_typed": True}, [])
    rows = apply_transformations(candidate, [step(mark)]).rows
    assert [cell_to_text(row["v"]) for row in rows[:2]] == [thousand, "2.5"]


@pytest.mark.parametrize("mark,thousand", SHAPES)
def test_large_table(tmp_path, mark, thousand):
    store, headers = make_store(tmp_path, CELLS)
    assert run(store, headers, step(mark)) == [thousand, "2.5", None]


def test_a_step_added_now_gets_the_new_mark():
    steps, added = mark_new_steps([], [step({})], {"power_bi_typed": True}, lambda index, steps: {"v": "text"})
    assert added == [0] and steps[0]["cells"] == "pbi_decimal"
