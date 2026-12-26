"""UX19.A4 (owed by UX18.5): a slice of the UX18.1 SAME / DIFFERS Power Query commands, re-run by the chapter gate (real app).

Every expected value is the saved Power BI answer in tests/pq_ribbon_hunt_answers.json, never an earlier answer of the app.
The rows are the ten synthetic rows those answers were asked on (the M of each saved answer holds them as a literal table).
Ids whose saved answer is UNREPRESENTABLE (date and duration columns; R107, which tests/test_ux18_pq.py checks) are left
to the sweep tool, as are R097 and C31 (tests/test_ux17_hunt_slices.py changes their recipe). An id in KNOWN_DIFFERENT
must still differ, so a fix shows up.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import pq_ribbon_hunt as pq  # noqa: E402

ANSWERS = json.loads(Path(__file__).with_name("pq_ribbon_hunt_answers.json").read_text(encoding="utf-8"))

HEADERS = ["Id", "Date", "Region", "Product", "Amount", "Amount", "Qty", "PriceText", "Flag", "Code", "Notes", "Start",
           "Elapsed", ""]
ROWS = [
    [1, "2026-03-07", "East", "P-01", "1,234.50", 5, 10, "3.50", "TRUE", '{"a": 1}', "ok, fine", "08:30:00", "0.01:30:00", ""],
    ["0042", "07/03/2026", " east", "P-02", "$1,234.50", 0, 0, "3,50", "yes", "<r><a>1</a></r>", 'say "hi"', "09:15:00", "0.02:00:00", ""],
    [3, "7 Mar 2026", "WEST ", "Widget A;Blue;Large", "AED 2,000", 20, -5, "12.00", "no", "plain-7", "Zürich", "10:00:00", "0.00:45:00", ""],
    [4, "", "North", "RedWidget42", "(150.00)", "five", 7, "9.99", "1", "plain-8", "東京", "11:45:00", "1.03:00:00", ""],
    [5, "n/a", "south", "P-03", "-75.25", 3, 12, "1.25", "0", "plain-9", "  lead", "12:00:00", "0.05:30:00", ""],
    [6, "2026-11-30", "", "P-04", 980.5, 8, 30, "5,00", "", '{"a": 2}', "tab\there", "13:30:00", "0.00:15:00", ""],
    [7, "2026-01-15", "East", "P-01", 15.25, 1, 1, "2.20", "FALSE", "plain-1", "a", "14:00:00", "0.01:00:00", ""],
    [7, "03/02/2026", "WEST ", "P-05", "n/a", 2, -1, "4.00", "TRUE", "plain-2", "b", "15:10:00", "0.00:20:00", ""],
    [9, "9 Dec 2026", "North", "P-06", "", 4, 15, "6.75", "no", "plain-3", "line\nbreak", "16:40:00", "0.03:10:00", ""],
    [10, "2026-06-01", "south", "P-07", 4200, 6, 25, "7.10", "yes", "<r><a>2</a></r>", "c", "17:05:00", "0.00:05:00", ""],
]


def _as_app_writes_a_time(answer: str) -> str:
    """Power BI writes a time as 08:30:00.0000000, the preview as 08:30:00: a zero fraction is no difference (the UX18.1 rule)."""
    return re.sub(r"(time:\d\d:\d\d:\d\d)\.0+(?!\d)", r"\1", answer)


KNOWN_DIFFERENT: frozenset[str] = frozenset()

_MENU = "column right-click"
CASES = [  # (id, place, command)
    ("R122", "Transform", "Sort by Columns"),  # DIFFERS in UX18.1, fixed since
    ("R132", "Transform", "Text Between Delimiters"),  # DIFFERS in UX18.1, OI-370
    ("R003", "Home", "Choose Columns"),
    ("R011", "Home", "Data Type: Any > Decimal Number"),
    ("R019", "Home", "Data Type: Any > Whole Number"),
    ("R022", "Home", "Group By"),
    ("R026", "Home", "Keep Rows > Keep Range of Rows"),
    ("R042", "Home", "Remove Rows > Remove Alternate Rows"),
    ("R052", "Home", "Split Column > By Delimiter..."),
    ("R063", "Transform", "Clean"),
    ("R096", "Transform", "Extract > Range..."),
    ("R098", "Transform", "Fill Up"),
    ("R099", "Transform", "Filter Rows"),
    ("R104", "Transform", "Information > Sign"),
    ("R109", "Transform", "Reverse"),
    ("R113", "Transform", "Rounding > Round..."),
    ("R120", "Transform", "Scientific > Square Root"),
    ("R127", "Transform", "Statistics > Median"),
    ("R131", "Transform", "Text Before/After Delimiter"),
    ("R136", "Transform", "Transpose"),
    ("R144", "Transform", "Unpivot Columns > Unpivot Only Selected Columns"),
    ("R148", "Add Column", "Conditional Column"),
    ("R183", "Add Column", "Index Column > Custom..."),
    ("R191", "Add Column", "Merge Columns"),
    ("R203", "Add Column", "Standard > Divide..."),
    ("C02", _MENU, "Remove"),
    ("C06", _MENU, "Remove Duplicates"),
    ("C08", _MENU, "Change Type > Decimal Number"),
    ("C26", _MENU, "Transform > Length"),
    ("C32", _MENU, "Group By..."),
    ("C33", _MENU, "Fill > Down"),
    ("C35", _MENU, "Unpivot Columns"),
    ("C42", _MENU, "Move > To End"),
]


@pytest.fixture(scope="module")
def pq_app(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ux19_a4_pq")
    with open(folder / "pq_small.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADERS)
        writer.writerows(ROWS)
    app = pq.Hunt(folder, "small", folder / "out", "light", no_m=True)
    (folder / "out" / "png").mkdir(parents=True)
    app.start()
    yield app, folder / "out" / "png"
    app.stop()


def test_the_base_rows_are_the_ones_power_bi_was_asked_on(pq_app) -> None:
    app, _shots = pq_app
    assert pq.m_table(app.base["headers"], app.base["rows"]) in ANSWERS["R122"]["m"]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_command_equals_the_saved_power_bi_answer(pq_app, case, monkeypatch) -> None:
    app, shots = pq_app
    line_id, place, command = case
    if line_id == "R052":  # the answer splits Id (the dialog then opened on the first column); the dialog now keeps the selection
        monkeypatch.setitem(pq.RECIPES, "R052", {"cols": ["Id"]})
    res = app.run_line({"id": line_id, "place": place, "command": command}, shots)
    assert res.get("rows_after_cells") is not None, f"{line_id} {res['status']}: {res.get('reason')}"
    status, reason = pq.compare_to_pbi(res, _as_app_writes_a_time(ANSWERS[line_id]["answer"]))
    assert status == ("FINDING" if line_id in KNOWN_DIFFERENT else "PASS"), f"{line_id}: {reason}"
