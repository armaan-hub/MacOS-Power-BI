"""UX25.A2 OI-627: Replace Values on a large number, date or true/false column compares VALUES.
Expected cells are plain Python on the synthetic rows."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from tests.store_value_menu_support import make_controller, record, wait_for_job


@pytest.fixture(autouse=True)
def _qt():
    from PySide6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication(["a2"])


def number(text):
    return None if not text else Decimal(text.replace(",", ""))


def boolean(text):
    return None if not text else text.lower() == "true"


def day(text):
    return None if not text else date.fromisoformat(text[:10])


def moment(text):
    return None if not text else datetime.fromisoformat(text)


# kind: (model type, cells, reader, [(search, replacement), ...])
KINDS = {
    "whole": ("whole_number", ["1,000", "1000", "5", "", "-7", "05"], number,
              [("1000", "2"), ("5", "6"), ("null", "9"), ("-7", "null"), ("12345", "1")]),
    "decimal": ("decimal_number", ["1.5", "1.50", "2.25", "", "-0.0", "1,000.5"], number,
                [("1.5", "15.0"), ("1.500", "3"), ("0", "4"), ("null", "0.25"), ("1000.5", "null"), ("9.9", "1")]),
    "boolean": ("boolean", ["TRUE", "true", "False", "", "false", "True"], boolean,
                [("true", "false"), ("FALSE", "True"), ("null", "true"), ("false", "null")]),
    "date": ("date", ["2026-01-05", "2026-01-06", "", "2026-01-05", "2026-02-01"], day,
             [("2026-01-05", "2026-03-01"), ("null", "2026-03-01"), ("2026-01-06", "null"), ("2030-01-01", "2026-01-01"),
              ("2026-01-05 00:00", "2026-03-02")]),
    "datetime": ("datetime", ["2026-01-05 08:30:00", "2026-01-05 08:30", "", "2026-01-05 00:00:00", "2026-01-06 09:00:00"],
                 moment, [("2026-01-05 08:30", "2026-02-01 10:00:00"), ("2026-01-05 08:30:00", "null"),
                          ("2026-01-05", "2026-02-01"), ("null", "2026-01-01 01:02:03")]),
}
CASES = [(kind, search, new) for kind, (_, _, _, pairs) in KINDS.items() for search, new in pairs]


def large_values(controller, column, reader):
    table = record(controller)["table"]
    with controller._project_store.read_lease() as store:
        rows = store.execute(f'SELECT CAST("{column}" AS VARCHAR) FROM "{table}" ORDER BY "__rn"')
    return [reader((value or "").replace("T", " ") if reader is moment else value or "") for value, in rows]


def start(tmp_path, kind, cells):
    model = KINDS[kind][0]
    controller, sid = make_controller(tmp_path, ["Id", "V"], [[str(i), c] for i, c in enumerate(cells)])
    if controller._active_store_candidate.model_types["V"] != model:
        assert controller.convertStoreColumnType(sid, "V", model), controller.statusMessage
        wait_for_job(controller)
    assert controller._active_store_candidate.model_types["V"] == model, controller.statusMessage
    return controller, sid


def replace(controller, sid, search, new):
    assert controller.replaceStoreValue(sid, "V", search, new), controller.statusMessage
    wait_for_job(controller)


@pytest.mark.parametrize("kind,search,new", CASES)
def test_replace_compares_values(tmp_path: Path, kind, search, new) -> None:
    model, cells, reader, _ = KINDS[kind]
    controller, sid = start(tmp_path, kind, cells)
    try:
        def read(text):
            return None if text == "null" else reader(text)

        want = [read(new) if reader(c) == read(search) else reader(c) for c in cells]
        replace(controller, sid, search, new)
        assert large_values(controller, "V", reader) == want, controller.statusMessage
        assert controller._active_store_candidate.model_types["V"] == model
        assert record(controller)["derived"]["steps"][-1]["op"] == "replace_value"
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("kind,search,new,sentence", [
    ("whole", "x", "1", "Value To Find must be a valid number."),
    ("whole", "1.5", "1", "Value To Find must be a valid number."),
    ("whole", "1", "", "Replace With must be a valid number."),
    ("decimal", "1", "nan", "Replace With must be a valid number."),
    ("boolean", "1", "true", "Value To Find must be true or false."),
    ("date", "soon", "2026-01-01", "Value To Find must be a valid date or datetime."),
    ("datetime", "null", "later", "Replace With must be a valid date or datetime."),
])
def test_text_that_is_no_value_is_refused(tmp_path: Path, kind, search, new, sentence) -> None:
    controller, sid = start(tmp_path, kind, KINDS[kind][1])
    try:
        before = dict(record(controller))
        assert not controller.replaceStoreValue(sid, "V", search, new)
        assert controller.statusMessage == sentence
        assert record(controller) == before
    finally:
        controller._close_project_store()


def test_failed_cells_never_match_and_stay(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, ["Id", "V"], [[str(i), c] for i, c in enumerate(["5", "x", "", "7"])])
    try:
        assert controller.convertStoreColumnType(sid, "V", "whole_number"), controller.statusMessage
        wait_for_job(controller)
        replace(controller, sid, "null", "9")
        assert large_values(controller, "V", number) == [5, None, 9, 7]
        table = record(controller)["table"]
        with controller._project_store.read_lease() as store:
            marks = store.execute(f'SELECT "__failed:V" FROM "{table}" ORDER BY "__rn"')
        assert [m for m, in marks] == [None, True, None, None]
    finally:
        controller._close_project_store()


def test_converted_and_filled_columns(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, ["Id", "V"], [[str(i), c] for i, c in enumerate(["1.50", "", "1.5", "n/a"])])
    try:
        assert controller.convertStoreColumnType(sid, "V", "decimal_number"), controller.statusMessage
        wait_for_job(controller)
        assert controller.fillDownStoreColumn(sid, "V"), controller.statusMessage
        wait_for_job(controller)
        replace(controller, sid, "1.5", "3")
        assert [None if not v else Decimal(v) for v in large_values(controller, "V", str)] == [3, 3, 3, None]  # the failed cell is kept
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("cells,type_name,search,new,want", [
    # a column converted by a step before: the value is compared, whatever text the conversion wrote
    (["1,000", "x", "1000", "5"], "whole_number", "1000", "2", ["2", None, "2", "5"]),
    (["TRUE", "no", "true", "False"], "boolean", "true", "false", ["FALSE", None, "FALSE", "FALSE"]),
    (["2026-01-05", "x", "2026-01-06", ""], "date", "2026-01-05", "2026-03-01", ["2026-03-01", None, "2026-01-06", None]),
    # a duration is a number of days
    (["12:00:00", "1.00:00:00", "", "12:00:00"], "duration", "0.5", "2", ["2", "1.0", None, "2"]),
])
def test_replace_on_a_column_converted_by_a_step(tmp_path: Path, cells, type_name, search, new, want) -> None:
    controller, sid = make_controller(tmp_path, ["Id", "V"], [[str(i), c] for i, c in enumerate(cells)])
    try:
        if controller._active_store_candidate.model_types["V"] != "text":
            assert controller.convertStoreColumnType(sid, "V", "text"), controller.statusMessage
            wait_for_job(controller)
        assert controller.convertStoreColumnType(sid, "V", type_name), controller.statusMessage
        wait_for_job(controller)
        replace(controller, sid, search, new)
        assert large_values(controller, "V", lambda t: t or None) == want, controller.statusMessage
    finally:
        controller._close_project_store()


def test_save_close_and_reopen_keeps_the_replaced_cells(tmp_path: Path) -> None:
    from analytics_studio.controller import StudioController

    controller, sid = start(tmp_path, "boolean", KINDS["boolean"][1])
    replace(controller, sid, "false", "true")
    path = tmp_path / "a2.npa"
    assert controller._save_to(path), controller.statusMessage
    saved = large_values(controller, "V", boolean)
    controller._close_project_store()
    reopened = StudioController()
    reopened._store_async = False
    reopened._effective_app_data_dir = controller._effective_app_data_dir
    try:
        assert reopened.open_project_path(path), reopened.statusMessage
        assert large_values(reopened, "V", boolean) == saved == [True, True, True, None, True, True]
        assert record(reopened)["derived"]["steps"][-1]["op"] == "replace_value"
    finally:
        reopened._close_project_store()
