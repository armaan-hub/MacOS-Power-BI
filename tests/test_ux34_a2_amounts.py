"""UX34.A2 OI-824: Change Type reads amounts as Power BI does.

Expected values are saved Power BI answers (tests/ux34_change_type_answers.json, tests/pq_convert_answers.json)."""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]

import pytest  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import store_sweep as sweep  # noqa: E402
import test_pq_convert_power_bi_battery as battery  # noqa: E402
from analytics_studio.controller import StudioController  # noqa: E402
from analytics_studio.import_preview_dialog import FileImportPreviewDialog  # noqa: E402
from analytics_studio.local_table_dialogs import TransformDataDialog  # noqa: E402
from analytics_studio.power_query_values import cell_to_text, is_cell_error  # noqa: E402
from analytics_studio.relationship_dialog import RelationshipDialog  # noqa: E402
from test_fix18 import EN_AE_CASES  # noqa: E402
from test_ux16_data import _fill_form  # noqa: E402
from test_ux22_a2_mixed import _edit, _import  # noqa: E402
from test_ux30_a2_step_forms import _small_step  # noqa: E402
from ux28_b4_large_pair import column, pair, settle  # noqa: E402

LOST = "values in {!r} could not be converted and are now empty"
HINT = "Amounts with AED: in Transform data, delete that "
ANSWERS = json.loads((HERE / "ux34_change_type_answers.json").read_text(encoding="utf-8"))
TYPES = ("whole_number", "decimal_number")


def _controller(folder: Path) -> StudioController:
    app = QApplication.instance() or QApplication([])
    c = StudioController(app, QSettings(str(folder / "s.ini"), QSettings.Format.IniFormat))
    c._effective_app_data_dir = lambda: str(folder)
    return c


def _small(text: str) -> StudioController:
    folder = Path(tempfile.mkdtemp())
    path = folder / "sales.csv"
    path.write_text(text, encoding="utf-8")
    c = _controller(folder)
    with patch("analytics_studio.controller.QMessageBox"):
        _import(c, path)
    return c


def _csv(texts: list[str]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["id", "c"])
    writer.writerows([i, text] for i, text in enumerate(texts))
    return out.getvalue()


def _shown(c, name: str = "c") -> list[str | None]:
    """The text of each cell of a small table; None for a blank or an error."""
    return [None if v is None or is_cell_error(v) else cell_to_text(v) for v in column(None, c, name)]


def _rows(key: str, kind: str, culture: str | None) -> list[dict]:
    return [r for r in ANSWERS[key] if r["type"] == kind and r["culture"] == culture]


@pytest.mark.parametrize("key", ["change_type", "shapes"])
@pytest.mark.parametrize("kind", TYPES)
@pytest.mark.parametrize("culture", [None, "en-US", "en-GB"])
def test_small_table_reads_the_saved_answers(key, kind, culture):
    rows = _rows(key, kind, culture)
    if not rows:
        pytest.skip("not asked")
    c = _small(_csv([r["text"] for r in rows]))
    assert c._active_column_type_map()["c"] == "text"
    if culture is None:
        assert c.setColumnType("c", kind), c.statusMessage
    else:  # the Using Locale dialog's own path: a step added in Transform data, then Close & Apply
        _edit(c, [{"op": "convert_type_using_locale", "column": "c", "type": kind, "culture": culture}])
    got = dict(zip([r["text"] for r in rows], (None if v is None else battery.canon(kind, v) for v in _shown(c))))
    assert got == {r["text"]: r["answer"] for r in rows}


@pytest.mark.parametrize("key", ["change_type", "shapes"])
@pytest.mark.parametrize("kind", TYPES)
def test_large_table_reads_the_saved_answers(key, kind):
    rows = _rows(key, kind, None)
    app, small, large = pair(_csv([r["text"] for r in rows]))
    assert large._store_tables_loaded()
    for c in (small, large):
        assert c.setColumnType("c", kind), c.statusMessage
        settle(app, c)
    for c in (small, large):
        got = [None if v is None or is_cell_error(v) else Decimal(str(v)) for v in column(app, c, "c")]
        assert got == [None if r["answer"] is None else Decimal(r["answer"]) for r in rows], c.statusMessage
    lost = sum(r["answer"] is None for r in rows)
    if lost:  # the large table's sentence stays, and its example form is still refused
        assert f"{lost} of {len(rows)} values could not be converted" in large.statusMessage, large.statusMessage


@pytest.mark.parametrize("kind", TYPES)
def test_power_bi_number_rows_through_the_app(kind):
    rows = [r for r in json.loads(battery.ANSWERS.read_text(encoding="utf-8"))
            if r["target"] == kind and r["text"].strip() and "\n" not in r["text"]
            and (kind, r["text"]) not in battery.KNOWN_DIFFERENT and r["power_bi"] != "null"]
    c = _small(_csv([r["text"] for r in rows] + ["word"]))
    assert c.setColumnType("c", kind), c.statusMessage
    want = {r["text"]: None if r["power_bi"] == "error" else battery.canon(kind, r["value"]) for r in rows}
    got = [None if v is None else battery.canon(kind, v) for v in _shown(c)[:-1]]
    assert dict(zip([r["text"] for r in rows], got)) == want


def test_the_import_type_guess_does_not_change(tmp_path):
    assert _small("id,c\n1,(500)\n2,(700)\n")._active_column_type_map()["c"] == "text"
    assert _small('id,c\n1,(500)\n2,"$1,200"\n3,5%\n')._active_column_type_map()["c"] == "text"
    assert _small("id,c\n1,(500)\n2,700\n")._active_column_type_map()["c"] == "text"
    book = Workbook()
    for row in (["id", "c"], [1, "(500)"], [2, "(700)"]):
        book.active.append(row)
    book.save(tmp_path / "a.xlsx")
    c = _controller(tmp_path)

    def load(dialog) -> int:  # the real Navigator: wait for the preview, press Load
        deadline = time.monotonic() + 30
        while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
            QApplication.instance().processEvents()
            time.sleep(0.005)
        dialog.import_button.click()
        return dialog.result()

    with patch.object(FileImportPreviewDialog, "exec", new=load):
        assert c._import_file_path(tmp_path / "a.xlsx"), c.statusMessage
    assert c._active_column_type_map()["c"] == "text"


def test_a_table_without_power_bi_numbers_keeps_its_cells_and_says_so():
    c = _small("id,c\n1,(500)\n2,7\n3,word\n")
    source = c._project["data_sources"][0]
    source["parser_options"].pop("power_bi_numbers")
    for candidate in [*c._raw_candidates.values(), *c._loaded_candidates.values(), *c._query_candidates.values()]:
        candidate.options.pop("power_bi_numbers", None)
    assert c.setColumnType("c", "decimal_number"), c.statusMessage
    assert _shown(c) == [None, "7", None]
    assert "; 2 of 3 " + LOST.format("c") in c.statusMessage, c.statusMessage


def test_nothing_that_converted_before_changes():
    texts = ["1,200", "1_0", " 5 ", "-5", "+5", "1e3", "12,34", "5,5,5", ".5", "007"]
    c = _small(_csv(texts + ["word"]))
    assert c.setColumnType("c", "decimal_number"), c.statusMessage
    assert _shown(c)[:-1] == ["1200", None, "5", "-5", "5", "1000", "1234", "555", "0.5", "7"]


@pytest.mark.parametrize("kind", TYPES)
def test_steps_and_visuals_after_change_type_on_amounts(kind):
    text = 'id,c\n1,(500)\n2,$100\n3,(500)\n4,7\n'
    app, small, large = pair(text)
    for c in (small, large):
        assert c.setColumnType("c", kind), c.statusMessage
        settle(app, c)
        sweep.reset(c)
        sweep.add(c, "card", [("Fields", "c")], title="v")
        card = sweep.settle(app, c, lambda c: c.visualCardData("v"))
        assert Decimal(str(card["value"]).replace(",", "")) == -893, card
    sid = large._active_source_id
    assert _small_step(small, {"op": "filter_rows", "column": "c", "operator": "less_than", "value": "0"})
    assert large.filterStoreRows(sid, "c", "less_than", "0"), large.statusMessage
    settle(app, large)
    assert _small_step(small, {"op": "sort_rows", "column": "id", "direction": "desc"})
    large.sortStoreRows(sid, "id", "desc")
    settle(app, large)
    for c in (small, large):
        assert [int(v) for v in column(app, c, "id")] == [3, 1], c.statusMessage
    assert _small_step(small, {"op": "remove_duplicates", "columns": ["c"]})
    assert [Decimal(str(v)) for v in column(app, small, "c")] == [-500], small.statusMessage
    done = large.removeStoreDuplicates(sid, ["c"])
    settle(app, large)
    if kind == "decimal_number":  # the large table's own limit for a converted decimal column, with or without amounts
        assert "not available for large tables yet" in large.statusMessage, large.statusMessage
    else:
        assert done and [int(v) for v in column(app, large, "c")] == [-500], large.statusMessage


def test_words_after_change_type_count_lost_cells_not_blanks():
    for cells, lost in ((["1", "2", ""], 0), (["1", "x", ""], 1), (["y", "1", "x", ""], 2)):
        c = _small("id,c\n" + "".join(f"{i},{v}\n" for i, v in enumerate(cells)))
        if c._active_column_type_map()["c"] != "text":
            assert c.setColumnType("c", "text"), c.statusMessage
        assert c.setColumnType("c", "decimal_number"), c.statusMessage
        if lost:
            assert f"; {lost} of {len(cells) - 1} " + LOST.format("c") in c.statusMessage, c.statusMessage
        else:
            assert "could not be converted" not in c.statusMessage
        assert HINT not in c.statusMessage


def test_words_name_three_columns_and_count_the_rest():
    c = _small("id,c,d,e,f,g\n1,x,x,x,x,x\n2,7,7,7,7,7\n")
    _edit(c, [{"op": "convert_type", "column": name, "type": "whole_number"} for name in "cdefg"])
    assert c.statusMessage.count("could not be converted") == 3 and "; and 2 more" in c.statusMessage, c.statusMessage


def test_words_after_close_and_apply_two_columns_rename_and_later_steps():
    c = _small("id,c,d\n1,x,y\n2,7,z\n3,8,4\n")
    _edit(c, [{"op": "convert_type", "column": "c", "type": "decimal_number"},
              {"op": "convert_type", "column": "d", "type": "whole_number"},
              {"op": "rename_column", "column": "c", "new_name": "e"}])
    assert "; 1 of 3 " + LOST.format("e") in c.statusMessage, c.statusMessage
    assert "; 2 of 3 " + LOST.format("d") in c.statusMessage, c.statusMessage
    _edit(c, [{"op": "rename_column", "column": "d", "new_name": "f"}])  # a later step says nothing about old ones
    assert "could not be converted" not in c.statusMessage, c.statusMessage


def test_words_after_refresh_with_an_unreadable_cell():
    c = _small("id,c\n1,5\n2,7\n")
    assert c.setColumnType("c", "decimal_number"), c.statusMessage
    Path(c._project["data_sources"][0]["path"]).write_text("id,c\n1,5\n2,oops\n", encoding="utf-8")
    with patch("analytics_studio.controller.QMessageBox"):
        c.refresh_source()
    assert "; 1 of 2 " + LOST.format("c") in c.statusMessage, c.statusMessage


def _old_project(tmp_path: Path) -> StudioController:
    """A project the code before UX34.A2 saved (c: Change Type, d: Using Locale en-AE; all cells but 7 were empty)."""
    for name in ("ux34_a2_old_project.npa", "ux34_a2_old_amounts.csv"):
        shutil.copy(HERE / "fixtures" / name, tmp_path / name)
    c = _controller(tmp_path)
    with patch("analytics_studio.controller.QMessageBox"):
        assert c.open_project_path(tmp_path / "ux34_a2_old_project.npa"), c.statusMessage
    return c


def test_a_project_saved_by_the_old_code_reads_amounts_when_opened_and_refreshed(tmp_path):
    c = _old_project(tmp_path)
    assert _shown(c) == ["-500", "1200", None, "7"]
    with patch("analytics_studio.controller.QMessageBox"):
        c.refresh_source()
    assert _shown(c) == ["-500", "1200", None, "7"]
    assert "; 1 of 4 " + LOST.format("c") in c.statusMessage, c.statusMessage
    assert _shown(c, "d") == ["1200", "-500", "0.05", "7"]  # the saved en-AE step


def _using_locale(c, kind: str, culture: str = "en-AE") -> None:
    """The Using Locale dialog's own path: the step added in Transform data, then Close & Apply."""
    _edit(c, [{"op": "convert_type_using_locale", "column": "c", "type": kind, "culture": culture}])


@pytest.mark.parametrize("kind", TYPES)
def test_en_ae_reads_the_saved_answers(kind):
    rows = _rows("change_type", kind, "en-AE")
    c = _small(_csv([r["text"] for r in rows]))
    _using_locale(c, kind)
    got = [None if v is None else battery.canon(kind, v) for v in _shown(c)]
    assert got == [r["answer"] for r in rows]
    if kind == "decimal_number":  # the cell's text: "500", never "500.0"
        assert not [v for v in _shown(c) if v is not None and v.endswith(".0")]
    assert all(v in (None, str(r["answer"])) for v, r in zip(_shown(c), rows) if "." not in str(r["answer"]))


def test_en_ae_reads_the_m_engine_cases():
    cases = [(text, answer) for text, _from_text, answer in EN_AE_CASES
             if answer is not None and text.strip() and text == text.strip() and "\n" not in text
             and "NaN" not in answer and "Infinity" not in answer]  # no number in a cell: an error, as before
    c = _small(_csv([text for text, _ in cases] + ["word"]))
    _using_locale(c, "decimal_number")

    def canon(answer: str) -> str | None:
        if not answer.startswith("number:"):
            return None
        return battery.canon("decimal_number", answer.removeprefix("number:"))

    got = [None if v is None else battery.canon("decimal_number", v) for v in _shown(c)[:-1]]
    wrong = {t: (g, a) for (t, a), g in zip(cases, got) if g != canon(a)}
    assert not wrong


def test_en_ae_without_power_bi_numbers_is_read_as_before():
    c = _small("id,c\n1,AED 5\n2,7\n3,word\n")
    c._project["data_sources"][0]["parser_options"].pop("power_bi_numbers")
    for candidate in [*c._raw_candidates.values(), *c._loaded_candidates.values(), *c._query_candidates.values()]:
        candidate.options.pop("power_bi_numbers", None)
    _using_locale(c, "decimal_number")
    assert _shown(c) == [None, "7", None]
    assert HINT not in c.statusMessage and "; 2 of 3 " + LOST.format("c") in c.statusMessage, c.statusMessage


def test_no_hint_to_use_en_ae_after_using_en_ae():
    c = _small("id,c\n1,aed 5\n2,AED 7\n")
    _using_locale(c, "decimal_number")
    assert _shown(c) == [None, "7"]
    assert HINT not in c.statusMessage, c.statusMessage


def test_remove_errors_after_change_type_keeps_the_amount_rows():
    c = _small("id,c\n1,(500)\n2,word\n3,7\n")
    _edit(c, [{"op": "convert_type", "column": "c", "type": "decimal_number"}, {"op": "remove_rows_with_errors"}])
    assert _shown(c) == ["-500", "7"], c.statusMessage  # before UX34.A2 the (500) row was an error and was removed


@pytest.mark.parametrize("large_side", [False, True])
def test_a_relationship_on_a_column_of_amounts(tmp_path, large_side):
    app, small, large = pair("id,c\n1,(500)\n2,$100\n3,(500)\n4,7\n")
    c = large if large_side else small
    fact = c.activeTableId
    assert c.setColumnType("c", "whole_number"), c.statusMessage
    settle(app, c)
    (tmp_path / "dim.csv").write_text("k,name\n-500,loss\n100,gain\n7,other\n", encoding="utf-8")
    with patch("analytics_studio.controller.QMessageBox"):
        dim = _import(c, tmp_path / "dim.csv")
    dialog = RelationshipDialog(
        c._table_catalog, [], lambda items: c._validate_relationship_candidate(items))
    _fill_form(dialog, fact, "c", dim, "k")
    dialog._apply_form()
    with patch.object(dialog, "exec", side_effect=lambda: (dialog._save(), dialog.result())[1]), \
            patch("analytics_studio.controller.RelationshipDialog", return_value=dialog):
        assert c.manage_relationships(), c.statusMessage
    sweep.reset(c)
    c.selectTable(dim)
    sweep.add(c, "slicer", [("Fields", "name")], title="s")
    c.selectTable(fact)
    sweep.add(c, "card", [("Fields", "c")], title="v")
    sweep.settle(app, c, lambda c: c.slicerItems("s", ""))
    c.selectVisual("")
    c.toggle_cross_filter("s", "loss")
    card = sweep.settle(app, c, lambda c: c.visualCardData("v"))
    assert Decimal(str(card["value"]).replace(",", "")) == -1000, (card, c.statusMessage)


SPELLINGS = ["AED (500)", "AED(500)", "AED (1,200)", "AED ( 500 )", "(500) AED", "AED (5.00)"]


@pytest.mark.parametrize("kind", TYPES)
def test_en_ae_step_over_bracketed_aed_amounts_is_not_refused(kind):
    c = _small(_csv(SPELLINGS + ["7"]))
    _using_locale(c, kind)
    assert _shown(c) == [None] * 6 + ["7"], c.statusMessage  # error cells, as before UX34.A2


def test_a_saved_en_ae_step_over_bracketed_aed_amounts_opens_and_refreshes(tmp_path):
    """The project was saved by the code before UX34.A2: the same cells, but for "AED 5" which en-AE now reads."""
    for name in ("ux34_a2_old_en_ae.npa", "ux34_a2_old_en_ae.csv"):
        shutil.copy(HERE / "fixtures" / name, tmp_path / name)
    c = _controller(tmp_path)
    with patch("analytics_studio.controller.QMessageBox"):
        assert c.open_project_path(tmp_path / "ux34_a2_old_en_ae.npa"), c.statusMessage
        assert _shown(c, "d") == [None] * 6 + ["5", "7"], c.statusMessage
        c.refresh_source()
    assert _shown(c, "d") == [None] * 6 + ["5", "7"], c.statusMessage
    assert "; 6 of 8 " + LOST.format("d") in c.statusMessage, c.statusMessage


@pytest.mark.parametrize("from_data_view", [True, False])
def test_the_route_the_aed_sentence_names_reads_the_amount(from_data_view):
    c = _small('id,c\n1,"AED 1,200"\n2,7\n')
    if from_data_view:
        assert c.setColumnType("c", "whole_number"), c.statusMessage
    else:
        _edit(c, [{"op": "convert_type", "column": "c", "type": "whole_number"}])
    said = c.statusMessage
    assert "1 of 2 " + LOST.format("c") in said, said
    name = said.split(HINT)[1].split(" step, then use Change Type, Using Locale, en-AE.")[0]

    def session(dialog):  # as a user: pick the named step, Delete, Using Locale on the ribbon, Add step, Close & Apply
        rows = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
        dialog.step_list.setCurrentRow(rows.index(name))
        dialog.remove_button.click()
        dialog.ribbon_command_buttons["convert_type_using_locale"].click()
        dialog.column_combo.setCurrentIndex(dialog.column_combo.findText("c"))
        dialog.option_combo.setCurrentIndex(dialog.option_combo.findData("whole_number"))
        dialog.culture_edit.setText("en-AE")
        dialog.add_button.click()
        dialog.apply_button.click()
        return dialog.result()

    with patch.object(TransformDataDialog, "exec", new=session):
        assert c.transform_data_dialog(), c.statusMessage
    assert _shown(c) == ["1200", "7"], c.statusMessage
    assert "could not be converted" not in c.statusMessage and HINT not in c.statusMessage, c.statusMessage


def test_the_aed_sentence_is_said_after_refresh_and_names_the_step(tmp_path):
    c = _old_project(tmp_path)
    with patch("analytics_studio.controller.QMessageBox"):
        c.refresh_source()
    assert HINT + "Changed Type" in c.statusMessage, c.statusMessage
