"""UX20.B3 OI-434 / OI-335: checks of the two hunt tools (expected values written here by hand)."""
from tools import chart_option_hunt as charts
from tools import pq_ribbon_hunt as ribbon


def _axis(labels, categories):
    readout = {"show_x_title": True, "x_title": "Category", "axis_labels": labels}
    return charts.check_axis(readout, {name: 1.0 for name in categories}, "Category", "Value1")[1]


def test_a_cut_blank_label_is_the_blank_category():
    assert _axis(["Bikes", "(Bla\u2026"], ["Bikes", ""]) == []
    assert _axis(["Bikes", "(Bla..."], ["Bikes", ""]) == []


def test_a_cut_label_that_starts_two_categories_is_a_difference():
    assert _axis(["Comp\u2026"], ["Compass", "Components"]) == ["axis label 'Comp\u2026' is the start of 2 categories"]


def test_thinned_combo_labels_are_compared():
    check = charts.check_data_labels("lineClusteredColumn", ["10", "20", "3"], {"a": 10.0, "b": 20.0},
                                     {"a": 3.0, "b": 4.0}, 30.0, 30.0)
    assert (check["compared"], check["unmatched"], check["not_compared"]) == (3, [], [])
    assert check["thinned"] == "3 of 4 data labels drawn"
    wrong = charts.check_data_labels("lineClusteredColumn", ["10", "99"], {"a": 10.0, "b": 20.0},
                                     {"a": 3.0, "b": 4.0}, 30.0, 30.0)
    assert wrong["unmatched"] == ["99"]


def test_seven_zero_decimals_in_a_time_are_not_a_difference():
    assert ribbon.same_cell({"v": "13:45:30", "t": "time"}, ("time", "13:45:30.0000000"))
    assert ribbon.same_cell({"v": "2026-01-05T10:00:00", "t": "datetime"}, ("datetime", "2026-01-05T10:00:00.0000000"))
    assert ribbon.same_cell({"v": "2026-01-05 10:00:00+04:00", "t": "datetimezone"},
                            ("datetimezone", "2026-01-05T10:00:00.0000000+04:00"))
    assert not ribbon.same_cell({"v": "13:45:30", "t": "time"}, ("time", "13:45:30.5000000"))


def test_a_pie_slice_of_six_percent_or_more_needs_its_label():
    shares = {"a": 50.0, "b": 30.0, "c": 15.0, "d": 5.0}
    one = charts.check_data_labels("pie", ["50%"], shares, None, 100.0, 100.0)
    assert one["missing"] == ["no label for the 30% slice", "no label for the 15% slice"]
    assert charts.check_data_labels("pie", ["50%", "30%", "15%"], shares, None, 100.0, 100.0)["missing"] == []


def test_thinned_combo_labels_below_half_are_a_difference():
    columns = {f"c{i}": float(i) for i in range(1, 8)}
    lines = {f"c{i}": float(100 + i) for i in range(1, 8)}
    one = charts.check_data_labels("lineClusteredColumn", ["1"], columns, lines, 28.0, 28.0)
    assert one["missing"] == ["only 1 of 14 data labels drawn, at least 7 expected"]
    seven = charts.check_data_labels("lineClusteredColumn", [str(i) for i in range(1, 8)], columns, lines, 28.0, 28.0)
    assert seven["missing"] == []


def test_scatter_panel_points_are_counted_from_the_rows():
    rows = [{"p": "x", "d": "a", "u": "1", "v": "2"}, {"p": "x", "d": "a", "u": "3", "v": "4"},
            {"p": "x", "d": "b", "u": "1", "v": "1"}, {"p": "", "d": "a", "u": "1", "v": "1"},
            {"p": "y", "d": "a", "u": "", "v": ""}]
    want = {"x": 2, "": 1}
    assert charts.scatter_panel_points(rows, "p", "d", "u", "v") == want
    assert charts.check_panel_points({"x": 2, "(Blank)": 1}, want) == []
    assert charts.check_panel_points({"x": 1, "(Blank)": 1}, want) == ["panel 'x' draws 1 points, expected 2"]
