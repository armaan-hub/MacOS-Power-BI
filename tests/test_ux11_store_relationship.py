"""UX11.4: a large table related to small tables. Expected values are plain Python over the same rows."""

from __future__ import annotations

import csv
import random
import threading
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

from analytics_studio import file_import
from analytics_studio.controller import StudioController
from analytics_studio.relationships import RELATIONSHIP_VERSION

# keys: C1..C6 have a customer (c2 differs in case only), C7 has none, "" is blank
CUSTOMERS = [
    ["CustomerID", "Segment", "Country", "Channel", "Credit"],
    ["C1", "Retail", "UK", "a", "10"], ["C2", "Retail", "FR", "b", "20"], ["C3", "Trade", "UK", "c", "30"],
    ["C4", "Trade", "FR", "d", "40"], ["C5", "Public", "UK", "e", "50"], ["C6", "Public", "FR", "f", "60"],
]
KEYS = ["C1", "c2", "C3", "C4", "C5", "C6", "C7", ""]
_rng = random.Random(114)
SALES = [[_rng.choice(KEYS), _rng.choice(["Web", "Shop"]), str(_rng.randint(1, 500))] for _ in range(900)]
SEGMENT = {row[0].casefold(): row[1] for row in CUSTOMERS[1:]}
COUNTRY = {row[0].casefold(): row[2] for row in CUSTOMERS[1:]}
TOTAL = "__dax_measure__:Total"


def total_by(group, keep=lambda row: True) -> dict:
    out: dict = defaultdict(Decimal)
    for row in SALES:
        if keep(row):
            out[group(row)] += Decimal(row[2])
    return dict(out)


def by_segment(row) -> str:
    return SEGMENT.get(row[0].casefold(), "")


def _write(path: Path, rows) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows(rows)
    return path


class LargeDialog:  # the Load button of the large-file preview
    def __init__(self, source, **_kwargs) -> None:
        self.candidate = None
        self.selected_action = "load"
        self.large_request = {"path": str(Path(source).resolve()), "kind": "csv",
                              "options": {"delimiter": ",", "has_header": True}, "limit_kind": "rows"}

    def exec(self) -> int:
        return 1


def pump(app, controller, read=lambda c: None):
    deadline = time.monotonic() + 60
    while True:
        result = read(controller)
        app.processEvents()
        if not controller.storeCalculating:
            app.processEvents()
            result = read(controller)
            if not controller.storeCalculating:
                return result
        assert time.monotonic() < deadline, "large-table requests did not end"
        time.sleep(0.01)


def build(app, work: Path) -> StudioController:
    from PySide6.QtWidgets import QMessageBox

    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(work)  # type: ignore[method-assign]
    customers = _write(work / "customers.csv", CUSTOMERS)
    sales = _write(work / "sales.csv", [["CustomerID", "Channel", "Amount"], *SALES])
    assert controller._commit_import(customers, file_import.parse_file(customers))
    with patch.object(file_import, "MAX_DATA_ROWS", 500), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(StudioController, "_run_store_summary_dialog", lambda self, candidate: None):
        assert controller._import_file_path(sales) is True
        while controller._large_import_job is not None:
            app.processEvents()
            time.sleep(0.01)
    return controller


def ids(controller) -> tuple[str, str]:
    tables = {t["name"]: t["id"] for t in controller._project["model"]["tables"]}
    return tables["sales"], tables["customers"]


def link(controller, **more) -> dict:
    sales, customers = ids(controller)
    return {"id": "link-1", "from_table_id": sales, "from_column": "CustomerID", "to_table_id": customers, "to_column": "CustomerID",
            "from": "sales[CustomerID]", "to": "customers[CustomerID]",
            "relationship_version": RELATIONSHIP_VERSION,
            "cardinality": "many_to_one", "cross_filter_direction": "single", "is_active": True, **more}


def relate(controller, **more) -> None:
    made = controller._validate_relationship_candidate([link(controller, **more)])
    assert controller._save_validated_relationships(made)


def add(controller, vtype: str, title: str, wells, **props) -> None:
    controller.add_visual(vtype, title, 20, 20, 600, 400)
    for well, table, field in wells:
        controller.selectVisual(title)
        controller.selectTable(table_source(controller, table))
        controller.add_field_to_well(well, field)
    visual = next(v for v in controller._active_page()["visuals"] if v["title"] == title)
    visual.update(props)


def table_source(controller, name: str) -> str:
    return next(t["sourceId"] for t in controller._table_catalog if t["name"] == name)


def series(app, controller, title: str) -> dict:
    found = pump(app, controller, lambda c: c.visualSeries(title))
    return {("" if p["label"] == "(Blank)" else p["label"]): Decimal(str(p["value"])) for p in found}


def matrix(app, controller) -> dict:
    data = pump(app, controller, lambda c: c.visualMatrixData("m"))
    heads = data["columns"]
    out = {}
    for row in data["rows"]:
        for head, value in zip(heads[1:], row["values"][1:]):
            name = head["name"] if isinstance(head, dict) else head
            if value != "":
                out[(row["values"][0], name)] = Decimal(value.replace(",", ""))
    return out


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(["ux11.4"])


@pytest.fixture()
def made(app, tmp_path):
    controller = build(app, tmp_path)
    controller.selectTable(table_source(controller, "sales"))
    relate(controller)
    controller.create_measure("Total", "SUM(sales[Amount])")
    yield app, controller, tmp_path
    controller._close_project_store()


def chart(controller) -> None:
    add(controller, "column", "c", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", "Amount")])


def test_chart_groups_by_the_related_column_with_unmatched_blank_and_other_case(made):
    app, controller, _work = made
    chart(controller)
    assert series(app, controller, "c") == total_by(by_segment), controller.statusMessage
    print(f"WIDE BUILD {controller.last_wide_build_s:.3f} s")


def test_matrix_with_totals_and_the_same_column_name_in_two_tables(made):
    app, controller, _work = made
    add(controller, "matrix", "m", [("Rows", "customers", "Segment"), ("Columns", "sales", "Channel"),
                                    ("Values", "sales", "Amount")],
        matrix_row_subtotals=True, matrix_column_subtotals=True)
    got = matrix(app, controller)
    assert sum(v for (r, c), v in got.items() if r == "Total" and c == "Total") == sum(total_by(by_segment).values())
    assert got[("Retail", "Web")] == total_by(by_segment, lambda r: r[1] == "Web")["Retail"]
    # customers[Channel] beside sales[Channel]
    add(controller, "column", "d", [("X-axis", "customers", "Channel"), ("Y-axis", "sales", "Amount")])
    channel = {row[0].casefold(): row[3] for row in CUSTOMERS[1:]}
    assert series(app, controller, "d") == total_by(lambda r: channel.get(r[0].casefold(), ""))


def test_slicer_lists_the_small_table_and_filters(made):
    app, controller, _work = made
    chart(controller)
    add(controller, "slicer", "s", [("Fields", "customers", "Country")])
    assert sorted(p["label"] for p in pump(app, controller, lambda c: c.visualSeries("s"))) == ["FR", "UK"]
    controller.toggle_cross_filter("s", "UK")
    uk = lambda r: COUNTRY.get(r[0].casefold()) == "UK"
    assert series(app, controller, "c") == total_by(by_segment, uk), controller.statusMessage


def test_clicked_related_bar_filters(made):
    app, controller, _work = made
    chart(controller)
    add(controller, "column", "d", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", "Amount")])
    controller.toggle_cross_filter("c", "Trade")
    assert series(app, controller, "d") == total_by(lambda r: r[1], lambda r: by_segment(r) == "Trade")


def test_page_filter_on_the_small_table_and_measure_value(made):
    app, controller, _work = made
    add(controller, "column", "c", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", TOTAL)])
    _sales, customers = ids(controller)
    assert [v["value"] for v in controller.pageFilterValues(customers, "Segment")]
    controller._active_page()["filters"] = [{"table_id": customers, "column": "Segment", "logic": "and",
                                             "clauses": [{"operator": "equals", "value": "Public"}]}]
    controller._refresh_report()
    assert series(app, controller, "c") == total_by(lambda r: r[1], lambda r: by_segment(r) == "Public")


def test_refused_words(made):
    app, controller, _work = made
    add(controller, "column", "c", [("X-axis", "customers", "Segment"), ("Y-axis", "customers", "Credit")])
    # UX12.3 OI-191 (expectation change): a visual of one small table is computed from that table
    assert series(app, controller, "c") == {"Retail": 30, "Trade": 70, "Public": 110}
    for change, word in (
        ({"cross_filter_direction": "both"}, "one direction"),
        ({"cardinality": "many_to_many"}, "many-to-many"),
        ({"is_active": False}, "inactive"),
    ):
        with pytest.raises(Exception, match=word):
            controller._validate_relationship_candidate([link(controller, **change)])


def test_duplicate_key_on_the_one_side_is_refused(app, tmp_path):
    controller = build(app, tmp_path)
    source = table_source(controller, "customers")
    controller._loaded_candidates[source].rows.append(dict(controller._loaded_candidates[source].rows[0]))
    with pytest.raises(Exception, match="unique"):
        controller._validate_relationship_candidate([link(controller)])
    controller._close_project_store()


def test_delete_and_add_again(made):
    app, controller, _work = made
    chart(controller)
    assert series(app, controller, "c") == total_by(by_segment)
    assert controller._save_validated_relationships([])
    assert pump(app, controller, lambda c: c.visualSeries("c")) == []
    relate(controller)
    assert series(app, controller, "c") == total_by(by_segment)


def test_a_change_of_the_small_table_changes_the_numbers(made):
    app, controller, _work = made
    chart(controller)
    assert series(app, controller, "c") == total_by(by_segment)
    source = table_source(controller, "customers")
    old = controller._loaded_candidates[source]
    changed = file_import.parse_file(_write(_work / "customers.csv", [
        CUSTOMERS[0], *[[r[0], "Trade", *r[2:]] for r in CUSTOMERS[1:]]]))
    changed.set_source_identity(old.source_id)
    controller._loaded_candidates[source] = changed
    controller._refresh_report()
    assert series(app, controller, "c") == total_by(lambda r: "Trade" if r[0].casefold() in SEGMENT else "")


def test_save_and_reopen(made):
    app, controller, work = made
    chart(controller)
    assert series(app, controller, "c") == total_by(by_segment)
    path = work / "star.npa"
    assert controller._save_to(path), controller.statusMessage
    assert "widemap" not in path.read_text(encoding="utf-8", errors="ignore")
    assert series(app, controller, "c") == total_by(by_segment)  # the save reclaims the wide copy; it is rebuilt
    controller._close_project_store()
    again = StudioController()
    again._effective_app_data_dir = lambda: str(work)  # type: ignore[method-assign]
    assert again.open_project_path(path), again.statusMessage
    assert len(again._project["model"]["relationships"]) == 1
    assert series(app, again, "c") == total_by(by_segment), again.statusMessage
    again._close_project_store()


def test_a_measure_naming_a_small_column_is_refused_in_words(made):
    app, controller, _work = made
    controller.create_measure("Credit", "SUM(customers[Credit])")
    add(controller, "column", "c", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", "__dax_measure__:Credit")])
    assert "cannot be computed on a large table" in controller.statusMessage
    assert not controller._active_page()["visuals"][-1]["fields"].get("Y-axis")


def test_a_canceled_build_keeps_the_project_and_is_retried(made):
    app, controller, _work = made
    chart(controller)
    controller._save_validated_relationships([])
    cancel = threading.Event()
    cancel.set()
    controller._wide_cancel = cancel
    relate(controller)
    assert pump(app, controller, lambda c: c.visualSeries("c")) == []
    assert len(controller._project["model"]["relationships"]) == 1
    assert [n for n in controller._project_store.call(lambda s: s.table_names()) if "wide" in n] == []
    controller._wide_cancel = None
    assert series(app, controller, "c") == total_by(by_segment), controller.statusMessage


def test_the_wide_copy_follows_a_new_type_and_a_new_name(made):
    app, controller, _work = made
    add(controller, "column", "c", [("X-axis", "customers", "Credit"), ("Y-axis", "sales", "Amount")])
    series(app, controller, "c")
    first = controller._wide_state["name"]
    _sales, customers = ids(controller)
    table = next(t for t in controller._project["model"]["tables"] if t["id"] == customers)
    table["column_types"]["Credit"] = "text"
    controller._refresh_report()
    series(app, controller, "c")
    second = controller._wide_state["name"]
    table["name"] = "clients"
    controller._refresh_report()
    series(app, controller, "c")
    third = controller._wide_state["name"]
    assert len({first, second, third}) == 3
    names = controller._project_store.call(lambda s: s.table_names())
    assert [n for n in names if "wide" in n] == [third]


def test_a_column_step_on_the_large_table_and_its_undo_rebuild_the_wide_copy(made):
    app, controller, _work = made
    chart(controller)
    assert series(app, controller, "c") == total_by(by_segment)
    first = controller._wide_state["name"]
    source = table_source(controller, "sales")
    assert controller.renameStoreColumn(source, "Channel", "Route"), controller.statusMessage
    deadline = time.monotonic() + 60
    while controller._project_store.busy:
        app.processEvents()
        assert time.monotonic() < deadline
        time.sleep(0.01)
    pump(app, controller)
    assert series(app, controller, "c") == total_by(by_segment), controller.statusMessage
    second = controller._wide_state["name"]
    assert "Route" in controller._store_table()["column_types"] and second != first
    assert controller.undoActiveStoreStep(), controller.statusMessage
    while controller._project_store.busy:
        app.processEvents()
        time.sleep(0.01)
    pump(app, controller)
    assert series(app, controller, "c") == total_by(by_segment), controller.statusMessage
    assert "Channel" in controller._store_table()["column_types"] and controller._wide_state["name"] != second


LEAKS = [
    "DISTINCTCOUNT(sales[Segment])", "COUNTROWS(VALUES([Segment]))", "DISTINCTCOUNT(sales[Channel\u2063])",
    'CALCULATE(SUM(sales[Amount]), sales[Segment] = "Retail")', "VAR x = DISTINCTCOUNT(sales[ country ]) RETURN x",
]


@pytest.mark.parametrize("dax", LEAKS)
def test_a_small_column_written_as_the_large_tables_is_refused_when_typed(made, dax):
    app, controller, _work = made
    chart(controller)
    series(app, controller, "c")
    controller.create_measure("Leak", dax)
    assert "is not a column of sales" in controller.statusMessage, controller.statusMessage
    assert "Leak" not in [m["name"] for m in controller._project["model"]["measures"]]
    assert "\u2063" not in controller.statusMessage


@pytest.mark.parametrize("vtype, well, read", [
    ("card", "Fields", "visualCardData"), ("table", "Fields", "visualTableData"), ("matrix", "Values", "visualMatrixData"),
    ("column", "Y-axis", "visualSeries"),
])
def test_a_saved_leaking_measure_shows_no_number_in_any_visual(made, vtype, well, read):
    app, controller, _work = made
    chart(controller)
    series(app, controller, "c")
    # a file saved before the refusal can hold such a measure, also one behind another measure
    controller._project["model"]["measures"] += [
        {"name": "Leak", "expression": "DISTINCTCOUNT(sales[Segment]) * 1000 + 7"}, {"name": "Outer", "expression": "[Leak] + 0"},
    ]
    group = {"card": [], "table": [("Fields", "sales", "Channel")], "matrix": [("Rows", "sales", "Channel")],
             "column": [("X-axis", "sales", "Channel")]}[vtype]
    add(controller, vtype, "v", group)
    visual = controller._active_page()["visuals"][-1]
    fields = visual.setdefault("fields", {})
    fields[well] = [*fields.get(well, []), "__dax_measure__:Outer"]
    controller._refresh_report()
    args = ("v",)
    shown = str(pump(app, controller, lambda c: getattr(c, read)(*args))).replace(",", "")
    assert "3007" not in shown and "4007" not in shown, shown


def test_a_saved_filter_naming_a_small_column_as_the_large_tables_shows_no_number(made):
    app, controller, _work = made
    add(controller, "column", "c", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", "Amount")])
    sales, _customers = ids(controller)
    controller._active_page()["filters"] = [{"table_id": sales, "column": "Segment", "logic": "and",
                                             "clauses": [{"operator": "equals", "value": "Public"}]}]
    controller._refresh_report()
    assert pump(app, controller, lambda c: c.visualSeries("c")) == []


def test_a_second_key_in_the_small_table_refuses_after_reopen(made):
    app, controller, work = made
    chart(controller)
    assert series(app, controller, "c") == total_by(by_segment)
    path = work / "dup.npa"
    assert controller._save_to(path), controller.statusMessage
    controller._close_project_store()
    _write(work / "customers.csv", [*CUSTOMERS, ["C1", "Trade", "FR", "z", "1"]])
    again = StudioController()
    again._effective_app_data_dir = lambda: str(work)  # type: ignore[method-assign]
    assert again.open_project_path(path), again.statusMessage
    assert pump(app, again, lambda c: c.visualSeries("c")) == []
    text = again._store_refusal_note()
    assert "customers[CustomerID]" in text and "more than once" in text, (text, again.statusMessage)
    again._close_project_store()


def test_the_small_tables_only_sentence_is_cleared_once_the_setup_is_served(made):
    app, controller, _work = made
    add(controller, "matrix", "m", [("Rows", "customers", "Segment")])
    pump(app, controller, lambda c: c.visualMatrixData("m"))
    add(controller, "matrix", "n", [])
    controller._set_status("m uses only small tables, which cannot be shown beside a large table yet.")
    controller.selectVisual("m")
    controller.selectTable(table_source(controller, "sales"))
    controller.add_field_to_well("Values", "Amount")
    assert matrix(app, controller)
    assert "only small tables" not in controller.statusMessage, controller.statusMessage


def _channel_chart_on_new_page(controller) -> str:
    controller.add_page()
    add(controller, "column", "p2", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", "Amount")])
    return str(controller._active_page()["id"])


def test_a_synced_slicer_on_the_small_table_filters_the_other_page(made):
    app, controller, _work = made
    second = _channel_chart_on_new_page(controller)
    controller.setActivePage(0)
    add(controller, "slicer", "s", [("Fields", "customers", "Country")])
    pump(app, controller, lambda c: c.visualSeries("s"))
    assert controller.setSlicerSync("s", second, True), controller.statusMessage
    controller.toggle_cross_filter("s", "UK")
    controller.setActivePage(1)
    uk = lambda r: COUNTRY.get(r[0].casefold()) == "UK"
    assert series(app, controller, "p2") == total_by(lambda r: r[1], uk), controller.statusMessage


def test_keep_all_filters_drill_through_carries_a_related_selection(made):
    app, controller, _work = made
    controller.add_page()
    second = str(controller._active_page()["id"])
    controller.selectTable(table_source(controller, "sales"))
    assert controller.addDrillThroughField("Channel"), controller.statusMessage
    add(controller, "column", "p2", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", "Amount")])
    assert controller.activePageDrillThrough["keepAllFilters"]
    controller.setActivePage(0)
    add(controller, "column", "d", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", "Amount")])
    add(controller, "slicer", "s", [("Fields", "customers", "Country")])
    pump(app, controller, lambda c: c.visualSeries("s"))
    controller.toggle_cross_filter("s", "UK")
    pump(app, controller, lambda c: c.visualSeries("d"))
    assert controller.drillThrough("d", "Web", second), controller.statusMessage
    uk_web = lambda r: COUNTRY.get(r[0].casefold()) == "UK" and r[1] == "Web"
    assert series(app, controller, "p2") == total_by(by_segment, uk_web), controller.statusMessage
