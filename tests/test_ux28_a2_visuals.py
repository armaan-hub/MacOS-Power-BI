"""UX28.A2: visuals and filters. Expected values are plain Python on the synthetic rows."""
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
