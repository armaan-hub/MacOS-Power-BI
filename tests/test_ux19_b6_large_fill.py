"""UX19.B6 OI-036, large part: a large table has Fill Down and Fill Up steps (UX21.A2); Transform data stays refused."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import store_sweep as sweep  # noqa: E402

from analytics_studio.store import pq_plan  # noqa: E402


@pytest.mark.parametrize("op", ["fill_down", "fill_up"])
def test_a_large_table_has_a_fill_step(tmp_path, op):
    from analytics_studio.controller import StudioController

    assert op in StudioController._STORE_STEP_KINDS  # built in UX21.A2
    got = pq_plan.plan_step("t", ["n"], {"op": op, "columns": ["n"]})
    assert isinstance(got, pq_plan.PlanSql)


def test_transform_data_is_refused_in_words_on_a_large_table(tmp_path):
    app, _memory, store = sweep.build_controllers(tmp_path, sweep.rows())
    try:
        assert store.transform_data_dialog() is False
        assert "Power Query transformations" in store.statusMessage
    finally:
        store._close_project_store()
