"""Autocomplete must not show a refused M function as "supported".

Every name in ``REFUSED_NAMES`` (refused_fns) or ``_CLOCK_NAMES`` (date_fns) is bound in GLOBALS, but calling it always
raises "is not supported by this engine yet". Those names must be listed with ``supported: False``.

Before this fix ``complete_m`` marked every name in GLOBALS as supported. The 33 clock names that are also Power Query
library names (the ones that existed before the refused-name work) were wrong too, and this test covers them.

The lists are read from the modules (not copied here) so a new refused name is covered without editing this file.
The literal lists below are the Power BI answer check's IMPLEMENT names (must stay unrefused) and the 5 implemented
samples (must stay supported).
"""

from __future__ import annotations

import pytest

from analytics_studio.m_engine.date_fns import _CLOCK_NAMES
from analytics_studio.m_engine.pbi_library_names import PBI_LIBRARY_NAMES
from analytics_studio.m_engine.refused_fns import REFUSED_NAMES, is_refused
from analytics_studio.m_engine.stdlib import GLOBALS
from analytics_studio.m_intellisense import complete_m

CLOCK_SET = frozenset(_CLOCK_NAMES)
REFUSED_OR_CLOCK = sorted(set(REFUSED_NAMES) | CLOCK_SET)

# Clock names that were added by the refused-name work (MA1). The other clock names are the 33 old ones that are also
# Power Query library names; they showed as supported before this fix.
MA1_CLOCK_ADDED = frozenset({
    "Date.IsInNextNDays", "Date.IsInNextNWeeks", "Date.IsInNextNMonths", "Date.IsInNextNQuarters", "Date.IsInNextNYears",
    "Date.IsInPreviousNDays", "Date.IsInPreviousNWeeks", "Date.IsInPreviousNMonths", "Date.IsInPreviousNQuarters",
    "Date.IsInPreviousNYears",
    "DateTime.IsInNextNHours", "DateTime.IsInNextNMinutes", "DateTime.IsInNextNSeconds",
    "DateTime.IsInPreviousNHours", "DateTime.IsInPreviousNMinutes", "DateTime.IsInPreviousNSeconds",
})
OLD_CLOCK_LIBRARY_NAMES = sorted((CLOCK_SET & set(PBI_LIBRARY_NAMES)) - MA1_CLOCK_ADDED)

IMPLEMENTABLE = (
    "Diagnostics.Trace", "Function.InvokeWithErrorContext", "Geography.FromWellKnownText", "Geography.ToWellKnownText",
    "GeographyPoint.From", "Geometry.FromWellKnownText", "Geometry.ToWellKnownText", "GeometryPoint.From",
    "Table.FilterWithDataTable", "Table.WithErrorContext", "Type.ReplaceTableKeys", "Variable.Value",
    "Variable.ValueOrDefault", "Xml.Document", "Xml.Tables",
)
SAMPLES = ("Text.Upper", "List.Sum", "Table.SelectRows", "Date.AddDays", "Number.Round")


def _entry(name: str) -> dict:
    """The completion entry for the full name (exact label match)."""
    matches = [e for e in complete_m(name, len(name), []) if e.get("label") == name]
    assert matches, f"{name} is not offered at all"
    return matches[0]


def test_sets_have_the_expected_size() -> None:
    # A dropped name must fail here, not pass quietly.
    assert len(REFUSED_NAMES) == 61
    assert len(CLOCK_SET) == 93
    assert len(REFUSED_OR_CLOCK) == 154


REFUSED_OR_CLOCK_LIBRARY = sorted(name for name in REFUSED_OR_CLOCK if name in PBI_LIBRARY_NAMES)
# Refused or clock names that are NOT Power Query library names (MA3): they must not be offered at all.
NOT_LIBRARY = sorted(name for name in REFUSED_OR_CLOCK if name not in PBI_LIBRARY_NAMES)


def _entries(name: str) -> list:
    return [e for e in complete_m(name, len(name), []) if e.get("label") == name]


def test_non_library_refused_or_clock_count() -> None:
    # Team-Thinker measured 44 such names in Power BI (DateTime/DateTimeZone/Time IsIn* and friends).
    assert len(NOT_LIBRARY) == 44


@pytest.mark.parametrize("name", NOT_LIBRARY)
def test_non_library_refused_or_clock_name_is_not_offered(name: str) -> None:
    # Not a Power Query function, so listing it would suggest that it exists: no entry at all.
    assert _entries(name) == [], name


@pytest.mark.parametrize("name", REFUSED_OR_CLOCK_LIBRARY)
def test_refused_or_clock_library_name_is_listed_unsupported(name: str) -> None:
    assert name in GLOBALS  # bound, so the old code listed it as supported
    assert _entry(name)["supported"] is False


@pytest.mark.parametrize("name", REFUSED_OR_CLOCK_LIBRARY)
def test_unsupported_insert_text_ends_with_open_paren(name: str) -> None:
    assert _entry(name)["insertText"].endswith("("), name


def test_unsupported_prefix_matches_come_first_then_alphabetical() -> None:
    # "Date.IsInNext": 3+ prefix hits among unsupported names, sorted alphabetically within the prefix group.
    results = complete_m("Date.IsInNext", len("Date.IsInNext"), [])
    unsupported = [e["label"] for e in results if e.get("supported") is False]
    assert len(unsupported) >= 3
    assert unsupported == sorted(unsupported)
    assert "Date.IsInNextNDays" in unsupported
    assert "Date.IsInNextDay" in unsupported


def test_unsupported_contains_only_match_is_listed() -> None:
    # "InCurrentDay" is inside "Date.IsInCurrentDay" but is not a prefix of it: the contains branch must list it.
    results = complete_m("InCurrentDay", len("InCurrentDay"), [])
    unsupported = [e["label"] for e in results if e.get("supported") is False]
    assert unsupported == ["Date.IsInCurrentDay"]


@pytest.mark.parametrize("name", OLD_CLOCK_LIBRARY_NAMES)
def test_old_clock_library_name_is_listed_unsupported(name: str) -> None:
    # These 33 names were wrongly listed as supported before this fix.
    assert _entry(name)["supported"] is False


@pytest.mark.parametrize("name", SAMPLES)
def test_implemented_sample_is_listed_supported(name: str) -> None:
    assert _entry(name)["supported"] is True


@pytest.mark.parametrize("name", REFUSED_OR_CLOCK)
def test_is_refused_true_for_refused_or_clock_name(name: str) -> None:
    assert is_refused(name) is True


@pytest.mark.parametrize("name", IMPLEMENTABLE + SAMPLES)
def test_is_refused_false_for_implementable_or_implemented_name(name: str) -> None:
    assert is_refused(name) is False


def test_is_refused_false_for_every_other_bound_name() -> None:
    others = [name for name in GLOBALS if name not in REFUSED_NAMES and name not in CLOCK_SET]
    assert others
    assert [name for name in others if is_refused(name)] == []


def test_is_refused_false_for_unbound_name() -> None:
    assert is_refused("Salesforce.Data") is False
