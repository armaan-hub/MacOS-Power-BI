"""UX32.A2: the text a NEW Change Type to Text writes (mark ``cells: pbi_decimal``), small and large table.
OI-789 expected values: Power BI's answers in briefs/UX32_pbi_answers.md (#date(9,6,1) -> "6/1/0009" and so on)."""
import json
import random
import re
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import QSettings

import test_ux11_store_relationship as star
from test_ux31_b2_saved_text import DATETIMES, NUMBERS

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b4_large_pair import column, pair, settle  # noqa: E402
from analytics_studio import transformations as engine  # noqa: E402
from analytics_studio.store import pq_facts  # noqa: E402
from analytics_studio.file_import import ImportCandidate, parse_file  # noqa: E402

DATES = [("0009-06-01", "6/1/0009"), ("0999-12-31", "12/31/0999"), ("1000-06-01", "6/1/1000")]
TIMES = [("0009-06-01 13:05:09", "6/1/0009 1:05:09 PM"), ("0999-06-01 00:00:00", "6/1/0999 12:00:00 AM"),
         ("2026-06-01 00:00:00", "6/1/2026 12:00:00 AM")]


def _change(app, controller, name, *kinds):
    for kind in kinds:
        assert controller.setColumnType(name, kind), controller.statusMessage
        settle(app, controller)


def _untype(controller):
    """The table as an old import left it: no option ``power_bi_typed``."""
    controller._loaded_candidates[controller._active_source_id].options.pop("power_bi_typed", None)
    for source in controller._project["data_sources"]:
        for key in ("import_options", "options"):
            (source.get(key) or {}).pop("power_bi_typed", None)


@pytest.mark.parametrize("typed", [True, False], ids=["typed-import", "untyped-import"])
@pytest.mark.parametrize("kind,cases", [("date", DATES), ("datetime", TIMES)], ids=["date", "datetime"])
def test_a_year_below_1000_has_four_digits(kind, cases, typed):
    app, small, large = pair("q,c\n" + "".join(f"{i},{v}\n" for i, (v, _) in enumerate(cases)))
    for size, controller in (("small", small), ("large", large)):
        if not typed:
            _untype(controller)
        _change(app, controller, "c", kind, "text")
        assert column(app, controller, "c") == [want for _, want in cases], (size, controller.statusMessage)


def test_a_json_import_writes_four_digits(tmp_path):
    path = tmp_path / "d.json"
    path.write_text(json.dumps([{"c": v} for v, _ in DATES]))
    raw = parse_file(path)
    steps = [{"op": "convert_type", "column": "c", "type": "date"}]
    steps, _ = engine.mark_new_steps(
        [], engine.validate_steps(steps + [{"op": "convert_type", "column": "c", "type": "text"}]), raw.options,
        lambda index, marked: {"c": "date"} if index else {"c": "text"})
    assert steps[-1]["cells"] == "pbi_decimal"
    assert [row["c"] for row in engine.apply_transformations(raw, steps).rows] == [want for _, want in DATES]


@pytest.mark.parametrize("mark", ["pbi_text", "typed-none"])
def test_a_saved_step_keeps_its_year(mark):
    raw = ImportCandidate(headers=["c"], rows=[{"c": "0009-06-01"}], kind="csv", options={"power_bi_typed": True}, notices=[])
    text = {"op": "convert_type", "column": "c", "type": "text", **({"cells": mark} if mark == "pbi_text" else {})}
    steps = [{"op": "convert_type", "column": "c", "type": "date"}, text]
    assert [r["c"] for r in engine.apply_transformations(raw, engine.validate_steps(steps)).rows] == ["6/1/9"]


@pytest.mark.parametrize("mark", ["pbi_decimal", "pbi_text"])
def test_a_saved_mixed_step_keeps_its_text(mark):
    """fix37 wrote ``pbi_decimal`` on a Change Type holding Text and Decimal number: its text stays."""
    raw = ImportCandidate(headers=["c", "n"], rows=[{"c": "0009-06-01", "n": "1.5"}], kind="csv",
                          options={"power_bi_typed": True}, notices=[])
    steps = [{"op": "convert_type", "column": "c", "type": "date"},
             {"op": "transform_column_types", "columns": [["c", "text"], ["n", "decimal_number"]], "cells": mark}]
    assert [r["c"] for r in engine.apply_transformations(raw, engine.validate_steps(steps)).rows] == ["6/1/9"]


def _save_and_open(app, controller, path, rewrite=None):
    assert controller._save_to(path), controller.statusMessage
    if rewrite:
        saved = json.loads(path.read_text())
        rewrite(saved)
        path.write_text(json.dumps(saved))
    fresh = type(controller)(app, QSettings(str(path.with_suffix(".ini")), QSettings.Format.IniFormat))
    fresh._effective_app_data_dir = controller._effective_app_data_dir
    if controller._project_store is not None:
        controller._project_store.close()  # one process may hold a large-data store only once
    with patch("analytics_studio.controller.QMessageBox"):
        assert fresh.open_project_path(path), fresh.statusMessage
        settle(app, fresh)
    return fresh


def test_a_fix37_project_with_a_mixed_step_opens_with_the_same_cells(tmp_path):
    """One Change Type holding Text and Decimal number, marked as fix37 wrote it: year 9, year 999 and 17 digits keep
    fix37's text through the controller. A large table cannot hold such a step (store/pq_plan.py has no
    transform_column_types), so for the same file it holds its single-column steps: the cells survive save and open."""
    app, small, large = pair("d,m,n\n0009-06-01,1.2345678901234567e-7,1.5\n0999-12-31,0.5,2.5\n"
                             "2026-06-01,0.25,3.5\n2026-06-02,0.75,4.5\n")
    fix37 = [{"op": "convert_type", "column": "d", "type": "date", "cells": "pbi_text"},
             {"op": "convert_type", "column": "m", "type": "decimal_number", "cells": "pbi_decimal"},
             {"op": "transform_column_types", "columns": [["d", "text"], ["m", "text"], ["n", "decimal_number"]],
              "cells": "pbi_decimal"}]
    _change(app, small, "n", "decimal_number")

    def rewrite(saved):
        saved["data_sources"][0]["transform_steps"] = fix37

    fresh = _save_and_open(app, small, tmp_path / "small.asproj", rewrite)
    assert column(app, fresh, "d")[:2] == ["6/1/9", "12/31/999"], fresh.statusMessage
    assert column(app, fresh, "m")[:2] == ["1.2345678901234567E-7", "0.5"], fresh.statusMessage

    _change(app, large, "d", "date", "text")
    _change(app, large, "m", "decimal_number", "text")
    before = [column(app, large, name) for name in ("d", "m")]
    assert before[0][:2] == ["6/1/0009", "12/31/0999"]
    fresh = _save_and_open(app, large, tmp_path / "large.asproj")
    assert [column(app, fresh, name) for name in ("d", "m")] == before, fresh.statusMessage


def _reopen(app, controller, path, mark):
    """Save, rewrite the to-text step's mark in the file as ``mark`` (what UX28 to UX31 wrote), open afresh."""
    assert controller._save_to(path), controller.statusMessage
    saved = json.loads(path.read_text())
    steps = [step for source in saved["data_sources"]
             for step in [*source.get("transform_steps", []),
                          *((source.get("store") or {}).get("derived") or {}).get("steps", [])]]
    changed = [step for step in steps if step.get("op") == "convert_type" and step.get("type") == "text"]
    for step in changed:
        step["cells"] = mark
    path.write_text(json.dumps(saved))
    settings = QSettings(str(path.with_suffix(".ini")), QSettings.Format.IniFormat)
    fresh = type(controller)(app, settings)
    fresh._effective_app_data_dir = controller._effective_app_data_dir
    if controller._project_store is not None:
        controller._project_store.close()  # one process may hold a large-data store only once
    assert fresh.open_project_path(path), fresh.statusMessage
    settle(app, fresh)
    return fresh, len(changed)


def test_a_project_with_a_saved_pbi_text_step_opens_with_the_same_cells(tmp_path):
    """Small: the step replays with the UX31 text. Large: the stored table is opened, no step runs again."""
    app, small, large = pair("q,c\n" + "".join(f"{i},{v}\n" for i, (v, _) in enumerate(DATES)))
    for size, controller, want in (("small", small, ["6/1/9", "12/31/999", "6/1/1000"]),
                                   ("large", large, [text for _, text in DATES])):
        _change(app, controller, "c", "date", "text")
        with patch("analytics_studio.controller.QMessageBox"):
            fresh, changed = _reopen(app, controller, tmp_path / f"{size}.asproj", "pbi_text")
        assert changed, size
        assert column(app, fresh, "c") == want, (size, fresh.statusMessage)


# ---- OI-767: more than 15 significant digits of a number read from a CSV file's text


@pytest.mark.parametrize("first", ["decimal_number", None], ids=["decimal-first", "direct"])
@pytest.mark.parametrize("items,kind", [(NUMBERS, "decimal_number"), (DATETIMES, "datetime")], ids=["number", "time"])
def test_every_saved_answer_on_both_sizes(items, kind, first):
    """ux30_data/pbi_answers/UX30_A1_1_out.json: DIFFERS is empty."""
    app, small, large = pair("V,Qty\n" + "".join(f"{value},1\n" for _, value, _ in items))
    for size, controller in (("small", small), ("large", large)):
        _change(app, controller, "V", *([kind, "text"] if first else ["text"]))
        got = column(app, controller, "V")
        assert [(i, g) for (i, _, want), g in zip(items, got) if g != want] == [], size


def _plain(text):
    """Plain Python: the digits of ``text`` when it has more than 15 significant ones and is below 1e16, else None."""
    value = Decimal(text.replace(",", ""))
    digits = "".join(map(str, value.as_tuple().digits)).strip("0")
    return format(value, "f") if len(digits) > 15 and abs(value) < Decimal("1e16") else None


def _sweep_cells():
    random.seed(32)
    cells = ["1,234,567,890,123,456.7", "+0001234567890123456.70", "-0.123456789012345678", "1234567890123456000",
             "0000.00000012345678901234561", "9999999999999999", "-1,000.0000000000000001"]
    for _ in range(3000):
        n = random.randint(1, 19)
        d = "".join(random.choice("0123456789") for _ in range(n))
        k = random.randint(0, n)
        t = (d[:k] or "0") + ("." + d[k:] if d[k:] else "")
        if random.random() < .15:
            t = random.choice(["-", "+"]) + t
        if random.random() < .1:
            t += f"e{random.randint(-9, 9)}"
        if random.random() < .1 and "." in t and "e" not in t:
            t += "0" * random.randint(1, 4)
        cells.append(t)
    return cells


def test_the_sweep_small_against_large():
    """Plain digits, which the import reads as Decimal number: straight to Text, both sizes through the app."""
    cells = [c for c in _sweep_cells() if re.fullmatch(r"-?([1-9][0-9]*|0)[.][0-9]+", c)]
    app, small, large = pair("V,Qty\n1.5,1\n" + "".join(f"{c},1\n" for c in cells))
    got = []
    for controller in (small, large):
        assert controller._active_column_type_map().get("V") == "decimal_number"
        _change(app, controller, "V", "text")
        got.append(column(app, controller, "V"))
    assert [(c, a, b) for c, a, b in zip(["1.5", *cells], *got) if a != b][:10] == []
    long = [(c, g, _plain(c)) for c, g in zip(cells, got[0][1:]) if _plain(c) is not None]
    assert len(long) > 300
    assert [item for item in long if item[1] != item[2]][:10] == []


def test_the_sweep_of_every_spelling_small_against_large():
    """Commas, signs, leading zeros and exponents: the import reads the column as text, so it is changed to Decimal
    number first; on the large table a rename keeps the Text step from replacing that one."""
    cells = _sweep_cells()
    _app, small = None, [r["V"] for r in _cells([DECIMAL, TEXT], rows=[{"V": c} for c in cells]).rows]
    app, _, large = pair("V,Qty\n" + "".join(f'"{c}",1\n' for c in cells))
    _change(app, large, "V", "decimal_number")
    assert large.renameActiveStoreColumn("V", "W"), large.statusMessage
    settle(app, large)
    _change(app, large, "W", "text")
    got = column(app, large, "W")
    assert [(c, a, b) for c, a, b in zip(cells, small, got) if a != b][:10] == []
    assert small[:2] == ["1234567890123456.7", "1234567890123456.70"]


def test_plain_long_cells_need_no_facts_and_no_run_cap(monkeypatch):
    """MUST 2 of UX31.B2 review 2: with the run cap at 5 a large table still converts, as the small one does."""
    cells = [f"{i}.1234567890123456" for i in range(1, 9)] + [f"123456789012345{i}.5" for i in range(8)] + \
            [f"+{i},000.0000000000000001" for i in range(1, 9)]
    app, small, large = pair("V,Qty\n" + "".join(f'"{c}",1\n' for c in cells))
    monkeypatch.setattr(pq_facts, "CONVERT_RUN_CAP", 5)
    for size, controller in (("small", small), ("large", large)):
        _change(app, controller, "V", "text")
        assert column(app, controller, "V") == [_plain(c) for c in cells], (size, controller.statusMessage)


def test_a_value_replaced_in_a_large_table_keeps_todays_text():
    """Changed in place: not the file's text any more. ``LONG`` is item 0 of UX30_A1_1; before this change the app
    wrote the double's 15 digits for it, 0.123456789012346 (plain Python: format(float(LONG), ".15g"))."""
    app, _small, large = pair(f"V,Qty\n{LONG},1\n5,1\n")
    _change(app, large, "V", "decimal_number") if large._active_column_type_map().get("V") != "decimal_number" else None
    assert large.replaceActiveStoreValue("V", "5", "6"), large.statusMessage
    settle(app, large)
    _change(app, large, "V", "text")
    assert column(app, large, "V")[0] == OLD, large.statusMessage


def _cells(steps, kind="csv", rows=None, headers=("V",)):
    raw = ImportCandidate(headers=list(headers), rows=[dict(r) for r in rows or [{"V": LONG}]], kind=kind,
                          options={"power_bi_typed": True}, notices=[])
    return engine.apply_transformations(raw, engine.validate_steps(steps))


DECIMAL = {"op": "convert_type", "column": "V", "type": "decimal_number", "cells": "pbi_decimal"}
TEXT = {"op": "convert_type", "column": "V", "type": "text", "cells": "pbi_decimal"}
LONG = "0.1234567890123456"  # item 0 of UX30_A1_1
OLD = format(float(LONG), ".15g") if float(format(float(LONG), ".15g")) == float(LONG) else format(float(LONG), ".17g")


@pytest.mark.parametrize("steps,kind", [
    ([DECIMAL, TEXT], "query"),  # appended or merged rows
    ([DECIMAL, TEXT], "excel"), ([DECIMAL, TEXT], "json"), ([DECIMAL, TEXT], "parquet"),
    ([DECIMAL, {"op": "replace_value", "column": "V", "value": "5", "replacement": "6"}, TEXT], "csv"),
    ([DECIMAL, {"op": "fill_down", "columns": ["V"]}, TEXT], "csv"),
    ([DECIMAL, {**TEXT, "cells": "pbi_text"}], "csv"),  # a saved step
], ids=["query", "excel", "json", "parquet", "replaced", "filled", "saved-pbi_text"])
def test_these_tables_keep_todays_text(steps, kind):
    got = _cells(steps, kind).rows[0]["V"]
    assert got == _cells([DECIMAL, {**TEXT, "cells": "pbi_text"}]).rows[0]["V"]
    assert kind != "csv" or steps[1]["op"] == "convert_type" or got != LONG or OLD == LONG


def test_a_renamed_column_of_the_file_keeps_its_digits():
    steps = [DECIMAL, {"op": "rename_column", "column": "V", "new_name": "W"}, {**TEXT, "column": "W"}]
    assert _cells(steps).rows[0]["W"] == LONG


def test_a_calculated_column_keeps_todays_text():
    """[V] / 3 is computed: not the file's text. Today's text of the same steps under the saved mark."""
    custom = {"op": "add_custom_column", "name": "C", "expression": "[V] / 3"}
    made = [DECIMAL, custom]
    new = _cells([*made, {**TEXT, "column": "C"}]).rows[0]["C"]
    assert new == _cells([*made, {**TEXT, "column": "C", "cells": "pbi_text"}]).rows[0]["C"]


def test_excel_thirds_stay():
    """tests/pq_audit1_answers.json key 210: 1/3 is 0.33333333333333331."""
    raw = ImportCandidate(headers=["V"], rows=[{"V": 1 / 3}, {"V": 2 / 3}], kind="excel",
                          options={"power_bi_typed": True}, notices=[])
    got = [r["V"] for r in engine.apply_transformations(raw, engine.validate_steps([DECIMAL, TEXT])).rows]
    assert got == ["0.33333333333333331", "0.66666666666666663"]


def test_merge_columns_and_a_slicer_on_the_new_text():
    steps = [DECIMAL, TEXT, {"op": "merge_columns", "columns": ["V", "Q"], "separator": "|", "new_name": "M"}]
    got = _cells(steps, rows=({"V": LONG, "Q": "a"},), headers=("V", "Q"))
    assert got.rows[0]["M"] == LONG + "|a"
    app, small, large = pair(f"V,Qty\n{LONG},1\n0.5,1\n")
    for controller in (small, large):
        _change(app, controller, "V", "text")
        star.add(controller, "slicer", "s", [("Fields", "sales", "V")])
        found = star.pump(app, controller, lambda c: c.slicerItems("s", ""))
        assert sorted(str(item["label"]) for item in found) == [LONG, "0.5"], found
