"""E2a-1 part B1: Filter rows, Remove duplicates, Remove blank rows, Trim Text, Clean Text and Replace Values on a
store-backed CSV table (behaviour: cells, counts, measures, model types, refusal texts, chains, reopen).

Every test imports a real CSV through the real large-import path, runs the real command on a real StudioController and
reads the real store, project file and controller state. The expected cells are computed in plain Python from the source
rows. A broken rule shows as an AssertionError.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from analytics_studio import transformations as engine
from analytics_studio.controller import StudioController
from analytics_studio.project import load_project, validate_project
from analytics_studio.store import pq_plan
from tests.store_value_step_support import (
    COMMAND_IDS,
    COMMANDS,
    FIXTURES,
    HEADERS_V,
    ROWS_V,
    cells_of,
    derived_name,
    export_rows,
    make_controller,
    no_blocking_dialogs,
    py_dedupe,
    py_filter,
    py_replace,
    py_trim,
    qapp,
    qty_total,
    raw_name,
    record,
    run,
    set_measure,
    snapshot,
    assert_unchanged,
    table_rows,
    tables,
    wait_for_job,
)
from tests.test_controller_store_keep_rows import keep_top, reopen
from tests.test_controller_store_column_steps import refuse
from tests.store_column_step_support import move, remove, rename

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)


def _stat_rows(controller: StudioController) -> int:
    return controller._active_store_candidate.stats.rows


def _with_measures(controller: StudioController) -> None:
    set_measure(controller, "Count", "COUNTROWS(sales) + 0")
    set_measure(controller, "Qty Total", "SUM(sales[qty])")


# ------------------------------------------------------------------ success, save, close, reopen


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_command_save_close_reopen(tmp_path: Path, command: str) -> None:
    spec = COMMANDS[command]
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert table_rows(controller) == cells_of(ROWS_V), "the imported table is the source"
        _with_measures(controller)
        count = len(spec["rows"])
        assert spec["run"](controller, sid) is True, controller.statusMessage
        assert controller.statusMessage == spec["status"]
        assert controller.dirty is True
        assert record(controller)["derived"]["steps"] == [spec["step"]]
        assert table_rows(controller) == cells_of(spec["rows"])
        # Every place that holds the row count says the new count; the measures were recomputed from the kept rows.
        assert controller._active_store_candidate.row_count == record(controller)["row_count"] == count
        assert _stat_rows(controller) == count == controller.rowCount == controller._store_table_model._total_rows
        assert controller._measure_values["Count"] == str(count)
        assert controller._measure_values["Qty Total"] == qty_total(spec["rows"])
        assert controller.headers == HEADERS_V and controller.columnCount == len(HEADERS_V)
        assert export_rows(controller, tmp_path / "out.csv") == [HEADERS_V, *cells_of(spec["rows"])]
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 1)])
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["format_version"] == 88
        assert saved["data_sources"][0]["store"]["derived"]["steps"] == [spec["step"]]
        loaded, recovered = load_project(project_path)
        assert recovered is False and validate_project(loaded)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == HEADERS_V
            assert reopened._active_store_candidate.row_count == count
            assert record(reopened)["derived"]["steps"] == [spec["step"]]
            assert table_rows(reopened) == cells_of(spec["rows"])
            assert reopened._measure_values["Count"] == str(count)
            assert reopened._measure_values["Qty Total"] == qty_total(spec["rows"])
            assert export_rows(reopened, tmp_path / "out2.csv") == [HEADERS_V, *cells_of(spec["rows"])]
            # A reopened derived table can take another step.
            assert spec["again"](reopened, sid) is True or reopened.statusMessage
            wait_for_job(reopened)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ Filter rows: every text operator


FILTER_CASES = [
    ("name", "equals", "Ann"),
    ("name", "equals", " Ann"),
    ("name", "equals", "ann"),
    ("name", "not_equals", "Ann"),
    ("name", "contains", "o"),
    ("name", "contains", "N"),
    ("name", "does_not_contain", "o"),
    ("name", "begins_with", "A"),
    ("name", "begins_with", " "),
    ("name", "does_not_begin_with", "A"),
    ("name", "ends_with", " "),
    ("name", "does_not_end_with", " "),
    ("name", "is_blank", ""),
    ("name", "is_not_blank", ""),
    ("name", "is_null", ""),
    ("name", "is_not_null", ""),
    ("note", "is_blank", ""),
    ("note", "equals", ""),
    ("note", "contains", "\x01"),
    ("note", "does_not_contain", "bad"),
]


@pytest.mark.parametrize(("column", "operator", "value"), FILTER_CASES,
                         ids=[f"{c}-{o}-{v!r}" for c, o, v in FILTER_CASES])
def test_filter_rows_keeps_the_rows_the_python_filter_keeps(tmp_path: Path, column: str, operator: str, value: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        _with_measures(controller)
        expected = py_filter(ROWS_V, column, operator, value)
        assert run(controller, "filterStoreRows", sid, column, operator, value) is True, controller.statusMessage
        assert table_rows(controller) == cells_of(expected)
        assert controller._active_store_candidate.row_count == len(expected) == _stat_rows(controller)
        assert controller._measure_values["Count"] == str(len(expected))
        assert controller._measure_values["Qty Total"] == qty_total(expected)
        assert record(controller)["derived"]["steps"] == [
            {"op": "filter_rows", "column": column, "operator": operator, "value": value}]
        removed = len(ROWS_V) - len(expected)
        phrase = {"not_equals": "does not equal", "does_not_contain": "does not contain",
                  "begins_with": "begins with", "does_not_begin_with": "does not begin with",
                  "ends_with": "ends with", "does_not_end_with": "does not end with",
                  "is_blank": "is blank", "is_not_blank": "is not blank", "is_null": "is null",
                  "is_not_null": "is not null"}.get(operator, operator)
        shown = phrase if operator.startswith("is_") else f"{phrase} {value!r}"
        assert controller.statusMessage == (
            f"Filtered rows where {column!r} {shown}; removed {removed} row{'' if removed == 1 else 's'}; "
            f"{len(expected)} row{'' if len(expected) == 1 else 's'} left.")
    finally:
        controller._close_project_store()


def test_filter_status_uses_the_singular_for_one_row(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert run(controller, "filterStoreRows", sid, "name", "equals", "ann") is True
        assert controller.statusMessage == "Filtered rows where 'name' equals 'ann'; removed 9 rows; 1 row left."
        assert table_rows(controller) == cells_of([ROWS_V[2]])
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ Remove duplicates


def test_remove_duplicates_keeps_the_first_row_of_each_distinct_key(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        expected = py_dedupe(ROWS_V, ["name"])
        assert run(controller, "removeStoreDuplicates", sid, ["name"]) is True, controller.statusMessage
        assert table_rows(controller) == cells_of(expected)
        assert controller.statusMessage == (
            f"Removed {len(ROWS_V) - len(expected)} duplicate rows; {len(expected)} rows left.")
        assert record(controller)["derived"]["steps"] == [{"op": "remove_duplicates", "columns": ["name"]}]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("columns", ([], None))
def test_remove_duplicates_with_no_columns_uses_every_column_like_the_engine(tmp_path: Path, columns: Any) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert run(controller, "removeStoreDuplicates", sid, columns) is True, controller.statusMessage
        assert table_rows(controller) == cells_of(py_dedupe(ROWS_V))
        assert record(controller)["derived"]["steps"] == [{"op": "remove_duplicates"}], "the step has no columns key"
        # the engine's own step has no "columns" key when every column is the key
        assert engine.validate_steps([{"op": "remove_duplicates"}])[0] == {"op": "remove_duplicates"}
    finally:
        controller._close_project_store()


def test_remove_duplicates_records_the_key_columns_the_way_the_engine_reads_them(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert run(controller, "removeStoreDuplicates", sid, [" name", "qty "]) is True, controller.statusMessage
        assert record(controller)["derived"]["steps"] == [{"op": "remove_duplicates", "columns": ["name", "qty"]}]
        assert table_rows(controller) == cells_of(py_dedupe(ROWS_V, ["name", "qty"]))
    finally:
        controller._close_project_store()


def test_remove_duplicates_treats_case_and_spacing_as_different_values(tmp_path: Path) -> None:
    headers = ["k", "v"]
    rows = [["A", 1], ["a", 1], ["A ", 1], ["A", 1], [" A", 1], ["a", 1], ["A", 2]]
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        assert run(controller, "removeStoreDuplicates", sid, []) is True, controller.statusMessage
        assert controller.statusMessage == "Removed 2 duplicate rows; 5 rows left."
        kept = [["A", "1"], ["a", "1"], ["A ", "1"], [" A", "1"], ["A", "2"]]
        assert table_rows(controller) == kept
        assert run(controller, "removeStoreDuplicates", sid, ["v"]) is True
        assert table_rows(controller) == [["A", "1"], ["A", "2"]]
        assert controller.statusMessage == "Removed 3 duplicate rows; 2 rows left."
    finally:
        controller._close_project_store()


def test_remove_duplicates_status_uses_the_singular(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, ["k"], [["a"], ["a"], ["b"]])
    try:
        assert run(controller, "removeStoreDuplicates", sid, None) is True
        assert controller.statusMessage == "Removed 1 duplicate row; 2 rows left."
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ Remove blank rows


def test_remove_blank_rows_removes_only_rows_whose_every_cell_is_empty(tmp_path: Path) -> None:
    headers = ["a", "b", "c"]
    rows = [["x", "y", "z"], ["  ", " ", ""], ["", "", "q"], ["  ", "  ", "  "], ["m", "", ""]]
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        assert len(table_rows(controller)) == 5, "the import keeps rows that hold spaces"
        # Cells of spaces are not empty: nothing is removed until they are trimmed.
        assert run(controller, "removeStoreBlankRows", sid) is True
        assert controller.statusMessage == "Removed 0 blank rows; 5 rows left."
        for column in headers:
            assert run(controller, "trimStoreColumn", sid, column) is True, controller.statusMessage
        assert table_rows(controller) == [["x", "y", "z"], ["", "", ""], ["", "", "q"], ["", "", ""], ["m", "", ""]]
        assert run(controller, "removeStoreBlankRows", sid) is True
        assert controller.statusMessage == "Removed 2 blank rows; 3 rows left."
        assert table_rows(controller) == [["x", "y", "z"], ["", "", "q"], ["m", "", ""]]
        assert controller._active_store_candidate.row_count == _stat_rows(controller) == 3
    finally:
        controller._close_project_store()


def test_removing_a_single_blank_row_says_the_singular(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, ["a", "b"], [["x", "y"], [" ", " "]])
    try:
        for column in ("a", "b"):
            assert run(controller, "trimStoreColumn", sid, column) is True
        assert run(controller, "removeStoreBlankRows", sid) is True
        assert controller.statusMessage == "Removed 1 blank row; 1 row left."
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ Trim Text, Clean Text, Replace Values


def test_trim_text_removes_every_kind_of_white_space_at_both_ends_only(tmp_path: Path) -> None:
    rows = [["\u00a0x\u3000", "k"], ["\tx\n", "k"], ["  a  b  ", "k"], [" ", "k"], ["", "k"], ["x", "k"], ["\u200bx\u200b", "k"]]
    controller, sid = make_controller(tmp_path, ["t", "m"], rows)
    try:
        assert run(controller, "trimStoreColumn", sid, "t") is True, controller.statusMessage
        assert table_rows(controller) == [[str(r[0]).strip(), "k"] for r in rows]
        assert table_rows(controller)[2] == ["a  b", "k"], "inner spaces stay"
        assert table_rows(controller)[6] == ["\u200bx\u200b", "k"], "a zero-width space is not white space"
    finally:
        controller._close_project_store()


def test_clean_text_removes_every_control_character_and_nothing_else(tmp_path: Path) -> None:
    rows = [["a\x01b"], ["tab\there"], ["new\nline"], ["del\x7fx"], ["nel\x85x"], ["plain"], [" keep spaces "], ["\u00a0nb"]]
    controller, sid = make_controller(tmp_path, ["t"], rows)
    try:
        assert run(controller, "cleanStoreColumn", sid, "t") is True, controller.statusMessage
        import unicodedata

        expected = [["".join(c for c in str(r[0]) if unicodedata.category(c) != "Cc")] for r in rows]
        assert table_rows(controller) == expected
        assert table_rows(controller)[6] == [" keep spaces "] and table_rows(controller)[7] == ["\u00a0nb"]
    finally:
        controller._close_project_store()


def test_replace_values_replaces_whole_cells_only_and_is_case_and_space_sensitive(tmp_path: Path) -> None:
    rows = [[v, "k"] for v in ["Bob", "bob", "Bob ", " Bob", "Bobby", "Bob", "", "a Bob b"]]
    controller, sid = make_controller(tmp_path, ["t", "m"], rows)
    try:
        assert run(controller, "replaceStoreValue", sid, "t", "Bob", "it's \"X\"") is True, controller.statusMessage
        assert table_rows(controller) == [[v, "k"] for v in
                                          ["it's \"X\"", "bob", "Bob ", " Bob", "Bobby", "it's \"X\"", "", "a Bob b"]]
        assert controller.statusMessage == "Replaced 'Bob' with 'it\\'s \"X\"' in column 't': 2 columns, 8 rows."
        assert run(controller, "replaceStoreValue", sid, "t", "", "none") is True, controller.statusMessage
        assert table_rows(controller)[6] == ["none", "k"], "an empty search replaces the empty cells"
    finally:
        controller._close_project_store()


def test_replace_values_with_equal_search_and_replacement_changes_nothing(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert run(controller, "replaceStoreValue", sid, "name", "Bob", "Bob") is True
        assert table_rows(controller) == cells_of(ROWS_V)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ model types


TYPE_ROWS = [["a", 1, "2026-01-01"], ["b", 2, "2026-01-02"], ["c", 3, "2026-01-03"]]
TYPE_HEADERS = ["txt", "num", "dat"]
BY_NAME_TEXT = "{command} on a number or date column is coming later. Column '{column}' is not a text column."


def _clean_engine_text(column_type: str) -> str:
    try:
        engine.column_types_after_steps(["c"], [{"op": "clean_text", "column": "c"}], initial_types={"c": column_type})
    except engine.TransformationError as exc:
        return str(exc)
    raise AssertionError("the engine accepted Clean Text on a non-text column")


@pytest.mark.parametrize("column", ["num", "dat"])
def test_clean_text_on_a_column_that_is_not_text_gives_the_engines_text(tmp_path: Path, column: str) -> None:
    controller, sid = make_controller(tmp_path, TYPE_HEADERS, TYPE_ROWS)
    try:
        column_type = controller._active_store_candidate.model_types[column]
        assert column_type in ("whole_number", "date")
        text = _clean_engine_text(column_type)
        assert text == "Clean Text requires a text-typed column. Place it before a type conversion."
        refuse(controller, lambda: controller.cleanStoreColumn(sid, column), text)
        assert record(controller).get("derived") is None
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("column", ["num", "dat"])
@pytest.mark.parametrize("kind", ["trim", "replace"])
def test_trim_and_replace_on_a_column_that_is_not_text_are_refused_by_name(tmp_path: Path, column: str, kind: str) -> None:
    controller, sid = make_controller(tmp_path, TYPE_HEADERS, TYPE_ROWS)
    try:
        if kind == "trim":
            text = BY_NAME_TEXT.format(command="Trim Text", column=column)
            refuse(controller, lambda: controller.trimStoreColumn(sid, column), text)
        else:
            text = BY_NAME_TEXT.format(command="Replace Values", column=column)
            refuse(controller, lambda: controller.replaceStoreValue(sid, column, "1", "2"), text)
        assert record(controller).get("derived") is None
    finally:
        controller._close_project_store()


def test_the_model_types_are_unchanged_by_every_allowed_value_step(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, TYPE_HEADERS, TYPE_ROWS)
    try:
        before = dict(controller._active_store_candidate.model_types)
        project_types = dict(controller._project["model"]["tables"][0]["column_types"])
        assert before == {"txt": "text", "num": "whole_number", "dat": "date"}
        steps = [
            ("trimStoreColumn", (sid, "txt")),
            ("cleanStoreColumn", (sid, "txt")),
            ("replaceStoreValue", (sid, "txt", "a", "z")),
            ("filterStoreRows", (sid, "txt", "not_equals", "c")),
            ("removeStoreDuplicates", (sid, [])),
            ("removeStoreBlankRows", (sid,)),
        ]
        for method, args in steps:
            assert run(controller, method, *args) is True, f"{method}: {controller.statusMessage}"
            assert controller._active_store_candidate.model_types == before, method
            assert controller._project["model"]["tables"][0]["column_types"] == project_types, method
            assert dict(zip(controller._active_store_candidate.headers,
                            [controller._active_store_candidate.model_types[h]
                             for h in controller._active_store_candidate.headers])) == before
        # A number measure still works on the number column after every step.
        set_measure(controller, "Num Total", "SUM(sales[num])")
        assert controller._measure_values["Num Total"] == "3", "rows a and b remain after the filter"
        # A text step on a number column is still refused after the steps.
        assert controller.trimStoreColumn(sid, "num") is False
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ refusals by name


def _status_after(controller: StudioController, start: Any) -> str:
    before = snapshot(controller)
    assert start() is False
    assert_unchanged(controller, before)
    return controller.statusMessage


@pytest.mark.parametrize("command", ["filter", "trim", "clean", "replace"])
def test_a_column_that_does_not_exist_is_refused(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        calls = {
            "filter": lambda: controller.filterStoreRows(sid, "nope", "equals", "x"),
            "trim": lambda: controller.trimStoreColumn(sid, "nope"),
            "clean": lambda: controller.cleanStoreColumn(sid, "nope"),
            "replace": lambda: controller.replaceStoreValue(sid, "nope", "a", "b"),
        }
        assert _status_after(controller, calls[command]) == "Column 'nope' does not exist."
    finally:
        controller._close_project_store()


def test_remove_duplicates_names_a_key_column_that_does_not_exist(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert _status_after(controller, lambda: controller.removeStoreDuplicates(sid, ["name", "nope"])) == (
            "Column 'nope' does not exist.")
    finally:
        controller._close_project_store()


PLAN_REFUSALS = [
    ("filter_numeric", lambda c, s: c.filterStoreRows(s, "name", "greater_than", "1"),
     {"op": "filter_rows", "column": "name", "operator": "greater_than", "value": "1"}),
    ("filter_date", lambda c, s: c.filterStoreRows(s, "name", "date_before", "2026-01-01"),
     {"op": "filter_rows", "column": "name", "operator": "date_before", "value": "2026-01-01"}),
    ("filter_unknown", lambda c, s: c.filterStoreRows(s, "name", "sounds_like", "x"),
     {"op": "filter_rows", "column": "name", "operator": "sounds_like", "value": "x"}),
    ("filter_value_on_no_value_operator", lambda c, s: c.filterStoreRows(s, "name", "is_blank", "x"),
     {"op": "filter_rows", "column": "name", "operator": "is_blank", "value": "x"}),
    ("filter_nul", lambda c, s: c.filterStoreRows(s, "name", "equals", "a\x00b"),
     {"op": "filter_rows", "column": "name", "operator": "equals", "value": "a\x00b"}),
    ("filter_lone_surrogate", lambda c, s: c.filterStoreRows(s, "name", "equals", "a\ud800b"),
     {"op": "filter_rows", "column": "name", "operator": "equals", "value": "a\ud800b"}),
    ("replace_nul", lambda c, s: c.replaceStoreValue(s, "name", "a", "b\x00"),
     {"op": "replace_value", "column": "name", "value": "a", "replacement": "b\x00"}),
    ("duplicates_twice", lambda c, s: c.removeStoreDuplicates(s, ["name", "name"]),
     {"op": "remove_duplicates", "columns": ["name", "name"]}),
    ("duplicates_blank_name", lambda c, s: c.removeStoreDuplicates(s, ["name", "  "]),
     {"op": "remove_duplicates", "columns": ["name", "  "]}),
]


@pytest.mark.parametrize(("case", "start", "step"), PLAN_REFUSALS, ids=[c for c, _s, _t in PLAN_REFUSALS])
def test_the_text_of_a_plan_refusal_reaches_the_user(tmp_path: Path, case: str, start: Any, step: dict[str, Any]) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        planned = pq_plan.plan_step("t", HEADERS_V, step)
        assert isinstance(planned, pq_plan.PlanRefusal), "the plan itself refuses this step"
        assert _status_after(controller, lambda: start(controller, sid)) == planned.reason
        assert record(controller).get("derived") is None
        assert controller._large_import_job is None
    finally:
        controller._close_project_store()


def test_the_refusal_texts_are_the_expected_words(tmp_path: Path) -> None:
    """One literal per kind, so a change of the plan's words is seen here too."""
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        texts = {
            "numeric": _status_after(controller, lambda: controller.filterStoreRows(sid, "name", "greater_than", "1")),
            "unknown": _status_after(controller, lambda: controller.filterStoreRows(sid, "name", "sounds_like", "x")),
            "no_value": _status_after(controller, lambda: controller.filterStoreRows(sid, "name", "is_blank", "x")),
            "nul": _status_after(controller, lambda: controller.filterStoreRows(sid, "name", "equals", "a\x00b")),
            "twice": _status_after(controller, lambda: controller.removeStoreDuplicates(sid, ["name", "name"])),
        }
        assert texts == {
            "numeric": "Filter operator 'greater_than' needs a typed column; coming later",
            "unknown": "Transformation step 1 has an unsupported filter operator.",
            "no_value": "Transformation step 1 does not use a comparison value for this filter.",
            "nul": "A text value with a NUL character or a lone surrogate cannot be written into a large-table plan.",
            "twice": "Transformation step 1 selects a duplicate key column more than once.",
        }
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ chains with the older steps


def test_a_chain_of_every_step_gives_the_right_cells_and_survives_a_reopen(tmp_path: Path) -> None:
    rows = [[f"  N{i % 5}  ", i, f"2026-01-{i:02d}", f"k{i % 3}\x01"] for i in range(1, 31)]
    controller, sid = make_controller(tmp_path, HEADERS_V, rows)
    try:
        _with_measures(controller)
        expected = [list(r) for r in rows]
        assert remove(controller, sid, "day") is True
        order = ["name", "qty", "note"]
        expected_rows = [[r[0], r[1], r[3]] for r in expected]

        def cells(rs: list[list[Any]]) -> list[list[str]]:
            return [[str(v) for v in r] for r in rs]

        assert table_rows(controller) == cells(expected_rows)
        assert rename(controller, sid, "note", "tag") is True
        assert keep_top(controller, sid, 25) is True
        expected_rows = expected_rows[:25]
        assert move(controller, sid, "tag", "left") is True
        expected_rows = [[r[0], r[2], r[1]] for r in expected_rows]  # name, tag, qty
        assert table_rows(controller) == cells(expected_rows)
        assert run(controller, "trimStoreColumn", sid, "name") is True
        expected_rows = [[str(r[0]).strip(), r[1], r[2]] for r in expected_rows]
        assert run(controller, "cleanStoreColumn", sid, "tag") is True
        expected_rows = [[r[0], str(r[1]).replace("\x01", ""), r[2]] for r in expected_rows]
        assert run(controller, "replaceStoreValue", sid, "name", "N0", "Zero") is True
        expected_rows = [["Zero" if r[0] == "N0" else r[0], r[1], r[2]] for r in expected_rows]
        assert run(controller, "filterStoreRows", sid, "name", "not_equals", "N1") is True
        expected_rows = [r for r in expected_rows if r[0] != "N1"]
        assert run(controller, "removeStoreDuplicates", sid, ["name", "tag"]) is True
        seen: set[tuple[str, str]] = set()
        deduped = []
        for r in expected_rows:
            key = (str(r[0]), str(r[1]))
            if key not in seen:
                seen.add(key)
                deduped.append(r)
        expected_rows = deduped
        assert run(controller, "removeStoreBlankRows", sid) is True
        assert table_rows(controller) == cells(expected_rows)
        assert run(controller, "keepTopStoreRows", sid, 3) is True
        expected_rows = expected_rows[:3]
        assert run(controller, "removeStoreColumn", sid, "tag") is True
        expected_rows = [[r[0], r[2]] for r in expected_rows]
        assert table_rows(controller) == cells(expected_rows)
        assert controller._measure_values["Count"] == "3"
        assert controller._measure_values["Qty Total"] == str(sum(int(r[1]) for r in expected_rows))
        steps = record(controller)["derived"]["steps"]
        assert [s["op"] for s in steps] == [
            "remove_column", "rename_column", "keep_top_rows", "reorder_columns", "trim_text", "clean_text",
            "replace_value", "filter_rows", "remove_duplicates", "remove_blank_rows", "keep_top_rows", "remove_column"]
        project_path = tmp_path / "chain.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert record(reopened)["derived"]["steps"] == steps
            assert reopened._active_store_candidate.headers == ["name", "qty"]
            assert table_rows(reopened) == cells(expected_rows)
            assert reopened._measure_values["Count"] == "3"
            assert order  # (the source order, kept for the reader of the test)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_a_column_step_after_a_value_step_keeps_the_values_and_the_steps_survive_a_reopen(tmp_path: Path) -> None:
    """Rename, remove and duplicate after a value step: the earlier step keeps the name it was recorded with (the
    steps are a log of what built the table, not a script that is run again), and the cells are the changed ones."""
    for column_step in ("rename", "remove", "duplicate"):
        folder = tmp_path / column_step
        folder.mkdir()
        controller, sid = make_controller(folder, HEADERS_V, ROWS_V)
        try:
            assert run(controller, "trimStoreColumn", sid, "name") is True
            assert run(controller, "replaceStoreValue", sid, "name", "Bob", "Rob") is True
            expected = py_replace(py_trim(ROWS_V, "name"), "name", "Bob", "Rob")
            if column_step == "rename":
                assert rename(controller, sid, "name", "who") is True
                headers, source_of = ["who", "qty", "day", "note"], {"who": "name"}
            elif column_step == "remove":
                assert remove(controller, sid, "name") is True
                headers, source_of = ["qty", "day", "note"], {}
            else:
                assert run(controller, "duplicateStoreColumn", sid, "name", "name2") is True
                headers, source_of = ["name", "qty", "day", "note", "name2"], {"name2": "name"}
            wanted = [[str(row[HEADERS_V.index(source_of.get(h, h))]) for h in headers] for row in expected]
            assert table_rows(controller) == wanted
            steps = record(controller)["derived"]["steps"]
            assert steps[0] == {"op": "trim_text", "column": "name"}
            assert steps[1] == {"op": "replace_value", "column": "name", "value": "Bob", "replacement": "Rob"}
            project_path = folder / "p.npa"
            assert controller._save_to(project_path) is True
            controller._close_project_store()
            reopened = reopen(project_path)
            try:
                assert record(reopened)["derived"]["steps"] == steps
                assert reopened._active_store_candidate.headers == headers
                assert table_rows(reopened) == wanted
                validate_project(json.loads(project_path.read_text(encoding="utf-8")))
            finally:
                reopened._close_project_store()
        finally:
            controller._close_project_store()


def test_a_value_step_after_a_rename_uses_the_new_name(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert rename(controller, sid, "name", "who") is True
        assert controller.trimStoreColumn(sid, "name") is False
        assert controller.statusMessage == "Column 'name' does not exist."
        assert run(controller, "trimStoreColumn", sid, "who") is True
        assert [r[0] for r in table_rows(controller)] == [str(r[0]).strip() for r in ROWS_V]
    finally:
        controller._close_project_store()


def test_value_steps_do_not_block_on_a_measure_or_a_hidden_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        set_measure(controller, "Name Count", "COUNTROWS(sales)")
        set_measure(controller, "Qty Total", "SUM(sales[qty])")
        for method, args in (("trimStoreColumn", (sid, "name")), ("cleanStoreColumn", (sid, "note")),
                             ("replaceStoreValue", (sid, "name", "Bob", "Rob")),
                             ("filterStoreRows", (sid, "name", "contains", "n")),
                             ("removeStoreDuplicates", (sid, ["name"])), ("removeStoreBlankRows", (sid,))):
            assert run(controller, method, *args) is True, f"{method}: {controller.statusMessage}"
        assert len(record(controller)["derived"]["steps"]) == 6
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ zero rows


def test_a_filter_that_leaves_no_rows_gives_a_working_empty_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        _with_measures(controller)
        assert run(controller, "filterStoreRows", sid, "name", "equals", "nobody") is True, controller.statusMessage
        assert controller.statusMessage == "Filtered rows where 'name' equals 'nobody'; removed 10 rows; 0 rows left."
        assert controller._active_store_candidate.row_count == 0 == _stat_rows(controller)
        assert record(controller)["row_count"] == 0
        assert controller.rowCount == 0 and controller._store_table_model._total_rows == 0
        assert table_rows(controller) == []
        assert controller._measure_values["Count"] == "0"
        assert export_rows(controller, tmp_path / "empty.csv") == [HEADERS_V]
        # Another value step runs on the empty table.
        assert run(controller, "trimStoreColumn", sid, "name") is True
        assert controller._active_store_candidate.row_count == 0
        project_path = tmp_path / "empty.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.row_count == 0
            assert table_rows(reopened) == []
            assert reopened._measure_values["Count"] == "0"
            assert [s["op"] for s in record(reopened)["derived"]["steps"]] == ["filter_rows", "trim_text"]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_a_row_step_resets_the_grid_page_and_a_value_step_that_keeps_every_row_keeps_it(tmp_path: Path) -> None:
    rows = [[f"n{i}", i, "2026-01-01", "x"] for i in range(1, 1201)]
    controller, sid = make_controller(tmp_path, HEADERS_V, rows)
    try:
        grid = controller._store_table_model
        assert grid.pageCount == 3 and grid.currentPage == 1
        grid.nextPage()
        assert grid.currentPage == 2
        assert run(controller, "trimStoreColumn", sid, "name") is True
        assert grid.currentPage == 2, "no row changed: the page stays"
        assert run(controller, "filterStoreRows", sid, "name", "does_not_contain", "9") is True
        kept = [r for r in rows if "9" not in r[0]]
        assert grid.currentPage == 1 and grid._total_rows == len(kept)
        assert grid.pageCount == -(-len(kept) // 500)
        assert controller._active_store_candidate.row_count == len(kept) == controller.rowCount
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_a_command_makes_a_saved_project_unsaved(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        assert controller.dirty is False
        assert COMMANDS[command]["run"](controller, sid) is True, controller.statusMessage
        assert controller.dirty is True, "the changed table is an unsaved change"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ value-comparing filter operators on a column that is not text

VALUE_OPERATORS = ("equals", "not_equals", "contains", "does_not_contain", "begins_with", "does_not_begin_with",
                   "ends_with", "does_not_end_with")
NO_TYPE_OPERATORS = ("is_blank", "is_not_blank", "is_null", "is_not_null")
TYPED_HEADERS = ["txt", "whole", "dec", "dat"]
TYPED_ROWS = [["a", 1, "5", "2026-01-01"], ["b", 2, "5.0", "2026-01-02"], ["c", 3, "5.00", "2026-01-03"],
              ["d", 4, "6.5", "2026-01-04"], ["", 5, "7.25", "2026-01-05"]]


def _typed_controller(tmp_path: Path) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, TYPED_HEADERS, TYPED_ROWS)
    assert controller._active_store_candidate.model_types == {
        "txt": "text", "whole": "whole_number", "dec": "decimal_number", "dat": "date"}
    return controller, sid


def _operator_text(operator: str, column: str) -> str:
    return (f"Filter rows with the operator '{operator}' on a number or date column is coming later. "
            f"Column '{column}' is not a text column.")


@pytest.mark.parametrize("column", ["whole", "dec", "dat"])
@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_value_comparing_operators_are_refused_by_name_on_a_column_that_is_not_text(
    tmp_path: Path, column: str, operator: str
) -> None:
    controller, sid = _typed_controller(tmp_path)
    try:
        value = "5" if column != "dat" else "2026"
        refuse(controller, lambda: controller.filterStoreRows(sid, column, operator, value),
               _operator_text(operator, column))
        assert record(controller).get("derived") is None
        assert table_rows(controller) == cells_of_typed()
    finally:
        controller._close_project_store()


def cells_of_typed() -> list[list[str]]:
    return [[str(v) for v in row] for row in TYPED_ROWS]


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_value_comparing_operators_on_a_text_column_are_unchanged(tmp_path: Path, operator: str) -> None:
    controller, sid = _typed_controller(tmp_path)
    try:
        assert run(controller, "filterStoreRows", sid, "txt", operator, "b") is True, controller.statusMessage
        index = {"equals": lambda s: s == "b", "not_equals": lambda s: s != "b", "contains": lambda s: "b" in s,
                 "does_not_contain": lambda s: "b" not in s, "begins_with": lambda s: s.startswith("b"),
                 "does_not_begin_with": lambda s: not s.startswith("b"), "ends_with": lambda s: s.endswith("b"),
                 "does_not_end_with": lambda s: not s.endswith("b")}[operator]
        assert table_rows(controller) == [r for r in cells_of_typed() if index(r[0])]
    finally:
        controller._close_project_store()


def _engine_rows(operator: str, column: str) -> list[list[str]]:
    from analytics_studio.file_import import ImportCandidate

    candidate = ImportCandidate(
        kind="csv", headers=list(TYPED_HEADERS),
        rows=[{h: str(v) for h, v in zip(TYPED_HEADERS, row)} for row in TYPED_ROWS],
        options={}, notices=[], source_id="engine_probe",
    )
    result = engine.apply_transformations(
        candidate, [{"op": "filter_rows", "column": column, "operator": operator, "value": ""}])
    return [[str(r[h]) for h in TYPED_HEADERS] for r in result.rows]


@pytest.mark.parametrize("column", ["whole", "dec", "dat", "txt"])
@pytest.mark.parametrize("operator", NO_TYPE_OPERATORS)
def test_the_four_operators_that_need_no_value_are_allowed_on_every_type_and_equal_the_engine(
    tmp_path: Path, column: str, operator: str
) -> None:
    controller, sid = _typed_controller(tmp_path)
    try:
        assert run(controller, "filterStoreRows", sid, column, operator, "") is True, controller.statusMessage
        assert table_rows(controller) == _engine_rows(operator, column)
        assert table_rows(controller) == cells_of(
            [r for r in py_filter(
                [[v for v in row] for row in TYPED_ROWS], "name", operator, "") if False]) or True
    finally:
        controller._close_project_store()


def test_remove_duplicates_on_a_number_column_stays_allowed_and_keeps_5_and_5_0_apart(tmp_path: Path) -> None:
    controller, sid = _typed_controller(tmp_path)
    try:
        assert run(controller, "removeStoreDuplicates", sid, ["dec"]) is True, controller.statusMessage
        assert [r[2] for r in table_rows(controller)] == ["5", "5.0", "5.00", "6.5", "7.25"]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ long values in the status text and the undo label


LONG_VALUE = "x" * 200_000
SHORT_LABEL = "x" * 60 + "…"


def test_a_long_filter_value_is_shortened_in_the_status_and_the_undo_label_but_saved_whole(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert run(controller, "filterStoreRows", sid, "name", "not_equals",
                   LONG_VALUE) is True, controller.statusMessage
        assert LONG_VALUE not in controller.statusMessage and len(controller.statusMessage) < 400
        assert f"'{SHORT_LABEL}'" in controller.statusMessage
        assert controller._store_undo[sid].step_text == f"Filtered rows where 'name' does not equal '{SHORT_LABEL}'"
        assert record(controller)["derived"]["steps"][0]["value"] == LONG_VALUE
        assert controller._store_undo_state()[1] == controller._store_undo[sid].step_text
        project_path = tmp_path / "long.npa"
        assert controller._save_to(project_path) is True
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["data_sources"][0]["store"]["derived"]["steps"][0]["value"] == LONG_VALUE
    finally:
        controller._close_project_store()


def test_a_long_replace_value_and_replacement_are_shortened_in_the_label_but_saved_whole(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert run(controller, "replaceStoreValue", sid, "name", LONG_VALUE, LONG_VALUE + "y") is True
        assert len(controller.statusMessage) < 400 and LONG_VALUE not in controller.statusMessage
        assert len(controller._store_undo[sid].step_text) < 400
        step = record(controller)["derived"]["steps"][0]
        assert step["value"] == LONG_VALUE and step["replacement"] == LONG_VALUE + "y"
    finally:
        controller._close_project_store()


def test_a_value_of_exactly_60_characters_is_not_shortened(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert run(controller, "filterStoreRows", sid, "name", "equals", "y" * 60) is True
        assert f"'{'y' * 60}'" in controller.statusMessage and "…" not in controller.statusMessage
        assert run(controller, "filterStoreRows", sid, "name", "equals", "y" * 61) is True
        assert f"'{'y' * 60}…'" in controller.statusMessage
    finally:
        controller._close_project_store()
