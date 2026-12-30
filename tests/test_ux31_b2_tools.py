"""UX31.B2 OI-738 / OI-687 (test list split) and OI-757 (judged error-cell lines of the Power Query ribbon hunt)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pq_ribbon_hunt as hunt  # noqa: E402
import split_test_list as split  # noqa: E402


def result(ident: str, error_row: int = 4, text: str = "Error: Cannot convert value 'n/a' in row 5 of column 'Date' to date.",
           more: tuple = ()) -> dict:
    rows = [[{"t": "date", "v": "2026-01-05"}] for _ in range(6)]
    rows[error_row] = [{"t": "PowerQueryCellError", "v": text}]
    return {"id": ident, "formula": "= x", "rows_after_cells": rows,
            "invariants": ["error cells: 2 in the result, 1 in the BASE; first 2: row 5 Date", *more]}


def test_a_judged_line_prints_known_and_anything_else_stays_a_finding():
    assert hunt.final_status(result("R150"), {}, "date")[0] == "KNOWN"
    assert len(hunt.KNOWN_ERROR_LINES) == 24
    for other in (result("R999"), result("R150", error_row=2), result("R150", text="Error: other"),
                  result("R150", more=("row count differs",))):
        assert hunt.final_status(other, {}, "date")[0] == "FINDING"


def test_the_list_is_split_under_the_limit_and_the_path_files_run_alone():
    times = {"tests/a.py": 400.0, "tests/b.py": 300.0, "tests/c.py::test_x": 100.0, "tests/c.py::test_y": 90.0}
    files = ["tests/a.py", "tests/b.py", "tests/c.py", "tests/d.py", *split.OWN_RUN]
    runs = split.split(files, times, limit=600.0, default=10.0)
    assert sorted(name for run in runs for name in run) == sorted(files)
    assert [run for run in runs if set(run) & set(split.OWN_RUN)] == [[name] for name in split.OWN_RUN]
    seconds = {"tests/a.py": 400.0, "tests/b.py": 300.0, "tests/c.py": 190.0, "tests/d.py": 10.0}
    assert all(sum(seconds[name] for name in run) <= 600 for run in runs if not set(run) & set(split.OWN_RUN))
    assert split.read_times("# note\ntests/a.py | 12.5 | 25\n") == {"tests/a.py": 12.5}
