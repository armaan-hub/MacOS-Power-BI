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


@pytest.fixture(scope="module")
def with_blanks(tmp_path_factory):
    regions = REGIONS + [""]
    rows = [[regions[i % 8], f"C{i % 4}", "1", "1"] for i in range(800)]
    return pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], rows)


@pytest.mark.parametrize("shape,expected", [("any_of_text_and_blank", 400.0), ("equals_or_equals", 500.0)])
def test_shapes_the_large_table_filters_by_rows_ignore_case(with_blanks, shape, expected):
    app, memory, large = with_blanks
    for c in (memory, large):
        sweep.reset(c)
        sweep.add(c, "gauge", [("Value", "Amount")])
        table = c._active_model_table_id()
        if shape == "any_of_text_and_blank":
            assert c.addPageMultiValueFilter(table, "Region", "is_any_of", json.dumps(["EAST", ""])), c.statusMessage
        else:
            assert c.addPageFilterRule(table, "Region", "equals", "EAST", "equals", "west", "or"), c.statusMessage
        assert sweep.settle(app, c, sweep.getter("gauge"))["value"] == expected
