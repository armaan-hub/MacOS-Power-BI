"""UX20.B1 OI-432 (tool): an error cell of the BASE is asked from Power BI as an M error, never as the text of its message."""

import json
from pathlib import Path

from tools import pq_ribbon_hunt as hunt

ERROR_CELL = {"t": "PowerQueryCellError", "v": "Error: Cannot convert value 'five' to whole_number."}
SAVED = json.loads(Path(__file__).with_name("pq_ribbon_hunt_answers.json").read_text(encoding="utf-8"))


def test_oi432_an_error_cell_is_written_as_an_m_error():
    assert hunt.m_literal(ERROR_CELL) == 'error "Cannot convert value \'five\' to whole_number."'
    assert hunt.m_literal({"t": "str", "v": "Error: typed text"}) == '"Error:#(0020)typed text"'
    assert hunt.m_table(["a"], [[ERROR_CELL]]) == '#table({"a"}, {{error "Cannot convert value \'five\' to whole_number."}})'


def test_oi432_compare_names_a_saved_question_that_held_an_error_as_text(tmp_path):
    rows = [[{"t": "int", "v": "999"}]]
    results = [{"id": rid, "file_kind": "small", "status": "DRIVEN-UNCHECKED", "reason": "driven", "columns_after": ["x"],
                "rows_after_cells": rows, "m_self": "let new M", "command": rid, "family": "f", "place": "Add Column", "warnings": [], "invariants": []} for rid in ("R209", "R210", "R212", "R213")]
    (tmp_path / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results), encoding="utf-8")
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({r["id"]: SAVED[r["id"]] for r in results}), encoding="utf-8")
    hunt.compare_mode([str(answers)], [str(tmp_path)], tmp_path / "out", 4)
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    text = json.dumps(report)
    assert text.count("question held an error as text") >= 4
    assert "M changed" not in text.replace("M changed: ask again 0", "")
    assert "differs from Power BI" not in text


def test_oi432_a_question_with_an_error_row_stays_answerable():
    base = {"headers": ["a"], "rows": [[ERROR_CELL], [{"t": "int", "v": "2"}]]}
    m, _ = hunt.m_expression(base, None, "Table.RowCount(Prev)", "Prev")
    assert "Table.ReplaceErrorValues(Result" in m and m.endswith("in\n  Shown")
    assert hunt.same_cell(ERROR_CELL, ("text", hunt.ERROR_MARK))
    assert not hunt.same_cell({"t": "int", "v": "2"}, ("text", hunt.ERROR_MARK))
    clean, _ = hunt.m_expression({"headers": ["a"], "rows": base["rows"][1:]}, None, "Prev", "Prev")
    assert "Shown" not in clean


def test_oi432_a_real_text_cell_that_starts_error_is_not_read_as_an_error(tmp_path):
    cell = {"t": "str", "v": "Error: typed text"}
    question, _ = hunt.m_expression({"headers": ["a"], "rows": [[cell]]}, None, "Prev", "Prev")
    assert 'error "' not in question and "Shown" not in question
    result = {"id": "R1", "file_kind": "small", "status": "DRIVEN-UNCHECKED", "reason": "driven", "columns_after": ["a"],
              "rows_after_cells": [[cell]], "m_self": question, "command": "R1", "family": "f", "place": "Home", "warnings": [], "invariants": []}
    (tmp_path / "results.jsonl").write_text(json.dumps(result) + "\n", encoding="utf-8")
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({"R1": {"m": question, "answer": SAVED["R209"]["answer"]}}), encoding="utf-8")
    hunt.compare_mode([str(answers)], [str(tmp_path)], tmp_path / "out", 1)
    assert "question held an error as text 1" not in (tmp_path / "out" / "report.json").read_text(encoding="utf-8")
    assert not hunt.ERROR_AS_TEXT_IN_M.search(question)
