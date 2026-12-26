"""The DEFAULT M work budget on every test of the tests/test_m_*.py files (LIM1 test 9; UX21.B3 OI-435).

tests/conftest.py imports the fixture, so it is active in the main run (before, test_m_budget.py ran all these files a
second time in a child run). A query past a limit raises EvaluationLimit and its test fails. test_m_budget.py keeps its
own small limits and is left out. When ``LIM1_METER_FILE`` is set, each test appends the counters it used (steps, items,
characters). ``LIM1_STEPS`` lowers the step limit (never raises it): the planted break.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent


def budget_files() -> list[Path]:
    return sorted(path for path in TESTS.glob("test_m_*.py") if path.name != "test_m_budget.py")


def applies(path: Path) -> bool:
    path = Path(path)
    return (path.name.startswith("test_m_") and path.suffix == ".py" and path.name != "test_m_budget.py"
            and path.parent.resolve() == TESTS)


@pytest.fixture(autouse=True)
def _lim1_default_budget(request):
    if not applies(request.node.path):
        yield
        return
    from analytics_studio.m_engine import budget as B

    meter = os.environ.get("LIM1_METER_FILE")
    lowered = os.environ.get("LIM1_STEPS")
    with B.limit(steps=min(int(lowered), B.STEP_BASE) if lowered else None) as used:
        try:
            yield
        finally:
            if meter:
                with open(meter, "a", encoding="utf-8") as handle:
                    handle.write(f"{used.steps} {used.items} {used.chars}\n")
