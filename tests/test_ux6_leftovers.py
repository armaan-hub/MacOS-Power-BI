"""UX6.1: the gaps UX5 left open (CL and CG rows). Each test failed on fix37 before its fix.

Expected values come from a named Power BI rule or are computed in plain Python from the synthetic rows, never from the code under test.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux6 leftovers"])


# ---- CL-006 / CL-020: the formula bar after a Changed Type ----

@pytest.mark.parametrize("aggregation", [
    {"operation": "sum", "column": "Qty", "new_name": "Total"},
    {"operation": "average", "column": "Qty", "new_name": "Total"},
    {"operation": "count_rows", "new_name": "Rows"},
])
def test_group_by_after_changed_type_has_an_m_formula(aggregation) -> None:
    """CL-006 / CL-020. Group By after a Changed Type to a number: the writer adds `type number` from the column type, the parsed step then
    carried an m_type the saved step lacked, and the round-trip probe said "The editor would change this step" (the formula bar read
    "M formula unavailable"). Power BI shows the step's M text ((from docs, not measured))."""
    from analytics_studio.power_query_m import m_compatibility_issues, steps_to_m_script

    steps = [
        {"op": "promote_headers"},
        {"op": "transform_column_types", "columns": [["Qty", "whole_number"]]},
        {"op": "group_by", "columns": ["Region"], "aggregations": [aggregation]},
    ]
    types = {"Region": "text", "Qty": "text"}
    assert m_compatibility_issues(steps, initial_column_types=types, query_name="Q") == []
    assert "Table.Group" in steps_to_m_script(steps, "Q", initial_column_types=types)
