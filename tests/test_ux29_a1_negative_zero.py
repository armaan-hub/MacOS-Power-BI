"""UX29.A1 OI-748: after Change Type, a large table groups -0 and 0 as the one number the small table holds."""
import pytest

from test_ux19_a3_large import pair, sweep

CELLS = {"failed": ["0", "-0", "-0", "abc", "2"], "clean": ["0", "-0", "-0", "2"]}


@pytest.mark.parametrize("cells", list(CELLS))
def test_negative_zero_is_one_item_and_one_bar(tmp_path_factory, cells):
    values = CELLS[cells]
    rows = [[values[i % len(values)], "R", "1", "1"] for i in range(900)]
    zeros = sum(row[0] in ("0", "-0") for row in rows)  # plain Python: -0 and 0 are one number
    both = pair(tmp_path_factory, ["V", "Region", "Amount", "Qty"], rows, [("V", "decimal_number")])
    for size, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        sweep.add(controller, "slicer", [("Fields", "V")], title="s")
        sweep.add(controller, "column", [("X-axis", "V"), ("Y-axis", "Amount")], title="col")
        sweep.add(controller, "card", [("Fields", "Amount")], title="total")
        items = [item["label"] for item in sweep.settle(both[0], controller, lambda c: c.slicerItems("s", ""))]
        found = [label for label in items if label in ("0", "-0")]
        assert len(found) == 1, (size, items)
        bars = sweep.settle(both[0], controller, lambda c: c.visualSeries("col"))
        assert [row["value"] for row in bars if row["label"] in ("0", "-0")] == [zeros], size
        controller.selectVisual("")
        controller.toggle_cross_filter("s", found[0])
        card = sweep.settle(both[0], controller, lambda c: c.visualCardData("total"))
        assert card["value"] == f"{zeros:,}", size


def test_a_number_column_typed_by_the_import_keeps_its_spellings_on_both(tmp_path_factory):
    rows = [[["0", "-0", "2", "-0.0"][i % 4], "R", "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["V", "Region", "Amount", "Qty"], rows)
    shown = []
    for controller in both[1:]:
        sweep.reset(controller)
        sweep.add(controller, "slicer", [("Fields", "V")])
        shown.append([item["label"] for item in sweep.settle(both[0], controller, lambda c: c.slicerItems("v", ""))])
    assert shown[0] == shown[1]


# cells (one more cell fails the Change Type), the label of a list, the label of a bar: UX30 NUMBER RULE, the text of the
# number whatever the row order (plain Decimal; -0 is "0" as the saved answer UX30_A1_2_dax_out.json "items")
SPELLINGS = [(["2.5", "2.50"], "2.5", "2.5"), (["2.50", "2.5"], "2.5", "2.5"), (["-0", "0"], "0", "0"),
             (["0", "-0"], "0", "0"), (["1.5e1", "15.0"], "15", "15"), (["15.0", "15"], "15", "15")]


@pytest.mark.parametrize("cells, listed, barred", SPELLINGS, ids=["-".join(case[0]) for case in SPELLINGS])
def test_one_number_in_two_spellings_is_labelled_alike_on_both_sizes(tmp_path_factory, cells, listed, barred):
    """UX29.A3 OI-761."""
    rows = [[cell, "R", "1", "1"] for cell in cells + ["abc"]]
    both = pair(tmp_path_factory, ["V", "Region", "Amount", "Qty"], rows, [("V", "decimal_number")])
    for size, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        sweep.add(controller, "slicer", [("Fields", "V")], title="s")
        sweep.add(controller, "column", [("X-axis", "V"), ("Y-axis", "Amount")], title="col")
        items = [item["label"] for item in sweep.settle(both[0], controller, lambda c: c.slicerItems("s", ""))]
        assert [label for label in items if label not in ("", "(null)", "(Null)", "(Blank)")] == [listed], size
        bars = sweep.settle(both[0], controller, lambda c: c.visualSeries("col"))
        assert [row["label"] for row in bars if row["label"] != "(Blank)"] == [barred], size
