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
