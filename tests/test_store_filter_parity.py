"""Differential test: the large-data grid filters and sorts like the ordinary grid (Stage B4b task 15b).

One small CSV is imported twice, the ordinary way (CsvTableModel) and the large way
(StoreTableModel, MAX_DATA_ROWS lowered so the real large path is taken). Every filter operator
with many values on every column, and an ascending and a descending sort on every column, must
give the same visible id column on both models.
"""

from __future__ import annotations

import csv
import os
from pathlib import Path
import random
import time
from typing import Any
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio import file_import
from analytics_studio.controller import (
    CsvTableModel,
    StudioController,
    _model_candidate_with_format_errors_as_blank,
)
from analytics_studio.file_import import ImportCandidate
from analytics_studio.store.candidate import StoreCandidate
from analytics_studio.store.duck_store import DuckStore
from analytics_studio.store.table_model import StoreTableModel
from tests.test_controller_store_import_large import _FakeLargeDialog, _wait_for_large_job

ROWS = 400
HEADERS = ["id", "whole", "dec", "txt", "day", "stamp", "zeros", "mess", "uni", "flag", "wnc", "dnc"]
OPERATORS = [
    "equals", "not_equals", "is_null", "is_not_null", "is_blank", "is_not_blank",
    "contains", "does_not_contain", "begins_with", "does_not_begin_with",
    "ends_with", "does_not_end_with", "greater_than", "greater_than_or_equal",
    "less_than", "less_than_or_equal",
]
COMMON_VALUES = [
    "", "0", "1", "7", "007", "12", "-5", "+5", " 7", "7 ", "3.5", "-0.5", "1e2",
    "abc", "ABC", "Abc", "a", "x", "(null)", "NaN", "é", "2026-03-05",
    "2026-03-05 10:00:00", "2026-03-05T10:00:00", "true", "True", "100", "399", "400",
]
PER_COLUMN_VALUES = {
    "id": ["150", "1500", "99", "100", "9", "10"],
    "whole": ["50", "49", "-1", "0", "100", "3.5"],
    "dec": ["2.5", "0.00", "-10.25", "10.250", "100.5"],
    "txt": ["alpha", "ALPHA", "Beta", "beta ", "gamma", "al", "ha", "Zed", "zed", "Gamma "],
    "day": ["2026-01-01", "2026-06-15", "2026-12-31", "2025-12-31", "2026-02-30"],
    "stamp": ["2026-01-01 00:00:00", "2026-06-15 12:30:45", "2026-06-15", "2026-06-15 12:30"],
    "zeros": ["007", "0007", "7", "010", "10", "00"],
    "mess": ["+12", "-12", "12", " 12", "12 ", "- 12", "1,000", "+1.5"],
    "uni": ["é", "É", "café", "Cafe", "ü"],
    "flag": ["true", "false", "TRUE", "False", "yes", "1", "0"],
    "wnc": ["5", "+5", "05", "-3", "7", "+6"],
    "dnc": ["2026-01-05", "2026-1-5", "2026-01-15", "2026-03-04"],
}


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication(["Analytics Studio tests"])


def _write_csv(path: Path) -> None:
    rng = random.Random(77)
    words = ["alpha", "BETA", "Gamma", "delta", "Zed", "", ""]
    messy = ["+12", "-12", "12", " 12", "- 12", "1,000", "+1.5", "abc", "", "007", "3.50", "-0"]
    unis = ["café", "ünder", "plain", "É", "", "é"]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADERS)
        for i in range(1, ROWS + 1):
            whole = "" if rng.random() < 0.1 else str(rng.randrange(-5, 101))
            dec = "" if rng.random() < 0.1 else f"{rng.randrange(-2000, 20000) / 100:.2f}"
            day = "" if rng.random() < 0.1 else f"2026-{rng.randrange(1, 13):02d}-{rng.randrange(1, 29):02d}"
            stamp = "" if rng.random() < 0.1 else (
                f"2026-{rng.randrange(1, 13):02d}-{rng.randrange(1, 29):02d} "
                f"{rng.randrange(24):02d}:{rng.randrange(60):02d}:{rng.randrange(60):02d}"
            )
            writer.writerow([
                str(i), whole, dec, rng.choice(words), day, stamp,
                f"{rng.randrange(0, 40):03d}", rng.choice(messy), rng.choice(unis),
                rng.choice(["true", "false", "", "true"]),
                rng.choice(["5", "+5", "05", "-3", "7", "", "+6", "12"]),
                rng.choice(["2026-01-05", "2026-1-5", "2026-01-15", "", "2026-03-04"]),
            ])


def _visible_ids(model: Any) -> list[str]:
    """The id of every visible row, in order (all 400 rows fit on one page)."""
    if isinstance(model, StoreTableModel):
        model._set_page(0)
    id_col = model._headers.index("id")
    return [model.data(model.index(r, id_col)) for r in range(model.rowCount())]


def _count(model: Any) -> int:
    return model._filtered_rows if isinstance(model, StoreTableModel) else len(model._all_rows)


def _import_both(work: Path, path: Path):
    """Import one CSV the ordinary way and the large way; yield (CsvTableModel, StoreTableModel)."""
    parsed = file_import.parse_file(path)

    class _SmallDialog:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.candidate = parsed
            self.large_request = None
            self.selected_action = "load"
            self.checked_sheets: list[Any] = []

        def exec(self) -> int:
            return 1

    ordinary = StudioController()
    with patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=_SmallDialog):
        assert ordinary._import_file_path(path) is True
    large = StudioController()
    large._effective_app_data_dir = lambda: str(work / "appdata")  # type: ignore[method-assign]
    try:
        with patch.object(file_import, "MAX_DATA_ROWS", 100), \
                patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=_FakeLargeDialog), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            assert large._import_file_path(path) is True
            _wait_for_large_job(large)
        assert isinstance(large._active_store_candidate, StoreCandidate)
        o_model, l_model = ordinary.dataModel, large.dataModel
        assert isinstance(o_model, CsvTableModel)
        assert isinstance(l_model, StoreTableModel)
        yield o_model, l_model
    finally:
        large._close_project_store()
        ordinary._close_project_store()


@pytest.fixture(scope="module")
def models(qapp: QApplication, tmp_path_factory: pytest.TempPathFactory):
    work = tmp_path_factory.mktemp("store_filter_parity")
    path = work / "parity.csv"
    _write_csv(path)
    yield from _import_both(work, path)


@pytest.fixture(scope="module")
def load_rule_models(qapp: QApplication, tmp_path_factory: pytest.TempPathFactory):
    work = tmp_path_factory.mktemp("store_filter_parity_load_rules")
    path = work / "load_rules.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "txt"])
        values = ["alpha", "ALPHA", "zed ", "zed", "Beta", "beta"] * 100
        for i, value in enumerate(values, start=1):
            writer.writerow([str(i), value])
    yield from _import_both(work, path)


def test_both_paths_hold_the_same_rows_and_types(models: Any) -> None:
    o_model, l_model = models
    assert o_model._headers == l_model._headers == HEADERS
    assert o_model._column_types == l_model._column_types
    assert _count(o_model) == _count(l_model) == ROWS
    assert _visible_ids(o_model) == _visible_ids(l_model)
    for header in HEADERS:
        o_col = o_model._headers.index(header)
        l_col = l_model._headers.index(header)
        o_cells = [o_model.data(o_model.index(r, o_col)) for r in range(ROWS)]
        l_cells = [l_model.data(l_model.index(r, l_col)) for r in range(ROWS)]
        assert o_cells == l_cells, header


@pytest.mark.parametrize("column", HEADERS)
def test_every_operator_gives_the_same_rows(models: Any, column: str) -> None:
    o_model, l_model = models
    differences: list[str] = []
    checked = 0
    for operator in OPERATORS:
        for value in COMMON_VALUES + PER_COLUMN_VALUES[column]:
            o_model.setColumnFilter(column, operator, value)
            l_model.setColumnFilter(column, operator, value)
            o_ids, l_ids = _visible_ids(o_model), _visible_ids(l_model)
            checked += 1
            if o_ids != l_ids or _count(o_model) != _count(l_model):
                differences.append(
                    f"{column} {operator} {value!r}: ordinary {_count(o_model)} rows, "
                    f"large {_count(l_model)} rows"
                )
    o_model.clearColumnFilter(column)
    l_model.clearColumnFilter(column)
    assert checked > 400
    assert not differences, f"{len(differences)} of {checked} differ, first 8: {differences[:8]}"


@pytest.mark.parametrize("column", HEADERS)
def test_ascending_and_descending_sort_give_the_same_rows(models: Any, column: str) -> None:
    o_model, l_model = models
    index = HEADERS.index(column)
    for direction in ("ascending", "descending"):
        for model in (o_model, l_model):
            if model.sortColumn == column and model.sortDirection == direction:
                continue
            model.sortByColumn(index)
            if model.sortDirection != direction:
                model.sortByColumn(index)
            assert (model.sortColumn, model.sortDirection) == (column, direction)
        o_ids, l_ids = _visible_ids(o_model), _visible_ids(l_model)
        assert o_ids == l_ids, f"{column} {direction}: first differing position " + str(
            next((i for i, (a, b) in enumerate(zip(o_ids, l_ids)) if a != b), None)
        )


def test_filter_and_sort_together_and_two_filters(models: Any) -> None:
    o_model, l_model = models
    for model in (o_model, l_model):
        model.setColumnFilter("txt", "contains", "ALPHA")
        model.setColumnFilter("whole", "greater_than", "20")
        model.setColumnFilter("dec", "less_than_or_equal", "50")
    assert _visible_ids(o_model) == _visible_ids(l_model)
    assert _count(o_model) == _count(l_model) > 0
    for column in ("txt", "whole", "dec"):
        o_model.clearColumnFilter(column)
        l_model.clearColumnFilter(column)
    assert _count(o_model) == _count(l_model) == ROWS


def test_filter_timing_on_the_small_file(models: Any) -> None:
    _, l_model = models
    started = time.monotonic()
    l_model.setColumnFilter("id", "greater_than", "150")
    l_model._set_page(0)
    print(f"[measured] filter_small_file_seconds={time.monotonic() - started:.3f}")
    assert l_model._filtered_rows > 0, "the filter on id > 150 must keep some rows"
    l_model.clearColumnFilter("id")


def test_text_cells_follow_the_model_load_rules_on_both_paths(load_rule_models: Any) -> None:
    o_model, l_model = load_rule_models
    o_cells = [o_model.data(o_model.index(r, 1)) for r in range(o_model.rowCount())]
    l_cells = [l_model.data(l_model.index(r, 1)) for r in range(l_model.rowCount())]
    assert o_cells == l_cells


def _col_cells(model: Any, column: str) -> list[str]:
    col_idx = model._headers.index(column)
    return [model.data(model.index(r, col_idx)) for r in range(model.rowCount())]


def _write_rows_csv(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def test_trailing_spaces_tabs_and_nul_dropped_on_both_paths(qapp: QApplication, tmp_path: Path) -> None:
    csv_path = tmp_path / "trailing.csv"
    raw_texts = [
        "alpha ", "alpha\t", "alpha\x00", "ALPHA \t\x00",
        "beta\t", "BETA ", "  lead\x00\t ", "  lead",
        "   ", "\t", "\x00", "",
    ]
    rows = [[str(i), txt] for i, txt in enumerate(raw_texts, start=1)]
    _write_rows_csv(csv_path, ["id", "txt"], rows)
    gen = _import_both(tmp_path, csv_path)
    o_model, l_model = next(gen)
    try:
        assert _col_cells(o_model, "txt") == _col_cells(l_model, "txt") == [
            "alpha", "alpha", "alpha", "alpha",
            "beta", "beta", "  lead", "  lead",
            "", "", "", "",
        ]
        # Stored DuckDB cells must stay raw for Power Query previews and M steps.
        stored_raw = [
            r[0]
            for r in l_model._store.execute(
                f'SELECT "txt" FROM "{l_model._table_name}" ORDER BY "__rn"'
            )
        ]
        assert stored_raw == raw_texts

        assert o_model.columnFilterValues("txt", "") == l_model.columnFilterValues("txt", "")
        for op, val in (
            ("equals", "alpha"),
            ("equals", "alpha "),
            ("equals", ""),
            ("ends_with", "a"),
            ("ends_with", " "),
            ("is_blank", ""),
            ("is_not_blank", ""),
        ):
            o_model.setColumnFilter("txt", op, val)
            l_model.setColumnFilter("txt", op, val)
            assert _visible_ids(o_model) == _visible_ids(l_model), (op, val)
            assert _col_cells(o_model, "txt") == _col_cells(l_model, "txt"), (op, val)
    finally:
        gen.close()


def test_non_ascii_case_not_folded_on_both_paths(qapp: QApplication, tmp_path: Path) -> None:
    csv_path = tmp_path / "non_ascii.csv"
    raw_texts = [
        "É", "é", "É ", "é\t",
        "Café", "CAFÉ", "CAFé", "café",
        "Straße", "STRASSE",
        "İstanbul", "istanbul",
    ]
    rows = [[str(i), txt] for i, txt in enumerate(raw_texts, start=1)]
    _write_rows_csv(csv_path, ["id", "txt"], rows)
    gen = _import_both(tmp_path, csv_path)
    o_model, l_model = next(gen)
    try:
        cells = _col_cells(l_model, "txt")
        assert _col_cells(o_model, "txt") == cells == [
            "É", "é", "É", "é",
            "Café", "CAFÉ", "Café", "Café",
            "Straße", "STRASSE",
            "İstanbul", "istanbul",
        ]
        assert o_model.columnFilterValues("txt", "") == l_model.columnFilterValues("txt", "")

        e_acute_key = [
            v["key"] for v in o_model.columnFilterValues("txt", "")["values"] if v["label"] == "É"
        ]
        o_model.setColumnValueFilter("txt", False, e_acute_key)
        l_model.setColumnValueFilter("txt", False, e_acute_key)
        assert _visible_ids(o_model) == _visible_ids(l_model) == ["1", "3"]
        assert _col_cells(o_model, "txt") == _col_cells(l_model, "txt") == ["É", "É"]

        o_model.clearColumnFilter("txt")
        l_model.clearColumnFilter("txt")
        for _ in range(2):
            o_model.sortByColumn(1)
            l_model.sortByColumn(1)
            assert _visible_ids(o_model) == _visible_ids(l_model)
            assert _col_cells(o_model, "txt") == _col_cells(l_model, "txt")
    finally:
        gen.close()


def test_first_seen_spelling_wins_after_sort_and_filter(qapp: QApplication, tmp_path: Path) -> None:
    csv_path = tmp_path / "first_seen.csv"
    rows = [
        ["1", "ALPHA", "g1"],
        ["2", "alpha", "g2"],
        ["3", "Beta ", "g1"],
        ["4", "beta", "g2"],
        ["5", "zed", "g2"],
        ["6", "ZED", "g1"],
    ]
    _write_rows_csv(csv_path, ["id", "txt", "grp"], rows)
    gen = _import_both(tmp_path, csv_path)
    o_model, l_model = next(gen)
    try:
        # Sort asc then desc: first-seen spellings ("ALPHA", "Beta", "zed") still win.
        for _ in range(2):
            o_model.sortByColumn(1)
            l_model.sortByColumn(1)
            assert _visible_ids(o_model) == _visible_ids(l_model)
            assert _col_cells(o_model, "txt") == _col_cells(l_model, "txt")

        # Filter out the first-seen rows via grp='g2': surviving rows keep whole-table first spellings.
        o_model.setColumnFilter("grp", "equals", "g2")
        l_model.setColumnFilter("grp", "equals", "g2")
        assert _visible_ids(o_model) == _visible_ids(l_model)
        assert _col_cells(o_model, "txt") == _col_cells(l_model, "txt")
        assert set(_col_cells(l_model, "txt")) == {"ALPHA", "Beta", "zed"}
        assert o_model.columnFilterValues("txt", "") == l_model.columnFilterValues("txt", "")

        # Value filter on "ALPHA" matches both "ALPHA" and "alpha".
        o_model.clearColumnFilter("grp")
        l_model.clearColumnFilter("grp")
        alpha_key = [
            v["key"] for v in o_model.columnFilterValues("txt", "")["values"] if v["label"] == "ALPHA"
        ]
        o_model.setColumnValueFilter("txt", False, alpha_key)
        l_model.setColumnValueFilter("txt", False, alpha_key)
        assert _visible_ids(o_model) == _visible_ids(l_model)
        assert _col_cells(o_model, "txt") == _col_cells(l_model, "txt") == ["ALPHA", "ALPHA"]
    finally:
        gen.close()

    # Verify ordering uses __rn even when physical insertion order differs from __rn.
    with DuckStore(str(tmp_path / "rn_order.duckdb")) as store:
        store.create_table("t_rn", [("txt", "text")])
        store.append_rows("t_rn", [("first_lower",), ("FIRST_LOWER",)])
        # Reverse __rn relative to physical insertion order so physical rowid and __rn disagree.
        store.create_table_as_select(
            "t_rn_rev",
            'SELECT "txt", (1 - "__rn") AS "__rn" FROM "t_rn" ORDER BY rowid ASC',
            expected_headers=["txt"],
        )
        sm = StoreTableModel(store)
        assert sm.replace_data("t_rn_rev", ["txt"], {"txt": "text"}, "rn")
        assert [sm.data(sm.index(r, 0)) for r in range(2)] == ["FIRST_LOWER", "FIRST_LOWER"]


def test_blank_and_null_text_cells_on_store_grid(qapp: QApplication, tmp_path: Path) -> None:
    headers = ["id", "txt"]
    ctypes = {"id": "whole_number", "txt": "text"}
    raw_rows = [
        ("1", None),
        ("2", "   "),
        ("3", ""),
        ("4", "\t\x00"),
        ("5", "a"),
        ("6", "A"),
        ("7", None),
    ]
    candidate = ImportCandidate(
        kind="csv",
        headers=headers,
        rows=[{"id": i, "txt": t} for i, t in raw_rows],
        options={"name": "blank_null"},
        notices=[],
    )
    model_cand = _model_candidate_with_format_errors_as_blank(candidate)
    cm = CsvTableModel()
    cm.replace_data(headers, model_cand.rows, "bn", ctypes)

    with DuckStore(str(tmp_path / "blank_null.duckdb")) as store:
        store.create_table("bn", [("id", "text"), ("txt", "text")])
        store.append_rows("bn", raw_rows)
        sm = StoreTableModel(store)
        assert sm.replace_data("bn", headers, ctypes, "bn")

        assert _col_cells(cm, "txt") == _col_cells(sm, "txt") == [
            "", "", "", "", "a", "a", "",   # UX6.1 CL-016: a null cell is an empty cell in the Data view (Power BI, from docs, not measured; planner decision)
        ]
        assert cm.columnFilterValues("txt", "") == sm.columnFilterValues("txt", "")

        for op, val in (
            ("is_null", ""),
            ("is_not_null", ""),
            ("is_blank", ""),
            ("is_not_blank", ""),
            ("equals", ""),
            ("equals", "(null)"),
            ("equals", "A"),
        ):
            cm.setColumnFilter("txt", op, val)
            sm.setColumnFilter("txt", op, val)
            assert _visible_ids(cm) == _visible_ids(sm), (op, val)
            assert _col_cells(cm, "txt") == _col_cells(sm, "txt"), (op, val)
        cm.clearColumnFilter("txt")
        sm.clearColumnFilter("txt")

        # Value filter separates (Null) from (Empty text).
        cfv = cm.columnFilterValues("txt", "")["values"]
        empty_key = [v["key"] for v in cfv if v["label"] == "(Empty text)"]
        null_key = [v["key"] for v in cfv if v["label"] == "(Null)"]
        cm.setColumnValueFilter("txt", False, empty_key)
        sm.setColumnValueFilter("txt", False, empty_key)
        assert _visible_ids(cm) == _visible_ids(sm) == ["2", "3", "4"]
        cm.setColumnValueFilter("txt", False, null_key)
        sm.setColumnValueFilter("txt", False, null_key)
        assert _visible_ids(cm) == _visible_ids(sm) == ["1", "7"]
        cm.clearColumnFilter("txt")
        sm.clearColumnFilter("txt")

        for _ in range(2):
            cm.sortByColumn(1)
            sm.sortByColumn(1)
            assert _visible_ids(cm) == _visible_ids(sm)


def test_100k_plus_distinct_text_values_timing_and_correctness(
    qapp: QApplication, tmp_path: Path
) -> None:
    distinct_count = 105_000
    rows = [(i, f"Val_{i:06d}" if i % 2 else f"val_{i:06d} ") for i in range(distinct_count)]
    # Add case/whitespace duplicates so normalization collapses them to first-seen spellings.
    rows += [(distinct_count + i, f"VAL_{i:06d}\t" if i % 2 else f"VAL_{i:06d}") for i in range(5_000)]

    with DuckStore(str(tmp_path / "100k_distinct.duckdb")) as store:
        store.create_table("t100k", [("id", "whole"), ("txt", "text")])
        store.append_rows("t100k", rows)

        # Raw baseline timing (equivalent SQL without text-load normalization).
        raw_t0 = time.monotonic()
        store.read_page("t100k", 0, 500, columns=["id", "txt"])
        store.create_view_ids(
            "__stm_bench_sort",
            'SELECT "__rn" FROM "t100k" ORDER BY "txt" COLLATE NOCASE ASC, "__rn" ASC',
        )
        store.drop_view("__stm_bench_sort")
        store.create_view_ids(
            "__stm_bench_flt",
            'SELECT "__rn" FROM "t100k" WHERE "txt" LIKE ? ESCAPE ? COLLATE NOCASE',
            ["%0500%", "\\"],
        )
        store.drop_view("__stm_bench_flt")
        store.execute(
            'SELECT "txt" AS v, min("__rn") AS m, count(*) OVER () AS c '
            'FROM "t100k" GROUP BY "txt" ORDER BY m LIMIT 2000'
        )
        baseline_seconds = time.monotonic() - raw_t0

        sm = StoreTableModel(store)
        t0 = time.monotonic()
        assert sm.replace_data("t100k", ["id", "txt"], {"id": "whole_number", "txt": "text"}, "k")
        sm.sortByColumn(1)
        sm.setColumnFilter("txt", "contains", "0500")
        sm.clearColumnFilter("txt")
        cfv = sm.columnFilterValues("txt", "")
        cfv_search = sm.columnFilterValues("txt", "val_00500")
        model_seconds = time.monotonic() - t0

        print(
            f"[measured] 105k_distinct baseline_seconds={baseline_seconds:.3f} "
            f"model_seconds={model_seconds:.3f}"
        )
        assert cfv["totalCount"] == distinct_count
        assert cfv_search["matchCount"] == 10
        assert model_seconds < 5.0

        # Duplicate row (distinct_count + 0 -> "VAL_000000") must display first-seen "val_000000".
        sm.setColumnFilter("txt", "equals", "val_000000")
        assert sm._filtered_rows == 2
        assert _col_cells(sm, "txt") == ["val_000000", "val_000000"]
