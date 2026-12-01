"""Refused and out-of-scope Power Query library names: an explicit ERR with the reason, never "matches no exports".

The expectations below are literal on purpose: a dropped name, a changed reason or a wrongly added name must fail here.
Names still to be implemented (IMPLEMENT in the Power BI answer check) stay unbound and must keep the unbound error.
"""

from __future__ import annotations

import pytest

from analytics_studio.m_engine import evaluate_to_text
from analytics_studio.m_engine.date_fns import _CLOCK_NAMES, CLOCK_GLOBALS
from analytics_studio.m_engine.evaluator import root_env
from analytics_studio.m_engine.refused_fns import REFUSAL_REASONS, REFUSED_GLOBALS, REFUSED_NAMES

CLOCK_PHRASE = "depends on the clock or the machine's time zone"

EXPECTED_REASONS = {
    "identity": "identity expressions are not supported at runtime",
    "internals": "it reads engine internals and its answer is not repeatable",
    "connection": "it needs a live data source connection",
    "metric": "Power BI's similarity score is not a published formula",
    "cube": "it needs an Analysis Services cube source",
    "plumbing": "it is a hook for connector authors, not for report queries",
}

EXPECTED_COUNTS = {"identity": 4, "internals": 12, "connection": 2, "metric": 4, "cube": 16, "plumbing": 23}

CLOCK_N_NAMES = (
    "Date.IsInNextNDays", "Date.IsInNextNWeeks", "Date.IsInNextNMonths", "Date.IsInNextNQuarters",
    "Date.IsInNextNYears", "Date.IsInPreviousNDays", "Date.IsInPreviousNWeeks", "Date.IsInPreviousNMonths",
    "Date.IsInPreviousNQuarters", "Date.IsInPreviousNYears", "DateTime.IsInNextNHours", "DateTime.IsInNextNMinutes",
    "DateTime.IsInNextNSeconds", "DateTime.IsInPreviousNHours", "DateTime.IsInPreviousNMinutes",
    "DateTime.IsInPreviousNSeconds",
)

IMPLEMENT_NAMES = (
    "Diagnostics.Trace", "Function.InvokeWithErrorContext", "Geography.FromWellKnownText",
    "Geography.ToWellKnownText", "GeographyPoint.From", "Geometry.FromWellKnownText", "Geometry.ToWellKnownText",
    "GeometryPoint.From", "Table.FilterWithDataTable", "Table.WithErrorContext", "Type.ReplaceTableKeys",
    "Variable.Value", "Variable.ValueOrDefault", "Xml.Document", "Xml.Tables",
)

# The 33 clock names refused before this slice: their text must not change.
OLD_CLOCK_SAMPLES = {
    "DateTime.LocalNow": "ERR:Expression.Error: The DateTime.LocalNow (depends on the clock or the machine's time zone) is not supported by this engine yet.",
    "Date.IsInCurrentDay": "ERR:Expression.Error: The Date.IsInCurrentDay (depends on the clock or the machine's time zone) is not supported by this engine yet.",
}


def _text(name: str) -> str:
    return evaluate_to_text(f"{name}(1)")


def test_refused_name_counts_per_category() -> None:
    assert len(REFUSED_NAMES) == 61
    counts: dict[str, int] = {}
    for category in REFUSED_NAMES.values():
        counts[category] = counts.get(category, 0) + 1
    assert counts == EXPECTED_COUNTS


def test_refusal_reasons_are_exact() -> None:
    assert REFUSAL_REASONS == EXPECTED_REASONS


def test_refused_names_and_globals_have_the_same_keys() -> None:
    assert set(REFUSED_GLOBALS) == set(REFUSED_NAMES)


@pytest.mark.parametrize("name", sorted(REFUSED_NAMES))
def test_each_refused_name_raises_its_category_reason(name: str) -> None:
    text = _text(name)
    reason = EXPECTED_REASONS[REFUSED_NAMES[name]]
    assert text == f"ERR:Expression.Error: The {name} ({reason}) is not supported by this engine yet.", text


@pytest.mark.parametrize("name", CLOCK_N_NAMES)
def test_each_clock_n_name_raises_the_clock_reason(name: str) -> None:
    assert name in _CLOCK_NAMES
    text = _text(name)
    assert text == f"ERR:Expression.Error: The {name} ({CLOCK_PHRASE}) is not supported by this engine yet.", text


def test_clock_n_names_are_in_clock_globals_and_root_env() -> None:
    env = root_env().vars
    for name in CLOCK_N_NAMES:
        assert name in CLOCK_GLOBALS
        assert name in env


def test_old_clock_names_text_unchanged() -> None:
    for name, expected in OLD_CLOCK_SAMPLES.items():
        assert _text(name) == expected, name


def test_each_refused_name_is_registered_in_root_env() -> None:
    env = root_env().vars
    for name in REFUSED_NAMES:
        assert name in env, name


def test_refused_and_clock_and_implement_names_are_disjoint() -> None:
    assert not (set(REFUSED_NAMES) & set(CLOCK_N_NAMES))
    assert not (set(REFUSED_NAMES) & set(IMPLEMENT_NAMES))
    assert not (set(CLOCK_N_NAMES) & set(IMPLEMENT_NAMES))
    assert not (set(REFUSED_NAMES) & set(_CLOCK_NAMES))


@pytest.mark.parametrize("name", IMPLEMENT_NAMES)
def test_implement_names_stay_unbound(name: str) -> None:
    assert name not in REFUSED_NAMES
    assert name not in root_env().vars
    assert "matches no exports" in _text(name), name
