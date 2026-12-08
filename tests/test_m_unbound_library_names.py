"""An unbound Power BI library name (a real function this engine does not implement) must be an engine gap.

The name raises "The import X matches no exports." when evaluated. That text is not an engine-gap message, so a
``try ... otherwise`` hides it and a guessed value would be stored. ``Env.lookup`` counts such a name as an engine gap
when it is in PBI_LIBRARY_NAMES, so every guard that reads ``engine_gap_count`` refuses. A typo or a user name that is
not a Power BI library name cannot be told apart from another query or a parameter inside a script step, so QREF1
refuses the script step before it runs (naming the identifier). It no longer stores the ``otherwise`` value there.
"""

from __future__ import annotations

import random

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_custom_column import MFormulaRefused, compile_m_formula, evaluate_m_formula
from analytics_studio.m_engine import evaluate_to_text
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import root_env
from analytics_studio.m_engine.pbi_library_names import PBI_LIBRARY_NAMES
from analytics_studio.m_engine.live_source_names import is_gap_message
from analytics_studio.m_engine.refused_fns import is_refused
from analytics_studio.m_engine.stdlib import GLOBALS
from analytics_studio.m_intellisense import complete_m

# Five real Power BI library names this engine does not bind yet (checked by test_unbound_now_names_are_unbound).
# Families: connector (Salesforce, Web, Pdf, Html). No Value.* or Type.* name is unbound today.
# PARQ1 bound Parquet.Document and Parquet.Metadata (replaced here by Pdf.Tables and Html.Table).
# When a later slice binds one of these names, remove it from this tuple on purpose (its refusal test then has to go).
# Brief SF1 bound Diagnostics.Trace, Function.InvokeWithErrorContext and Table.WithErrorContext; Geography.FromWellKnownText
# and Geography.ToWellKnownText were bound by the spatial functions (SF3) and replaced here by connector names.
UNBOUND_NOW = (
    "Salesforce.Data",
    "Web.Contents",
    "Salesforce.Reports",
    "Pdf.Tables",
    "Html.Table",
)

SCRIPT_HEADERS = ["Region", "Day"]
SCRIPT_TYPES = {"Region": "text", "Day": "date"}
SCRIPT_RAW = [["North", "2024-01-15"], ["South", "2024-01-20"], ["East", "2024-02-03"]]
GAP_PHRASE = "is not supported by this engine yet"
SEED = 20261201


def _root_names() -> frozenset:
    return frozenset(root_env().vars)


def _script(body: str) -> str:
    return "\n".join(["let", "    Source = Sales,", f'    Added = Table.AddColumn(Source, "N", {body}, type any)',
                      "in", "    Added"])


def _run_script(script: str):
    from analytics_studio.transformations import apply_transformations

    candidate = ImportCandidate("inline", list(SCRIPT_HEADERS),
                                [dict(zip(SCRIPT_HEADERS, row)) for row in SCRIPT_RAW], {}, [])
    step = [{"op": "m_script", "script": script, "source_binding": "Source"}]
    return apply_transformations(candidate, step, initial_types=SCRIPT_TYPES)


def _stored_values(script: str) -> list:
    return [row["N"] for row in _run_script(script).rows]


def test_unbound_now_names_are_unbound() -> None:
    assert len(set(UNBOUND_NOW)) == 5
    for name in UNBOUND_NOW:
        assert name in PBI_LIBRARY_NAMES, name
        assert name not in _root_names(), name


@pytest.mark.parametrize("name", UNBOUND_NOW)
def test_script_try_otherwise_refuses_unbound_library_name(name: str) -> None:
    from analytics_studio.transformations import TransformationError

    with pytest.raises(TransformationError) as raised:
        _run_script(_script(f"each try {name}([Day]) otherwise 0"))
    assert is_gap_message(str(raised.value)), (name, str(raised.value))


@pytest.mark.parametrize("name", UNBOUND_NOW)
def test_custom_column_path_stays_refused_for_unbound_library_name(name: str) -> None:
    compiled = compile_m_formula(f"each try {name}([Day]) otherwise 0")
    assert compiled.unsupported, name
    with pytest.raises(MFormulaRefused):
        evaluate_m_formula(compiled, {})


def test_control_typo_name_in_try_is_refused_by_script_step() -> None:
    from analytics_studio.transformations import TransformationError

    with pytest.raises(TransformationError) as raised:
        _run_script(_script("each try Nope.Func([Day]) otherwise 0"))
    assert "Nope" in str(raised.value) and "not bound in the script" in str(raised.value), str(raised.value)


def test_control_typo_name_without_dot_in_try_is_refused_by_script_step() -> None:
    from analytics_studio.transformations import TransformationError

    with pytest.raises(TransformationError) as raised:
        _run_script(_script("each try Nope([Day]) otherwise 0"))
    assert "Nope" in str(raised.value) and "not bound in the script" in str(raised.value), str(raised.value)


def test_control_real_error_in_try_stores_otherwise_value() -> None:
    assert _stored_values(_script('each try Number.FromText("x") otherwise 0')) == [0, 0, 0]


def test_control_refused_but_bound_name_in_try_still_refuses() -> None:
    from analytics_studio.transformations import TransformationError

    with pytest.raises(TransformationError) as raised:
        _run_script(_script("each try Table.FuzzyJoin([Day], 5) otherwise 0"))  # CLK1: Date.IsInCurrentDay is implemented now
    assert GAP_PHRASE in str(raised.value)


def test_bare_reference_to_unbound_library_name_is_not_evaluated() -> None:
    assert _stored_values(_script("each 7")) == [7, 7, 7]
    script = "\n".join(["let", "    Source = Sales,", "    f = Salesforce.Data,",
                        '    Added = Table.AddColumn(Source, "N", each 7, type any)', "in", "    Added"])
    assert _stored_values(script) == [7, 7, 7]


def _gap_count_moved_by(expression: str) -> bool:
    before = V.engine_gap_count()
    evaluate_to_text(expression)
    return V.engine_gap_count() != before


def test_guard_counter_moves_exactly_for_unbound_library_names_on_seeded_sample() -> None:
    sample = random.Random(SEED).sample(sorted(PBI_LIBRARY_NAMES), 30)
    bound = _root_names()
    moved = {name for name in sample if _gap_count_moved_by(name)}
    expected = {name for name in sample if name not in bound}
    assert moved == expected
    assert not (moved & bound)


def test_guard_bound_names_never_move_the_counter() -> None:
    bound_library = sorted(name for name in _root_names() if name in PBI_LIBRARY_NAMES)
    assert bound_library
    moved = [name for name in bound_library if _gap_count_moved_by(name)]
    assert moved == []


def test_xml_tables_is_bound_supported_and_not_refused() -> None:
    # Xml.Tables was unbound before the X2 slice; now it is built, so it must be bound, listed as supported, not refused.
    assert "Xml.Tables" in GLOBALS
    assert is_refused("Xml.Tables") is False
    entries = [e for e in complete_m("Xml.Tables", len("Xml.Tables"), []) if e.get("label") == "Xml.Tables"]
    assert len(entries) == 1
    assert entries[0]["supported"] is True
