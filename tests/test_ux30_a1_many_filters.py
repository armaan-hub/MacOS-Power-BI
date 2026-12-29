"""UX30.A1 OI-755: a large page with a filter on each of 90 number columns that need the number rule neither crashes nor
loses a row. The work runs in a subprocess, so a crash of the engine fails the test instead of ending pytest."""
from __future__ import annotations

import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]

COLUMNS, ROWS = 90, 40


def _cell(row: int, column: int) -> str:
    if row % 7 == 3 and column == row % COLUMNS:
        return "2"  # one other number: the whole row goes
    return ("1,000", "1000", "1000.0", "1e3")[(row + column) % 4]


def _child() -> None:
    import store_sweep as sweep
    from ux28_b4_large_pair import pair, settle

    lines = [",".join(["Q"] + [f"c{i}" for i in range(COLUMNS)])]
    for row in range(ROWS):
        lines.append(",".join(["1"] + [f'"{_cell(row, i)}"' for i in range(COLUMNS)]))
    app, _small, large = pair("\n".join(lines) + "\n")
    for i in range(COLUMNS):
        assert large.setColumnType(f"c{i}", "decimal_number"), large.statusMessage
        settle(app, large)
    sweep.reset(large)
    sweep.add(large, "card", [("Fields", "Q")], title="k")

    def total() -> str:
        value = sweep.settle(app, large, lambda c: c.visualCardData("k")).get("value")
        return f"{value} {large.statusMessage}"

    print("TYPED", flush=True)
    table = large._active_source_id
    for i in range(COLUMNS):
        assert large.addPageFilter(table, f"c{i}", "1000"), large.statusMessage
        if i % 10 == 9:
            print("filters", i + 1, total(), flush=True)
    want = sum(
        all(Decimal(_cell(row, i).replace(",", "")) == 1000 for i in range(COLUMNS)) for row in range(ROWS)
    )
    got = total()
    assert Decimal(got.split()[0].replace(",", "")) == want, (got, want)
    print("DONE", want, flush=True)


def test_many_number_filters_on_a_large_page():
    done = subprocess.run([sys.executable, "-X", "faulthandler", __file__, "--child"], capture_output=True, text=True,
                          timeout=240, env={**os.environ, "PYTHONPATH": str(HERE.parent)})
    assert done.returncode == 0 and "DONE" in done.stdout, (done.returncode, done.stdout[-500:], done.stderr[-2500:])




WIDE_ROWS = 1_100  # one odd cell per row and column: more than the 1,000 a condition lists as literals


def _wide_cell(row: int, column: int) -> str:
    if row % 7 == 3 and column == row % COLUMNS:
        return "2"
    return f"{1000 + (row + column) % WIDE_ROWS}e0"  # exponent text stays as written and needs the number rule


def _child_wide() -> None:
    import time

    from unittest.mock import patch

    import store_sweep as sweep
    import ux28_b4_large_pair as large_pair
    from PySide6.QtWidgets import QApplication, QDialog
    from analytics_studio.import_preview_dialog import FileImportPreviewDialog

    def waiting_import(controller, path):  # a file of this size is read in the background: wait for it
        def choose(dialog):
            end = time.monotonic() + 100
            while dialog._preview_candidate is None and time.monotonic() < end:
                QApplication.processEvents()
                time.sleep(0.01)
            dialog._accept_candidate("load")
            return QDialog.DialogCode.Accepted

        with patch.object(FileImportPreviewDialog, "exec", new=choose):
            assert controller._import_file_path(path), controller.statusMessage

    large_pair._import = waiting_import
    pair, settle = large_pair.pair, large_pair.settle
    from analytics_studio.store import dax_route

    plain, sizes = dax_route._row_clause, []

    def deaf_to_exponents(column, column_type, clause):
        # no cell as written passes, so every passing cell has to come from the list of cells (the hashed lookup)
        return f"(NOT contains(CAST(\"{column}\" AS VARCHAR), 'e') AND {plain(column, column_type, clause)})"

    dax_route._row_clause = deaf_to_exponents
    built = dax_route._number_row_condition

    def counted(*args):
        made = built(*args)
        sizes.append("IN (SELECT unnest" in made.sql)
        return made

    dax_route._number_row_condition = counted
    began = time.monotonic()
    lines = [",".join(["Q"] + [f"c{i}" for i in range(COLUMNS)])]
    for row in range(WIDE_ROWS):
        lines.append(",".join(["1"] + [f'"{_wide_cell(row, i)}"' for i in range(COLUMNS)]))
    app, _small, large = pair("\n".join(lines) + "\n")
    for i in range(COLUMNS):
        assert large.setColumnType(f"c{i}", "decimal_number"), large.statusMessage
        settle(app, large)
    sweep.reset(large)
    sweep.add(large, "card", [("Fields", "Q")], title="k")

    def total() -> str:
        value = sweep.settle(app, large, lambda c: c.visualCardData("k")).get("value")
        return f"{value} {large.statusMessage}"

    print("TYPED", flush=True)
    table = large._active_source_id
    print("setup seconds", round(time.monotonic() - began, 1), flush=True)
    started = time.monotonic()
    for i in range(COLUMNS):
        assert large.addPageFilterRule(table, f"c{i}", "greater_than", "999", "", "", "and"), large.statusMessage
    got = total()
    want = sum(
        all(Decimal(_wide_cell(row, i).replace(",", "")) > 999 for i in range(COLUMNS)) for row in range(WIDE_ROWS)
    )
    assert Decimal(got.split()[0].replace(",", "")) == want, (got, want)
    assert sizes and all(sizes), sizes[:5]
    print("DONE", want, "seconds", round(time.monotonic() - started, 1), flush=True)


def test_many_number_filters_with_over_a_thousand_odd_cells():
    done = subprocess.run([sys.executable, "-X", "faulthandler", __file__, "--wide"], capture_output=True, text=True,
                          timeout=600, env={**os.environ, "PYTHONPATH": str(HERE.parent)})
    print(done.stdout[-500:])
    assert done.returncode == 0 and "DONE" in done.stdout, (done.returncode, done.stdout[-500:], done.stderr[-2500:])


if __name__ == "__main__":
    _child_wide() if "--wide" in sys.argv else _child()
