"""UX32.A2: the text a NEW Change Type to Text writes (mark ``cells: pbi_decimal``), small and large table.
OI-789 expected values: Power BI's answers in briefs/UX32_pbi_answers.md (#date(9,6,1) -> "6/1/0009" and so on)."""
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import QSettings

import test_ux11_store_relationship as star

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b4_large_pair import column, pair, settle  # noqa: E402
from analytics_studio import transformations as engine  # noqa: E402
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
