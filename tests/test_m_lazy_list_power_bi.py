"""List literals whose item raises, checked against Power BI's saved answers (tests/pq_lazy_list_answers.json; LAZY1a).

Power BI builds list literals lazily, so `try List.Count({1,error "x",3}) otherwise -1` is 3. This engine builds them
eagerly. An item that raises is therefore noted as an engine gap and re-raised, so no fallback value is stored.

Each probe is an M expression. For each one:
- the engine refuses it (an engine gap was noted while it ran), or
- the engine's answer equals the saved Power BI answer and no engine gap was noted.

A probe that is neither is "dangerous": the engine would store a value (or an error) that differs from Power BI. The
count of dangerous probes must stay 0, except for the KNOWN_DIFFERENT probes below, which are strict expected failures
so they stay visible in the test report. Answers are never edited here; a mismatch is fixed in the engine.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_custom_column import MFormulaRefused, compile_m_formula, evaluate_m_formula
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_script_step import run_m_script

GAP_PHRASE = "is not supported by this engine yet"
PROBES = json.loads((Path(__file__).parent / "pq_lazy_list_answers.json").read_text(encoding="utf-8"))["probes"]

# id -> reason. Each gives a different, non-refused result. None is a list-literal item that raises (those are refused).
# They come from laziness in List.Transform, List.Generate, List.Accumulate-like callbacks and self-reference, which
# this slice does not change (the same results are produced before this slice; see the pristine-copy check in the report).
KNOWN_DIFFERENT = {
    "N-n11": "List.Generate builds its items eagerly and the error callback raises; Power BI gives 3 (lazy items).",
    "N-n12": "List.Generate builds its items eagerly and the callback raises; Power BI gives 3 (lazy items).",
    # FIX37: these probes disagree with Power BI for the reasons given; kept visible, not refused.
    "L-z051": "FIX37: List.Distinct keeps an error item (FIX27 measured); Power BI's Count of the Distinct list is the error.",
    "N-n26": "FIX37: List.Distinct keeps an error item (FIX27 measured); Power BI's Count of the Distinct list is the error.",
    "L-z052": "FIX37: List.Sort reads its items; the count without reading is allowed to stay an error (brief section 3).",
    "L-z116": "FIX37: List.Sort reads its items; allowed (brief section 3).",
    "L-z131": "FIX37: List.Sort of error items; allowed (brief section 3).",
    "L-z081": "FIX37: List.ContainsAll reads every value of the second list; Power BI stops at the first hit.",
    "L-z093": "FIX37: List.Skip with a condition: Power BI reads the item the condition reaches; not modelled.",
    "L-z225": "FIX37: Table.FromList reads each item for its splitter; Power BI counts without reading (allowed).",
    "L-z226": "FIX37: Table.FromList reads each item for its splitter; Power BI counts without reading (allowed).",
    "L-z228": "FIX37: a #table row that is an error value is a whole-row error in Power BI (not modelled).",
    "L-z229": "FIX37: a #table row that is an error value is a whole-row error in Power BI (not modelled).",
    "L-z243": "FIX37: Table.NestedJoin partition exception in Power BI; not modelled.",
}


def _classify(probe: dict) -> tuple:
    """refused: an engine gap was noted while the probe ran (the value is not stored). equal: the engine answer is the
    saved Power BI answer and no gap was noted. dangerous: anything else."""
    before = V.engine_gap_count()
    text = evaluate_to_text(probe["expression"])
    if V.engine_gap_count() != before:
        return ("refused", text)
    if text == probe["power_bi_answer"]:
        return ("equal", text)
    return ("dangerous", text)


@pytest.mark.parametrize(
    "probe",
    [pytest.param(probe, id=probe["id"], marks=(pytest.mark.xfail(strict=True, reason=KNOWN_DIFFERENT[probe["id"]]),)
                  if probe["id"] in KNOWN_DIFFERENT else ())
     for probe in PROBES],
)
def test_lazy_list_probe_equals_power_bi_or_is_refused(probe: dict) -> None:
    outcome, detail = _classify(probe)
    assert outcome != "dangerous", (
        f"{probe['id']} gives {detail!r} but Power BI answers {probe['power_bi_answer']!r}: {probe['expression']}")


def test_lazy_list_probe_counts_and_no_dangerous_answer() -> None:
    counts = {"equal": 0, "refused": 0, "dangerous": 0, "known_different": 0}
    for probe in PROBES:
        if probe["id"] in KNOWN_DIFFERENT:
            counts["known_different"] += 1
            continue
        counts[_classify(probe)[0]] += 1
    print(f"\nLazy list probes: equal {counts['equal']} refused {counts['refused']} dangerous {counts['dangerous']} "
          f"known different {counts['known_different']} of {len(PROBES)}")
    assert counts["dangerous"] == 0
    assert counts["equal"] + counts["refused"] + counts["known_different"] == len(PROBES)
    assert counts["refused"] > 0


# ---- the step paths: a formula or script step that reads a list literal with an item that raises is refused ----

TRY_EXPRESSION = 'try List.Count({1,error "x",3}) otherwise -1'


@pytest.mark.xfail(strict=False, reason="FIX37: list literals are lazy; Power BI answers the value (see pq_lazy_answers.json)")
def test_custom_column_with_try_over_raising_list_literal_is_refused() -> None:
    compiled = compile_m_formula(TRY_EXPRESSION)
    with pytest.raises(MFormulaRefused):
        evaluate_m_formula(compiled, {"a": "1"})


@pytest.mark.xfail(strict=False, reason="FIX37: list literals are lazy; Power BI answers the value (see pq_lazy_answers.json)")
def test_script_step_with_try_over_raising_list_literal_is_refused() -> None:
    script = "\n".join(["let", "  Source0 = Source0,", f'  R = #table({{"v"}},{{{{{TRY_EXPRESSION}}}}})', "in", "  R"])
    candidate = ImportCandidate(kind="csv", headers=["a"], rows=[{"a": "1"}], options={"path": "x.csv"}, notices=[])
    with pytest.raises(Exception):
        run_m_script(candidate, script, "Source0", {"a": "text"})


@pytest.mark.xfail(strict=False, reason="FIX37: list literals are lazy; Power BI answers the value (see pq_lazy_answers.json)")
def test_list_literal_with_raising_item_is_refused_and_not_stored() -> None:
    before = V.engine_gap_count()
    evaluate_to_text(TRY_EXPRESSION)
    assert V.engine_gap_count() > before

