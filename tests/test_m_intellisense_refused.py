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
# CLK1: the clock names are implemented (clock_fns.py), so they are supported; only the refused names are unsupported.
REFUSED_OR_CLOCK = sorted(set(REFUSED_NAMES))
# Names Power BI does not have (CLK1 measured): unbound, so they are not offered at all.
NONEXISTENT = sorted(
    [f"DateTime.IsIn{w}{u}" for w in ("Current", "Next", "Previous") for u in ("Day", "Week", "Month", "Quarter", "Year")]
    + ["DateTime.IsInYearToDate"]
    + [f"DateTime.IsIn{w}N{u}" for w in ("Next", "Previous") for u in ("Days", "Weeks", "Months", "Quarters", "Years")]
    + [f"DateTimeZone.IsIn{w}{u}" for w in ("Current", "Next", "Previous")
       for u in ("Day", "Week", "Month", "Quarter", "Year", "Hour", "Minute", "Second")]
    + ["DateTimeZone.IsInYearToDate"]
    + [f"Time.IsIn{w}Hour" for w in ("Current", "Next", "Previous")]
)

IMPLEMENTABLE = (
    "Diagnostics.Trace", "Function.InvokeWithErrorContext", "Geography.FromWellKnownText", "Geography.ToWellKnownText",
    "GeographyPoint.From", "Geometry.FromWellKnownText", "Geometry.ToWellKnownText", "GeometryPoint.From",
    "Table.FilterWithDataTable", "Table.WithErrorContext", "Variable.Value",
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
    assert len(CLOCK_SET) == 49
    assert len(REFUSED_OR_CLOCK) == 61


REFUSED_OR_CLOCK_LIBRARY = sorted(name for name in REFUSED_OR_CLOCK if name in PBI_LIBRARY_NAMES)
# Names that Power BI does not have (CLK1): they must not be offered at all.
NOT_LIBRARY = NONEXISTENT


def _entries(name: str) -> list:
    return [e for e in complete_m(name, len(name), []) if e.get("label") == name]


def test_non_library_refused_or_clock_count() -> None:
    # CLK1: the names that are not in Power BI's library (DateTime/DateTimeZone/Time IsIn* that do not exist).
    assert len(NOT_LIBRARY) == len(set(NOT_LIBRARY))
    assert not (set(NOT_LIBRARY) & set(PBI_LIBRARY_NAMES))
    assert not (set(NOT_LIBRARY) & CLOCK_SET)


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


def test_implemented_prefix_matches_are_listed_supported_in_order() -> None:
    # "Date.IsInNext": the implemented names are listed as supported, sorted alphabetically.
    results = complete_m("Date.IsInNext", len("Date.IsInNext"), [])
    labels = [e["label"] for e in results]
    assert "Date.IsInNextNDays" in labels and "Date.IsInNextDay" in labels
    supported = [e["label"] for e in results if e.get("supported") is True]
    assert supported == sorted(supported)
    assert all(e.get("supported") is not False for e in results if e["label"].startswith("Date.IsInNext"))


def test_contains_only_match_of_an_implemented_name_is_supported() -> None:
    # "InCurrentDay" is inside "Date.IsInCurrentDay" but is not a prefix of it: the contains branch lists it, supported.
    results = complete_m("InCurrentDay", len("InCurrentDay"), [])
    found = [e for e in results if e["label"] == "Date.IsInCurrentDay"]
    assert found and found[0]["supported"] is True


@pytest.mark.parametrize("name", sorted(CLOCK_SET))
def test_clock_name_is_listed_supported(name: str) -> None:
    # CLK1: implemented clock names are supported (they were refused before).
    assert _entry(name)["supported"] is True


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
