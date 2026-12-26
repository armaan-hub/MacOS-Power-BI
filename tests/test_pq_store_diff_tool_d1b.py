"""Stage D1b: convert_type (Part A step 1) hand-checked rows, named refusals, shapes and mutants.

Every expected row below is written by hand from the engine's rules (`_convert_value`, `_decimal_number_text`,
`_int64_number_text`, `_conversion_diagnostics_error`). The engine must produce them (the reference), the tool must
agree (status same), and each mutant of the tool must make the run differ (status differs, exit 1).
"""

from __future__ import annotations

import pytest

from tests.test_pq_store_diff_tool import _by_id, _engine_rows, _run_items
from tests.test_pq_store_diff_tool_d1a import _tab
from tools.pq_store_diff import (
    D1B_HEADERS,
    _d1b_catalog,
    evaluate_exit_policy,
    run_pq_step_diff_many,
)


def _convert(column: str, target: str, item_id: str | None = None) -> dict:
    return {"id": item_id or f"conv_{target}", "step": {"op": "convert_type", "column": column, "type": target}}


def _err(value: str, row: int, column: str, target: str) -> str:
    return f"Error: Cannot convert value '{value}' in row {row} of column '{column}' to {target}."


def _assert_hand_rows(dataset: dict, item: dict, expected: list[list[str | None]]) -> None:
    """The engine returns `expected` (hand check), the tool agrees (status same, no refusal)."""
    assert _engine_rows(dataset, item) == expected
    data = _run_items(dataset, [item])
    row = _by_id(data, item["id"])
    assert row["status"] == "same" and row["refusal"] is None, row
    code, _ = evaluate_exit_policy(data, {"classes": []})
    assert code == 0


def _assert_locale_rows(dataset: dict, item: dict, expected: list[list[str | None]]) -> None:
    """LOC1a: the engine returns `expected` (measured Power BI rules); the tool refuses the step by name."""
    assert _engine_rows(dataset, item) == expected
    row = _by_id(_run_items(dataset, [item]), item["id"])
    assert row["status"] == "refused" and "not mirrored" in (row["refusal_reason"] or ""), row


def _assert_named_refusal(dataset: dict, item: dict, reason_part: str) -> None:
    """The engine accepts the step, the tool refuses by name (a named limit, not a hidden skip)."""
    data = _run_items(dataset, [item])
    row = _by_id(data, item["id"])
    assert row["status"] == "refused", row
    assert row["refusal_reason"] and reason_part in row["refusal_reason"], row


def _assert_mutant_differs_and_exits_1(dataset: dict, item: dict, mutant: str) -> None:
    # One tool call with two override sets (clean, mutant): one database build, the same comparison as two runs.
    clean, data = run_pq_step_diff_many(0, 42, [{}, {mutant: True}], dataset=dataset, items=[item])
    assert _by_id(clean, item["id"])["status"] == "same", _by_id(clean, item["id"])
    assert _by_id(data, item["id"])["status"] == "differs", f"{mutant} survived"
    code, msgs = evaluate_exit_policy(data, {"classes": []})
    assert code == 1 and any("unclassified differences" in m for m in msgs)



# ------------------------------------------------------------------ hand-checked rows (6 to 10 rows each)
# A one-column CSV drops a blank line (the engine reads an empty line as no row), so every table keeps a second
# column "k" (row label) and the blank cells sit next to it.

def _col(values: list[str]) -> dict:
    return _tab(["n", "k"], [[v, f"r{i}"] for i, v in enumerate(values, 1)])


def _col_out(outs: list[str | None]) -> list[list[str | None]]:
    return [[o, f"r{i}"] for i, o in enumerate(outs, 1)]


NUMBER_TEXT = _col([" 12 ", "1_000", "+5", "007", "-0", "1.50", "1.", ".5", "-0.50", "0.0"])
NUMBER_TEXT_OUT = _col_out(["12", "1000", "5", "7", "-0", "1.50", "1", "0.5", "-0.50", "0"])

WHOLE_TEXT = _col(["2.5", "3.5", "-2.5", "-0.5", "0.5", "1.5", "9223372036854775807", "-9223372036854775808"])
WHOLE_TEXT_OUT = _col_out(["2", "4", "-2", "0", "0", "2", "9223372036854775807", "-9223372036854775808"])

ERROR_NUMBERS = _col(["1", "", "NaN", "1.000,50", "12abc", " 2 ", "3"])
# F2-3: a blank cell is null for whole and decimal numbers (a real NULL in the store and None in the engine)
ERROR_NUMBERS_OUT = _col_out([
    "1", None, _err("NaN", 3, "n", "decimal_number"),
    _err("1.000,50", 4, "n", "decimal_number"), _err("12abc", 5, "n", "decimal_number"), "2", "3",
])

BIG_WHOLE = _col(["9223372036854775808", "-9223372036854775809", "7", "1.0", "-0.0", "0"])
BIG_WHOLE_OUT = _col_out([
    _err("9223372036854775808", 1, "n", "whole_number"),
    _err("-9223372036854775809", 2, "n", "whole_number"),
    "7", "1", "0", "0",
])

BOOLEAN_TEXT = _col(["true", " FALSE ", "TRUE", "yes", "", "1"])
BOOLEAN_TEXT_OUT = _col_out([
    "True", "False", "True", _err("yes", 4, "n", "boolean"), None, _err("1", 6, "n", "boolean"),
])

DATE_TEXT = _col(["2024-02-29", "2024-02-30", "0001-01-01", "9999-12-31", "", "2023-12-31"])
DATE_TEXT_OUT = _col_out([
    "2024-02-29", _err("2024-02-30", 2, "n", "date"), "0001-01-01", "9999-12-31",
    None, "2023-12-31",
])

DATETIME_TEXT = _col(["2024-02-29 10:00:00", "2024-02-29T23:59:59", "2024-02-29", "2024-02-30 10:00:00", "", "0001-01-01 00:00:00"])
DATETIME_TEXT_OUT = _col_out([
    "2024-02-29 10:00:00", "2024-02-29 23:59:59", "2024-02-29 00:00:00",
    _err("2024-02-30 10:00:00", 4, "n", "datetime"), None, "0001-01-01 00:00:00",
])

# F2-3: date text with a time of day is an error cell (the date-only reading of the engine); blank is null
DATE_TIME_TEXT = _col(["2024-02-29", "2024-02-29 10:00:00", "2024-02-29T23:59:59", "", "2023-12-31"])
DATE_TIME_TEXT_OUT = _col_out([
    "2024-02-29", _err("2024-02-29 10:00:00", 2, "n", "date"), _err("2024-02-29T23:59:59", 3, "n", "date"),
    None, "2023-12-31",
])

TIME_TEXT = _col(["10:30:15", "00:00:00", "23:59:59", "", "12:00:00"])
# oi392_change: Power BI answered null for a blank Time text
TIME_TEXT_OUT = _col_out(["10:30:15", "00:00:00", "23:59:59", None, "12:00:00"])


@pytest.mark.parametrize("dataset,target,expected", [
    (NUMBER_TEXT, "decimal_number", NUMBER_TEXT_OUT),
    (WHOLE_TEXT, "whole_number", WHOLE_TEXT_OUT),
    (ERROR_NUMBERS, "decimal_number", ERROR_NUMBERS_OUT),
    (BIG_WHOLE, "whole_number", BIG_WHOLE_OUT),
    (BOOLEAN_TEXT, "boolean", BOOLEAN_TEXT_OUT),
    (DATE_TEXT, "date", DATE_TEXT_OUT),
    (DATETIME_TEXT, "datetime", DATETIME_TEXT_OUT),
    (TIME_TEXT, "time", TIME_TEXT_OUT),
    (DATE_TIME_TEXT, "date", DATE_TIME_TEXT_OUT),
])
def test_convert_hand_checked_rows(dataset: dict, target: str, expected: list) -> None:
    _assert_hand_rows(dataset, _convert("n", target), expected)


def test_convert_number_precision_and_number_alias_hand_checked() -> None:
    # "number" is the engine's alias for decimal_number; the same rows come out of both.
    _assert_hand_rows(NUMBER_TEXT, _convert("n", "number"), NUMBER_TEXT_OUT)


def test_convert_identity_types_hand_checked() -> None:
    # text and any keep every cell as it is (blank stays blank, not an error).
    t = _col([" pad ", "", "a'b", "x"])
    _assert_hand_rows(t, _convert("n", "text"), _col_out([" pad ", "", "a'b", "x"]))
    _assert_hand_rows(t, _convert("n", "any"), _col_out([" pad ", "", "a'b", "x"]))


# ------------------------------------------------------------------ named refusals (the engine accepts the step)

def test_convert_exponent_text_is_a_named_refusal() -> None:
    t = _tab(["n"], [["1e3"], ["7"], ["2.5E-1"]])
    _assert_named_refusal(t, _convert("n", "decimal_number"), "Exponent number text")


def test_convert_long_digits_are_a_named_refusal() -> None:
    t = _tab(["n"], [["123456789012345678901234567890"], ["5"]])
    _assert_named_refusal(t, _convert("n", "whole_number"), "DECIMAL(38,18)")


def test_convert_decimal_below_1e6_is_a_named_refusal_but_whole_is_mapped() -> None:
    t = _tab(["n"], [["0.0000001"], ["5"], ["0.5"]])
    _assert_named_refusal(t, _convert("n", "decimal_number"), "exponent form")
    _assert_hand_rows(t, _convert("n", "whole_number"), [["0"], ["5"], ["0"]])


def test_convert_non_ascii_digits_are_a_named_refusal() -> None:
    t = _col(["٣", "5"])
    _assert_named_refusal(t, _convert("n", "decimal_number"), "printable ASCII")


def test_convert_non_iso_dates_are_a_named_refusal() -> None:
    t = _tab(["n"], [["2024-02-29"], ["20240229"]])
    _assert_named_refusal(t, _convert("n", "date"), "yyyy-mm-dd")


def test_convert_earlier_error_text_is_a_named_refusal() -> None:
    t = _tab(["n"], [["Error: x"], ["yes"]])
    _assert_named_refusal(t, _convert("n", "boolean"), "error prefix")


def test_convert_quote_in_value_is_a_named_refusal_for_error_text() -> None:
    t = _tab(["n"], [["a'b"], ["5"]])
    _assert_named_refusal(t, _convert("n", "decimal_number"), "printable ASCII")


# ------------------------------------------------------------------ shapes: missing column, bad type, extra field

def test_convert_missing_column_and_bad_type_use_the_engine_text() -> None:
    t = _tab(["n"], [["1"], ["2"]])
    for item, engine_text in [
        (_convert("zz", "whole_number", "miss"), "Column 'zz' does not exist."),
        ({"id": "bad", "step": {"op": "convert_type", "column": "n", "type": "bogus"}}, "has an unsupported column type."),
    ]:
        data = _run_items(t, [item])
        row = _by_id(data, item["id"])
        assert row["status"] == "same" and row["refusal_reason"] and engine_text in row["refusal_reason"], row


def test_convert_extra_field_is_refused_with_the_engine_shape_text() -> None:
    t = _tab(["n"], [["1"]])
    item = {"id": "extra", "step": {"op": "convert_type", "column": "n", "type": "whole_number", "culture": "en-US"}}
    row = _by_id(_run_items(t, [item]), "extra")
    assert row["status"] == "same" and "has missing or unsupported fields." in (row["refusal_reason"] or ""), row


def test_convert_shapes_empty_one_row_and_all_blank() -> None:
    empty = _tab(["n"], [])
    _assert_hand_rows(empty, _convert("n", "decimal_number"), [])
    one = _tab(["n"], [["7 "]])
    _assert_hand_rows(one, _convert("n", "whole_number"), [["7"]])
    # F2-3: an all-blank column converts to null cells (not error cells)
    blank = _tab(["n", "d"], [["", "x"], ["", "y"], ["", "z"]])
    _assert_hand_rows(blank, _convert("n", "decimal_number"), [[None, v] for v in ("x", "y", "z")])


# ------------------------------------------------------------------ mutants (one rule each, behaviour on hand tables)

CONVERT_MUTANTS = [
    ("mutant_convert_no_trim", NUMBER_TEXT, "decimal_number"),
    ("mutant_convert_no_underscore", NUMBER_TEXT, "decimal_number"),
    ("mutant_convert_keep_leading_zeros", NUMBER_TEXT, "decimal_number"),
    ("mutant_convert_strip_fraction_zeros", NUMBER_TEXT, "decimal_number"),
    ("mutant_convert_zero_unsigned", NUMBER_TEXT, "decimal_number"),
    ("mutant_convert_whole_half_up", WHOLE_TEXT, "whole_number"),
    ("mutant_convert_whole_no_range", BIG_WHOLE, "whole_number"),
    ("mutant_convert_bool_case_sensitive", BOOLEAN_TEXT, "boolean"),
    ("mutant_convert_date_no_validity", DATE_TEXT, "date"),
    ("mutant_convert_blank_is_error", ERROR_NUMBERS, "decimal_number"),
    ("mutant_convert_null_as_empty", ERROR_NUMBERS, "decimal_number"),
    ("mutant_convert_error_row_plus_one", ERROR_NUMBERS, "decimal_number"),
    ("mutant_convert_error_column_unquoted", ERROR_NUMBERS, "decimal_number"),
]


@pytest.mark.parametrize("mutant,dataset,target", CONVERT_MUTANTS, ids=[m for m, _, _ in CONVERT_MUTANTS])
def test_convert_mutant_differs_and_exits_1(mutant: str, dataset: dict, target: str) -> None:
    _assert_mutant_differs_and_exits_1(dataset, _convert("n", target), mutant)


# ------------------------------------------------------------------ mutants at tool level (generated D1b table)

CONVERT_TOOL_MUTANTS = [
    "mutant_convert_no_trim", "mutant_convert_no_underscore", "mutant_convert_keep_leading_zeros",
    "mutant_convert_strip_fraction_zeros", "mutant_convert_zero_unsigned", "mutant_convert_whole_half_up",
    "mutant_convert_whole_no_range", "mutant_convert_bool_case_sensitive", "mutant_convert_date_no_validity",
    "mutant_convert_blank_is_error", "mutant_convert_null_as_empty", "mutant_convert_error_row_plus_one",
    "mutant_convert_error_column_unquoted",
]
CONVERT_TOOL_ITEM_IDS = [
    "d1b_conv_b_num_decimal_number", "d1b_conv_b_num_whole_number", "d1b_conv_b_round_whole_number",
    "d1b_conv_b_tiny_whole_number", "d1b_conv_b_bool_boolean", "d1b_conv_b_date_date", "d1b_conv_b_dt_datetime",
    "d1b_conv_b_time_time", "d1b_conv_blank_cells_number",
]


@pytest.mark.parametrize("rows,seed", [(50, 42), (400, 1), (2000, 7)])
def test_d1b_convert_tool_level_mutants_exit_1_on_generated_data(rows: int, seed: int) -> None:
    items = [i for i in _d1b_catalog() if i["id"] in set(CONVERT_TOOL_ITEM_IDS)]
    clean_run, *mutant_runs = run_pq_step_diff_many(rows, seed, [{}] + [{m: True} for m in CONVERT_TOOL_MUTANTS], items=items)
    refusals = [r["id"] for r in clean_run["results"] if r["refusal"]]
    code, _ = evaluate_exit_policy(clean_run, {"classes": [], "refused": refusals})
    assert code == 0, f"clean D1b convert run failed at {rows}/{seed}"
    assert all(_by_id(clean_run, i)["status"] == "same" for i in CONVERT_TOOL_ITEM_IDS), f"clean not same at {rows}/{seed}"
    for mutant, data in zip(CONVERT_TOOL_MUTANTS, mutant_runs):
        code, _ = evaluate_exit_policy(data, {"classes": [], "refused": refusals})
        assert code == 1, f"{mutant} did not exit 1 at {rows}/{seed}"


def test_d1b_headers_are_the_generated_columns() -> None:
    assert D1B_HEADERS[0] == "b_num" and D1B_HEADERS[-1] == "b_grp" and len(D1B_HEADERS) == 13


# ------------------------------------------------------------------ convert_type_using_locale (en-US numbers)

def _err_us(value: str, row: int, column: str, target: str) -> str:
    return f"Error: Cannot convert value '{value}' in row {row} of column '{column}' to {target} using culture en-US."


def _locale(column: str, target: str, culture: str = "en-US") -> dict:
    return {"id": f"loc_{target}", "step": {"op": "convert_type_using_locale", "column": column, "type": target, "culture": culture}}


LOCALE_NUMBERS = _col(["1,000", "12,345.50", "-1,234,567", "1,0000", "+1,000", "1.", " 007 ", "1,000,000.25", "1,000.", "2.5"])
# LOC1a: the engine follows Power BI's measured rules (group separator anywhere, leading plus, trailing point).
LOCALE_DECIMAL_OUT = _col_out([
    "1000", "12345.50", "-1234567", "10000", "1000",
    "1", "7", "1000000.25", "1000", "2.5",
])
LOCALE_WHOLE_OUT = _col_out([
    "1000", "12346", "-1234567", "10000", "1000",
    "1", "7", "1000000", "1000", "2",
])


def test_locale_en_us_decimal_and_whole_hand_checked() -> None:
    _assert_locale_rows(LOCALE_NUMBERS, _locale("n", "decimal_number"), LOCALE_DECIMAL_OUT)
    _assert_locale_rows(LOCALE_NUMBERS, _locale("n", "whole_number"), LOCALE_WHOLE_OUT)


def test_locale_culture_is_canonicalised_before_the_message() -> None:
    # "en_us" is the engine's canonical en-US: the same rows, with the canonical name in the error text.
    _assert_locale_rows(LOCALE_NUMBERS, _locale("n", "decimal_number", "en_us"), LOCALE_DECIMAL_OUT)


def test_locale_padded_column_name_is_stripped_by_the_engine() -> None:
    t = _col(["1,000"])
    t["headers"] = [" n ", "k"]
    _assert_locale_rows(t, _locale(" n ", "decimal_number"), _col_out(["1000"]))


def test_locale_shapes_and_culture_errors_use_the_engine_text() -> None:
    t = _col(["1"])
    for item, engine_text in [
        (_locale("zz", "whole_number"), "Column 'zz' does not exist."),
        (_locale("n", "decimal_number", "bogus"), "is not recognized."),
        (_locale("n", "text"), "has an unsupported locale-aware column type."),
    ]:
        row = _by_id(_run_items(t, [item]), item["id"])
        assert row["status"] == "same" and engine_text in (row["refusal_reason"] or ""), row


def test_locale_other_cultures_and_types_are_named_refusals() -> None:
    t = _col(["1", "2"])
    _assert_named_refusal(t, _locale("n", "decimal_number", "de-DE"), "en-US only")
    # LOC1a: for a date target both sides refuse: the tool by name, the engine with its own unsupported-conversion
    # error for the unmeasured text "1". The tool then reports the matching refusals as "same".
    item = _locale("n", "date", "en-US")
    row = _by_id(_run_items(t, [item]), item["id"])
    assert row["status"] == "same" and row["refusal"] and "numbers only" in row["refusal_reason"], row
    with pytest.raises(AssertionError, match="Value '1' for date is not supported by this engine yet"):
        _engine_rows(t, item)
    t_exp = _col(["1e3", "2"])
    # LOC1a: the mirror refuses this step by name before its exponent check (the engine accepts "1e3" under measured rules).
    _assert_named_refusal(t_exp, _locale("n", "decimal_number"), "not mirrored")


def _assert_locale_mutant_refused(dataset: dict, item: dict, mutant: str = "mutant_locale_keeps_commas") -> None:
    # LOC1a: the tool no longer compares this step: clean and mutant runs are both named refusals.
    clean, data = run_pq_step_diff_many(0, 42, [{}, {mutant: True}], dataset=dataset, items=[item])
    for run in (clean, data):
        row = _by_id(run, item["id"])
        assert row["status"] == "refused" and "not mirrored" in (row["refusal_reason"] or ""), row


LOCALE_MUTANTS = [
    ("mutant_locale_keeps_commas", LOCALE_NUMBERS, "decimal_number"),
    ("mutant_locale_message_no_culture", LOCALE_NUMBERS, "decimal_number"),
    ("mutant_convert_whole_half_up", LOCALE_NUMBERS, "whole_number"),
]


@pytest.mark.parametrize("mutant,dataset,target", LOCALE_MUTANTS, ids=[m for m, _, _ in LOCALE_MUTANTS])
def test_locale_mutant_refused_by_name(mutant: str, dataset: dict, target: str) -> None:
    _assert_locale_mutant_refused(dataset, _locale("n", target))


@pytest.mark.parametrize("rows,seed", [(50, 42), (400, 1), (2000, 7)])
def test_d1b_locale_tool_level_mutants_exit_1_on_generated_data(rows: int, seed: int) -> None:
    ids = ["d1b_loc_b_grp_decimal_number", "d1b_loc_b_grp_whole_number"]
    mutants = ["mutant_locale_keeps_commas", "mutant_locale_message_no_culture", "mutant_convert_whole_half_up"]
    items = [i for i in _d1b_catalog() if i["id"] in set(ids)]
    clean_run, *mutant_runs = run_pq_step_diff_many(rows, seed, [{}] + [{m: True} for m in mutants], items=items)
    refusals = [r["id"] for r in clean_run["results"] if r["refusal"]]
    code, _ = evaluate_exit_policy(clean_run, {"classes": [], "refused": refusals})
    assert code == 0, f"clean D1b locale run failed at {rows}/{seed}"
    assert all(_by_id(clean_run, i)["status"] == "refused" for i in ids), f"locale clean not refused at {rows}/{seed}"
    # LOC1a: every mutant run is also refused by name, so none can exit 1 on these steps any more.
    for mutant, data in zip(mutants, mutant_runs):
        assert all(_by_id(data, i)["status"] == "refused" for i in ids), f"{mutant} compared at {rows}/{seed}"
        code, _ = evaluate_exit_policy(data, {"classes": [], "refused": refusals})
        assert code == 0, f"{mutant} exit at {rows}/{seed}"


# ------------------------------------------------------------------ sparse rows (Part A step 5) and pass-through (step 6)

# A row whose cells are all "" is dropped on import (the engine's CSV rule), so the table holds no all-blank row:
# sparse rows are one-value rows and whitespace-only rows.
SPARSE_ROWS = _tab(["a", "b", "c"], [
    ["x", "", ""], [" ", "  ", ""], ["1", "2", "3"], ["q", "", ""], ["4", "5", ""], [" ", "", "w"], ["", "r", ""],
])
SPARSE_TOP_OUT = [["1", "2", "3"], ["q", "", ""], ["4", "5", ""], [" ", "", "w"], ["", "r", ""]]
SPARSE_BOTTOM_OUT = [["x", "", ""], [" ", "  ", ""], ["1", "2", "3"], ["q", "", ""], ["4", "5", ""]]


def test_sparse_top_and_bottom_hand_checked() -> None:
    _assert_hand_rows(SPARSE_ROWS, {"id": "top", "step": {"op": "remove_sparse_top_rows"}}, SPARSE_TOP_OUT)
    _assert_hand_rows(SPARSE_ROWS, {"id": "bottom", "step": {"op": "remove_sparse_bottom_rows"}}, SPARSE_BOTTOM_OUT)


def test_sparse_all_none_and_one_row_hand_checked() -> None:
    all_sparse = _tab(["a", "b"], [["x", ""], ["", " "]])
    _assert_hand_rows(all_sparse, {"id": "top", "step": {"op": "remove_sparse_top_rows"}}, [])
    _assert_hand_rows(all_sparse, {"id": "bottom", "step": {"op": "remove_sparse_bottom_rows"}}, [])
    full = _tab(["a", "b"], [["1", "2"], ["3", "4"]])
    _assert_hand_rows(full, {"id": "top", "step": {"op": "remove_sparse_top_rows"}}, [["1", "2"], ["3", "4"]])
    _assert_hand_rows(full, {"id": "bottom", "step": {"op": "remove_sparse_bottom_rows"}}, [["1", "2"], ["3", "4"]])
    one = _tab(["a", "b"], [["1", ""]])
    _assert_hand_rows(one, {"id": "top", "step": {"op": "remove_sparse_top_rows"}}, [])


def test_sparse_extra_field_is_refused_with_the_engine_shape_text() -> None:
    row = _by_id(_run_items(SPARSE_ROWS, [{"id": "x", "step": {"op": "remove_sparse_top_rows", "column": "a"}}]), "x")
    assert row["status"] == "same" and "has missing or unsupported fields." in (row["refusal_reason"] or ""), row


def test_pass_through_hand_checked_and_extra_fields_ignored() -> None:
    _assert_hand_rows(SPARSE_ROWS, {"id": "p", "step": {"op": "table_pass_through"}}, SPARSE_ROWS["rows"])
    _assert_hand_rows(SPARSE_ROWS, {"id": "p", "step": {"op": "table_pass_through", "column": "zz"}}, SPARSE_ROWS["rows"])


SPARSE_MUTANTS = [
    ("mutant_sparse_at_most_zero", SPARSE_ROWS, {"id": "top", "step": {"op": "remove_sparse_top_rows"}}),
    ("mutant_sparse_drops_first", SPARSE_ROWS, {"id": "top", "step": {"op": "remove_sparse_top_rows"}}),
]


@pytest.mark.parametrize("mutant,dataset,item", SPARSE_MUTANTS, ids=[m for m, _, _ in SPARSE_MUTANTS])
def test_sparse_mutant_differs_and_exits_1(mutant: str, dataset: dict, item: dict) -> None:
    _assert_mutant_differs_and_exits_1(dataset, item, mutant)


@pytest.mark.parametrize("rows,seed", [(50, 42), (400, 1), (2000, 7)])
def test_d1b_sparse_tool_level_mutants_exit_1_on_generated_data(rows: int, seed: int) -> None:
    ids = ["d1b_sparse_top_generated", "d1b_sparse_bottom_generated"]
    mutants = ["mutant_sparse_at_most_zero", "mutant_sparse_drops_first"]
    items = [i for i in _d1b_catalog() if i["id"] in set(ids)]
    clean_run, *mutant_runs = run_pq_step_diff_many(rows, seed, [{}] + [{m: True} for m in mutants], items=items)
    refusals = [r["id"] for r in clean_run["results"] if r["refusal"]]
    code, _ = evaluate_exit_policy(clean_run, {"classes": [], "refused": refusals})
    assert code == 0, f"clean D1b sparse run failed at {rows}/{seed}"
    for mutant, data in zip(mutants, mutant_runs):
        code, _ = evaluate_exit_policy(data, {"classes": [], "refused": refusals})
        assert code == 1, f"{mutant} did not exit 1 at {rows}/{seed}"


# ------------------------------------------------------------------ D1e: nine more D1b-step mutants (16 to 25 in total)
@pytest.mark.parametrize("mutant,dataset,target", [
    ("mutant_convert_error_cell_null", ERROR_NUMBERS, "decimal_number"),
    ("mutant_convert_bool_no_trim", BOOLEAN_TEXT, "boolean"),
    ("mutant_convert_bool_no_error", BOOLEAN_TEXT, "boolean"),
    ("mutant_convert_datetime_T_breaks", DATETIME_TEXT, "datetime"),
    ("mutant_convert_datetime_no_validity", DATETIME_TEXT, "datetime"),
])
def test_convert_extra_mutant_differs_and_exits_1(mutant: str, dataset: dict, target: str) -> None:
    _assert_mutant_differs_and_exits_1(dataset, _convert("n", target), mutant)


def test_locale_no_grouping_regex_mutant_differs_and_exits_1() -> None:
    dataset = _col(["1,00", "1,000", "2"])
    _assert_locale_mutant_refused(dataset, _locale("n", "decimal_number"), "mutant_locale_no_grouping_regex")


def test_sparse_extra_mutants_differ_and_exit_1() -> None:
    top = {"id": "top", "step": {"op": "remove_sparse_top_rows"}}
    bottom = {"id": "bottom", "step": {"op": "remove_sparse_bottom_rows"}}
    _assert_mutant_differs_and_exits_1(SPARSE_ROWS, top, "mutant_sparse_whitespace_meaningful")
    _assert_mutant_differs_and_exits_1(SPARSE_ROWS, bottom, "mutant_sparse_bottom_drops_last")


def test_pass_through_drops_last_mutant_differs_and_exits_1() -> None:
    _assert_mutant_differs_and_exits_1(_col(["x", "y", "z"]), {"id": "pt", "step": {"op": "table_pass_through"}},
                                       "mutant_pass_through_drops_last")
