"""pytest plugin for LIM1 test 9: every test runs with the DEFAULT M work budget active.

Loaded only by test_m_budget.py in a child pytest run (``-p m_budget_plugin``). The normal suite calls the engine with
no budget, so it cannot show that ordinary saved answers fit the default limits. With this plugin, a query that goes
past a limit raises EvaluationLimit, the test errors, and the child run fails. When ``LIM1_METER_FILE`` is set, each
test appends the counters it used (steps, items, characters) so the largest counts can be reported.
"""

from __future__ import annotations

import os

import pytest

from analytics_studio.m_engine import budget as B


@pytest.fixture(autouse=True)
def _lim1_default_budget():
    meter = os.environ.get("LIM1_METER_FILE")
    with B.limit() as used:
        try:
            yield
        finally:
            if meter:
                with open(meter, "a", encoding="utf-8") as handle:
                    handle.write(f"{used.steps} {used.items} {used.chars}\n")
