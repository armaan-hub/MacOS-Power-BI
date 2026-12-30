"""UX31.A2: steps of a large table. Expected cells are written by hand from the step's rule."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from ux28_b4_large_pair import column, pair, settle


def _convert(cells: list[str], kind: str):
    app, small, large = pair("Q,c\n" + "".join(f'{i},"{c}"\n' for i, c in enumerate(cells)))
    out = []
    for controller in (small, large):
        ok = controller.setColumnType("c", kind)
        settle(app, controller)
        assert ok, controller.statusMessage
        out.append((controller._active_column_type_map()["c"], column(app, controller, "c"), controller.statusMessage))
    return out


def _texts(cells):
    return ["" if c is None else str(c) for c in cells]


# OI-755 rest: every odd cell the small table converts keeps its answer on a large table.
@pytest.mark.parametrize("cells, kind, expected", [
    (["7.", "8", ""], "whole_number", ["7", "8", ""]),
    ([".5", "8", ""], "whole_number", ["0", "8", ""]),
    (["0.0000001", "8", ""], "whole_number", ["0", "8", ""]),
    (["1e30", "8", ""], "whole_number", ["", "8", ""]),
    (["-1e30", "8", ""], "whole_number", ["", "8", ""]),
    (["1234.5", "8", ""], "whole_number", ["1234", "8", ""]),
    (["2026-01-05T10:00", "2026-01-06 10:00:00", "abc", ""], "datetime",
     ["2026-01-05T10:00:00", "2026-01-06T10:00:00", "", ""]),
    (["2026-01-05 10:00:00.1234567", "2026-01-06 10:00:00", "abc", ""], "datetime",
     ["2026-01-05T10:00:00.123456", "2026-01-06T10:00:00", "", ""]),  # OI-784: keeps six digits (OI-569)
    (["20260105", "Jan 5 2026", "abc", ""], "date", ["2026-01-05", "2026-01-05", "", ""]),
    (["true\t", "FALSE", "abc", ""], "boolean", ["TRUE", "FALSE", "", ""]),
])
def test_an_odd_cell_the_small_table_converts_keeps_its_answer(cells, kind, expected):
    (small_type, _, _), (large_type, large_cells, message) = _convert(cells, kind)
    assert (small_type, large_type) == (kind, kind), message
    assert _texts(large_cells) == expected


def test_a_number_too_large_for_a_whole_number_is_counted_as_a_failed_cell():
    (_, _, small_message), (large_type, _, large_message) = _convert(["1e30", "8", ""], "whole_number")
    assert large_type == "whole_number"
    assert "1 " in large_message and "could not" in large_message, (small_message, large_message)


# OI-786: the Data view of a large table shows a converted date/time with a space; the stored cell keeps its T.
def test_a_converted_date_time_is_shown_with_a_space_and_stored_with_a_t():
    cells = ["2026-01-05 08:30:00", "2026-01-05 08:30:00.25", "2026-01-06 10:00:00+04:00", "abc"]
    app, _, large = pair("Q,c\n" + "".join(f"{i},{c}\n" for i, c in enumerate(cells)))
    assert large.setColumnType("c", "datetime"), large.statusMessage
    settle(app, large)
    view = large.dataModel
    assert [view.data(view.index(i, 1)) for i in range(view.rowCount())] == [
        "2026-01-05 08:30:00", "2026-01-05 08:30:00.250000", "2026-01-06 10:00:00+04:00", ""]
    assert column(app, large, "c")[0] == "2026-01-05T08:30:00"


# OI-760: one number in two spellings converts on a large table and a slicer shows one item for it.
@pytest.mark.parametrize("cells, items", [
    (["1e3", "1000", "1000", "abc"], 1), (["-0", "0", ".5", "abc"], 2), (["0.0000001", "0.00000010", "1", "abc"], 2),
])
def test_one_number_in_two_spellings_converts_and_is_one_slicer_item(cells, items):
    from test_ux19_a3_large import sweep

    app, small, large = pair("V,Qty\n" + "".join(f"{c},1\n" for c in cells))
    for controller in (small, large):
        assert controller.setColumnType("V", "decimal_number"), controller.statusMessage
        settle(app, controller)
    assert _texts(column(app, large, "V")) == _texts(column(app, small, "V")), large.statusMessage
    sweep.reset(large)
    sweep.add(large, "slicer", [("Fields", "V")])
    labels = sweep.settle(app, large, lambda c: [item["label"] for item in c.slicerItems("v", "")])
    assert len([x for x in labels if x not in ("", "<blank>", "(Blank)", "(null)")]) == items, labels


# OI-763: the refusals that stay name the column, the first such cell and what to do.
@pytest.mark.parametrize("cell", ["1e30", "1e-30"])
@pytest.mark.parametrize("step", ["sort", "filter"])
def test_a_number_outside_the_exact_range_is_refused_in_words_that_name_it(cell, step):
    app, _, large = pair(f"q,c\n0,5\n1,{cell}\n2,2\n")
    assert large.setColumnType("c", "decimal_number"), large.statusMessage
    settle(app, large)
    sid = large._active_source_id
    if step == "sort":
        large.sortStoreRows(sid, "c", "asc")
    else:
        large.filterStoreRows(sid, "c", "greater_than", "3")
    settle(app, large)
    stored = column(app, large, "c")[1]
    assert f"Column 'c', row 2 holds '{stored}': remove or replace it first." in large.statusMessage
    assert column(app, large, "q") == ["0", "1", "2"] or column(app, large, "q") == [0, 1, 2]


def test_a_sort_of_a_column_with_failed_cells_names_the_first_row():
    app, _, large = pair("q,c\n0,5\n1,abc\n2,xyz\n")
    assert large.setColumnType("c", "decimal_number"), large.statusMessage
    settle(app, large)
    large.sortStoreRows(large._active_source_id, "c", "asc")
    settle(app, large)
    assert large.statusMessage.endswith("Replace or remove the errors first. The first one is in row 2.")


# OI-787: "greater than" and the like on a date/time column of a large table filter by the moment.
@pytest.mark.parametrize("operator, kept", [
    ("greater_than", [2]), ("greater_than_or_equal", [1, 2]), ("less_than", [0]), ("less_than_or_equal", [0, 1]),
])
def test_a_number_comparison_on_a_date_time_column_filters_by_the_moment(operator, kept):
    app, _, large = pair("q,c\n0,2026-01-05 08:00:00\n1,2026-01-06 00:00:00\n2,2026-01-07 08:00:00\n3,\n")
    large.filterStoreRows(large._active_source_id, "c", operator, "2026-01-06 00:00:00")
    settle(app, large)
    assert [int(q) for q in column(app, large, "q")] == kept, large.statusMessage


# OI-755: a number cell with a thousands comma and a no-break space is summed on a large table too.
@pytest.mark.parametrize("cell", ["1,000\u00a0", "\u00a01,000", "1000\u00a0"])
def test_a_number_cell_with_a_no_break_space_is_in_a_large_sum(cell):
    from test_ux19_a3_large import sweep

    app, small, large = pair(f'G,Q,A\nx,1,"{cell}"\ny,1,5\n')
    for controller in (small, large):
        sweep.reset(controller)
        sweep.add(controller, "card", [("Fields", "A")], title="k", agg={("Fields", "A"): "sum"})
        assert str(sweep.settle(app, controller, lambda c: c.visualCardData("k")).get("value")) == "1,005"


# OI-787: a DATE column too, with the value read as the small table reads it; anything else is refused in words.
@pytest.mark.parametrize("kind", ["date", "datetime"])
def test_a_typed_date_compares_on_a_date_column(kind):
    app, _, large = pair("q,c\n0,2026-01-04\n1,2026-01-05\n2,2026-01-06\n3,\n")
    assert large.setColumnType("c", kind), large.statusMessage
    settle(app, large)
    for value in ("abc", "next week"):
        assert not large.filterStoreRows(large._active_source_id, "c", "greater_than", value)
        assert "Column 'c'" in large.statusMessage and "type a date" in large.statusMessage
    large.filterStoreRows(large._active_source_id, "c", "greater_than", "1/5/2026")
    settle(app, large)
    assert [int(q) for q in column(app, large, "q")] == [2], large.statusMessage


def test_a_date_comparison_on_a_column_with_a_failed_cell_is_refused():
    app, _, large = pair("q,c\n0,2026-01-04\n1,2026-01-06\n2,abc\n")
    assert large.setColumnType("c", "date"), large.statusMessage
    settle(app, large)
    large.filterStoreRows(large._active_source_id, "c", "greater_than", "2026-01-05")
    settle(app, large)
    assert len(column(app, large, "q")) == 3 and "'c'" in large.statusMessage, large.statusMessage


# OI-755: a DATE column to Date/time takes the typed date, also for a cell written another way.
def test_a_date_column_to_date_time_keeps_a_compact_date():
    app, small, large = pair("Q,c\n0,2026-01-05\n1,2026-01-06\n2,2026-01-07\n3,20260108\n4,\n")
    assert large._active_column_type_map()["c"] == "date"
    for controller in (small, large):
        assert controller.setColumnType("c", "datetime"), controller.statusMessage
        settle(app, controller)
    assert _texts(column(app, large, "c")) == [
        "2026-01-05T00:00:00", "2026-01-06T00:00:00", "2026-01-07T00:00:00", "2026-01-08T00:00:00", ""]
