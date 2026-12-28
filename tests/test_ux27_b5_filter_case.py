"""UX27.B5 OI-203: a report filter "is" / "is any of" on text ignores upper and lower case, as Power BI does."""
import json
from pathlib import Path

import pytest

from test_ux19_a3_large import pair, sweep

PBI = json.loads((Path(__file__).with_name("ux27_b5_pbi_fixtures.json")).read_text())["OI-203"]["answer"]
REGIONS = ["East", "east", "West", "EAST", "North", "west", "South"]
ROWS = [[REGIONS[i % 7], f"C{i % 4}", "1", "1"] for i in range(700)]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], ROWS)


def shown(both, vtype, operator, value):
    app, memory, large = both
    out = []
    for c in (memory, large):
        sweep.reset(c)
        sweep.add(c, vtype, [("Value", "Amount")] if vtype == "gauge" else [("X-axis", "Region"), ("Y-axis", "Amount")])
        if operator == "is_any_of":
            assert c.addPageMultiValueFilter(c._active_model_table_id(), "Region", operator, json.dumps(value)), c.statusMessage
        else:
            assert c.addPageFilterRule(c._active_model_table_id(), "Region", operator, value, "", "", "and"), c.statusMessage
        got = sweep.settle(app, c, sweep.getter(vtype))
        out.append(got["value"] if vtype == "gauge" else sorted((r["label"], r["value"]) for r in got))
    return out


@pytest.mark.parametrize("operator,value,expected", [
    ("equals", "EAST", PBI["equals EAST"]), ("is_any_of", ["EAST", "west"], PBI["in EAST, west"]),
])
def test_the_total_ignores_case(both, operator, value, expected):
    memory, large = shown(both, "gauge", operator, value)
    assert memory == large == expected * 100, (memory, large)


def test_other_operators_keep_case(both):
    assert shown(both, "gauge", "contains", "EA")[0] == 0.0
    assert shown(both, "gauge", "not_equals", "EAST")[0] == 700.0
