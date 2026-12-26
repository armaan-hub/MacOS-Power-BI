"""UX19.B6 OI-036, large part (re-check): a large table offers no Fill Down or Fill Up, and refuses in words.

So there is no large-table fill that could leave a blank number cell; a new step would be a new feature."""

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
def test_a_large_table_has_no_fill_step(tmp_path, op):
    from analytics_studio.controller import StudioController

    assert op not in StudioController._STORE_STEP_KINDS
    got = pq_plan.plan_step("t", ["n"], {"op": op, "columns": ["n"]})
    assert isinstance(got, pq_plan.PlanRefusal)


def test_transform_data_is_refused_in_words_on_a_large_table(tmp_path):
    app, _memory, store = sweep.build_controllers(tmp_path, sweep.rows())
    try:
        assert store.transform_data_dialog() is False
        assert "Power Query transformations" in store.statusMessage
    finally:
        store._close_project_store()
