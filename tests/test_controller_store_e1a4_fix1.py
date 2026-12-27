"""E1a-4 fix 1: the controller plans every Keep top rows / Remove top rows step against the store limit.

A real StudioController on a real imported CSV store project; the real planner is wrapped by a spy that records
the keywords of every call and still runs the real plan.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from analytics_studio.store import pq_plan
from tests.store_column_step_support import FIXTURES, HEADERS, ROWS, remove, assert_unchanged, make_controller, no_blocking_dialogs, qapp, snapshot
from tests.test_controller_store_keep_rows import keep_top, remove_top

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
STORE_RANGE_TEXT = "Transformation step 1 needs a whole number from 0 to 1,000,000."


def _spy(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []
    real = pq_plan.plan_step

    def spy(table_name: str, headers: Any, step: dict[str, Any], **kwargs: Any) -> Any:
        seen.append({"op": step.get("op"), "count": step.get("count"), "kwargs": dict(kwargs)})
        return real(table_name, headers, step, **kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", spy)
    return seen


@pytest.mark.parametrize("command", [keep_top, remove_top])
@pytest.mark.parametrize("count", [0, 1, 3, 100_000, len(ROWS) + 5])
def test_every_row_step_is_planned_with_the_store_limit_and_the_row_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: Any, count: int
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        seen = _spy(monkeypatch)
        types = dict(controller._active_store_candidate.model_types)
        assert command(controller, sid, count) is True, controller.statusMessage
        row_calls = [c for c in seen if c["op"] in ("keep_top_rows", "remove_top_rows")]
        assert len(row_calls) == 2, f"expected the pre-check and the job to plan once each, saw {row_calls}"
        for call in row_calls:
            assert call["kwargs"] == {"max_count": pq_plan.STORE_MAX_ROWS, "row_count": len(ROWS), "types": types}, call
    finally:
        controller._close_project_store()


def test_a_column_step_is_still_planned_with_no_row_keywords(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        seen = _spy(monkeypatch)
        types = dict(controller._active_store_candidate.model_types)
        assert remove(controller, sid, HEADERS[-1]) is True, controller.statusMessage
        assert seen and all(c["kwargs"] == {"types": types} for c in seen), seen
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("method", ["keepTopStoreRows", "removeTopStoreRows"])
@pytest.mark.parametrize("bad", [-1, -5, "-5", -100_001])
def test_a_negative_count_on_a_small_store_table_names_the_store_limit(tmp_path: Path, method: str, bad: Any) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        assert getattr(controller, method)(sid, bad) is False
        assert controller.statusMessage == STORE_RANGE_TEXT, controller.statusMessage
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()
