"""Locale-step refusals match only the engine's own unsupported-conversion error (tool-side matching rule)."""

from __future__ import annotations

from tools.pq_store_diff import Refusal, _map_convert_type_using_locale, refusal_matches_engine_error

UNSUPPORTED = "Value '1' for date is not supported by this engine yet."
OTHER_LOCALE_ERROR = "Error: Cannot convert value 'x' in row 1 of column 'n' to decimal_number using culture en-US."


def test_locale_refusal_matches_engine_unsupported_error() -> None:
    assert refusal_matches_engine_error(Refusal("numbers only", locale_step=True), UNSUPPORTED)


def test_locale_refusal_still_mismatches_other_engine_error() -> None:
    assert not refusal_matches_engine_error(Refusal("numbers only", locale_step=True), OTHER_LOCALE_ERROR)


def test_non_locale_refusal_does_not_match_unsupported_error() -> None:
    assert not refusal_matches_engine_error(Refusal("some other step"), UNSUPPORTED)


def test_expected_error_refusal_matches_as_before() -> None:
    assert refusal_matches_engine_error(Refusal("r", expected_error="Cannot convert value 'x'"), OTHER_LOCALE_ERROR)
    assert not refusal_matches_engine_error(Refusal("r", expected_error="Cannot convert value 'zzz'"), OTHER_LOCALE_ERROR)
    assert not refusal_matches_engine_error(Refusal("r", expected_error=None), UNSUPPORTED)


def test_mapped_locale_refusals_carry_the_flag() -> None:
    headers = ["n", "k"]
    step = {"op": "convert_type_using_locale", "column": "n", "type": "date", "culture": "en-US"}
    result = _map_convert_type_using_locale(step, headers, "t", "t", {}, None, None)
    assert isinstance(result, Refusal) and result.locale_step and result.expected_error is None
