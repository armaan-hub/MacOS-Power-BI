"""UX31.B1: the multi-row card and its export. Expected values are plain Python over the rows."""
from __future__ import annotations

import csv
from decimal import Decimal

import pytest

import test_ux11_store_relationship as star
from test_ux11_store_relationship import app  # noqa: F401
from test_ux29_a3_two_tables import make, number

EMPTY = ["C9", "", "UK", "g", "7"]
SPACES = ["C10", "   ", "UK", "g", "11"]
MEASURES = {"Mixed": "SUM(customers[Credit]) + SUM(sales[Amount])", "Am": "SUM(sales[Amount])"}


def blank_group(measure: str) -> Decimal:
    """(Blank) = the sales without a known segment, and for Mixed also the credit of customers with a blank Segment."""
    segment = {row[0].casefold(): row[1] for row in star.CUSTOMERS[1:]}
    total = sum(Decimal(row[2]) for row in star.SALES if not segment.get(row[0].casefold(), "").strip())
    if measure == "Mixed":
        total += sum(Decimal(row[4]) for row in star.CUSTOMERS[1:] if not row[1].strip())
    return total


def model_with(app, folder, size: str, monkeypatch, extra):  # noqa: F811
    monkeypatch.setattr(star, "CUSTOMERS", [*star.CUSTOMERS, *extra])
    controller = make(app, folder, size, True)
    home = star.ids(controller)[0]
    controller.selectTable(star.table_source(controller, "sales"))
    for name, expression in MEASURES.items():
        assert controller.create_measure(name, expression, home_table_id=home), controller.statusMessage
    return controller


def cards(app, controller, title: str, fields) -> dict[str, list[str]]:  # noqa: F811
    star.add(controller, "multiRowCard", title, [("Fields", table, field) for table, field in fields])
    data = star.pump(app, controller, lambda c: c.visualCardData(title))
    assert data.get("kind") == "multiRow" and data["rows"], data
    return {row["title"]: [cell["value"] for cell in row["cells"]] for row in data["rows"]}


@pytest.mark.parametrize("extra", [[EMPTY], [EMPTY, SPACES], [SPACES]], ids=["empty", "empty-and-spaces", "spaces"])
@pytest.mark.parametrize("size,measure", [("memory", "Mixed"), ("memory", "Am"), ("large", "Am")])
def test_oi803_the_blank_card_counts_the_blank_segment_and_the_unmatched_rows(app, tmp_path, monkeypatch, size, measure, extra):  # noqa: F811
    controller = model_with(app, tmp_path, size, monkeypatch, extra)
    try:
        found = cards(app, controller, "cards", [("customers", "Segment"), ("sales", f"__dax_measure__:{measure}")])
        assert number(found["(Blank)"][0]) == blank_group(measure)
        retail = sum(Decimal(row[2]) for row in star.SALES if star.by_segment(row) == "Retail")
        assert number(found["Retail"][0]) == retail + (30 if measure == "Mixed" else 0)  # C1 10 + C2 20
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("size", ["memory", "large"])
@pytest.mark.parametrize("segment", ["", "   "], ids=["empty", "spaces"])
def test_oi803_a_blank_segment_with_sales_is_in_the_blank_card(app, tmp_path, monkeypatch, size, segment):  # noqa: F811
    controller = model_with(app, tmp_path, size, monkeypatch, [["C7", segment, "UK", "g", "7"]])
    try:
        found = cards(app, controller, "cards", [("customers", "Segment"), ("sales", "__dax_measure__:Am")])
        assert number(found["(Blank)"][0]) == blank_group("Am")
    finally:
        controller._close_project_store()


def exported(app, controller, kind: str, title: str, fields, folder) -> list[list[str]]:  # noqa: F811
    star.add(controller, kind, title, [("Fields", table, field) for table, field in fields])
    star.pump(app, controller, lambda c: c.visualCardData(title))
    path = folder / f"{title}.csv"
    assert controller.export_visual_data_path(title, path), controller.statusMessage
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))


def plain(value) -> str:
    return format(Decimal(value).normalize(), "f")


def by_channel(channel: str) -> list[Decimal]:
    return [Decimal(row[2]) for row in star.SALES if row[1] == channel]


AM = ("sales", "__dax_measure__:Am")


@pytest.mark.parametrize("size", ["memory", "large"])
def test_oi802_a_multi_row_card_exports_one_line_per_card(app, tmp_path, monkeypatch, size):  # noqa: F811
    controller = model_with(app, tmp_path, size, monkeypatch, [EMPTY])
    try:
        rows = exported(app, controller, "multiRowCard", "none", [("sales", "Channel")], tmp_path)
        assert rows == [["Channel"], ["Shop"], ["Web"]]
        rows = exported(app, controller, "multiRowCard", "one", [("sales", "Channel"), AM], tmp_path)
        assert rows[0] == ["Channel", "Measure · Am"]
        assert rows[1:] == [[c, plain(sum(by_channel(c)))] for c in ("Shop", "Web")]
        rows = exported(app, controller, "multiRowCard", "two", [("sales", "Channel"), AM, ("sales", "Amount")], tmp_path)
        assert rows[0][:2] == ["Channel", "Measure · Am"] and len(rows[0]) == 3
        assert rows[1:] == [[c, plain(sum(by_channel(c))), plain(sum(by_channel(c)))] for c in ("Shop", "Web")]
        rows = exported(app, controller, "multiRowCard", "flat", [AM], tmp_path)
        assert rows == [["Measure · Am"], [plain(sum(Decimal(row[2]) for row in star.SALES))]]
        rows = exported(app, controller, "multiRowCard", "related", [("customers", "Segment"), AM], tmp_path)
        assert rows[-1] == ["(Blank)", plain(blank_group("Am"))] and len(rows) == 5
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("size", ["memory", "large"])
def test_oi802_a_card_exports_its_values(app, tmp_path, monkeypatch, size):  # noqa: F811
    controller = model_with(app, tmp_path, size, monkeypatch, [])
    total = plain(sum(Decimal(row[2]) for row in star.SALES))
    try:
        assert exported(app, controller, "card", "single", [AM], tmp_path) == [["Measure · Am"], [total]]
        rows = exported(app, controller, "card", "column", [("sales", "Amount")], tmp_path)
        assert len(rows) == 2 and rows[1] == [total]
        home = star.ids(controller)[0]
        assert controller.create_measure("Half", "SUM(sales[Amount]) / 2", home_table_id=home), controller.statusMessage
        # a card takes several fields by a switch from a multi-row card, which keeps them
        star.add(controller, "multiRowCard", "tiles", [("Fields", "sales", "__dax_measure__:Am"), ("Fields", "sales", "__dax_measure__:Half")],
                 type="card")
        star.pump(app, controller, lambda c: c.visualCardData("tiles"))
        path = tmp_path / "tiles.csv"
        assert controller.export_visual_data_path("tiles", path), controller.statusMessage
        assert path.read_text(encoding="utf-8-sig").splitlines() == ["Measure · Am,Measure · Half", f"{total},{plain(Decimal(total) / 2)}"]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("fields", [[("customers", "Segment"), ("sales", "__dax_measure__:Mixed")]])
def test_oi802_a_card_refused_in_words_writes_no_file(app, tmp_path, monkeypatch, fields):  # noqa: F811
    controller = model_with(app, tmp_path, "large", monkeypatch, [])
    try:
        star.add(controller, "multiRowCard", "refused", [("Fields", table, field) for table, field in fields])
        data = star.pump(app, controller, lambda c: c.visualCardData("refused"))
        assert data["kind"] == "message", data
        path = tmp_path / "refused.csv"
        assert not controller.export_visual_data_path("refused", path)
        assert not path.exists() and "cannot be computed on a large table" in controller.statusMessage
    finally:
        controller._close_project_store()


def points(app, controller, kind: str, title: str, wells) -> list[dict]:  # noqa: F811
    star.add(controller, kind, title, wells)
    found = star.pump(app, controller, lambda c: c.visualSeries(title))
    assert found, controller.statusMessage
    return found


SEGMENT = ("customers", "Segment")
C9 = [EMPTY]  # a blank Segment without sales
C7 = [["C7", "", "UK", "g", "7"]]  # a blank Segment with sales, beside the sales with a blank key


@pytest.mark.parametrize("extra", [C9, C7], ids=["no-sales", "with-sales"])
@pytest.mark.parametrize("kind", ["column", "bar", "line"])
@pytest.mark.parametrize("measure", ["Mixed", "Am"])
def test_oi805_one_blank_bar_of_a_measure_and_its_click(app, tmp_path, monkeypatch, measure, kind, extra):  # noqa: F811
    controller = model_with(app, tmp_path, "memory", monkeypatch, extra)
    try:
        found = points(app, controller, kind, "chart", [("X-axis", *SEGMENT), ("Y-axis", "sales", f"__dax_measure__:{measure}")])
        blanks = [p for p in found if p["label"] in ("", "(Blank)")]
        assert [(p["label"], Decimal(str(p["value"]))) for p in blanks] == [("(Blank)", blank_group(measure))], found
        assert len(found) == 4
        table = controller.visualTableSeries("chart")
        assert [p["label"] for p in table] == [p["label"] for p in found]
        path = tmp_path / "chart.csv"
        assert controller.export_visual_data_path("chart", path), controller.statusMessage
        with path.open(encoding="utf-8-sig", newline="") as stream:
            lines = [row for row in csv.reader(stream) if row[0] in ("", "(Blank)")]
        assert lines == [["(Blank)", plain(blank_group(measure))]]
        star.add(controller, "card", "after", [("Fields", "sales", f"__dax_measure__:{measure}")])
        controller.selectVisual("")
        controller.toggle_cross_filter("chart", "(Blank)")
        data = star.pump(app, controller, lambda c: c.visualCardData("after"))
        assert number(data["value"]) == blank_group(measure), controller.statusMessage
    finally:
        controller._close_project_store()


def test_oi805_one_blank_legend_entry(app, tmp_path, monkeypatch):  # noqa: F811
    controller = model_with(app, tmp_path, "memory", monkeypatch, C7)
    try:
        found = points(app, controller, "stackedColumn", "chart", [
            ("X-axis", "customers", "Country"), ("Y-axis", "sales", "__dax_measure__:Am"), ("Legend", *SEGMENT)])
        segments = {(p["label"], s["label"]): Decimal(str(s["value"])) for p in found for s in p["segments"]}
        assert "" not in {legend for _, legend in segments}, segments
        unmatched = blank_group("Am") - sum(Decimal(row[2]) for row in star.SALES if row[0] == "C7")
        assert segments[("(Blank)", "(Blank)")] == unmatched
        assert segments[("UK", "(Blank)")] == sum(Decimal(row[2]) for row in star.SALES if row[0] == "C7")
    finally:
        controller._close_project_store()


def test_oi805_one_blank_bar_of_a_column_sum_and_its_click(app, tmp_path, monkeypatch):  # noqa: F811
    controller = model_with(app, tmp_path, "memory", monkeypatch, C7)
    try:
        found = points(app, controller, "column", "chart", [("X-axis", *SEGMENT), ("Y-axis", "sales", "Amount")])
        blanks = [(p["label"], Decimal(str(p["value"]))) for p in found if p["label"] in ("", "(Blank)")]
        assert blanks == [("(Blank)", blank_group("Am"))], found
        star.add(controller, "card", "after", [("Fields", "sales", "__dax_measure__:Am")])
        controller.selectVisual("")
        controller.toggle_cross_filter("chart", "(Blank)")
        data = star.pump(app, controller, lambda c: c.visualCardData("after"))
        assert number(data["value"]) == blank_group("Am"), controller.statusMessage
    finally:
        controller._close_project_store()


def test_oi805_a_blank_cell_of_the_charts_own_table_is_unchanged(app, tmp_path, monkeypatch):  # noqa: F811
    controller = model_with(app, tmp_path, "memory", monkeypatch, C9)
    try:
        found = points(app, controller, "column", "chart", [("X-axis", *SEGMENT), ("Y-axis", "customers", "Credit")])
        assert {p["label"]: p["value"] for p in found} == {"Public": 110, "Trade": 70, "Retail": 30, "": 7}
    finally:
        controller._close_project_store()


def table(app, controller, wells) -> tuple[list[tuple[str, ...]], list[str]]:  # noqa: F811
    # a related-table Table has its Total row only with Format > Totals on (UX10.3 D75)
    star.add(controller, "table", "t", [("Fields", table_name, field) for table_name, field in wells], table_totals=True)
    data = star.pump(app, controller, lambda c: c.visualTableData("t"))
    assert data.get("rows"), data
    total = star.pump(app, controller, lambda c: c.visualTableTotals("t"))
    return [tuple(row["values"]) for row in data["rows"]], total.get("cells", [])


@pytest.mark.parametrize("extra", [C9, []], ids=["blank-segment", "unmatched-only"])
@pytest.mark.parametrize("size,measure", [("memory", "Mixed"), ("memory", "Am"), ("large", "Am")])
def test_oi806_a_table_keeps_the_rows_with_a_blank_key_in_its_blank_line(app, tmp_path, monkeypatch, size, measure, extra):  # noqa: F811
    controller = model_with(app, tmp_path, size, monkeypatch, extra)
    try:
        rows, total = table(app, controller, [("customers", "Segment"), ("sales", f"__dax_measure__:{measure}")])
        found = {label: number(value) for label, value in rows}
        assert len(found) == len(rows) == 4 and found[""] == blank_group(measure), rows
        credit = sum(Decimal(row[4]) for row in star.CUSTOMERS[1:]) if measure == "Mixed" else 0
        everything = sum(Decimal(row[2]) for row in star.SALES) + credit
        assert total[0] == "Total" and number(total[1]) == everything == sum(found.values())
        star.add(controller, "card", "after", [("Fields", "sales", f"__dax_measure__:{measure}")])
        assert number(star.pump(app, controller, lambda c: c.visualCardData("after"))["value"]) == everything
        if size == "memory":  # a large table refuses a pick in a Table, in words, as before
            controller.selectVisual("")
            controller.toggle_cross_filter("t", "")
            data = star.pump(app, controller, lambda c: c.visualCardData("after"))
            assert number(data["value"]) == blank_group(measure), controller.statusMessage
    finally:
        controller._close_project_store()


def test_oi806_a_pick_of_a_segment_leaves_no_blank_line(app, tmp_path, monkeypatch):  # noqa: F811
    controller = model_with(app, tmp_path, "memory", monkeypatch, [])
    try:
        star.add(controller, "slicer", "s", [("Fields", "customers", "Segment")])
        star.pump(app, controller, lambda c: c.slicerItems("s", ""))
        controller.selectVisual("")
        controller.toggle_cross_filter("s", "Retail")
        rows, total = table(app, controller, [("customers", "Segment"), ("sales", "__dax_measure__:Am")])
        retail = sum(Decimal(row[2]) for row in star.SALES if star.by_segment(row) == "Retail")
        assert [(label, number(value)) for label, value in rows] == [("Retail", retail)]
        assert number(total[1]) == retail
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("extra", [C9, C7], ids=["no-sales", "with-sales"])
@pytest.mark.parametrize("value,measure", [("__dax_measure__:Mixed", "Mixed"), ("__dax_measure__:Am", "Am"), ("Amount", "Am")])
def test_oi805_a_bookmark_saved_with_the_empty_bar_keeps_its_pick(app, tmp_path, monkeypatch, value, measure, extra):  # noqa: F811
    controller = model_with(app, tmp_path, "memory", monkeypatch, extra)
    try:
        points(app, controller, "column", "chart", [("X-axis", *SEGMENT), ("Y-axis", "sales", value)])
        star.add(controller, "card", "after", [("Fields", "sales", f"__dax_measure__:{measure}")])
        controller.selectVisual("")
        controller.toggle_cross_filter("chart", "(Blank)")
        bookmark = controller.addBookmark()
        saved = controller._bookmark(bookmark)["cross_filters"]
        visual_id = next(key for key, picked in saved.items() if picked == ["(Blank)"])
        saved[visual_id] = [""]  # as fix37 saved a pick on the separate empty bar
        assert controller.applyBookmark(bookmark)
        data = star.pump(app, controller, lambda c: c.visualCardData("after"))
        assert number(data["value"]) == blank_group(measure), controller.statusMessage
        assert controller._cross_filters["chart"] == ["(Blank)"] and "cleared" not in controller.statusMessage
    finally:
        controller._close_project_store()


def test_oi805_a_bookmark_keeps_the_empty_bar_of_the_charts_own_table(app, tmp_path, monkeypatch):  # noqa: F811
    controller = model_with(app, tmp_path, "memory", monkeypatch, C9)
    try:
        points(app, controller, "column", "chart", [("X-axis", *SEGMENT), ("Y-axis", "customers", "Credit")])
        controller.selectVisual("")
        controller.toggle_cross_filter("chart", "")
        bookmark = controller.addBookmark()
        assert controller.applyBookmark(bookmark)
        assert controller._cross_filters["chart"] == [""] and "cleared" not in controller.statusMessage
    finally:
        controller._close_project_store()


def grouped(app, controller, kind: str, measure: str, title: str) -> dict[str, Decimal]:  # noqa: F811
    value = ("sales", "Amount") if measure == "column" else ("sales", f"__dax_measure__:{measure}")
    if kind == "multiRowCard":
        return {k: number(v[0]) for k, v in cards(app, controller, title, [("customers", "Segment"), value]).items()}
    if kind == "table":
        rows, _ = table_rows(app, controller, title, [("customers", "Segment"), value])
    else:
        star.add(controller, "matrix", title, [("Rows", "customers", "Segment"), ("Values", *value)])
        data = star.pump(app, controller, lambda c: c.visualMatrixData(title))
        rows = [row["values"] for row in data["rows"]]
        assert rows, data
    return {("(Blank)" if label == "" else label): number(found) for label, found in rows}


def table_rows(app, controller, title: str, wells):  # noqa: F811
    star.add(controller, "table", title, [("Fields", t, f) for t, f in wells])
    data = star.pump(app, controller, lambda c: c.visualTableData(title))
    return [tuple(row["values"]) for row in data["rows"]], data


@pytest.mark.parametrize("kind,measure", [
    ("multiRowCard", "Mixed"), ("multiRowCard", "Am"), ("matrix", "Mixed"), ("matrix", "Am"), ("table", "column")])
def test_oi807_unmatched_keys_get_a_blank_line_without_a_blank_segment(app, tmp_path, monkeypatch, kind, measure):  # noqa: F811
    controller = model_with(app, tmp_path, "memory", monkeypatch, [])
    try:
        found = grouped(app, controller, kind, measure, "v")
        credit = sum(Decimal(row[4]) for row in star.CUSTOMERS[1:]) if measure == "Mixed" else 0
        assert len(found) == 4 and found["(Blank)"] == blank_group("Am"), found
        assert sum(found.values()) == sum(Decimal(row[2]) for row in star.SALES) + credit
        if kind == "matrix":  # a pick of the blank row filters to the rows with no match
            star.add(controller, "card", "after", [("Fields", "sales", f"__dax_measure__:{measure}")])
            controller.selectVisual("")
            controller.toggle_cross_filter("v", "")
            data = star.pump(app, controller, lambda c: c.visualCardData("after"))
            assert number(data["value"]) == blank_group(measure), controller.statusMessage
            controller.toggle_cross_filter("v", "")
        star.add(controller, "slicer", "s", [("Fields", "customers", "Segment")])
        star.pump(app, controller, lambda c: c.slicerItems("s", ""))
        controller.selectVisual("")
        controller.toggle_cross_filter("s", "Retail")  # a filter that excludes blank hides the line
        assert set(grouped(app, controller, kind, measure, "picked")) == {"Retail"}
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("kind", ["multiRowCard", "matrix"])
def test_oi807_no_blank_line_without_unmatched_keys_or_on_a_dimension_only_measure(app, tmp_path, monkeypatch, kind):  # noqa: F811
    controller = model_with(app, tmp_path, "memory", monkeypatch, [])
    try:
        home = star.ids(controller)[0]
        assert controller.create_measure("Owed", "SUM(customers[Credit])", home_table_id=home), controller.statusMessage
        assert "(Blank)" not in grouped(app, controller, kind, "Owed", "dim")
    finally:
        controller._close_project_store()
    known = {row[0].casefold() for row in star.CUSTOMERS[1:]}
    monkeypatch.setattr(star, "SALES", [row for row in star.SALES if row[0].casefold() in known])
    (tmp_path / "matched").mkdir()
    controller = model_with(app, tmp_path / "matched", "memory", monkeypatch, [])
    try:
        assert "(Blank)" not in grouped(app, controller, kind, "Am", "matched")
    finally:
        controller._close_project_store()
