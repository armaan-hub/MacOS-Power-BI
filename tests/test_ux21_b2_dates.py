"""UX21.B2 OI-374, OI-375: date text read as the saved Power BI answers (tests/pq_convert_answers.json) say."""

import json
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from analytics_studio import file_import as F
from analytics_studio.controller import StudioController
from analytics_studio.power_query_values import cell_to_text, is_cell_error
from analytics_studio.transformations import apply_transformations
from tests.test_controller_store_remove_column import no_blocking_dialogs, qapp  # noqa: F401
from tests.test_ux19_b4_rest import _new_import_options

ANSWERS = json.loads(Path(__file__).with_name("pq_convert_answers.json").read_text(encoding="utf-8"))
SAVED = {(a["target"], a["text"]): a for a in ANSWERS}


def _convert(tmp_path, text, target, options=None):
    path = tmp_path / "d.csv"
    path.write_text(f'd,n\n"{text}",1\n')
    loaded = F.parse_file(path, options=options or _new_import_options(path), import_rules=2)
    # UX25.B1: the saved answers are for a TEXT column; a typed column of a new import is read as its value first
    value = apply_transformations(loaded, [{"op": "convert_type", "column": "d", "type": target}],
                                  initial_types={"d": "text", "n": "text"}).rows[0]["d"]
    return "error" if is_cell_error(value) else cell_to_text(value)


def _power_bi(target, text):
    answer = SAVED[(target, text)]
    return "error" if answer["power_bi"] == "error" else answer["value"]


@pytest.mark.parametrize("target", ["date", "datetime"])
def test_oi374_month_dot_four_digit_year(tmp_path, target):
    assert _convert(tmp_path, "1.4999", target) == _power_bi(target, "1.4999")


NEW_READINGS = ["2026-01-05 24:00", "2026-01-05T24:00:00", "2026-01-05 24:00:00.000", "20260105"]


@pytest.mark.parametrize("text", NEW_READINGS)
def test_oi375_a_new_import_reads_as_power_bi(tmp_path, text):
    assert _convert(tmp_path, text, "datetime") == _power_bi("datetime", text) == "error"


def test_oi375_the_date_target_still_reads_eight_digits(tmp_path):
    assert _convert(tmp_path, "20260105", "date") == _power_bi("date", "20260105")


# a project saved by fix37 has no power_bi_dates: its values stay (plain calendar arithmetic)
def test_oi375_a_saved_project_reads_as_before(tmp_path):
    path = tmp_path / "d.csv"
    path.write_text("d,n\nx,1\n")
    old = {k: v for k, v in _new_import_options(path).items() if k != "power_bi_dates"}
    assert _convert(tmp_path, "2026-01-05 24:00", "datetime", old) == "2026-01-06T00:00:00"
    assert _convert(tmp_path, "20260105", "datetime", old) == "2026-01-05T00:00:00"


def test_oi375_a_new_excel_import_reads_as_power_bi(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "d.xlsx"
    book = openpyxl.Workbook()
    for row in (["d", "n"], ["2026-01-05T24:00:00", 1]):
        book.active.append(row)
    book.save(path)
    options = {**_new_import_options(path), "sheet_name": "Sheet"}
    loaded = F.parse_file(path, options=options, import_rules=2)
    steps = [{"op": "convert_type", "column": "d", "type": "datetime"}]
    assert is_cell_error(apply_transformations(loaded, steps).rows[0]["d"])


# the large-table planner asks the engine about the cells its SQL does not take: same option, same answer
@pytest.mark.parametrize("new_import, fails", [(True, 2), (False, 0)])
def test_oi375_the_large_table_facts_follow_the_option(new_import, fails):
    from analytics_studio.store import pq_facts
    from analytics_studio.transformations import date_rules

    query = pq_facts.convert_facts_query("t", "d", "datetime")
    with date_rules({"power_bi_dates": True} if new_import else {}):
        facts = query.read([(2, 0, 0, 0)], lambda: [("2026-01-05 24:00",), ("20260105",)])
    assert (facts.fails, facts.unusual) == (fails, 2 - fails)


# end to end: a large (store) import keeps the option and Change type on the stored table follows it
@pytest.mark.parametrize("new_import, want", [(True, None), (False, "2026-01-06T00:00:00")])  # UX31 OI-755: old import, the small table's next day
def test_oi375_a_large_import_converts_as_its_options_say(qapp, tmp_path, new_import, want):  # noqa: F811
    path = tmp_path / "big.csv"
    path.write_text("d,n\n" + "2026-01-05 10:00,1\n" * 600 + "2026-01-05 24:00,2\n", encoding="utf-8")
    options = _new_import_options(path)
    if not new_import:
        del options["power_bi_dates"]
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / "appdata")  # type: ignore[method-assign]
    (tmp_path / "appdata").mkdir()

    class LargeDialog:  # the Load button of the large-file preview
        def __init__(self, source, **_kwargs) -> None:
            self.candidate = None
            self.selected_action = "load"
            self.large_request = {"path": str(Path(source).resolve()), "kind": "csv",
                                  "options": options, "limit_kind": "rows"}

        def exec(self) -> int:
            return 1

    def wait(job: str) -> None:
        deadline = time.monotonic() + 60
        while getattr(controller, job) is not None:
            assert time.monotonic() < deadline, controller.statusMessage
            qapp.processEvents()
            time.sleep(0.01)

    with patch.object(F, "MAX_DATA_ROWS", 500), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
            patch.object(type(controller), "_run_store_summary_dialog", lambda self, candidate: None):
        assert controller._import_file_path(path) is True
        wait("_large_import_job")
        sid = controller._active_store_candidate.source_id
        assert controller.convertStoreColumnType(sid, "d", "datetime"), controller.statusMessage
        wait("_large_import_job")
    table = controller._active_store_candidate.store_table
    rows = controller._project_store.call(lambda store: store.execute(f'SELECT d FROM "{table}" WHERE n = \'2\' OR CAST(n AS VARCHAR) = \'2\''))
    assert [None if r[0] is None else str(r[0]) for r in rows] == [want], controller.statusMessage
    controller._close_project_store()
