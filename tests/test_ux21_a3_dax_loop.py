"""UX21.A3 OI-031: a loop inside a SUMMARIZE column beside a cleared group key. Answers: tests/ux21_dax_loop_answers.json."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import parity_check  # noqa: E402

ANSWERS = json.loads((ROOT / "tests" / "ux21_dax_loop_answers.json").read_text())


def _local(case: dict) -> str:
    if case["facts_table"] is None:
        return parity_check.dax.local(case["expression"])
    battery = json.loads((parity_check.PARITY / "dax_battery_hunt_review246.json").read_text())
    return parity_check.dax.local(case["expression"], battery["facts_tables"][case["facts_table"]])


def test_countx_beside_a_cleared_key():
    case = ANSWERS["countx_beside_cleared_key"]
    assert _local(case) == case["powerbi"]


def test_a_key_and_a_non_key_cleared_is_refused_or_right():
    case = ANSWERS["key_and_non_key_as_outer_filter"]
    answer = _local(case)
    assert answer == case["powerbi"] or answer.startswith("LOCAL-REJECT:"), answer  # never another number
