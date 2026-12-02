"""Spatial well-known-text writers (Geography and Geometry ToWellKnownText), checked against Power BI's saved answers
(tests/pq_spatial_live_answers.json; SF3d, round C of the live Power BI run).

Each probe is an M expression. For each one:
- the engine refuses it (its text says "is not supported by this engine yet"), or
- the engine's answer equals the saved Power BI answer and no engine gap was noted.

A probe that is neither is "dangerous": the engine would store a value (or an error) that differs from Power BI. The
count of dangerous probes must stay 0. Answers are never edited here; a mismatch is fixed in the engine.

OWN checks (marked OWN below) cover MULTILINESTRING and MULTIPOLYGON with a FULLGLOBE member or a wrong member. Power BI
was not measured for these two exact texts: they use the same member-kind rule as MULTIPOINT (SF3d), so the expected
text is the generic BADREC text measured for MULTIPOINT (probe C-c0327 and its neighbours).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP_PHRASE = "is not supported by this engine yet"
DATA = json.loads((Path(__file__).parent / "pq_spatial_live_answers.json").read_text(encoding="utf-8"))
PROBES = DATA["probes"]
ANSWERS = {probe["id"]: probe["power_bi_answer"] for probe in PROBES}

# Power BI's generic BADREC text, as measured for MULTIPOINT member kinds (round C, probe C-c0327 and its neighbours).
BADREC = ANSWERS["C-c0327"]
assert BADREC.startswith("ERR:DataFormat.Error: The given record does not appear to conform")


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


@pytest.mark.parametrize("probe", [pytest.param(probe, id=probe["id"]) for probe in PROBES])
def test_spatial_probe_equals_power_bi_or_is_refused(probe: dict) -> None:
    outcome, detail = _classify(probe)
    assert outcome != "dangerous", (
        f"{probe['id']} gives {detail!r} but Power BI answers {probe['power_bi_answer']!r}: {probe['expression']}")


def test_spatial_probe_counts_and_no_dangerous_answer() -> None:
    counts = {"equal": 0, "refused": 0, "dangerous": 0}
    for probe in PROBES:
        counts[_classify(probe)[0]] += 1
    print(f"\nSpatial live probes: equal {counts['equal']} refused {counts['refused']} dangerous {counts['dangerous']} "
          f"of {len(PROBES)}")
    assert counts["dangerous"] == 0
    assert counts["equal"] + counts["refused"] == len(PROBES)
    assert counts["equal"] > 0


# ---- OWN: the member-kind rule runs before any SRID is collected (SF3d) ----

@pytest.mark.parametrize(("expression", "answer"), [
    # MULTIPOINT: the SRID conflict (5 and 7) is not reported when a member is a FULLGLOBE (measured, C-c0327).
    ('Geography.ToWellKnownText([Kind="MULTIPOINT",Components={[Kind="POINT",Longitude=1,Latitude=2,SRID=5],'
     '[Kind="FULLGLOBE",SRID=7]}])', BADREC),
    # OWN: MULTILINESTRING with a FULLGLOBE member and a LINESTRING with SRID 5 (Geography).
    ('Geography.ToWellKnownText([Kind="MULTILINESTRING",Components={[Kind="LINESTRING",Points={[Kind="POINT",'
     'Longitude=1,Latitude=2,SRID=5],[Kind="POINT",Longitude=3,Latitude=4,SRID=5]},SRID=5],[Kind="FULLGLOBE",SRID=7]}])',
     BADREC),
    # OWN: MULTILINESTRING with a POINT member that has SRID 7 (Geometry, wrong member kind).
    ('Geometry.ToWellKnownText([Kind="MULTILINESTRING",Components={[Kind="LINESTRING",Points={[Kind="POINT",X=1,Y=2,'
     'SRID=5],[Kind="POINT",X=3,Y=4,SRID=5]},SRID=5],[Kind="POINT",X=1,Y=2,SRID=7]}])', BADREC),
    # OWN: MULTIPOLYGON with a FULLGLOBE member (Geography).
    ('Geography.ToWellKnownText([Kind="MULTIPOLYGON",Components={[Kind="POLYGON",Rings={[Kind="LINESTRING",Points={'
     '[Kind="POINT",Longitude=1,Latitude=2,SRID=5]},SRID=5]},SRID=5],[Kind="FULLGLOBE",SRID=7]}])', BADREC),
    # OWN: MULTIPOLYGON with a POINT member that has SRID 7 (Geometry, wrong member kind).
    ('Geometry.ToWellKnownText([Kind="MULTIPOLYGON",Components={[Kind="POLYGON",Rings={[Kind="POINT",X=1,Y=2,SRID=5]},'
     'SRID=5],[Kind="POINT",X=1,Y=2,SRID=7]}])', BADREC),
    # OWN: a FULLGLOBE alone inside MULTILINESTRING and MULTIPOLYGON (Geography, no SRID).
    ('Geography.ToWellKnownText([Kind="MULTILINESTRING",Components={[Kind="FULLGLOBE"]}])', BADREC),
    ('Geography.ToWellKnownText([Kind="MULTIPOLYGON",Components={[Kind="FULLGLOBE"]}])', BADREC),
])
def test_member_kind_is_checked_before_srid(expression: str, answer: str) -> None:
    assert evaluate_to_text(expression) == answer
