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


if __name__ == "__main__":
    _child()
