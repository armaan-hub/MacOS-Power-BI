"""Table.PromoteHeaders with and without PromoteAllScalars and Culture, checked against Power BI's saved answers
(tests/pq_promote_headers_answers.json; TASK ENG1, rows H, I and J of the m_t120x round).

Each probe is an M expression. For each one:
- the engine refuses it (its text says "is not supported by this engine yet"), or
- the engine's answer equals the saved Power BI answer and no engine gap was noted.

A probe that is neither is "dangerous": the engine would store a value (or an error) that differs from Power BI. The
count of dangerous probes must stay 0. Answers are never edited here; a mismatch is fixed in the engine. The rows whose
Power BI answer is UNREPRESENTABLE are not probes (listed in the answers file's description).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP_PHRASE = "is not supported by this engine yet"
PROBES = json.loads((Path(__file__).parent / "pq_promote_headers_answers.json").read_text(encoding="utf-8"))["probes"]

# id -> reason. Strict expected failures, so each stays visible until the general gap is fixed (PromoteHeaders itself
# matches Power BI on these rows). Not edited to fit: the saved answers stay as Power BI measured them.
_ERROR_ROW_GAP = ("the #table literal with an error cell raises a general engine gap (no message) although the "
                  "answer equals Power BI; the same gap appears without PromoteHeaders")
KNOWN_GAPS = {
    "h0164": "the M parser rejects a numeric field selector t{0}[1] (SYNTAX error); Power BI answers 2. General parser "
             "gap, reproduced without PromoteHeaders.",
    "h0172": _ERROR_ROW_GAP + "; the probe reads t{0}[x] from a row whose other cell is an error.",
    "h0173": _ERROR_ROW_GAP,
    "i0027": _ERROR_ROW_GAP,
    "i0028": _ERROR_ROW_GAP,
    "i0029": _ERROR_ROW_GAP,
    "i0030": _ERROR_ROW_GAP,
    "i0031": _ERROR_ROW_GAP,
}


def _classify(probe: dict) -> tuple:
    """refused: the engine refuses with an engine-gap text. equal: the engine answer is the saved Power BI answer and no
    gap was noted. dangerous: anything else."""
    before = V.engine_gap_count()
    text = evaluate_to_text(probe["expression"])
    gapped = V.engine_gap_count() != before
    if gapped and GAP_PHRASE in (V.last_engine_gap_message() or ""):
        return ("refused", text)
    if text == probe["power_bi_answer"] and not gapped:
        return ("equal", text)
    return ("dangerous", text)


@pytest.mark.parametrize(
    "probe",
    [pytest.param(probe, id=probe["id"], marks=(pytest.mark.xfail(strict=True, reason=KNOWN_GAPS[probe["id"]]),)
                  if probe["id"] in KNOWN_GAPS else ())
     for probe in PROBES],
)
def test_promote_headers_probe_equals_power_bi_or_is_refused(probe: dict) -> None:
    outcome, detail = _classify(probe)
    assert outcome != "dangerous", (
        f"{probe['id']} gives {detail!r} but Power BI answers {probe['power_bi_answer']!r}: {probe['expression']}")


def test_promote_headers_probe_counts_and_no_dangerous_answer() -> None:
    counts = {"equal": 0, "refused": 0, "dangerous": 0, "known_gap": 0}
    for probe in PROBES:
        if probe["id"] in KNOWN_GAPS:
            counts["known_gap"] += 1
            continue
        counts[_classify(probe)[0]] += 1
    print(f"\nPromoteHeaders probes: equal {counts['equal']} refused {counts['refused']} "
          f"dangerous {counts['dangerous']} known gap {counts['known_gap']} of {len(PROBES)}")
    assert counts["dangerous"] == 0
    assert counts["equal"] + counts["refused"] + counts["known_gap"] == len(PROBES)
    assert counts["equal"] > 0
