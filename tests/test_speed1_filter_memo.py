"""SPEED1: the per-context-build memo for report filters and page filter labels must not change any answer."""
from __future__ import annotations

import random
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any

from analytics_studio import controller as ctl
from analytics_studio.controller import (
    _REPORT_FILTER_VALUE_TOKEN,
    _compile_report_filter,
    _disambiguate_report_filter_labels,
    _encode_report_filter_value,
    _memoised_report_filter_matcher,
    _page_filter_distinct_labels,
    _report_filter_clause_matches,
    _report_filter_token_label,
    _report_filter_operators,
    _value_memo_key,
)
from analytics_studio.power_query_values import is_cell_error

ANCHOR_DATE = date(2024, 5, 15)
ANCHOR_TIME = datetime(2024, 5, 15, 12, 0, tzinfo=timezone.utc)

# Values that must stay distinct under the memo key, plus extra mixed-type cells.
POOL: list[Any] = [
    1, True, False, 0, 1.0, 0.0, -0.0, "1", "1.0", " 1", "", None, "0", "-0",
    Decimal("1.0"), Decimal("1"), Decimal("1.00"), Decimal("0"), Decimal("-0.0"),
    float("nan"), float("inf"), 5, 5.5, Decimal("5.5"), -5, "-5", "5.5",
    "true", "TRUE", "false", "null", "empty", "text", "Text",
    date(2024, 1, 5), date(2024, 5, 15), date(2023, 5, 15),
    datetime(2024, 1, 5, 12, 0), datetime(2024, 5, 15, 12, 0, tzinfo=timezone.utc),
    datetime(2024, 5, 15, 12, 0), time(12, 0), time(9, 30),
    "2024-01-05", "2024-05-15T12:00:00+00:00", "12:00",
    _REPORT_FILTER_VALUE_TOKEN + "null", _REPORT_FILTER_VALUE_TOKEN + "empty",
    _REPORT_FILTER_VALUE_TOKEN + "text:" + "dGV4dA",
]

COLUMN_TYPES = ["text", "any", "whole_number", "decimal_number", "date", "datetime", "time", "boolean"]
OPERATORS = [
    "equals", "not_equals", "is_any_of", "is_none_of", "is_blank", "is_not_blank",
    "contains", "does_not_contain", "begins_with", "does_not_begin_with",
    "ends_with", "does_not_end_with", "greater_than", "greater_than_or_equal",
    "less_than", "less_than_or_equal", "relative_date", "relative_time", "top_n", "report_month",
]


def _reference_report_filter_matches(
    raw_value: Any,
    report_filter: dict[str, Any],
    column_type: str,
) -> bool:
    # Verbatim copy of the pre-SPEED1 _report_filter_matches; the clause function is unchanged production code.
    results = [
        _report_filter_clause_matches(raw_value, clause, column_type)
        for clause in report_filter["clauses"]
    ]
    return all(results) if report_filter["logic"] == "and" else any(results)


def _reference_distinct_labels(rows: list[dict[str, Any]], column: str) -> dict[str, str]:
    # Verbatim copy of the pre-SPEED1 per-row labelling loop used by pageFilterValues.
    distinct: dict[str, str] = {}
    for row in rows:
        raw_value = row.get(column)
        if is_cell_error(raw_value):
            continue
        value = _encode_report_filter_value(raw_value)
        distinct[value] = _report_filter_token_label(value)
    return distinct


def _random_value(rng: random.Random) -> Any:
    if rng.random() < 0.15:
        return rng.choice([1.5, -2.25, Decimal("3.10"), 7, "x" + str(rng.randrange(5)), date(2024, rng.randrange(1, 13), 1)])
    return rng.choice(POOL)


def _random_clause(rng: random.Random, operator: str, column_type: str) -> dict[str, Any]:
    if operator in {"is_blank", "is_not_blank"}:
        return {"operator": operator, "value": ""}
    if operator in {"is_any_of", "is_none_of"}:
        pool = [str(_encode_report_filter_value(_random_value(rng))) for _ in range(rng.randint(1, 4))]
        pool.append(rng.choice(["", "plain", "1", "2024-01-05"]))
        return {"operator": operator, "values": pool}
    if operator == "relative_date":
        return {
            "operator": operator, "direction": rng.choice(["last", "next", "this"]),
            "count": rng.randint(1, 3), "unit": rng.choice(["days", "months", "calendar_months"]),
            "include_today": rng.choice([True, False]),
        }
    if operator == "relative_time":
        return {
            "operator": operator, "direction": rng.choice(["last", "next", "this"]),
            "count": rng.randint(1, 3), "unit": rng.choice(["minutes", "hours"]),
        }
    if operator == "top_n":
        return {
            "operator": operator, "direction": rng.choice(["top", "bottom"]),
            "count": rng.randint(1, 3), "order_by": {"column": "Amount"},
        }
    if operator == "report_month":
        return {"operator": operator, "value": rng.choice(["2024-01", "2024-05", "2023-05"])}
    value = _encode_report_filter_value(_random_value(rng)) if rng.random() < 0.7 else rng.choice(["1", "", "text"])
    return {"operator": operator, "value": value}


def _random_filter(rng: random.Random, column_type: str) -> dict[str, Any]:
    operators = [op for op in OPERATORS if op in set(_report_filter_operators(column_type)) or op == "top_n"]
    clauses = [
        _random_clause(rng, rng.choice(operators), column_type)
        for _ in range(rng.randint(1, 3))
    ]
    return {"logic": rng.choice(["and", "or"]), "clauses": clauses}


def test_memo_key_keeps_mixed_scalars_apart() -> None:
    keys = {}
    for sample in [1, True, 1.0, "1", "", None, Decimal("1.0"), Decimal("1"), "1.0", float("nan"), 0.0, -0.0]:
        key = _value_memo_key(sample)
        assert key is not None
        keys.setdefault(key, []).append(sample)
    # Twelve samples, twelve keys: type separates 1/True/1.0/"1"; repr separates Decimal("1.0") from Decimal("1")
    # and 0.0 from -0.0.
    assert len(keys) == 12
    assert all(len(group) == 1 for group in keys.values())
    assert _value_memo_key(object()) is None


def test_memo_matcher_equals_reference_on_random_mixed_columns() -> None:
    rng = random.Random(20261206)
    checked = 0
    for column_type in COLUMN_TYPES:
        for _ in range(40):
            raw_filter = _random_filter(rng, column_type)
            compiled = _compile_report_filter(raw_filter, column_type, ANCHOR_DATE, ANCHOR_TIME)
            matcher = _memoised_report_filter_matcher()
            column = [_random_value(rng) for _ in range(300)]
            for raw in column:
                expected = _reference_report_filter_matches(raw, compiled, column_type)
                actual = matcher(raw, compiled, column_type)
                assert actual == expected, (column_type, raw, raw_filter)
                # second lookup comes from the memo and must not change
                assert matcher(raw, compiled, column_type) == expected
                checked += 1
    assert checked > 10_000


def test_memo_matcher_equals_reference_for_every_operator() -> None:
    rng = random.Random(7)
    for column_type in COLUMN_TYPES:
        for operator in OPERATORS:
            for logic in ("and", "or"):
                clause = _random_clause(rng, operator, column_type)
                raw_filter = {"logic": logic, "clauses": [clause]}
                compiled = _compile_report_filter(raw_filter, column_type, ANCHOR_DATE, ANCHOR_TIME)
                matcher = _memoised_report_filter_matcher()
                for raw in POOL:
                    assert matcher(raw, compiled, column_type) == _reference_report_filter_matches(
                        raw, compiled, column_type
                    ), (column_type, operator, raw)


def test_distinct_labels_equal_reference_on_random_mixed_columns() -> None:
    rng = random.Random(99)
    for _ in range(30):
        rows = [{"Col": _random_value(rng), "Other": 1} for _ in range(200)]
        rows.append({"Col": None, "Other": 2})
        expected = _disambiguate_report_filter_labels(_reference_distinct_labels(rows, "Col"))
        actual = _disambiguate_report_filter_labels(_page_filter_distinct_labels(rows, "Col"))
        assert list(actual.items()) == list(expected.items())


def test_distinct_labels_missing_column_and_empty_rows() -> None:
    assert _page_filter_distinct_labels([], "Col") == {}
    assert _page_filter_distinct_labels([{"Other": 1}], "Col") == _reference_distinct_labels([{"Other": 1}], "Col")


def test_matcher_memo_call_count_is_bounded_by_distinct_values(monkeypatch) -> None:
    rows = [{"Category": f"C{i % 20:02d}"} for i in range(5000)]
    raw_filter = {"logic": "and", "clauses": [
        {"operator": "is_any_of", "values": [_encode_report_filter_value("C01"), _encode_report_filter_value("C07")]},
    ]}
    compiled = _compile_report_filter(raw_filter, "text", ANCHOR_DATE, ANCHOR_TIME)
    calls = {"n": 0}
    original = ctl._report_filter_matches

    def counting(*args: Any, **kwargs: Any) -> bool:
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(ctl, "_report_filter_matches", counting)
    matcher = _memoised_report_filter_matcher()
    kept = [row for row in rows if matcher(row["Category"], compiled, "text")]
    assert len(kept) == 500
    assert calls["n"] <= 20, calls["n"]

    # A fresh build starts with an empty memo, so the count is again bounded per pass.
    calls["n"] = 0
    matcher = _memoised_report_filter_matcher()
    again = [row for row in rows if matcher(row["Category"], compiled, "text")]
    assert len(again) == 500
    assert calls["n"] <= 20, calls["n"]
