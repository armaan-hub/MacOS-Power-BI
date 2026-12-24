"""UX15.4: Model view, column ribbon, Manage relationships, in-memory distinct count. Expected values: plain Python."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

DC_HEADERS = ["Group", "Score", "Code", "Qty", "Amount"]  # the sweep measures read Qty and Amount
SCORES = ["1", "1.0", "2.5", "-0.0", "0", "", "3"]
CODES = ["1", "1.0", "a", "A", "0", "", "-0.0"]


@pytest.fixture(scope="module")
def numbers(tmp_path_factory):
    saved = sweep.HEADERS
    sweep.HEADERS = DC_HEADERS
    try:
        rows = [["g", SCORES[i % 7], CODES[i % 7], "1", "1"] for i in range(70)]
        yield sweep.build_controllers(tmp_path_factory.mktemp("ux15dc"), rows)
    finally:
        sweep.HEADERS = saved


# OI-261: a number column counts numbers; a text column counts texts (ASCII case folded) as before
@pytest.mark.parametrize("column,want", [
    ("Score", len({float(v) if v else None for v in SCORES})),
    ("Code", len({v.lower() for v in CODES})),
])
def test_in_memory_distinct_count(numbers, column, want):
    _app, memory, _store = numbers
    assert memory._project["model"]["tables"][0]["column_types"]["Score"] != "text"
    assert memory._project["model"]["tables"][0]["column_types"]["Code"] == "text"
    name = f"Distinct {column}"
    assert memory.create_measure(name, f"DISTINCTCOUNT(sales[{column}])"), memory.statusMessage
    sweep.reset(memory)
    sweep.add(memory, "card", [("Fields", f"__dax_measure__:{name}")])
    assert sweep.getter("card")(memory)["value"] == str(want)


def test_in_memory_matrix_distinct_count_of_numbers(numbers):
    _app, memory, _store = numbers
    sweep.reset(memory)
    sweep.add(memory, "matrix", [("Rows", "Group"), ("Values", "Score")], agg={("Values", "Score"): "distinctcount"})
    data = memory.visualMatrixData("v")
    want = len({float(v) for v in SCORES if v})  # the matrix count skips blank
    assert data["rows"][0]["values"][-1] == str(want), data


# OI-254: every refusal a user reads says "large tables"
def test_no_refusal_says_store_tables():
    from analytics_studio.store import pq_plan

    texts = {name: value for name, value in vars(pq_plan).items() if name.endswith("_TEXT") and isinstance(value, str)}
    assert "large tables" in texts["NUMERIC_FILTER_CONVERTED_TEXT"]
    assert not [name for name, value in texts.items() if "store table" in value.lower()]
