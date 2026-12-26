"""UX19.B6 OI-407: the large-table CSV importer keeps the blank lines the small importer keeps.

Power BI (briefs/UX19_pbi_answers.md, OI-407): Csv.Document keeps a ',' line and an empty line as ["",""]. The other shapes
are compared with the in-memory parser, which carries the rules of 427b9d70 and 62d5d7ea."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from analytics_studio import file_import as F  # noqa: E402
from analytics_studio.store.csv_import import import_csv_to_store  # noqa: E402
from analytics_studio.store.duck_store import DuckStore  # noqa: E402

NEW = {"delimiter": ",", "encoding": "utf-8-sig", "has_header": True, "power_bi_cells": True}
OLD = {"delimiter": ",", "encoding": "utf-8-sig", "has_header": True}


def large(tmp_path, text, options, **more):
    tmp_path.mkdir(exist_ok=True)
    path = tmp_path / "blank.csv"
    path.write_bytes(text.encode("utf-8"))
    store = DuckStore(str(tmp_path / "s.duckdb"))
    try:
        summary = import_csv_to_store(store, "t", path, options, import_rules=2, **more)
        columns = ", ".join('"' + h.replace('"', '""') + '"' for h in summary.headers)
        reader = store.reader()
        rows = reader.execute(f'SELECT {columns} FROM "t" ORDER BY rowid')
        reader.close()
        return summary.headers, [list(r) for r in rows]
    finally:
        store.close()


def test_measured_answers(tmp_path):
    assert large(tmp_path / "a", "n,t\n1,x\n,\n3,z\n,w\n", NEW) == (
        ["n", "t"], [["1", "x"], ["", ""], ["3", "z"], ["", "w"]])
    assert large(tmp_path / "b", "n,t\n1,x\n\n3,z\n", NEW) == (["n", "t"], [["1", "x"], ["", ""], ["3", "z"]])


SHAPES = [
    "n,t\n1,x\n,\n3,z\n,w\n",
    "n,t\n1,x\n\n3,z\n",
    "\nn,t\n1,x\n\n\n",                 # leading and trailing empty lines
    "n,t\n1,x\n,\n",                    # a trailing ',' line
    "n,t\n1,x\n\n,\n\n",
    "n,t\n1,x\n,,,\n3,z\n",             # wider than the table
    "n,t\n1,x\n\n,,,\n",
    "n,t\r\n1,x\r\n,\r\n\r\n3,z",
    "n,t\r1,x\r\r3,z\r",
    'n,t\n1,x\n""\n"",""\n3,z\n',
    'n,t\n1,"a\n\nb"\n\n3,z\n',         # an empty line inside quotes stays in the cell
    "n\n1\n\n3\n,\n\n",                 # one column
    ",\n1,x\n\n3,z\n",                  # a delimiter-only header
    "\n\n,,\n1,x,y\n,,\n",
    'n,t\n1,5" pipe\n\n3,z\n',
    "n,t\n1,x\n3,z\n",
]


@pytest.mark.parametrize("has_header", [True, False])
@pytest.mark.parametrize("text", SHAPES)
def test_large_equals_memory(tmp_path, text, has_header):
    for name, options in (("new", NEW), ("old", OLD)):
        (tmp_path / name).mkdir()
        opts = dict(options, has_header=has_header)
        path = tmp_path / name / "m.csv"
        path.write_bytes(text.encode("utf-8"))
        memory = F.parse_file(path, options=opts, import_rules=2)
        want = [[row[h] for h in memory.headers] for row in memory.rows]
        assert large(tmp_path / name, text, opts) == (list(memory.headers), want), name


def test_utf16_and_small_chunks(tmp_path):
    path = tmp_path / "u.csv"
    path.write_bytes("n,t\n1,é\n,\n3,z\n".encode("utf-16"))
    store = DuckStore(str(tmp_path / "s.duckdb"))
    try:
        got = import_csv_to_store(store, "t", path, dict(NEW, encoding="utf-16"), import_rules=2,
                                  scan_chunk_size=3, chunk_size_transcode=5)
        assert got.row_count == 3
    finally:
        store.close()


def test_the_dialog_sends_the_option_in_large_mode(tmp_path):
    from PySide6.QtWidgets import QApplication

    from analytics_studio.import_preview_dialog import FileImportPreviewDialog

    QApplication.instance() or QApplication([])
    path = tmp_path / "d.csv"
    path.write_text("n,t\n1,x\n")
    dialog = FileImportPreviewDialog(path, replacing=False)
    try:
        dialog._large_mode = True
        assert dialog._current_options().get("power_bi_cells") is True
    finally:
        dialog.close()
