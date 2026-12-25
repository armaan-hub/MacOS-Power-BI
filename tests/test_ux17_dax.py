"""UX17.3: DAX values and large-table engine rows. References are plain Python or saved Power BI answers (UX16_pbi_answers.md)."""
from __future__ import annotations

import pytest

from test_ux16_dax import _groups_pair, sweep

# ---- OI-323: a large table draws more than 10,000 groups on a TEXT axis -----------------------------------------------
@pytest.mark.parametrize("vtype,count,with_memory", [("column", 30_000, True), ("line", 120_000, False), ("bar", 15_000, True)])
def test_a_text_axis_with_more_than_10000_groups_draws_every_group(tmp_path_factory, vtype, count, with_memory):
    (app, memory, store), rows = _groups_pair(tmp_path_factory, count, with_memory=with_memory)
    drawn = []
    for controller in ((memory, store) if with_memory else (store,)):
        sweep.reset(controller)
        sweep.add(controller, vtype, [("X-axis", "Id"), ("Y-axis", "Amount")])
        drawn.append(sweep.settle(app, controller, sweep.getter(vtype)))
    points = drawn[-1]
    assert {p["label"]: float(p["value"]) for p in points} == {r[0]: float(r[2]) for r in rows}, store.statusMessage  # plain Python
    if with_memory:
        assert not sweep.first_difference(drawn[0], points), sweep.first_difference(drawn[0], points)
