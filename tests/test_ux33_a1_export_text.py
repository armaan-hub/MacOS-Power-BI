"""UX33.A1 (OI-820): the export of a large table writes the loaded text, byte for byte as the small table's export does.

The loaded rule is measured (docs/rea-power-bi-desktop-2.157.879.0.md, Iteration 66): trailing spaces and control
characters are dropped and ASCII-case variants take the first spelling seen. The stored cells stay raw."""

from __future__ import annotations

import csv
import io
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from test_ux30_a2_step_forms import _small_step
from ux28_b4_large_pair import column, pair, settle

RAW = ["  ", "\t", "x   ", " x", "\u00a0", "Alpha", "alpha ", "ALPHA", ""]
LOADED = ["", "", "x", " x", "\u00a0", "Alpha", "Alpha", "Alpha", ""]  # by hand, from the rule above
TEXT = "q,c,n,d\n" + "".join(f'{i},"{cell}",{i},2026-01-0{i + 1}\n' for i, cell in enumerate(RAW))


def sides():
    app, small, large = pair(TEXT)
    assert large._store_tables_loaded() and not small._store_tables_loaded()
    return app, small, large


def exported(controller, tmp_path: Path, name: str) -> bytes:
    path = tmp_path / f"{name}.csv"
    assert controller.export_data_path(path), controller.statusMessage
    return path.read_bytes()


def rows(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))[1:]


def test_both_sizes_export_the_same_bytes_and_the_stored_cells_stay_raw(tmp_path):
    app, small, large = sides()
    raw = column(app, large, "c")
    assert [cell or "" for cell in raw] == RAW
    one, two = exported(small, tmp_path, "small"), exported(large, tmp_path, "large")
    assert [row[1] for row in rows(two)] == LOADED
    assert one == two
    assert column(app, large, "c") == raw


def test_a_step_after_the_import_still_sees_the_spaces(tmp_path):
    app, small, large = sides()
    assert [row[1] for row in rows(exported(large, tmp_path, "before"))] == LOADED
    assert large.replaceStoreValue(large._active_source_id, "c", "x   ", "found"), large.statusMessage
    settle(app, large)
    assert [row[1] for row in rows(exported(large, tmp_path, "after"))] == [*LOADED[:2], "found", *LOADED[3:]]


def test_a_column_a_step_makes_is_written_the_same_way(tmp_path):
    app, small, large = sides()
    assert _small_step(small, {"op": "duplicate_column", "column": "c", "new_name": "c2"}), small.statusMessage
    assert large.duplicateStoreColumn(large._active_source_id, "c", "c2"), large.statusMessage
    settle(app, large)
    one, two = exported(small, tmp_path, "small"), exported(large, tmp_path, "large")
    header = two.decode("utf-8-sig").splitlines()[0].split(",")
    assert [row[header.index("c2")] for row in rows(two)] == LOADED
    assert one == two


def test_a_column_whose_only_difference_is_letter_case_takes_the_first_spelling(tmp_path):
    app, small, large = pair("q,c\n1,Beta\n2,BETA\n3,beta\n4,Gamma\n")
    assert large._store_tables_loaded()
    one, two = exported(small, tmp_path, "small"), exported(large, tmp_path, "large")
    assert [row[1] for row in rows(two)] == ["Beta", "Beta", "Beta", "Gamma"]
    assert one == two
