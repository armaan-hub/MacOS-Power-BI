"""UX28.A2: visuals and filters. Expected values are plain Python on the synthetic rows."""
import pytest

from test_ux19_a3_large import drawn, pair, sweep

# 900 rows, days cycle "2026-01-02", "" and "abc": 300 rows of one day in January, 600 Null or failed cells
DAY_ROWS = [[["2026-01-02", "", "abc"][i % 3], "R", "1", "1"] for i in range(900)]


def test_a_converted_date_with_blank_and_failed_cells_groups_the_same_on_both_tables(tmp_path_factory):
    both = pair(tmp_path_factory, ["Day", "Region", "Amount", "Qty"], DAY_ROWS, [("Day", "date")])
    memory, store = drawn(
        both, lambda c: sweep.add(c, "matrix", [("Rows", "Region"), ("Columns", "Day"), ("Values", "Amount")]),
        lambda c: c.visualMatrixData("v"))
    for data in (memory, store):
        assert data["columns"] == ["Region", "Jan", "(null)"]
        assert data["rows"][0]["values"] == ["R", "300", "600"]
    memory, store = drawn(
        both, lambda c: sweep.add(c, "matrix", [("Rows", "Day"), ("Values", "Amount")]),
        lambda c: c.visualMatrixData("v"))
    for data in (memory, store):
        assert [row["values"] for row in data["rows"]] == [["Jan", "300"], ["(null)", "600"]]
    memory, store = drawn(
        both, lambda c: sweep.add(c, "column", [("X-axis", "Day"), ("Y-axis", "Amount")]), lambda c: c.visualSeries("v"))
    for data in (memory, store):
        assert [(point["label"], point["value"]) for point in data] == [("Jan", 300.0), ("(Blank)", 600.0)]


def test_a_date_in_matrix_columns_fills_the_cells_of_a_measure(tmp_path_factory):
    days = ["2026-01-02", "2026-02-03", "2026-02-04"]
    rows = [[days[i % 3], "R", "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Day", "Region", "Amount", "Qty"], rows, [("Day", "date")])
    for controller in both[1:]:
        name = controller._project["model"]["tables"][0]["name"]
        assert controller.create_measure("Days sum", f"SUM('{name}'[Amount])"), controller.statusMessage
    memory, store = drawn(
        both, lambda c: sweep.add(c, "matrix", [("Rows", "Region"), ("Columns", "Day"), ("Values", "__dax_measure__:Days sum")]),
        lambda c: c.visualMatrixData("v"))
    for data in (memory, store):
        assert data["columns"] == ["Region", "Jan", "Feb"]  # plain Python: 300 January rows, 600 February rows
        assert data["rows"][0]["values"] == ["R", "300", "600"]


@pytest.mark.parametrize("chart,gone", [("column", "X-axis"), ("pie", "Y-axis")])
def test_a_bookmark_does_not_bring_back_a_pick_the_visual_cannot_show(tmp_path_factory, chart, gone):
    rows = [[f"R{i % 3}", f"C{i % 5}", "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], rows)
    axis = "Legend" if chart == "pie" else "X-axis"
    for controller in both[1:]:
        sweep.reset(controller)
        sweep.add(controller, chart, [(axis, "Region"), ("Y-axis", "Amount")], title="s")
        sweep.add(controller, "card", [("Fields", "Amount")], title="total")
        controller.selectVisual("")
        controller.toggle_cross_filter("s", "R1")
        mark = controller.addBookmark()
        controller.selectVisual("s")
        for name in list(controller._active_page()["visuals"][0]["fields"][gone]):
            controller.remove_field_from_well(gone, name)
        controller.selectVisual("")
        assert controller.applyBookmark(mark)
        assert not controller._cross_filters
        card = sweep.settle(both[0], controller, lambda c: c.visualCardData("total"))
        assert card["value"] == "900"  # plain Python: all 900 rows of 1


@pytest.mark.parametrize("values", [1500, 5000])
def test_a_working_between_slicer_leaves_no_refusal_in_the_status(tmp_path_factory, values):
    rows = [[str(i % values), "R", "1", "1"] for i in range(max(3000, values))]
    app, _memory, large = pair(tmp_path_factory, ["M", "Region", "Amount", "Qty"], rows)
    sweep.reset(large)
    sweep.add(large, "slicer", [("Fields", "M")], title="s", props={"slicerStyle": "Between"})
    sweep.add(large, "card", [("Fields", "Amount")], title="total")
    shown = sweep.settle(app, large, lambda c: c.slicerSettings("s"))
    assert (shown["lowText"], shown["highText"]) == ("0", str(values - 1))
    assert "different values" not in large.statusMessage and "groups" not in large.statusMessage
    assert large.set_slicer_range("s", "0", "9")
    card = sweep.settle(app, large, lambda c: c.visualCardData("total"))
    assert card["value"] == str(sum(1 for r in rows if int(r[0]) <= 9))
    assert "different values" not in large.statusMessage and "groups" not in large.statusMessage


@pytest.mark.parametrize("chart", ["ribbon", "stackedColumn", "column"])
def test_export_with_an_all_blank_legend_names_the_value_column(tmp_path_factory, chart, tmp_path):
    rows = [[f"R{i % 3}", "", "1", "2"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    for index, controller in enumerate(both[1:]):
        sweep.reset(controller)
        sweep.add(controller, chart, [("X-axis", "Region"), ("Legend", "E"), ("Y-axis", "Amount"), ("Y-axis", "Qty")])
        sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))
        out = tmp_path / f"{index}.csv"
        assert controller.export_visual_data_path("v", out)
        lines = out.read_text(encoding="utf-8-sig").splitlines()
        header = lines[0].split(",")
        assert header[:2] == ["Region", "Amount"] and "" not in header, header
        assert lines[1].split(",")[:2] == ["R0", "300"]  # plain Python: 300 rows of 1


@pytest.mark.parametrize("chart", ["funnel", "treemap"])
def test_a_bookmark_keeps_the_pick_of_a_chart_that_draws_row_counts(tmp_path_factory, chart):
    rows = [[f"R{i % 3}", f"C{i % 5}", "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "City", "Amount", "Qty"], rows)
    for controller in both[1:]:
        sweep.reset(controller)
        sweep.add(controller, chart, [("X-axis", "Region"), ("Y-axis", "Amount")], title="s")
        sweep.add(controller, "card", [("Fields", "Amount")], title="total")
        controller.selectVisual("")
        controller.toggle_cross_filter("s", "R1")
        mark = controller.addBookmark()
        controller.selectVisual("s")
        for name in list(controller._active_page()["visuals"][0]["fields"]["Y-axis"]):
            controller.remove_field_from_well("Y-axis", name)
        controller.selectVisual("")
        assert controller.applyBookmark(mark)
        assert controller._cross_filters
        card = sweep.settle(both[0], controller, lambda c: c.visualCardData("total"))
        assert card["value"] == "300"  # plain Python: 300 of the 900 rows are R1, Amount 1 each


@pytest.mark.parametrize("chart", ["column", "stackedColumn", "treemap"])
def test_an_export_with_an_all_blank_legend_writes_every_value_column(tmp_path_factory, tmp_path, chart):
    rows = [[f"R{i % 3}", "", "1", "2"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    # plain Python: 300 rows of each region, Amount 1 and Qty 2 each
    right = ["Region,Amount,Qty", "R0,300,600", "R1,300,600", "R2,300,600"]
    for size, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)  # the large table refuses the all-blank column as Legend, so it exports without it
        sweep.add(controller, chart, [("X-axis", "Region"), ("Legend", "E"), ("Y-axis", "Amount"), ("Y-axis", "Qty")])
        sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))
        out = tmp_path / f"{size}.csv"
        assert controller.export_visual_data_path("v", str(out)), controller.statusMessage
        assert out.read_text(encoding="utf-8-sig").splitlines() == right, size


def test_a_treemap_export_with_an_all_blank_legend_and_no_value_writes_the_categories(tmp_path_factory, tmp_path):
    rows = [[f"R{i % 3}", "", "1", "2"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], rows)
    right = ["Region,Value", "R0,300", "R1,300", "R2,300"]  # plain Python: 300 rows of each region
    for size, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        sweep.add(controller, "treemap", [("X-axis", "Region"), ("Legend", "E")])
        sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))
        out = tmp_path / f"{size}.csv"
        assert controller.export_visual_data_path("v", str(out)), controller.statusMessage
        assert out.read_text(encoding="utf-8-sig").splitlines() == right, size
