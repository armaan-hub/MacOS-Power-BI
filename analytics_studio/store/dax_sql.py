"""DAX to DuckDB SQL for the store (Stage C1b1).

Turns a measure expression that the whitelist (dax_whitelist.classify_measure) allows into one SELECT on the
store table and converts the SQL result into the SAME Python value the engine returns. The default answer is
REFUSE: a wrong value here is a silent wrong answer, so every rule is proved against the real engine by the rules
tool (tools/store_engine_diff.py, run_comparison with use_plan=True).

The first part of this module holds the code moved without a logic change from the rules tool (Refusal, the
result layer, the fold expression, the legacy WHERE clauses, the mapped SQL builder and the store metadata).
The second part is the planner (plan_measure).

A plan is a snapshot: it keeps the decimal scale and digit counts read from the store when it was built (and
re-reads them on every execute). After a reload or `append_rows` that changes those, `execute` returns a
Refusal ("plan is stale; rebuild it"): REBUILD the plan after any reload or append. Guards (non-ASCII text,
unreadable dates, dates before 1900, stale decimal metadata) run as cheap queries on every execute and are never
cached. A plan does not see a column that changes TYPE (a whole column that gains decimals) without a rebuild; the
route builds a new plan on every call and its cache key holds the table version, so no plan outlives a data change.
"""

from __future__ import annotations

import datetime as _dt
import functools
import math
import string
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Callable, Mapping

from analytics_studio import dax_dates, dax_typed, number_rule
from analytics_studio.measures import MeasureError, parse_expression
from analytics_studio.store import dax_arith
from analytics_studio.store.base import StoreError
from analytics_studio.store.pq_plan import _text_literal
from analytics_studio.store.dax_whitelist import (
    ITERATOR_FUNCTIONS,
    MAX_PREDICATES,
    REASON_CAP_PREDICATES,
    REASON_SLICER_SAME_COLUMN,
    _canonical_type,
    REASON_IN_FOLD_EQ_MIX,
    REASON_ITERATOR_RISKY_ZERO_NAN,
    REASON_CLEAR_GROUPED,
    _collect_references,
    _in_item_folds_differently,
    classify_filter_context,
    REASON_DISTINCTCOUNT_NUMERIC,
    WhitelistDecision,
    classify_measure,
    clear_context,
    has_clear_call,
    in_mix_reason,
    row_expr_kind,
    split_clear_arguments,
)
from analytics_studio.store.text_rules import TRIM_CHARS_SQL, first_spelling_expr_sql, first_spelling_sql, fold_sql, trim_sql


# The one Parquet refusal that the Parquet difference class parquet_counta_refusal accepts
PARQUET_COUNTA_REFUSAL_REASON = "COUNTA on Parquet typed columns differs from CSV store"


class Refusal:
    """Explicit refusal object representing an intentionally unsupported shape."""

    def __init__(self, reason: str, expected_error: str | None = None):
        self.reason = reason
        self.expected_error = expected_error

    def __repr__(self) -> str:
        return f"Refusal({self.reason!r}, expected_error={self.expected_error!r})"

    def __str__(self) -> str:
        return f"REFUSED: {self.reason}"


def refusal_matches_engine_error(refusal: Refusal, engine_err: str) -> bool:
    """A refusal that stands for an engine error must name that error: no expected text, or text not in the error, fails."""
    return bool(refusal.expected_error) and refusal.expected_error in engine_err


# ==============================================================================
# SECTION: RESULT LAYER (Aggregates from SQL, Arithmetic via Decimal layer)
# ==============================================================================

class StoreResultLayer:
    """Prototypes the app's execution layer: aggregate leaves from SQL, exact Decimal arithmetic."""

    @staticmethod
    def divide(sum_val: Any, cnt_val: Any, overrides: dict[str, Any] | None = None) -> Decimal | None:
        if sum_val is None or cnt_val is None or cnt_val == 0:
            return None
        overrides = overrides or {}
        res = Decimal(str(sum_val)) / Decimal(str(cnt_val))
        if overrides.get("trunc_div_4"):
            return res.quantize(Decimal("0.0001"))
        return res

    @staticmethod
    def divide_ratio(sum_val: Any, cnt_val: Any, overrides: dict[str, Any] | None = None) -> Decimal | None:
        if sum_val is None or cnt_val is None or cnt_val == 0:
            return None
        overrides = overrides or {}
        # In DAX, binary `/` between measures evaluates in IEEE 754 float
        f_val = float(sum_val) / float(cnt_val)
        # Exact binary value of the float: the engine prints the full binary tail, not the shortest repr
        res = Decimal(f_val)
        if overrides.get("trunc_div_4"):
            return res.quantize(Decimal("0.0001"))
        return res

    @staticmethod
    def add(a: Any, b: Any) -> Decimal | None:
        if a is None and b is None:
            return None
        dec_a = Decimal(0) if a is None else Decimal(str(a))
        dec_b = Decimal(0) if b is None else Decimal(str(b))
        return dec_a + dec_b

    @staticmethod
    def subtract(a: Any, b: Any) -> Decimal | None:
        if a is None and b is None:
            return None
        dec_a = Decimal(0) if a is None else Decimal(str(a))
        dec_b = Decimal(0) if b is None else Decimal(str(b))
        return dec_a - dec_b


# ==============================================================================
# SECTION: SQL GENERATOR & REFUSAL LOGIC
# ==============================================================================

def make_fold_expr(c: str, agg: str | None, overrides: dict[str, Any]) -> str:
    """SQL fold for text comparison: rtrim U+0000..U+0020 then ASCII-only lowercase."""
    if overrides.get("drop_distinct_fold") and agg in ("DISTINCTCOUNT", "DISTINCTCOUNTNOBLANK"):
        return c
    if overrides.get("trim_set_space_only"):
        trim_arg = "' \\t\\r\\n'"
    else:
        trim_arg = TRIM_CHARS_SQL
    if overrides.get("drop_rtrim"):
        return f"translate(COALESCE({c}, ''), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')"
    if trim_arg == TRIM_CHARS_SQL:
        return fold_sql(c)
    return f"translate(rtrim(COALESCE({c}, ''), {trim_arg}), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')"


def build_where_clause(
    f_type: str | None,
    mode: str,
    is_parquet: bool,
    store_meta: dict[str, Any] | None,
    overrides: dict[str, Any] | None,
    agg: str | None = None,
) -> str:
    """Build the WHERE clause of one filter shape; the single source used by the mapped SQL and the class predicates."""
    overrides = overrides or {}
    fold_t = make_fold_expr("t", agg, overrides)

    # Filtered decimal column scale (C1): the scale of column d itself, never the aggregated column
    filter_d_scale = 4 if overrides.get("hardcode_scale_4") else (store_meta or {}).get("decimal_scales", {}).get("d", 4)

    where_clause = ""
    if f_type:
        cast_w = "w" if is_parquet else "TRY_CAST(NULLIF({number_cell_sql('w')}, '') AS HUGEINT)"
        cast_d_filter = (
            f"CAST(d AS DECIMAL(38, {filter_d_scale}))"
            if is_parquet
            else f"TRY_CAST(NULLIF({number_cell_sql('d')}, '') AS DECIMAL(38, {filter_d_scale}))"
        )
        cast_dt = "TRY_CAST(dt AS DATE)" if is_parquet else "TRY_CAST(NULLIF(dt, '') AS DATE)"

        if overrides.get("drop_w_zero_coalesce"):
            w_zero_cond = f"{cast_w} = 0"
        else:
            w_zero_cond = f"COALESCE({cast_w}, 0) = 0"

        if overrides.get("drop_w_lt_coalesce"):
            w_lt_cond = f"{cast_w} < 100"
        else:
            w_lt_cond = f"COALESCE({cast_w}, 0) < 100"

        if overrides.get("drop_w_lte_coalesce"):
            w_lte_cond = f"{cast_w} <= 100"
        else:
            w_lte_cond = f"COALESCE({cast_w}, 0) <= 100"

        if overrides.get("drop_w_neq_coalesce"):
            w_neq_cond = f"{cast_w} <> 100"
        else:
            w_neq_cond = f"COALESCE({cast_w}, 0) <> 100"

        if overrides.get("drop_d_gte_coalesce"):
            d_gte_cond = f"{cast_d_filter} >= 0"
        else:
            d_gte_cond = f"COALESCE({cast_d_filter}, 0) >= 0"

        if f_type == "cat_eq":
            where_clause = "WHERE cat = 'A'"
        elif f_type == "cat_eq_other":
            where_clause = "WHERE cat = 'B'"
        elif f_type == "text_eq_lower":
            where_clause = "WHERE t = 'east'" if mode == "naive" else f"WHERE {fold_t} = 'east'"
        elif f_type == "text_eq_upper":
            where_clause = "WHERE t = 'EAST'" if mode == "naive" else f"WHERE {fold_t} = 'east'"
        elif f_type == "text_eq_space":
            if overrides.get("hardcode_text_space_false"):
                where_clause = "WHERE 1 = 0"
            else:
                where_clause = "WHERE t = 'west '" if mode == "naive" else f"WHERE {fold_t} = 'west '"
        elif f_type == "text_eq_tab":
            where_clause = "WHERE t = 'west\t'" if mode == "naive" else f"WHERE {fold_t} = 'west\t'"
        elif f_type == "text_eq_untrimmed":
            where_clause = "WHERE t = 'west'" if mode == "naive" else f"WHERE {fold_t} = 'west'"
        elif f_type == "text_uni_upper":
            where_clause = "WHERE t = 'Ünï'" if mode == "naive" else f"WHERE {fold_t} = 'Ünï'"
        elif f_type == "text_uni_lower":
            where_clause = "WHERE t = 'ünï'" if mode == "naive" else f"WHERE {fold_t} = 'ünï'"
        elif f_type == "text_sharp_s":
            where_clause = "WHERE t = 'ß'" if mode == "naive" else f"WHERE {fold_t} = 'ß'"
        elif f_type == "text_ss":
            where_clause = "WHERE t = 'SS'" if mode == "naive" else f"WHERE {fold_t} = 'ss'"
        elif f_type == "w_zero":
            where_clause = "WHERE TRY_CAST(w AS DOUBLE) = 0" if mode == "naive" else f"WHERE {w_zero_cond}"
        elif f_type == "w_lt":
            where_clause = "WHERE TRY_CAST(w AS DOUBLE) < 100" if mode == "naive" else f"WHERE {w_lt_cond}"
        elif f_type == "w_lte":
            where_clause = "WHERE TRY_CAST(w AS DOUBLE) <= 100" if mode == "naive" else f"WHERE {w_lte_cond}"
        elif f_type == "w_gt":
            where_clause = "WHERE TRY_CAST(w AS DOUBLE) > 100" if mode == "naive" else f"WHERE {cast_w} > 100"
        elif f_type == "w_gte":
            if overrides.get("m15_num_gte_to_gt"):
                where_clause = "WHERE TRY_CAST(w AS DOUBLE) >= 100" if mode == "naive" else f"WHERE {cast_w} > 100"
            else:
                where_clause = "WHERE TRY_CAST(w AS DOUBLE) >= 100" if mode == "naive" else f"WHERE {cast_w} >= 100"
        elif f_type == "w_neq":
            where_clause = "WHERE TRY_CAST(w AS DOUBLE) <> 100" if mode == "naive" else f"WHERE {w_neq_cond}"
        elif f_type == "w_not":
            where_clause = "WHERE NOT(TRY_CAST(w AS DOUBLE) = 100)" if mode == "naive" else f"WHERE {w_neq_cond}"
        elif f_type == "w_or":
            where_clause = "WHERE TRY_CAST(w AS DOUBLE) = 100 OR TRY_CAST(w AS DOUBLE) = 200" if mode == "naive" else f"WHERE COALESCE({cast_w}, 0) = 100 OR COALESCE({cast_w}, 0) = 200"
        elif f_type == "w_in":
            where_clause = "WHERE TRY_CAST(w AS DOUBLE) IN (100, 200)" if mode == "naive" else f"WHERE COALESCE({cast_w}, 0) IN (100, 200)"
        elif f_type == "d_gte":
            where_clause = "WHERE TRY_CAST(d AS DOUBLE) >= 0" if mode == "naive" else f"WHERE {d_gte_cond}"
        elif f_type == "d_lt":
            where_clause = "WHERE TRY_CAST(d AS DOUBLE) < 0" if mode == "naive" else f"WHERE {cast_d_filter} < 0"
        elif f_type == "d_neq":
            where_clause = "WHERE TRY_CAST(d AS DOUBLE) <> 0" if mode == "naive" else f"WHERE COALESCE({cast_d_filter}, 0) <> 0"
        elif f_type == "dt_range":
            if overrides.get("m15_date_gte_to_gt"):
                where_clause = "WHERE dt >= '2026-06-01'" if mode == "naive" else f"WHERE {cast_dt} > DATE '2026-06-01'"
            else:
                where_clause = "WHERE dt >= '2026-06-01'" if mode == "naive" else f"WHERE {cast_dt} >= DATE '2026-06-01'"
        elif f_type == "dt_gt":
            where_clause = "WHERE dt > '2026-06-01'" if mode == "naive" else f"WHERE {cast_dt} > DATE '2026-06-01'"
        elif f_type == "dt_lte":
            # Item A1: dt <= D includes blank dates (epoch DATE '1899-12-30')
            where_clause = "WHERE dt <= '2026-06-01'" if mode == "naive" else f"WHERE COALESCE({cast_dt}, DATE '1899-12-30') <= DATE '2026-06-01'"
        elif f_type == "dt_lt":
            # Item A1: dt < D includes blank dates (epoch DATE '1899-12-30')
            where_clause = "WHERE dt < '2026-06-01'" if mode == "naive" else f"WHERE COALESCE({cast_dt}, DATE '1899-12-30') < DATE '2026-06-01'"
        elif f_type == "dt_neq":
            # Item A1: dt <> D includes blank dates (epoch DATE '1899-12-30')
            where_clause = "WHERE dt <> '2026-06-01'" if mode == "naive" else f"WHERE COALESCE({cast_dt}, DATE '1899-12-30') <> DATE '2026-06-01'"
        elif f_type == "dt_in":
            where_clause = "WHERE dt IN ('2026-06-01', '2026-07-01')"
        elif f_type == "cat_in":
            where_clause = "WHERE cat IN ('A', 'B')"
        elif f_type == "empty_set":
            where_clause = "WHERE id = '-999'"
        elif f_type == "two_filters_w":
            where_clause = f"WHERE {cast_w} > 5 AND {cast_w} < 15"
        elif f_type == "filter_two_cols":
            where_clause = f"WHERE {cast_w} > 5 AND cat = 'A'"
        elif f_type == "all_blank_filter":
            where_clause = f"WHERE {cast_w} = 999999"

    return where_clause


# UX31 (OI-755): digits with well-formed thousands commas ("1,234.50", never "1,23"), as number_rule.py reads them
_GROUPED_NUMBER = r"\s*[+-]?[0-9]{1,3}(,[0-9]{3})+(\.[0-9]*)?([eE][+-]?[0-9]+)?\s*"


def grouped_cell_sql(col: str) -> str:
    return f"(strpos({col}, ',') > 0 AND regexp_full_match({col}, '{_GROUPED_NUMBER}'))"


def number_cell_sql(col: str) -> str:
    """The text of a number cell ready to cast: its thousands commas out. Every cast of a stored number cell uses it."""
    return f"CASE WHEN {grouped_cell_sql(col)} THEN replace({col}, ',', '') ELSE {col} END"


def _pq_dec(c: str, scale: int, overrides: dict[str, Any]) -> str:
    """Parquet DOUBLE to exact DECIMAL via its shortest text form (the cast the store uses)."""
    if overrides.get("pq_decimal_direct_cast"):
        return f"CAST({c} AS DECIMAL(38, {scale}))"
    return f"CAST(CAST({c} AS VARCHAR) AS DECIMAL(38, {scale}))"


def average_cast_sql(col: str, c_type: str | None, scale: int, is_parquet: bool, overrides: dict[str, Any]) -> str:
    """The exact cast an AVERAGE sums and counts (the legacy EXACT_AVERAGE leaf)."""
    if overrides.get("csv_avg_scale_3") and not is_parquet:
        cast_c = f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS DECIMAL(38, 3))"
    elif c_type == "whole_number":
        cast_c = col if is_parquet else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS HUGEINT)"
    else:
        cast_c = (
            _pq_dec(col, 0 if overrides.get("pq_avg_scale0") else (3 if overrides.get("pq_avg_scale3") else scale), overrides)
            if is_parquet
            else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS DECIMAL(38, {scale}))"
        )
    return cast_c


# every character Python's str.strip() removes, as SQL text (the in-memory visuals' rule for a blank cell)
_PY_SPACE_CHARS_SQL = " || ".join(f"chr({i})" for i in range(0x3001) if chr(i).isspace())


_VISUAL_BLANK_CHARS_SQL = " || ".join(
    f"chr({i})" for i in range(0x3001) if chr(i).isspace() and i not in (0xA0, 0x3000))


def aggregate_sql(
    agg: str,
    col: str | None,
    c_type: str | None,
    where_clause: str,
    scale: int,
    *,
    t_q: str,
    is_parquet: bool = False,
    overrides: dict[str, Any] | None = None,
) -> str | Refusal | None:
    """SQL of one aggregate leaf over a quoted table t_q with a ready WHERE clause.

    Shared by the legacy mapped builder (generate_mapped_sql) and the planner (plan_measure). `scale` is the
    decimal scale of the aggregated column. AVERAGE returns the legacy token "EXACT_AVERAGE:<cast>:<where>".
    """
    overrides = overrides or {}
    if overrides.get("drop_empty_guard"):
        empty_guard = ""
        empty_end = ""
    else:
        empty_guard = "CASE WHEN COUNT(*) = 0 THEN NULL ELSE "
        empty_end = " END"

    def pq_dec(c: str, scale: int) -> str:
        """Parquet DOUBLE to exact DECIMAL via its shortest text form (the cast the store uses)."""
        return _pq_dec(c, scale, overrides)

    if agg == "COUNTROWS":
        return f"SELECT {empty_guard}COUNT(*){empty_end} FROM {t_q} {where_clause}"

    if agg == "SUM":
        if c_type == "whole_number":
            if overrides.get("m4_whole_double"):
                cast_col = f"TRY_CAST({col} AS DOUBLE)" if is_parquet else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS DOUBLE)"
            else:
                cast_col = col if is_parquet else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS HUGEINT)"
                if is_parquet and overrides.get("pq_sum_plus_one"):
                    cast_col = f"({col} + 1)"
            return f"SELECT {empty_guard}SUM({cast_col}){empty_end} FROM {t_q} {where_clause}"
        if c_type == "decimal_number":
            if overrides.get("m8_decimal_double") or (not is_parquet and overrides.get("m8_prime_decimal_double")):
                cast_col = f"TRY_CAST({col} AS DOUBLE)" if is_parquet else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS DOUBLE)"
            else:
                cast_col = (
                    pq_dec(col, scale)
                    if is_parquet
                    else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS DECIMAL(38, {scale}))"
                )
            return f"SELECT {empty_guard}SUM({cast_col}){empty_end} FROM {t_q} {where_clause}"
        cast_col = col if is_parquet else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS DOUBLE)"
        return f"SELECT {empty_guard}SUM({cast_col}){empty_end} FROM {t_q} {where_clause}"


    if agg == "AVERAGE":
        # Work item A2: Return special token so run_comparison executes exact sum and count
        cast_c = average_cast_sql(col, c_type, scale, is_parquet, overrides)
        return f"EXACT_AVERAGE:{cast_c}:{where_clause}"

    if agg == "MIN":
        if c_type == "date":
            cast_col = f"TRY_CAST({col} AS DATE)" if is_parquet else f"TRY_CAST(NULLIF({col}, '') AS DATE)"
            if overrides.get("m6_date_epoch_off"):
                epoch = "DATE '1899-12-31'"
                return f"SELECT {empty_guard}date_diff('day', {epoch}, MIN({cast_col})){empty_end} FROM {t_q} {where_clause}"
            return f"SELECT {empty_guard}MIN({cast_col}){empty_end} FROM {t_q} {where_clause}"
        if c_type == "whole_number":
            cast_col = col if is_parquet else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS HUGEINT)"
            return f"SELECT {empty_guard}MIN({cast_col}){empty_end} FROM {t_q} {where_clause}"
        if c_type == "decimal_number":
            cast_col = (
                pq_dec(col, scale)
                if is_parquet
                else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS DECIMAL(38, {scale}))"
            )
            return f"SELECT {empty_guard}MIN({cast_col}){empty_end} FROM {t_q} {where_clause}"
        cast_col = col if is_parquet else f"NULLIF({col}, '')"
        return f"SELECT {empty_guard}MIN({cast_col}){empty_end} FROM {t_q} {where_clause}"

    if agg == "MAX":
        if c_type == "date":
            cast_col = f"TRY_CAST({col} AS DATE)" if is_parquet else f"TRY_CAST(NULLIF({col}, '') AS DATE)"
            if overrides.get("m6_date_epoch_off"):
                epoch = "DATE '1899-12-31'"
                return f"SELECT {empty_guard}date_diff('day', {epoch}, MAX({cast_col})){empty_end} FROM {t_q} {where_clause}"
            return f"SELECT {empty_guard}MAX({cast_col}){empty_end} FROM {t_q} {where_clause}"
        if c_type == "whole_number":
            cast_col = col if is_parquet else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS HUGEINT)"
            return f"SELECT {empty_guard}MAX({cast_col}){empty_end} FROM {t_q} {where_clause}"
        if c_type == "decimal_number":
            cast_col = (
                pq_dec(col, scale)
                if is_parquet
                else f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS DECIMAL(38, {scale}))"
            )
            return f"SELECT {empty_guard}MAX({cast_col}){empty_end} FROM {t_q} {where_clause}"
        cast_col = col if is_parquet else f"NULLIF({col}, '')"
        return f"SELECT {empty_guard}MAX({cast_col}){empty_end} FROM {t_q} {where_clause}"

    if agg == "COUNT":
        if c_type in ("whole_number", "decimal_number", "date"):
            cnt_col = f"COUNT({col})" if is_parquet else f"COUNT(NULLIF({col}, ''))"
            return f"SELECT {empty_guard}NULLIF({cnt_col}, 0){empty_end} FROM {t_q} {where_clause}"
        if c_type == "boolean":
            return Refusal(
                "COUNT not supported on boolean column",
                expected_error=f"Column '{col}' contains a non-numeric value",
            )
        # Text column: refused on mapped mode above
        cnt_col = f"COUNT(NULLIF({col}, ''))"
        return f"SELECT {empty_guard}NULLIF({cnt_col}, 0){empty_end} FROM {t_q} {where_clause}"

    if overrides.get("visual_nonblank") and agg in ("COUNTA", "DISTINCTCOUNT"):
        # a visual's Count / Distinct count skips blank cells and cells of only white space, as the in-memory visuals do;
        # a no-break or ideographic space is a value (OI-190)
        if agg == "DISTINCTCOUNT" and c_type in ("whole_number", "decimal_number"):
            cast_type = "HUGEINT" if c_type == "whole_number" else f"DECIMAL(38, {scale})"
            inner = f"COUNT(DISTINCT TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS {cast_type}))"
        else:
            raw = f"CAST({col} AS VARCHAR)"
            # text is folded; a date or True/False value counts as its own text (a number cast would make it NULL)
            value = make_fold_expr(col, agg, overrides) if agg == "DISTINCTCOUNT" and c_type == "text" else raw
            filled = f"CASE WHEN trim({raw}, {_VISUAL_BLANK_CHARS_SQL}) <> '' THEN {value} END"
            inner = f"COUNT({'DISTINCT ' if agg == 'DISTINCTCOUNT' else ''}{filled})"
        return f"SELECT {empty_guard}NULLIF({inner}, 0){empty_end} FROM {t_q} {where_clause}"

    if agg == "COUNTA":
        # empty text is a value; an empty number, date or True/False cell is the blank (OI-390)
        # m5_counta_all_rows is the rules tool's mutant
        if is_parquet or c_type == "text" or overrides.get("m5_counta_all_rows"):
            cnt_col = f"COUNT({col})"
        else:
            cnt_col = f"COUNT(NULLIF({col}, ''))"
        return f"SELECT {empty_guard}NULLIF({cnt_col}, 0){empty_end} FROM {t_q} {where_clause}"

    if agg == "COUNTBLANK":
        if c_type in ("text",):
            cnt_nonblank = f"COUNT(NULLIF({trim_sql(col)}, ''))"
        else:
            cnt_nonblank = f"COUNT({col})" if is_parquet else f"COUNT(NULLIF({col}, ''))"
        return f"SELECT {empty_guard}NULLIF(COUNT(*) - {cnt_nonblank}, 0){empty_end} FROM {t_q} {where_clause}"

    if agg == "DISTINCTCOUNT":
        if c_type == "text":
            fold_c = make_fold_expr(col, agg, overrides)
            blank_add = f"MAX(CASE WHEN {trim_sql(col)} = '' THEN 1 ELSE 0 END)"
            return (
                f"SELECT {empty_guard}COUNT(DISTINCT NULLIF({fold_c}, '')) + {blank_add}{empty_end} "
                f"FROM {t_q} {where_clause}"
            )
        if is_parquet:
            if overrides.get("pq_distinct_no_blank_add"):
                return f"SELECT {empty_guard}COUNT(DISTINCT {col}){empty_end} FROM {t_q} {where_clause}"
            blank_add = f"MAX(CASE WHEN {col} IS NULL THEN 1 ELSE 0 END)"
            return f"SELECT {empty_guard}COUNT(DISTINCT {col}) + {blank_add}{empty_end} FROM {t_q} {where_clause}"
        else:
            cast_type = "HUGEINT" if c_type == "whole_number" else f"DECIMAL(38, {scale})" if c_type == "decimal_number" else "DATE" if c_type == "date" else "BOOLEAN"
            cast_c = f"TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS {cast_type})"
            if overrides.get("m14_distinct_no_blank_add"):
                return f"SELECT {empty_guard}COUNT(DISTINCT {cast_c}){empty_end} FROM {t_q} {where_clause}"
            blank_add = f"MAX(CASE WHEN COALESCE({col}, '') = '' THEN 1 ELSE 0 END)"
            return f"SELECT {empty_guard}COUNT(DISTINCT {cast_c}) + {blank_add}{empty_end} FROM {t_q} {where_clause}"

    return None


def generate_mapped_sql(
    formula: dict[str, Any],
    table_name: str,
    column_types: dict[str, str],
    is_parquet: bool = False,
    store_meta: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
) -> str | Refusal | None:
    """Legacy mapped SQL, token or explicit Refusal of one catalog formula (the mapped part of generate_sql)."""
    overrides = overrides or {}
    mode = "mapped"
    t_q = f'"{table_name}"'
    agg = formula["agg"]
    col = formula.get("col")
    f_type = formula.get("filter_type")
    group_col = formula.get("group_col")
    c_type = column_types.get(col, "text") if col else None

    # Numeric IN / && filters over blank cells are translated: the in-memory engine answers them since UX18.B3 (OI-316)
    if f_type == "dt_in":
        return Refusal(
            "Engine bug: date IN filter with blank cells raises type error",
            expected_error="Cannot convert value '46174' of type Text to type Date.",
        )

    # Refusal D2: COUNT of a text column
    if agg == "COUNT" and c_type == "text":
        return Refusal("COUNT not supported on text column", expected_error="type error")

    # Refusal D1: DISTINCTCOUNTNOBLANK on store
    if agg == "DISTINCTCOUNTNOBLANK":
        if overrides.get("noblank_equals_distinctcount"):
            pass
        else:
            return Refusal("DISTINCTCOUNTNOBLANK not supported on store")
    if col == "w_blank" and agg in ("SUM", "AVERAGE"):
        return Refusal(
            f"{agg} not supported on text column",
            expected_error=f"The function {agg} cannot work with values of type String.",
        )

    # Refusal: Parquet COUNTA
    if agg == "COUNTA" and is_parquet and not overrides.get("pq_counta_no_refusal"):
        return Refusal(PARQUET_COUNTA_REFUSAL_REASON)

    # Aggregated column scale (the filtered column scale is handled in build_where_clause)
    agg_d_scale = 4 if overrides.get("hardcode_scale_4") else (store_meta or {}).get("decimal_scales", {}).get(col, 4)
    if col == "w_d":
        agg_d_scale = 4 if overrides.get("hardcode_scale_4") else (store_meta or {}).get("decimal_scales", {}).get("d", 4)

    # Check 38 digit total limit, exactness, and integer-digits + scale fit
    max_digits = (store_meta or {}).get("max_digits", {}).get(col, 0)
    if max_digits > 38:
        return Refusal("Decimal value exceeds 38 total digits")
    if (store_meta or {}).get("not_exact", {}).get(col):
        return Refusal(REASON_DECIMAL_NOT_EXACT)
    max_int = (store_meta or {}).get("max_int_digits", {}).get(col)
    if max_int is not None and (agg_d_scale > MAX_DECIMAL_TOTAL or max_int + agg_d_scale > MAX_DECIMAL_TOTAL):
        return Refusal(REASON_DECIMAL_PRECISION)

    # Build WHERE clause (same function the class predicates use)
    where_clause = build_where_clause(f_type, mode, is_parquet, store_meta, overrides, agg)

    # F5 / Work item G: Group-by shapes
    if group_col:
        # Group-by evaluation delegates to run_comparison for mapped mode
        return None

    # Arithmetic combos
    if f_type in ("plus_scalar", "ratio", "divide_zero", "combo_sum", "combo_sub", "sumx_divide_zero", "sumx_slash_zero"):
        cast_w = "w" if is_parquet else "TRY_CAST(NULLIF({number_cell_sql('w')}, '') AS HUGEINT)"

        if f_type == "plus_scalar":
            return "PLUS_SCALAR"
        if f_type == "ratio":
            return "RATIO"
        if f_type == "divide_zero":
            return "SELECT NULL"
        if f_type == "sumx_divide_zero":
            return "SELECT NULL"
        if f_type == "sumx_slash_zero":
            return f"SELECT SUM(CAST({cast_w} AS DOUBLE) / 0.0) FROM {t_q}"
        if f_type == "combo_sum":
            # Work item A3 / Result layer: return special token so run_comparison executes exact leaf sums
            return "COMBO_SUM"
        if f_type == "combo_sub":
            return "COMBO_SUB"

    # Mapped mode Refusal checks
    if overrides.get("broken_sql_m9"):
        if agg in ("SUM", "AVERAGE") and c_type in ("text", "boolean", "date"):
            return "SELECT BROKEN SYNTAX"

    if agg in ("SUM", "AVERAGE") and c_type in ("text", "boolean", "date"):
        if col in ("id", "big", "w_blank"):
            expected = f"The function {agg} cannot work with values of type String."
        else:
            expected = f"Column '{col}' contains a non-numeric value"
        return Refusal(f"{agg} not supported on {c_type} column", expected_error=expected)
    if agg in ("MIN", "MAX") and c_type in ("text", "boolean"):
        expected = f"Column '{col}' contains a non-numeric value" if c_type == "boolean" else None
        return Refusal(f"{agg} not supported on {c_type} column", expected_error=expected)

    return aggregate_sql(
        agg, col, c_type, where_clause, agg_d_scale, t_q=t_q, is_parquet=is_parquet, overrides=overrides
    )


@dataclass(frozen=True)
class ColumnMeta:
    """Decimal scale, max digit count, max integer digits, and exact-cast flag (filled by column_decimal_meta)."""

    scale: int
    digits: int
    int_digits: int | None = field(default=None, compare=False)
    exact: bool = field(default=True, compare=False)
    raw_scale: int | None = field(default=None, compare=False)


_DECIMAL_CELL_RE = "^[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?$"


def table_fact(store: Any, table: str, sql: str) -> list:
    """The rows of a question about a whole column: a ProjectStore keeps them until the table changes."""
    ask = getattr(store, "table_fact", None)
    return ask(table, sql) if ask is not None else store.execute(sql)


def column_decimal_meta(store: Any, table: str, columns: list[str]) -> dict[str, ColumnMeta]:
    """Decimal scale (at least 4), max digit count, max integer digits, and exact-cast flag per store column.

    Handles both plain and scientific-notation decimal text cells in one pass. A cell with unsupported syntax,
    an oversized exponent, or an exponent cell at scale 38 (where DuckDB TRY_CAST returns NULL) marks the column
    as not exact (`exact=False`). Column and table names are quoted; a failing metadata query omits the column so
    plan_measure refuses with "no decimal metadata".
    """
    meta: dict[str, ColumnMeta] = {}
    t_q = quote_identifier(table)
    ws = "chr(32) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13)"
    for col in columns:
        c_q = quote_identifier(col)
        try:
            res = table_fact(store, table,
                f"WITH vals AS ("
                f"  SELECT trim({number_cell_sql(c_q)}, {ws}) AS v FROM {t_q} WHERE {c_q} IS NOT NULL"
                f"), parsed AS ("
                f"  SELECT v, regexp_full_match(v, '{_DECIMAL_CELL_RE}') AS ok, strpos(lower(v), 'e') > 0 AS has_exp "
                f"  FROM vals WHERE v <> ''"
                f"), parts AS ("
                f"  SELECT ok, has_exp, "
                f"    CASE WHEN ok THEN ltrim(split_part(regexp_replace(split_part(lower(v), 'e', 1), '^[+-]', ''), '.', 1), '0') ELSE '' END AS whole_sig, "
                f"    CASE WHEN ok AND strpos(split_part(lower(v), 'e', 1), '.') > 0 "
                f"      THEN rtrim(split_part(split_part(lower(v), 'e', 1), '.', 2), '0') ELSE '' END AS frac_nz, "
                f"    CASE WHEN ok AND has_exp THEN split_part(lower(v), 'e', 2) ELSE '0' END AS exp_raw "
                f"  FROM parsed"
                f"), calc AS ("
                f"  SELECT ok, has_exp, (whole_sig = '' AND frac_nz = '') AS is_zero, "
                f"    length(ltrim(regexp_replace(exp_raw, '^[+-]', ''), '0')) > (CASE WHEN whole_sig = '' AND frac_nz = '' THEN 3 ELSE 4 END) AS big_exp, "
                f"    CASE WHEN NOT ok OR (whole_sig = '' AND frac_nz = '') THEN 0::BIGINT "
                f"      WHEN length(ltrim(regexp_replace(exp_raw, '^[+-]', ''), '0')) > 4 THEN 0::BIGINT "
                f"      ELSE COALESCE(TRY_CAST(exp_raw AS BIGINT), 0::BIGINT) END AS exp_val, "
                f"    whole_sig, frac_nz "
                f"  FROM parts"
                f"), metrics AS ("
                f"  SELECT ok, has_exp, big_exp, is_zero, "
                f"    CASE WHEN NOT ok OR is_zero OR big_exp THEN 0::BIGINT "
                f"      ELSE GREATEST(0::BIGINT, CASE WHEN whole_sig <> '' THEN length(whole_sig) + exp_val "
                f"        ELSE exp_val - (length(frac_nz) - length(ltrim(frac_nz, '0'))) END) END AS c_int, "
                f"    CASE WHEN NOT ok OR is_zero OR big_exp THEN 0::BIGINT "
                f"      ELSE GREATEST(0::BIGINT, CASE WHEN frac_nz <> '' THEN length(frac_nz) - exp_val "
                f"        ELSE -((length(whole_sig) - length(rtrim(whole_sig, '0'))) + exp_val) END) END AS c_scale "
                f"  FROM calc"
                f") "
                f"SELECT "
                f"  COALESCE(MAX(CASE WHEN ok THEN c_scale END), 0)::BIGINT, "
                f"  COALESCE(MAX(CASE WHEN ok THEN (CASE WHEN is_zero THEN 1 ELSE GREATEST(1, c_int + c_scale) END) END), 0)::BIGINT, "
                f"  COALESCE(MAX(CASE WHEN ok THEN c_int END), 0)::BIGINT, "
                f"  COALESCE(BOOL_OR(NOT ok), FALSE), "
                f"  COALESCE(BOOL_OR(ok AND big_exp), FALSE), "
                f"  COALESCE(BOOL_OR(ok AND has_exp), FALSE) "
                f"FROM metrics"
            )
            if res:
                raw_scale, raw_digits, raw_int, bad_syntax, big_exp, has_exp = res[0]
                scale = max(4, int(raw_scale))
                digits = int(raw_digits)
                int_digits = int(raw_int)
                exact = not bool(bad_syntax) and not bool(big_exp) and not (bool(has_exp) and scale >= MAX_DECIMAL_TOTAL)
                actual_raw_scale = int(raw_scale)
            else:
                scale, digits, int_digits, exact, actual_raw_scale = 4, 0, 0, True, 0
        except Exception:
            continue
        meta[col] = ColumnMeta(scale, digits, int_digits=int_digits, exact=exact, raw_scale=actual_raw_scale)
    return meta


# ==============================================================================
# SECTION: PLANNER (Stage C1b1): an allowed expression becomes one SELECT and one Python value
# ==============================================================================

PARQUET_PLAN_REASON = "Parquet plan is not on the store path yet"
REASON_IN_NON_ASCII_COLUMN = (
    "the IN, blank-literal or equality-beside-IN column holds non-ASCII text; the engine folds and trims it differently"
)
REASON_DATE_UNREADABLE = "date column holds text the store cannot read the way the engine does"
REASON_PLAN_STALE = "plan is stale; rebuild it"
REASON_DATE_BEFORE_1900 = "date column holds a date before 1900, which the engine shows differently"
REASON_DECIMAL_LITERAL_FIT = "literal does not fit the column's decimal precision"
REASON_DECIMAL_NOT_EXACT = "decimal column holds values that cannot be cast exactly"
REASON_DECIMAL_PRECISION = "decimal integer digits plus scale exceed 38"
REASON_DECIMAL_28_DIGITS = "decimal sum could exceed 28 significant digits"
REASON_DECIMAL_OVERFLOW = "decimal sum overflows 38-digit precision"
MAX_DECIMAL_TOTAL = 38


def is_hugeint_overflow(exc: BaseException) -> bool:
    """True when DuckDB failed with a HUGEINT / 128-bit integer addition or cast overflow."""
    msg = str(exc).casefold()
    return "overflow in hugeint" in msg or ("out of range" in msg and "hugeint" in msg)

# The store's own load-order column. The physical rowid is the load order only on a fresh import: after a
# re-sort or a derived table it is not, so any "first seen" order must use "__rn".
STORE_ORDER_COLUMN = '"__rn"'

# DAX comparison operator to SQL operator. Only these six exist; an operator not in the table is refused.
_SQL_OPERATORS: dict[str, str] = {"=": "=", "<>": "<>", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
_OR_JOIN = " OR "
_AND_JOIN = " AND "
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def is_missing_table_error(exc: BaseException) -> bool:
    """Does this store error say that a table (or catalog entry) the plan reads is gone?

    Only that case means "the plan is stale". Any other store error (an interrupt, a closed store, a bad column)
    is NOT stale and must reach the caller: the route turns an interrupt into a timeout or a cancel.
    """
    message = str(exc)
    return "does not exist" in message or "Catalog Error" in message


def in_column_has_non_ascii(store: Any, guard: tuple[str, str]) -> bool:
    """Does any cell of the (physical table, column) hold a non-ASCII character? Kept until the table changes."""
    t_q, c_q = quote_identifier(guard[0]), quote_identifier(guard[1])
    rows = table_fact(store, guard[0], f"SELECT EXISTS (SELECT 1 FROM {t_q} WHERE strlen({c_q}) <> length({c_q}))")
    return bool(rows and rows[0][0])


def run_plan_guards(
    store: Any,
    *,
    in_guards: tuple[tuple[str, str], ...] = (),
    date_guards: tuple[tuple[str, str], ...] = (),
    decimal_stamps: tuple[tuple[Any, ...], ...] = (),
) -> Refusal | None:
    """The cheap per-execute guard queries shared by every plan kind: a Refusal on the first failure, else None.

    The answers are kept by the store only while the table is unchanged (table_fact): a write between two executes of one
    plan moves the table token, and the question is asked again. A table that was dropped after the plan was
    built is a stale plan (Refusal), never a StoreError; every other store error propagates.
    """
    try:
        return _run_plan_guards(store, in_guards, date_guards, decimal_stamps)
    except StoreError as exc:
        if is_missing_table_error(exc):
            return Refusal(REASON_PLAN_STALE)
        raise


def _run_plan_guards(
    store: Any,
    in_guards: tuple[tuple[str, str], ...],
    date_guards: tuple[tuple[str, str], ...],
    decimal_stamps: tuple[tuple[Any, ...], ...],
) -> Refusal | None:
    for stamp in decimal_stamps:
        physical, column, scale, digits = stamp[:4]
        now = column_decimal_meta(store, physical, [column]).get(column)
        if now is None or now.scale != scale or now.digits != digits:
            return Refusal(REASON_PLAN_STALE)
        if len(stamp) >= 6 and (now.int_digits != stamp[4] or now.exact != stamp[5]):
            return Refusal(REASON_PLAN_STALE)
    for guard in in_guards:
        if in_column_has_non_ascii(store, guard):
            return Refusal(REASON_IN_NON_ASCII_COLUMN)
    for physical, column in date_guards:
        t_q, c_q = quote_identifier(physical), quote_identifier(column)
        # One scan: any cell the store cannot cast, and the earliest readable cell (before 1900-01-01 the engine
        # shows other key text, other values or raises).
        rows = table_fact(store, physical,
            f"SELECT COALESCE(BOOL_OR({c_q} IS NOT NULL AND trim({c_q}) <> '' AND TRY_CAST({c_q} AS DATE) IS NULL), FALSE), "
            f"COALESCE(MIN(TRY_CAST({c_q} AS DATE)) < DATE '1900-01-01', FALSE) FROM {t_q}"
        )
        if rows and rows[0][0]:
            return Refusal(REASON_DATE_UNREADABLE)
        if rows and rows[0][1]:
            return Refusal(REASON_DATE_BEFORE_1900)
    return None


@dataclass(frozen=True)
class _IterSpec:
    """Execution spec for SUMX / AVERAGEX row expressions (S3.2 T2).

    Mirrors analytics_studio/measures.py:
    - blank rows skipped; blank in +/- counts as 0 (both blank -> blank), in * gives blank (_binary_value, :6966-6994)
    - DIVIDE blank numerator -> blank; 0/blank/subnormal denominator -> alt/blank (:25438-25489)
    - int64 row ops wrap at 64 bits (:6954-6963, :23874, :24076-24077); SUMX/AVERAGEX wraps int64 sum (:24572-24577)
    - double row ops run in IEEE 754 float (:22871-22905); SUMX sums double in __rn order (:24545-24552) or counted*val if const (:24554)
    - single non-blank row keeps exact Decimal (:24544-24545); AVERAGEX of all-NaN over stored scan is 0 (:24585)
    """

    agg: str
    expr: tuple[Any, ...]
    row_kind: str  # "int" or "double"
    cols: tuple[tuple[str, str, int], ...] = ()  # (actual_col, col_type, scale)
    single_sql: str = ""
    risky_zero: bool = False


_INT64_RANGE = Decimal(2) ** 63
_DOUBLE_MAX = Decimal("1.7976931348623157E+308")


def _wrap_int64(value: int) -> int:
    """Signed 64-bit two's-complement wrap (measures.py:6963, :24577)."""
    return ((value + 2**63) % 2**64) - 2**63


def _wrap64_sql(expr_sql: str) -> str:
    """DuckDB HUGEINT expression reproducing signed 64-bit wrap (measures.py:6963)."""
    return (
        f"((((({expr_sql}) + 9223372036854775808::HUGEINT) % 18446744073709551616::HUGEINT) "
        f"+ 18446744073709551616::HUGEINT) % 18446744073709551616::HUGEINT) - 9223372036854775808::HUGEINT"
    )


def _has_nonzero_divide(node: Any) -> bool:
    """True when the row expression contains DIVIDE whose divisor is not literal zero."""
    if not isinstance(node, tuple) or not node:
        return False
    if node[0] == "call" and node[1] == "DIVIDE" and len(node[2]) >= 2:
        if _number_literal(node[2][1]) != 0:
            return True
    return any(_has_nonzero_divide(child) for child in node[1:] if isinstance(child, (tuple, list)))


def _has_risky_zero_product(node: Any) -> bool:
    """Mirror measures._risky_zero_product (:3378-3391): (non-plain-col reading data) * 0."""
    if not isinstance(node, tuple) or not node:
        return False
    if node[0] == "binary" and node[1] == "*":
        for zero, other in ((node[2], node[3]), (node[3], node[2])):
            if _number_literal(zero) == 0 and _collect_references(other) and not (
                isinstance(other, tuple) and other and other[0] == "reference"
            ):
                return True
    return any(_has_risky_zero_product(child) for child in node if isinstance(child, (tuple, list)))


def _row_expr_to_int64_sql(node: tuple[Any, ...], col_map: Mapping[str, tuple[str, str, int]]) -> str:
    """Translate an int64-typed row expression to DuckDB HUGEINT SQL (measures.py:6954-6994, :23874, :24076)."""
    kind = node[0]
    if kind == "number":
        return f"CAST({int(node[1])} AS HUGEINT)"
    if kind == "reference":
        actual, _, _ = col_map[str(node[2]).casefold()]
        return f"TRY_CAST(NULLIF({number_cell_sql(quote_identifier(actual))}, '') AS HUGEINT)"
    if kind == "unary":
        c = _row_expr_to_int64_sql(node[2], col_map)
        return (
            f"CASE WHEN ({c}) IS NULL THEN NULL "
            f"WHEN ({c}) = -9223372036854775808::HUGEINT THEN -9223372036854775808::HUGEINT "
            f"ELSE -({c}) END"
        )
    if kind == "binary":
        op, left, right = node[1], node[2], node[3]
        l = _row_expr_to_int64_sql(left, col_map)
        r = _row_expr_to_int64_sql(right, col_map)
        if op == "*":
            return _wrap64_sql(f"({l}) * ({r})")
        if op == "+":
            return (
                f"CASE WHEN ({l}) IS NULL AND ({r}) IS NULL THEN NULL "
                f"ELSE {_wrap64_sql(f'COALESCE(({l}), 0::HUGEINT) + COALESCE(({r}), 0::HUGEINT)')} END"
            )
        return (
            f"CASE WHEN ({l}) IS NULL AND ({r}) IS NULL THEN NULL "
            f"WHEN ({l}) IS NULL THEN -({r}) "
            f"WHEN ({r}) IS NULL THEN ({l}) "
            f"ELSE {_wrap64_sql(f'({l}) - ({r})')} END"
        )
    raise ValueError(f"unsupported int64 row node {kind!r}")


def _row_expr_to_double_sql(node: tuple[Any, ...], col_map: Mapping[str, tuple[str, str, int]]) -> str:
    """Translate a double-typed row expression (without non-zero DIVIDE) to DuckDB DOUBLE SQL (measures.py:22871-22905)."""
    kind = node[0]
    if kind == "number":
        return f"CAST({repr(float(node[1]))} AS DOUBLE)"
    if kind == "reference":
        actual, _, _ = col_map[str(node[2]).casefold()]
        return f"TRY_CAST(NULLIF({number_cell_sql(quote_identifier(actual))}, '') AS DOUBLE)"
    if kind == "unary":
        c = _row_expr_to_double_sql(node[2], col_map)
        return f"-({c})"
    if kind == "binary":
        op, left, right = node[1], node[2], node[3]
        l = _row_expr_to_double_sql(left, col_map)
        r = _row_expr_to_double_sql(right, col_map)
        if op == "*":
            return f"(({l}) * ({r}))"
        return (
            f"CASE WHEN ({l}) IS NULL AND ({r}) IS NULL THEN NULL "
            f"ELSE COALESCE(({l}), 0.0::DOUBLE) {op} COALESCE(({r}), 0.0::DOUBLE) END"
        )
    if kind == "call" and node[1] == "DIVIDE":
        args = node[2]
        a = _row_expr_to_double_sql(args[0], col_map)
        if len(args) == 2:
            return f"CASE WHEN ({a}) IS NULL THEN CAST(NULL AS DOUBLE) ELSE CAST(NULL AS DOUBLE) END"
        alt = _row_expr_to_double_sql(args[2], col_map)
        return f"CASE WHEN ({a}) IS NULL THEN CAST(NULL AS DOUBLE) ELSE ({alt}) END"
    raise ValueError(f"unsupported double row node {kind!r}")


def _eval_row_expr(node: tuple[Any, ...], col_vals: Mapping[str, Decimal | None], col_kinds: Mapping[str, str]) -> tuple[Decimal | None, str]:
    """Evaluate a row expression per row by measures.py rules (:6966-6994, :23735, :23874, :25438-25489)."""
    kind = node[0]
    if kind == "number":
        text = node[2] if len(node) > 2 and isinstance(node[2], str) else str(node[1])
        lit_kind = "double" if ("." in text or "e" in text.lower()) else "int"
        return node[1], lit_kind
    if kind == "reference":
        c_fold = str(node[2]).casefold()
        return col_vals[c_fold], col_kinds[c_fold]
    if kind == "unary":
        val, rk = _eval_row_expr(node[2], col_vals, col_kinds)
        if val is None:
            return None, rk
        if rk == "int" and val == -_INT64_RANGE:
            return val, rk
        return dax_arith._typed_zero(val.copy_negate(), rk), rk
    if kind == "binary":
        lv, lk = _eval_row_expr(node[2], col_vals, col_kinds)
        rv, rk = _eval_row_expr(node[3], col_vals, col_kinds)
        res = dax_arith.combine(node[1], dax_arith.Num(lk, lv), dax_arith.Num(rk, rv))
        return res.value, res.kind
    if kind == "call" and node[1] == "DIVIDE":
        args = node[2]
        nv, _ = _eval_row_expr(args[0], col_vals, col_kinds)
        dv, _ = _eval_row_expr(args[1], col_vals, col_kinds)
        if nv is None:
            return None, "double"
        if dv is not None and dv.is_nan():
            if len(args) == 3:
                raise dax_arith.ArithUnsupported(dax_arith.REASON_ARITH_DIVIDE_NON_FINITE)
            return None, "double"
        if dv is None or dv == 0 or 0 < abs(dv) < dax_typed.DBL_MIN:
            if len(args) == 3:
                av, _ = _eval_row_expr(args[2], col_vals, col_kinds)
                return av, "double"
            return None, "double"
        quotient = dax_typed.QUIET.divide(nv, dv)
        if quotient.is_finite() and float(quotient) in (float("inf"), float("-inf")):
            quotient = Decimal("Infinity") if quotient > 0 else Decimal("-Infinity")
        return quotient, "double"
    raise ValueError(f"unsupported row node {kind!r}")


def _aggregate_iter_values(agg: str, row_kind: str, values: list[Decimal], risky_zero: bool) -> Decimal | None:
    """Reduce non-blank row values to SUMX/AVERAGEX result (measures.py:24357, :24539-24588)."""
    if not values:
        return None
    if risky_zero and any(v.is_nan() for v in values):
        raise dax_arith.ArithUnsupported(REASON_ITERATOR_RISKY_ZERO_NAN)
    if len(values) == 1:
        total = values[0]
        if row_kind == "int" and total.is_finite() and not (-_INT64_RANGE <= total < _INT64_RANGE):
            total = Decimal(_wrap_int64(int(total)))
        if agg == "SUMX":
            return dax_arith.bare_result(total)
        if total.is_nan():
            return Decimal(0)  # measures.py:24585: AVERAGEX of all-NaN over stored scan is 0
        return dax_arith.bare_result(dax_typed.QUIET.divide(total, Decimal(1)))
    if row_kind == "double":
        running = float(values[0])
        for v in values[1:]:
            running += float(v)
        total = Decimal(running)
        if total.is_nan():
            total = next((v for v in values if v.is_nan()), Decimal("-NaN"))
        if total.is_finite() and abs(total) > _DOUBLE_MAX:
            total = Decimal("Infinity") if total > 0 else Decimal("-Infinity")
        if agg == "AVERAGEX" and all(v.is_nan() for v in values):
            return Decimal(0)
        result = (
            total
            if agg == "SUMX"
            else (Decimal(float(total) / len(values)) if total.is_finite() else dax_typed.QUIET.divide(total, Decimal(len(values))))
        )
        return dax_arith.bare_result(result)
    total = values[0]
    for v in values[1:]:
        total = dax_typed.QUIET.add(total, v)
    if total.is_finite() and not (-_INT64_RANGE <= total < _INT64_RANGE):
        total = Decimal(_wrap_int64(int(total)))
    result = total if agg == "SUMX" else dax_typed.QUIET.divide(total, Decimal(len(values)))
    return dax_arith.bare_result(result)


def _eval_iter_const(spec: _IterSpec, count: int) -> Decimal | Refusal | None:
    """Evaluate a constant-body SUMX/AVERAGEX from row count `count` (measures.py:24554, :24587)."""
    if count <= 0:
        return None
    try:
        const_val, _ = _eval_row_expr(spec.expr, {}, {})
    except dax_arith.ArithUnsupported as exc:
        return Refusal(exc.reason)
    if const_val is None:
        return None
    if spec.row_kind == "int":
        total = _wrap_int64(count * int(const_val))
        return Decimal(total) if spec.agg == "SUMX" else dax_typed.QUIET.divide(Decimal(total), Decimal(count))
    if count == 1:
        val = const_val if spec.agg == "SUMX" else (Decimal(0) if const_val.is_nan() else dax_typed.QUIET.divide(const_val, Decimal(1)))
        return dax_arith.bare_result(val)
    if const_val.is_nan():
        return Decimal(0) if spec.agg == "AVERAGEX" else Decimal("NaN")
    counted = float(count) * float(const_val)
    if math.isnan(counted):
        return Decimal(0) if spec.agg == "AVERAGEX" else Decimal("NaN")
    if spec.agg == "SUMX":
        return dax_arith.bare_result(Decimal(counted))
    if math.isinf(counted):
        return Decimal("Infinity") if counted > 0 else Decimal("-Infinity")
    return dax_arith.bare_result(Decimal(float(Decimal(counted)) / count))


def _eval_iter_int(agg: str, sum_val: Any, cnt_val: Any) -> Decimal | None:
    """Reduce SQL SUM/COUNT of an int64 row expression (measures.py:24572-24587)."""
    cnt = int(cnt_val or 0)
    if cnt == 0 or sum_val is None:
        return None
    wrapped = _wrap_int64(int(sum_val))
    if agg == "SUMX":
        return Decimal(wrapped)
    return dax_typed.QUIET.divide(Decimal(wrapped), Decimal(cnt))


def _eval_iter_double(spec: _IterSpec, sum_val: Any, cnt_val: Any, nan_cnt: Any) -> Decimal | Refusal | None:
    """Reduce SQL SUM/COUNT/NAN_COUNT of a double row expression (for cnt != 1 or nan_cnt > 0)."""
    cnt = int(cnt_val or 0)
    nans = int(nan_cnt or 0)
    if cnt == 0 or sum_val is None:
        return None
    if nans > 0:
        if spec.risky_zero:
            return Refusal(REASON_ITERATOR_RISKY_ZERO_NAN)
        if spec.agg == "AVERAGEX" and nans == cnt:
            return Decimal(0)
        return Decimal("NaN")
    sum_f = float(sum_val)
    if spec.agg == "SUMX":
        return dax_arith.bare_result(Decimal(sum_f))
    if math.isinf(sum_f):
        return Decimal("Infinity") if sum_f > 0 else Decimal("-Infinity")
    return dax_arith.bare_result(Decimal(sum_f / cnt))


def _eval_iter_rows(spec: _IterSpec, rows: list[tuple[Any, ...]]) -> Decimal | Refusal | None:
    """Evaluate a row expression over fetched (col0, col1, ...) tuples."""
    col_names = [c[0].casefold() for c in spec.cols]
    col_kinds = {c[0].casefold(): ("int" if c[1] == "whole_number" else "double") for c in spec.cols}
    values: list[Decimal] = []
    try:
        for row in rows:
            col_vals = {name: (None if raw is None else Decimal(raw)) for name, raw in zip(col_names, row)}
            val, _ = _eval_row_expr(spec.expr, col_vals, col_kinds)
            if val is not None:
                values.append(val)
        return _aggregate_iter_values(spec.agg, spec.row_kind, values, spec.risky_zero)
    except dax_arith.ArithUnsupported as exc:
        return Refusal(exc.reason)


def _decimal_sum_28(
    sum_val: Any,
    cnt_val: Any,
    abs_sum_val: Any,
    raw_scale: int,
    is_avg: bool,
    overrides: dict[str, Any],
) -> Decimal | Refusal | None:
    """Guard SUM / AVERAGE over decimal columns against the engine's 28-digit Decimal rounding rule
    (measures.py:26661, :26678): a single value is rounded once in 28-digit half-even context; multiple
    values are answered only when sum(|v_i|) fits in 28 significant digits at `raw_scale` (so no
    intermediate addition rounds), and refused otherwise.
    """
    cnt = int(cnt_val or 0)
    if cnt == 0 or sum_val is None:
        return None
    sum_dec = to_decimal(sum_val)
    divide_fn = StoreResultLayer.divide_ratio if overrides.get("gb_avg_float") else StoreResultLayer.divide
    if cnt == 1:
        rounded = dax_typed.QUIET.plus(sum_dec)
        if not is_avg:
            return rounded
        return divide_fn(rounded, 1, overrides=overrides)
    abs_dec = to_decimal(abs_sum_val)
    if abs_dec > 0:
        abs_int = (abs_dec.adjusted() + 1) if abs_dec >= 1 else 0
        if abs_int + raw_scale > 28:
            return Refusal(REASON_DECIMAL_28_DIGITS)
    if not is_avg:
        return sum_dec
    return divide_fn(sum_val, cnt_val, overrides=overrides)


def _eval_median(lo: Any, hi: Any, cnt_val: Any) -> Decimal | None:
    """MEDIAN over exact middle values (measures.py:26662-26667): odd returns middle Decimal exact;
    even computes (lo + hi) / 2 in the engine's 28-digit half-even Decimal context; empty is None.
    """
    cnt = int(cnt_val or 0)
    if cnt == 0 or lo is None:
        return None
    low_dec = to_decimal(lo)
    if cnt % 2 == 1:
        return low_dec
    high_dec = to_decimal(hi)
    return dax_typed.QUIET.divide(dax_typed.QUIET.add(low_dec, high_dec), Decimal(2))


@dataclass(frozen=True)
class MeasurePlan:
    """One SELECT on the store and the rule that turns its result into the engine's Python value.

    kind is "scalar" (the first cell is the value), "average" (the SELECT returns SUM and COUNT and the value
    is their exact quotient), "decimal_sum"/"decimal_average" (28-digit guarded), "whole_sum", "median",
    or "iter_*" (SUMX / AVERAGEX row expressions). value_type is "number" (Decimal) or "date" (DaxDateTime).
    """

    kind: str
    sql: str
    table: str
    shape: str
    value_type: str = "number"
    overrides: Mapping[str, Any] | None = field(default=None, compare=False, repr=False)
    in_guards: tuple[tuple[str, str], ...] = ()
    date_guards: tuple[tuple[str, str], ...] = ()
    decimal_stamps: tuple[tuple[Any, ...], ...] = ()
    num_kind: str = "double"  # "int" (Int64) or "double": the static type the arithmetic combiner needs
    signed_zero_possible: bool = False
    iter_spec: _IterSpec | None = field(default=None, compare=False, repr=False)
    raw_scale: int = 4

    grouped = False

    def _in_column_has_non_ascii(self, store: Any, guard: tuple[str, str]) -> bool:
        """Asked on EVERY execute: does any cell hold a non-ASCII character?

        The store can gain a non-ASCII cell between two executes of one plan; that moves the table token (table_fact).
        """
        return in_column_has_non_ascii(store, guard)

    def execute(self, store: Any) -> Decimal | dax_dates.DaxDateTime | Refusal | None:
        """Run the SELECT through the store's public read call and return the engine's value.

        A plan with a text IN (on its IN column AND on every text-equality column of the same plan), or a text
        equality with an empty or whitespace-only literal, first checks that column for non-ASCII cells on every
        execute (the engine casefolds and trims those differently from the store's ASCII-only rules). A date
        column the plan reads must hold only text the store can cast; a decimal column must still have the scale
        and digits the plan was built with. If a guard fails the answer is a Refusal and the aggregate query is
        not run. A table dropped after planning makes a guard query fail: that is a stale plan (Refusal); any
        other store error propagates (the route turns an interrupt into a timeout or a cancel).
        """
        refused = run_plan_guards(store, decimal_stamps=self.decimal_stamps)
        if refused is not None:
            return refused
        try:
            for guard in self.in_guards:
                if self._in_column_has_non_ascii(store, guard):
                    return Refusal(REASON_IN_NON_ASCII_COLUMN)
        except StoreError as exc:
            if is_missing_table_error(exc):
                return Refusal(REASON_PLAN_STALE)
            raise
        refused = run_plan_guards(store, date_guards=self.date_guards)
        if refused is not None:
            return refused
        try:
            rows = store.execute(self.sql)
        except StoreError as exc:
            if is_hugeint_overflow(exc):
                return Refusal(REASON_DECIMAL_OVERFLOW)
            raise
        if self.kind in ("decimal_sum", "decimal_average"):
            sum_val, count_val, abs_val = rows[0] if rows else (None, 0, None)
            return _decimal_sum_28(
                sum_val, count_val, abs_val, self.raw_scale, self.kind == "decimal_average", dict(self.overrides or {})
            )
        if self.kind == "median":
            lo, hi, cnt_val = rows[0] if rows else (None, None, 0)
            return _eval_median(lo, hi, cnt_val)
        if self.kind == "whole_sum":
            cell = rows[0][0] if rows else None
            val = convert_result(cell, self.value_type)
            if isinstance(val, Decimal) and abs(val) >= Decimal(10) ** 28:
                return Refusal(REASON_DECIMAL_28_DIGITS)
            return val
        if self.kind == "average":
            sum_val, count_val = rows[0] if rows else (None, None)
            return StoreResultLayer.divide(sum_val, count_val, overrides=dict(self.overrides or {}))
        if self.kind == "iter_const":
            assert self.iter_spec is not None
            n = int(rows[0][0]) if rows and rows[0][0] is not None else 0
            return _eval_iter_const(self.iter_spec, n)
        if self.kind == "iter_int":
            assert self.iter_spec is not None
            sum_val, cnt_val = rows[0] if rows else (None, 0)
            return _eval_iter_int(self.iter_spec.agg, sum_val, cnt_val)
        if self.kind == "iter_double":
            assert self.iter_spec is not None
            sum_val, cnt_val, nan_cnt = rows[0] if rows else (None, 0, 0)
            if cnt_val == 1 and not nan_cnt:
                single_rows = store.execute(self.iter_spec.single_sql)
                return _eval_iter_rows(self.iter_spec, single_rows)
            return _eval_iter_double(self.iter_spec, sum_val, cnt_val, nan_cnt)
        if self.kind == "iter_divide":
            assert self.iter_spec is not None
            return _eval_iter_rows(self.iter_spec, rows)
        cell = rows[0][0] if rows else None
        return convert_result(cell, self.value_type)


def to_decimal(value: Any) -> Decimal:
    """An SQL integer or Decimal as an exact Decimal. A float is a bug, never converted."""
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"unexpected SQL result type {type(value).__name__}")
    if isinstance(value, (int, Decimal)):
        return Decimal(value)
    raise TypeError(f"unexpected SQL result type {type(value).__name__}")


def to_dax_date(value: Any) -> dax_dates.DaxDateTime:
    """An SQL date as the DaxDateTime the engine returns for a date column."""
    if isinstance(value, _dt.datetime) or not isinstance(value, _dt.date):
        raise TypeError(f"unexpected SQL result type {type(value).__name__}")
    return dax_dates.from_datetime(_dt.datetime.combine(value, _dt.time.min))


def convert_result(cell: Any, value_type: str) -> Decimal | dax_dates.DaxDateTime | None:
    """One SQL result cell as the engine's value: SQL NULL is None (BLANK)."""
    if cell is None:
        return None
    if value_type == "date":
        return to_dax_date(cell)
    return to_decimal(cell)


def quote_identifier(name: str) -> str:
    """A column or table name as a double-quoted SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


def _fold_literal(text: str) -> str:
    """A text literal as the engine compares it: ASCII A-Z lower-cased, never trimmed."""
    return text.translate(_ASCII_LOWER)


def _sql_string(text: str) -> str:
    """A SQL string literal; a single quote is doubled."""
    return "'" + text.replace("'", "''") + "'"


def text_predicate_sql(col: str, op: str, literal: str) -> str:
    """Text comparison: the folded cell against the literal with only A-Z lower-cased."""
    return f"{fold_sql(col)} {_SQL_OPERATORS[op]} {_sql_string(_fold_literal(literal))}"


def text_in_sql(col: str, items: list[str]) -> str:
    """Text IN: the folded cell against the lower-cased literals."""
    listed = ", ".join(_sql_string(_fold_literal(item)) for item in items)
    return f"{fold_sql(col)} IN ({listed})"


def _whole_cell(col: str) -> str:
    return f"COALESCE(TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS HUGEINT), 0)"


def whole_predicate_sql(col: str, op: str, literal: int) -> str:
    """Whole number comparison: a blank cell counts as 0."""
    return f"{_whole_cell(col)} {_SQL_OPERATORS[op]} {int(literal)}"


def whole_not_predicate_sql(col: str, literal: int) -> str:
    """NOT over a whole-number equality: the blank cell is 0 first, then the comparison is negated."""
    return f"NOT ({whole_predicate_sql(col, '=', literal)})"


def whole_or_sql(col: str, literals: list[int]) -> str:
    """A || chain of whole-number equalities on one column."""
    return "(" + _OR_JOIN.join(whole_predicate_sql(col, "=", lit) for lit in literals) + ")"


def decimal_predicate_sql(col: str, op: str, literal: Decimal, scale: int) -> str:
    """Decimal comparison at scale `scale`: a blank cell counts as 0."""
    cell = f"COALESCE(TRY_CAST(NULLIF({number_cell_sql(col)}, '') AS DECIMAL(38, {scale})), 0)"
    return f"{cell} {_SQL_OPERATORS[op]} CAST({format(literal, 'f')} AS DECIMAL(38, {scale}))"


def date_predicate_sql(col: str, op: str, day: _dt.date) -> str:
    """Date comparison: a blank cell counts as DATE '1899-12-30'."""
    cell = f"COALESCE(TRY_CAST(NULLIF({col}, '') AS DATE), DATE '1899-12-30')"
    return f"{cell} {_SQL_OPERATORS[op]} DATE '{day.isoformat()}'"


def first_spelling_query(store_table: str, column: str) -> str:
    """first_spelling_sql ordered by the store's own "__rn" (not the physical rowid)."""
    return first_spelling_sql(quote_identifier(store_table), quote_identifier(column), rowid=STORE_ORDER_COLUMN)


def _number_literal(node: Any) -> Decimal | None:
    """Exact signed value of a number literal or a unary minus over one."""
    sign = 1
    if isinstance(node, tuple) and node and node[0] == "unary" and node[1] == "-":
        sign = -1
        node = node[2]
    if isinstance(node, tuple) and len(node) > 2 and node[0] == "number" and isinstance(node[1], Decimal):
        return -node[1] if sign < 0 else node[1]
    return None


def _date_literal(node: Any) -> _dt.date | None:
    """The date of a DATE(y, m, d) literal, else None."""
    if not (isinstance(node, tuple) and len(node) == 3 and node[0] == "call" and node[1] == "DATE"):
        return None
    try:
        year, month, day = (int(a[2]) for a in node[2])
        return _dt.date(year, month, day)
    except (TypeError, ValueError, IndexError):
        return None


@dataclass(frozen=True)
class _Resolved:
    table: str
    column: str
    col_type: str


class _Planner:
    """Everything one plan_measure call needs: the case-folded names, metadata and hooks."""

    def __init__(
        self,
        home_table: str,
        tables: Mapping[str, Mapping[str, str]],
        column_meta: Mapping[tuple[str, str], ColumnMeta],
        overrides: Mapping[str, Any],
    ) -> None:
        self.home = home_table.casefold()
        self.tables = {t.casefold(): (t, {c.casefold(): (c, ty) for c, ty in cols.items()}) for t, cols in tables.items()}
        self.meta = {(t.casefold(), c.casefold()): m for (t, c), m in column_meta.items()}
        self.overrides = dict(overrides)
        self.in_columns: list[tuple[str, str]] = []
        self.eq_columns: list[tuple[str, str]] = []
        self.date_columns: list[tuple[str, str]] = []
        self.decimal_columns: list[tuple[str, str, ColumnMeta]] = []
        self.has_in = False

    def resolve(self, ref: Any) -> _Resolved | Refusal:
        if not (isinstance(ref, tuple) and len(ref) == 3 and ref[0] == "reference"):
            return Refusal("not a column reference")
        table_fold = (ref[1] or "").casefold() or self.home
        entry = self.tables.get(table_fold)
        if entry is None:
            return Refusal(f"unknown table '{ref[1]}'")
        table_name, columns = entry
        found = columns.get(ref[2].casefold())
        if found is None:
            return Refusal(f"unknown column '{ref[2]}'")
        canonical, reason = _canonical_type(found[1])
        if canonical is None:
            return Refusal(reason or "unknown column type")
        return _Resolved(table_name, found[0], canonical)

    def meta_for(self, resolved: _Resolved) -> ColumnMeta | None:
        return self.meta.get((resolved.table.casefold(), resolved.column.casefold()))

    def predicate(self, node: Any) -> str | Refusal:
        """SQL of one admitted predicate node; any other shape is refused."""
        if not (isinstance(node, tuple) and node):
            return Refusal("unsupported predicate")
        kind = node[0]
        if kind == "comparison":
            return self._comparison(node)
        if kind == "in":
            return self._in(node)
        if kind == "call" and node[1] == "NOT" and len(node[2]) == 1:
            leaf = self._whole_equality(node[2][0])
            if isinstance(leaf, Refusal):
                return leaf
            return whole_not_predicate_sql(quote_identifier(leaf[0].column), leaf[1])
        if kind == "logical" and node[1] == "||":
            leaves: list[Any] = []
            stack: list[Any] = [node]
            while stack:
                current = stack.pop()
                if isinstance(current, tuple) and current and current[0] == "logical" and current[1] == "||":
                    stack.append(current[3])
                    stack.append(current[2])
                else:
                    leaves.append(current)
            columns: set[str] = set()
            literals: list[int] = []
            column = ""
            for leaf_node in leaves:
                leaf = self._whole_equality(leaf_node)
                if isinstance(leaf, Refusal):
                    return leaf
                columns.add(f"{leaf[0].table.casefold()}\0{leaf[0].column.casefold()}")
                column = leaf[0].column
                literals.append(leaf[1])
            if len(columns) != 1:
                return Refusal("all operands of || must be on the same column")
            return whole_or_sql(quote_identifier(column), literals)
        return Refusal("unsupported predicate")

    def _whole_equality(self, node: Any) -> tuple[_Resolved, int] | Refusal:
        if not (isinstance(node, tuple) and node and node[0] == "comparison" and node[1] == "="):
            return Refusal("unsupported predicate")
        resolved = self.resolve(node[2])
        if isinstance(resolved, Refusal):
            return resolved
        value = _number_literal(node[3])
        if resolved.col_type != "whole_number" or value is None or value != value.to_integral_value():
            return Refusal("unsupported predicate")
        return resolved, int(value)

    def _comparison(self, node: tuple[Any, ...]) -> str | Refusal:
        op = node[1]
        if op not in _SQL_OPERATORS:
            return Refusal(f"operator {op} is not supported")
        resolved = self.resolve(node[2])
        if isinstance(resolved, Refusal):
            return resolved
        col = quote_identifier(resolved.column)
        right = node[3]
        if resolved.col_type == "text":
            if op != "=" or not (isinstance(right, tuple) and right and right[0] == "string"):
                return Refusal("unsupported text predicate")
            refused = self._text_checked(right[1], lambda: text_predicate_sql(col, op, right[1]))
            if isinstance(refused, str):
                self.eq_columns.append((resolved.table, resolved.column))
                if right[1].strip() == "":
                    self.in_columns.append((resolved.table, resolved.column))
            return refused
        if resolved.col_type == "whole_number":
            value = _number_literal(right)
            if value is None or value != value.to_integral_value():
                return Refusal("unsupported whole-number predicate")
            return whole_predicate_sql(col, op, int(value))
        if resolved.col_type == "decimal_number":
            value = _number_literal(right)
            meta = self.meta_for(resolved)
            if value is None:
                return Refusal("unsupported decimal predicate")
            if meta is None:
                return Refusal(f"no decimal metadata for column '{resolved.column}'")
            if not meta.exact:
                return Refusal(REASON_DECIMAL_NOT_EXACT)
            literal_scale = max(0, -int(value.as_tuple().exponent)) if isinstance(value.as_tuple().exponent, int) else 0
            scale = max(meta.scale, literal_scale)
            literal_int_digits = len(str(int(abs(value)))) if abs(value) >= 1 else 0
            col_int_digits = meta.digits if meta.int_digits is None else meta.int_digits
            if max(literal_int_digits, meta.digits, col_int_digits) + scale > MAX_DECIMAL_TOTAL:
                return Refusal(REASON_DECIMAL_LITERAL_FIT)
            self.decimal_columns.append((resolved.table, resolved.column, meta))
            return decimal_predicate_sql(col, op, value, scale)
        if resolved.col_type == "date":
            day = _date_literal(right)
            if day is None:
                return Refusal("unsupported date predicate")
            self.date_columns.append((resolved.table, resolved.column))
            return date_predicate_sql(col, op, day)
        return Refusal(f"predicate on a {resolved.col_type} column is not supported")

    def _in(self, node: tuple[Any, ...]) -> str | Refusal:
        resolved = self.resolve(node[1])
        if isinstance(resolved, Refusal):
            return resolved
        ctor = node[2]
        if resolved.col_type != "text" or not (isinstance(ctor, tuple) and ctor and ctor[0] == "tableconstructor"):
            return Refusal("unsupported IN predicate")
        items: list[str] = []
        for item in ctor[1]:
            if not (isinstance(item, tuple) and item and item[0] == "string"):
                return Refusal("unsupported IN predicate")
            items.append(item[1])
        if not items:
            return Refusal("unsupported IN predicate")
        refused = self._text_checked(items, lambda: "")
        if isinstance(refused, Refusal):
            return refused
        self.in_columns.append((resolved.table, resolved.column))
        self.has_in = True
        return text_in_sql(quote_identifier(resolved.column), items)

    @staticmethod
    def _text_checked(literal: str | list[str], build: Any) -> str | Refusal:
        """Refuse a text literal that cannot travel inside SQL text (NUL, lone surrogates)."""
        for text in [literal] if isinstance(literal, str) else literal:
            try:
                text.encode("utf-8")
            except UnicodeEncodeError:
                return Refusal("text literal cannot be sent to the store")
            if "\x00" in text:
                return Refusal("text literal contains U+0000")
        return build()


def _flatten_measure(
    expression: str, measures_norm: Mapping[str, str], depth: int = 0
) -> tuple[Any, list[Any]] | Refusal:
    """The base aggregate node and ALL filter predicates of an expression, measure references expanded."""
    if depth > 33:
        return Refusal("measure reference chain too deep")
    node = parse_expression(expression)
    if node[0] == "reference" and not node[1]:
        sub = measures_norm.get(node[2].casefold())
        if sub is None:
            return Refusal(f"unknown measure '{node[2]}'")
        return _flatten_measure(sub, measures_norm, depth + 1)
    if node[0] == "call" and node[1] == "CALCULATE" and node[2]:
        first, outer = node[2][0], list(node[2][1:])
        if isinstance(first, tuple) and first[0] == "reference" and not first[1]:
            sub = measures_norm.get(first[2].casefold())
            if sub is None:
                return Refusal(f"unknown measure '{first[2]}'")
            inner = _flatten_measure(sub, measures_norm, depth + 1)
            if isinstance(inner, Refusal):
                return inner
            return inner[0], inner[1] + outer
        return first, outer
    return node, []


class RowCondition(str):
    """UX11.5: a report filter that only chooses rows, carried beside the DAX predicates of a filter context."""

    table: str
    column: str
    sql: str

    def __new__(cls, table: str, column: str, sql: str) -> "RowCondition":
        made = super().__new__(cls, f"row condition: {sql}")
        made.table, made.column, made.sql = table, column, sql
        return made

    def __getnewargs__(self) -> tuple[str, str, str]:
        return (self.table, self.column, self.sql)


def own_predicate_columns(predicates: tuple[Any, ...], planner: Any) -> list[tuple[str, str]]:
    """(table, column) case-folded of EVERY column the measure's own predicates touch, at any depth (NOT, ||, IN).

    A reference that does not resolve is left out: the planner refuses the predicate itself a moment later.
    """
    found: list[tuple[str, str]] = []
    for t_name, c_name in _collect_references(tuple(predicates)):
        resolved = planner.resolve(("reference", t_name, c_name))
        if not isinstance(resolved, Refusal):
            found.append((resolved.table.casefold(), resolved.column.casefold()))
    return found


@dataclass(frozen=True)
class _PlanParts:
    """What plan_measure and plan_group_by share: the checked measure, its WHERE clause and its guards."""

    table: str
    shape: str
    t_q: str
    agg: str
    col: str | None
    c_type: str | None
    scale: int
    where_clause: str
    in_guards: tuple[tuple[str, str], ...]
    value_type: str
    overrides: dict[str, Any]
    own_columns: tuple[tuple[str, str], ...] = ()  # (table, column) case-folded, every column an own predicate touches
    has_in: bool = False
    physical: str = ""
    date_guards: tuple[tuple[str, str], ...] = ()
    decimal_stamps: tuple[tuple[Any, ...], ...] = ()
    num_kind: str = "double"
    signed_zero_possible: bool = False
    iter_expr: tuple[Any, ...] | None = None
    iter_cols: tuple[tuple[str, str, int], ...] = ()
    iter_row_kind: str = "double"
    raw_scale: int = 4
    clears: tuple[tuple[str, str | None], ...] = ()  # the measure's ALL / REMOVEFILTERS: ("col", name) or ("all", None)
    dropped_outer: bool = False  # a clear removed an outer slicer or filter


def _number_kind(agg: str, c_type: str | None) -> str:
    """The engine's static type of a total: COUNT-like totals and a whole-number SUM, MIN, MAX are Int64, the rest Double."""
    if agg in ("COUNTROWS", "COUNT", "COUNTA", "COUNTBLANK", "DISTINCTCOUNT"):
        return "int"
    if agg in ("SUM", "MIN", "MAX") and c_type == "whole_number":
        return "int"
    return "double"


def _plan_parts(
    expression: str,
    *,
    filter_context: tuple[str, ...],
    blocked_columns: tuple[tuple[str, str], ...],
    home_table: str,
    tables: Mapping[str, Mapping[str, str]],
    store_tables: Mapping[str, str],
    column_meta: Mapping[tuple[str, str], ColumnMeta],
    measures: Mapping[str, str] | None,
    source_kind: str,
    overrides: Mapping[str, Any] | None,
) -> _PlanParts | Refusal:
    overrides = dict(overrides or {})
    max_digits = {col: meta.digits for (_, col), meta in column_meta.items()}
    decision = classify_measure(
        expression,
        home_table=home_table,
        tables=tables,
        measures=measures,
        source_kind=source_kind,
        max_digits=max_digits or None,
    )
    if (overrides.get("visual_nonblank") or overrides.get("numeric_distinct")) and decision.reasons == (REASON_DISTINCTCOUNT_NUMERIC,):
        # a Distinct count of a number column, asked by the app (a visual or, with numeric_distinct, a measure)
        decision = WhitelistDecision(True, home_table, "DISTINCTCOUNT", ())
    if not decision.allowed:
        return Refusal("; ".join(decision.reasons) or "refused by the whitelist")
    if source_kind == "parquet":
        return Refusal(PARQUET_PLAN_REASON)
    if decision.table is None or decision.shape is None:
        return Refusal("the whitelist gave no table")
    physical = next((p for t, p in store_tables.items() if t.casefold() == decision.table.casefold()), None)
    if physical is None:
        return Refusal(f"no store table for '{decision.table}'")
    try:
        measures_norm = {name.casefold(): body for name, body in (measures or {}).items()}
        flat = _flatten_measure(expression, measures_norm)
        if isinstance(flat, Refusal):
            return flat
        base, predicates = flat
        # ALL / REMOVEFILTERS (S3.2 T1b): clears drop the OUTER slicers on the columns they name; the measure's own
        # filter arguments stay (they are in `predicates`). The mix rule below sees the dropped slicers too.
        predicates, clears, clear_problems = split_clear_arguments(
            tuple(predicates), decision.table.casefold(), {c.casefold() for c in tables[decision.table]}
        )
        if clear_problems:
            return Refusal(clear_problems[0])
        planner = _Planner(home_table, tables, column_meta, overrides)
        predicate_nodes = list(predicates)
        own_columns = own_predicate_columns(tuple(predicates), planner)
        row_parts = [item for item in filter_context if isinstance(item, RowCondition)]
        filter_context = tuple(item for item in filter_context if not isinstance(item, RowCondition))
        cleared_rows: list[Any] = []
        for row in row_parts:
            cleared = any(kind == "all" or col == row.column.casefold() for kind, col in clears)
            if cleared:  # ALL(c) drops the pick, so it does not matter that the formula also uses c (OI-755)
                cleared_rows.append(row)
            elif (row.table.casefold(), row.column.casefold()) in own_columns:
                return Refusal(REASON_SLICER_SAME_COLUMN)
        row_parts = [row for row in row_parts if row not in cleared_rows]
        # a slicer on the field the chart is grouped by only chooses rows too (not when the formula uses the column)
        blocked = {(t.casefold(), c.casefold()) for t, c in blocked_columns} - set(own_columns)
        on_group: list[Any] = []
        kept: list[str] = []
        for text in filter_context:
            found = own_predicate_columns((parse_expression(text),), planner) if text.strip() else []
            if found and set(found) <= blocked:
                on_group.append(parse_expression(text))
            else:
                kept.append(text)
        filter_context = tuple(kept)
        original_context = tuple(filter_context)
        # Validate the ORIGINAL filter context first, so a slicer the whitelist refuses is refused even when ALL clears it.
        # Own-column blocking is not applied here: a slicer on a column the clear drops is legal; the post-clear check
        # below still blocks the own-column slicers that survive.
        if original_context:
            o_decision = classify_filter_context(
                original_context,
                home_table=decision.table,
                tables=tables,
                source_kind=source_kind,
                max_digits=max_digits or None,
                blocked_columns=list(blocked_columns),
            )
            if not o_decision.allowed:
                return Refusal("; ".join(o_decision.reasons) or "filter context refused by the whitelist")
        filter_context, _dropped_context, clear_refusal = clear_context(filter_context, clears, decision.table.casefold())
        if clear_refusal:
            return Refusal(clear_refusal)
        all_context_nodes = [parse_expression(text) for text in original_context if text.strip()] if clears else []
        dropped_outer = bool(_dropped_context or cleared_rows)
        if filter_context:
            f_decision = classify_filter_context(
                filter_context,
                home_table=decision.table,
                tables=tables,
                source_kind=source_kind,
                max_digits=max_digits or None,
                blocked_columns=[*own_columns, *blocked_columns],
            )
            if not f_decision.allowed:
                return Refusal("; ".join(f_decision.reasons) or "filter context refused by the whitelist")
            if len(predicates) + len(filter_context) > MAX_PREDICATES:
                return Refusal(REASON_CAP_PREDICATES)
            predicate_nodes.extend(parse_expression(text) for text in filter_context)
        if clears:
            mix = in_mix_reason([*predicate_nodes, *all_context_nodes], tables, home_table)
        elif filter_context:
            mix = in_mix_reason(predicate_nodes, tables, home_table)
        else:
            mix = None
        if mix:
            return Refusal(mix)
        where_parts: list[str] = [f"({row.sql})" for row in row_parts]
        for predicate in [*predicate_nodes, *on_group]:
            sql = planner.predicate(predicate)
            if isinstance(sql, Refusal):
                return sql
            where_parts.append(f"({sql})")
        if not (isinstance(base, tuple) and base and base[0] == "call"):
            return Refusal("unsupported base expression")
        agg = base[1]
        if (
            agg == "COUNTROWS"
            and len(base[2]) == 1
            and isinstance(base[2][0], tuple)
            and len(base[2][0]) == 3
            and base[2][0][0] == "call"
            and base[2][0][1] == "FILTER"
        ):
            filter_pred = base[2][0][2][1]
            pred_sql = planner.predicate(filter_pred)
            if isinstance(pred_sql, Refusal):
                return pred_sql
            if isinstance(filter_pred, tuple) and filter_pred[0] == "in":
                ctor = filter_pred[2]
                if any(str(item[1]).strip() == "" for item in ctor[1]):
                    resolved_in = planner.resolve(filter_pred[1])
                    if isinstance(resolved_in, Refusal):
                        return resolved_in
                    pred_sql = f"(NULLIF({trim_sql(quote_identifier(resolved_in.column))}, '') IS NOT NULL AND ({pred_sql}))"
            where_parts.append(f"({pred_sql})")
        def physical_of(table_name: str) -> str | None:
            return next((p for t, p in store_tables.items() if t.casefold() == table_name.casefold()), None)

        in_guards: list[tuple[str, str]] = []
        # A text IN also makes every text-equality column of the plan matter: the engine's behaviour for the
        # pair depends on the DATA of the equality column (Kelvin sign, ligatures, micro sign), not on the literal.
        for in_table, in_column in [*planner.in_columns, *(planner.eq_columns if planner.has_in else [])]:
            in_physical = physical_of(in_table)
            if in_physical is None:
                return Refusal(f"no store table for '{in_table}'")
            if (in_physical, in_column) not in in_guards:
                in_guards.append((in_physical, in_column))
        date_guards: list[tuple[str, str]] = []
        decimal_stamps: list[tuple[Any, ...]] = []
        date_refs = list(planner.date_columns)

        def register_decimal(table_name: str, col_name: str, meta: ColumnMeta | None) -> int | Refusal:
            if meta is None:
                return Refusal(f"no decimal metadata for column '{col_name}'")
            if not meta.exact:
                return Refusal(REASON_DECIMAL_NOT_EXACT)
            col_int = meta.digits if meta.int_digits is None else meta.int_digits
            if meta.scale > MAX_DECIMAL_TOTAL or col_int + meta.scale > MAX_DECIMAL_TOTAL:
                return Refusal(REASON_DECIMAL_PRECISION)
            phys = physical_of(table_name)
            if phys is None:
                return Refusal(f"no store table for '{table_name}'")
            stamp = (phys, col_name, meta.scale, meta.digits, meta.int_digits, meta.exact)
            if stamp not in decimal_stamps:
                decimal_stamps.append(stamp)
            return meta.scale

        for dec_table, dec_column, dec_meta in planner.decimal_columns:
            reg = register_decimal(dec_table, dec_column, dec_meta)
            if isinstance(reg, Refusal):
                return reg
        where_clause = ("WHERE " + _AND_JOIN.join(where_parts)) if where_parts else ""
        col: str | None = None
        c_type: str | None = None
        scale = 4
        raw_scale = 4
        iter_expr: tuple[Any, ...] | None = None
        iter_cols: list[tuple[str, str, int]] = []
        iter_row_kind = "double"
        num_kind = "double"
        signed_zero_possible = agg == "MEDIAN"
        if agg in ITERATOR_FUNCTIONS:
            iter_expr = base[2][1]
            seen_cols: dict[str, tuple[str, str, int]] = {}
            for t_name, c_name in _collect_references(iter_expr):
                c_fold = c_name.casefold()
                if c_fold in seen_cols:
                    continue
                resolved = planner.resolve(("reference", t_name, c_name))
                if isinstance(resolved, Refusal):
                    return resolved
                col_scale = 4
                if resolved.col_type == "decimal_number":
                    reg = register_decimal(resolved.table, resolved.column, planner.meta_for(resolved))
                    if isinstance(reg, Refusal):
                        return reg
                    col_scale = reg
                seen_cols[c_fold] = (resolved.column, resolved.col_type, col_scale)
                iter_cols.append(seen_cols[c_fold])
            tables_norm = {t.casefold(): {c.casefold(): ty for c, ty in cols.items()} for t, cols in tables.items()}
            tables_orig = {t.casefold(): t for t in tables}
            computed_kind = row_expr_kind(iter_expr, tables_norm, tables_orig, decision.table.casefold(), measures_norm)
            if computed_kind is None:
                return Refusal("unsupported iterator row expression")
            iter_row_kind = computed_kind
            num_kind = "double" if agg == "AVERAGEX" else iter_row_kind
            signed_zero_possible = iter_row_kind == "double"
        elif agg != "COUNTROWS":
            resolved = planner.resolve(base[2][0])
            if isinstance(resolved, Refusal):
                return resolved
            col, c_type = quote_identifier(resolved.column), resolved.col_type
            if c_type == "decimal_number":
                dec_meta = planner.meta_for(resolved)
                reg = register_decimal(resolved.table, resolved.column, dec_meta)
                if isinstance(reg, Refusal):
                    return reg
                scale = reg
                assert dec_meta is not None
                raw_scale = dec_meta.scale if dec_meta.raw_scale is None else dec_meta.raw_scale
            elif c_type == "date":
                date_refs.append((resolved.table, resolved.column))
        if agg not in ITERATOR_FUNCTIONS:
            num_kind = _number_kind(agg, c_type)
        for date_table, date_column in date_refs:
            date_physical = physical_of(date_table)
            if date_physical is None:
                return Refusal(f"no store table for '{date_table}'")
            if (date_physical, date_column) not in date_guards:
                date_guards.append((date_physical, date_column))
    except MeasureError as exc:
        return Refusal(str(exc))
    return _PlanParts(
        table=decision.table,
        shape=decision.shape,
        t_q=quote_identifier(physical),
        agg=agg,
        col=col,
        c_type=c_type,
        scale=scale,
        where_clause=where_clause,
        in_guards=tuple(in_guards),
        value_type="date" if agg in ("MIN", "MAX") and c_type == "date" else "number",
        overrides=overrides,
        own_columns=tuple(dict.fromkeys(own_columns)),
        has_in=planner.has_in,
        physical=physical,
        date_guards=tuple(date_guards),
        decimal_stamps=tuple(decimal_stamps),
        num_kind=num_kind,
        clears=tuple(clears),
        dropped_outer=dropped_outer,
        signed_zero_possible=signed_zero_possible,
        iter_expr=iter_expr,
        iter_cols=tuple(iter_cols),
        iter_row_kind=iter_row_kind,
        raw_scale=raw_scale,
    )


def _iter_col_selects(cols: tuple[tuple[str, str, int], ...], alias_prefix: str = "") -> str:
    parts: list[str] = []
    for col_name, col_type, col_scale in cols:
        c_q = quote_identifier(col_name)
        ref = f"{alias_prefix}.{c_q}" if alias_prefix else c_q
        if col_type == "whole_number":
            parts.append(f"TRY_CAST(NULLIF({number_cell_sql(ref)}, '') AS HUGEINT)")
        else:
            parts.append(f"TRY_CAST(NULLIF({number_cell_sql(ref)}, '') AS DECIMAL(38, {col_scale}))")
    return ", ".join(parts)


def _build_iter_measure(parts: _PlanParts) -> tuple[str, str, _IterSpec]:
    assert parts.iter_expr is not None
    expr = parts.iter_expr
    col_map = {c[0].casefold(): c for c in parts.iter_cols}
    risky_zero = _has_risky_zero_product(expr)
    if not parts.iter_cols:
        sql_text = f"SELECT COUNT(*) FROM {parts.t_q} {parts.where_clause}"
        spec = _IterSpec(parts.agg, expr, parts.iter_row_kind, (), risky_zero=risky_zero)
        return "iter_const", sql_text, spec
    if _has_nonzero_divide(expr):
        col_selects = _iter_col_selects(parts.iter_cols)
        sql_text = f"SELECT {col_selects} FROM {parts.t_q} {parts.where_clause} ORDER BY {STORE_ORDER_COLUMN}"
        spec = _IterSpec(parts.agg, expr, parts.iter_row_kind, parts.iter_cols, risky_zero=risky_zero)
        return "iter_divide", sql_text, spec
    if parts.iter_row_kind == "int":
        row_sql = _row_expr_to_int64_sql(expr, col_map)
        sql_text = f"SELECT SUM({row_sql}), COUNT({row_sql}) FROM {parts.t_q} {parts.where_clause}"
        spec = _IterSpec(parts.agg, expr, "int", parts.iter_cols, risky_zero=risky_zero)
        return "iter_int", sql_text, spec
    dbl_sql = _row_expr_to_double_sql(expr, col_map)
    sql_text = (
        f"SELECT SUM(({dbl_sql}) ORDER BY {STORE_ORDER_COLUMN}), COUNT({dbl_sql}), "
        f"COUNT(CASE WHEN isnan({dbl_sql}) THEN 1 END) FROM {parts.t_q} {parts.where_clause}"
    )
    col_selects = _iter_col_selects(parts.iter_cols)
    non_null_where = f"{parts.where_clause} AND" if parts.where_clause else "WHERE"
    single_sql = f"SELECT {col_selects} FROM {parts.t_q} {non_null_where} ({dbl_sql}) IS NOT NULL LIMIT 1"
    spec = _IterSpec(parts.agg, expr, "double", parts.iter_cols, single_sql=single_sql, risky_zero=risky_zero)
    return "iter_double", sql_text, spec


def plan_measure(
    expression: str,
    *,
    home_table: str,
    tables: Mapping[str, Mapping[str, str]],
    store_tables: Mapping[str, str],
    column_meta: Mapping[tuple[str, str], ColumnMeta],
    measures: Mapping[str, str] | None = None,
    source_kind: str = "csv",
    overrides: Mapping[str, Any] | None = None,
    filter_context: tuple[str, ...] = (),
) -> MeasurePlan | Refusal:
    """Plan one measure expression on the store, or refuse. Never raises for a bad expression.

    `tables` is {table: {column: type}} as classify_measure takes it, `store_tables` {table: physical store
    table name}, `column_meta` {(table, column): ColumnMeta} from column_decimal_meta. Anything the whitelist
    refuses is a Refusal with the reasons joined; no SQL is built for it. `filter_context` is a tuple of DAX
    predicate strings (slicers): the value is that of CALCULATE(<measure>, <own predicates>, <context>), all ANDed;
    a context column that the measure itself filters is refused.

    An arithmetic measure (+ - * / unary minus, DIVIDE over totals) gives an ArithPlan: one plan per distinct total,
    combined by dax_arith (the engine's own rules).
    """
    arith = _arith_parse(expression, home_table, tables, column_meta, measures, source_kind)
    if arith is not None:
        if isinstance(arith, Refusal):
            return arith
        built: list[MeasurePlan] = []
        for leaf in arith.leaves:
            leaf_plan = plan_measure(
                leaf.text, home_table=home_table, tables=tables, store_tables=store_tables, column_meta=column_meta,
                measures=measures, source_kind=source_kind, overrides=overrides, filter_context=filter_context,
            )
            if isinstance(leaf_plan, Refusal):
                return leaf_plan
            if not isinstance(leaf_plan, MeasurePlan):
                return Refusal(dax_arith.REASON_ARITH_LEAF)
            if leaf_plan.value_type == "date":
                return Refusal(dax_arith.REASON_ARITH_DATE)
            built.append(leaf_plan)
        return ArithPlan(
            tree=arith.tree, leaf_plans=tuple(built), table=built[0].table,
            untyped=tuple(leaf.unknown for leaf in arith.leaves),
            min_max=tuple(leaf.min_max or plan.signed_zero_possible for leaf, plan in zip(arith.leaves, built)),
            read_tables=_physical_read_tables(tuple(plan.table for plan in built), store_tables),
        )
    parts = _plan_parts(
        expression,
        filter_context=tuple(filter_context),
        blocked_columns=(),
        home_table=home_table,
        tables=tables,
        store_tables=store_tables,
        column_meta=column_meta,
        measures=measures,
        source_kind=source_kind,
        overrides=overrides,
    )
    if isinstance(parts, Refusal):
        return parts
    iter_spec: _IterSpec | None = None
    legacy_decimal = bool(parts.overrides.get("m8_decimal_double") or parts.overrides.get("m8_prime_decimal_double"))
    legacy_whole = bool(parts.overrides.get("m4_whole_double"))
    if parts.agg in ITERATOR_FUNCTIONS:
        kind, sql_text, iter_spec = _build_iter_measure(parts)
    elif parts.agg == "SUM" and parts.c_type == "decimal_number" and not legacy_decimal:
        # The engine sums in a 28-digit Decimal context (measures.py:26661): the guard checks the abs sum (see _decimal_sum_28)
        cast_c = f"TRY_CAST(NULLIF({number_cell_sql(parts.col)}, '') AS DECIMAL(38, {parts.scale}))"
        sql_text = f"SELECT SUM({cast_c}), COUNT({cast_c}), SUM(ABS({cast_c})) FROM {parts.t_q} {parts.where_clause}"
        kind = "decimal_sum"
    elif parts.agg == "AVERAGE" and parts.c_type == "decimal_number" and not parts.overrides.get("csv_avg_scale_3"):
        cast_c = f"TRY_CAST(NULLIF({number_cell_sql(parts.col)}, '') AS DECIMAL(38, {parts.scale}))"
        sql_text = f"SELECT SUM({cast_c}), COUNT({cast_c}), SUM(ABS({cast_c})) FROM {parts.t_q} {parts.where_clause}"
        kind = "decimal_average"
    elif parts.agg == "SUM" and parts.c_type == "whole_number" and not legacy_whole:
        built = aggregate_sql(
            parts.agg, parts.col, parts.c_type, parts.where_clause, parts.scale,
            t_q=parts.t_q, is_parquet=False, overrides=parts.overrides,
        )
        if not isinstance(built, str):
            return built if isinstance(built, Refusal) else Refusal("no SQL for SUM")
        sql_text = built
        kind = "whole_sum"
    elif parts.agg == "MEDIAN":
        if parts.c_type == "decimal_number":
            cast_c = f"TRY_CAST(NULLIF({number_cell_sql(parts.col)}, '') AS DECIMAL(38, {parts.scale}))"
        else:
            cast_c = f"TRY_CAST(NULLIF({number_cell_sql(parts.col)}, '') AS HUGEINT)"
        # the two middle values of the non-blank sorted column and the count; the engine's arithmetic runs in Python
        sql_text = (
            f"WITH v AS (SELECT {cast_c} AS x FROM {parts.t_q} {parts.where_clause}), "
            "nv AS (SELECT x FROM v WHERE x IS NOT NULL), "
            "c AS (SELECT COUNT(*) AS n FROM nv), "
            "r AS (SELECT x, row_number() OVER (ORDER BY x) - 1 AS i FROM nv) "
            "SELECT (SELECT x FROM r WHERE i = (SELECT (n - 1) // 2 FROM c)), "
            "(SELECT x FROM r WHERE i = (SELECT n // 2 FROM c)), (SELECT n FROM c)"
        )
        kind = "median"
    elif parts.agg == "AVERAGE":
        cast_c = average_cast_sql(parts.col or "", parts.c_type, parts.scale, False, parts.overrides)
        sql_text = f"SELECT SUM({cast_c}), COUNT({cast_c}) FROM {parts.t_q} {parts.where_clause}"
        kind = "average"
    else:
        built = aggregate_sql(
            parts.agg, parts.col, parts.c_type, parts.where_clause, parts.scale,
            t_q=parts.t_q, is_parquet=False, overrides=parts.overrides,
        )
        if not isinstance(built, str):
            return built if isinstance(built, Refusal) else Refusal(f"no SQL for {parts.agg}")
        sql_text = built
        kind = "scalar"
    return MeasurePlan(
        kind=kind,
        sql=sql_text,
        table=parts.table,
        shape=parts.shape,
        value_type=parts.value_type,
        overrides=parts.overrides,
        in_guards=parts.in_guards,
        date_guards=parts.date_guards,
        decimal_stamps=parts.decimal_stamps,
        num_kind=parts.num_kind,
        signed_zero_possible=parts.signed_zero_possible,
        iter_spec=iter_spec,
        raw_scale=parts.raw_scale,
    )


def _arith_parse(
    expression: str,
    home_table: str,
    tables: Mapping[str, Mapping[str, str]],
    column_meta: Mapping[tuple[str, str], ColumnMeta],
    measures: Mapping[str, str] | None,
    source_kind: str,
) -> dax_arith.ArithParse | Refusal | None:
    """None when the expression is not an arithmetic measure; the parse when it is; a Refusal when it must not be planned.

    The whitelist decides (shape "ARITH"); a refused expression falls through to the ordinary path, which reports
    the same reasons.
    """
    max_digits = {col: meta.digits for (_, col), meta in column_meta.items()}
    decision = classify_measure(
        expression, home_table=home_table, tables=tables, measures=measures, source_kind=source_kind,
        max_digits=max_digits or None,
    )
    if not (decision.allowed and decision.shape == "ARITH"):
        return None
    forbidden_names = {
        *(str(t).casefold() for t in tables),
        *(str(c).casefold() for cols in tables.values() for c in cols),
    }
    try:
        parsed = dax_arith.parse_arith(parse_expression(expression), measures, forbidden_names=forbidden_names)
    except MeasureError as exc:
        return Refusal(str(exc))
    if not parsed.ok or not parsed.leaves:
        return Refusal("; ".join(parsed.reasons) or dax_arith.REASON_ARITH_LEAF)
    if source_kind == "parquet":
        return Refusal(PARQUET_PLAN_REASON)
    return parsed


# Test seam (inert by default): called once, between the first and the second leaf query of an arithmetic plan.
# A test appends rows here to show that a change between two statements is refused as stale (never a mixed value).
ARITH_BETWEEN_LEAF_QUERIES: Callable[[], None] | None = None


def _physical_read_tables(logical: tuple[str, ...], store_tables: Mapping[str, str]) -> tuple[str, ...]:
    """The physical store table names (store_tables maps a model table to its store table) of the plans' tables."""
    physical: set[str] = set()
    for name in logical:
        match = next((p for t, p in store_tables.items() if t.casefold() == name.casefold()), None)
        physical.add(match if match is not None else name)
    return tuple(sorted(physical))


def _arith_table_versions(store: Any, read_tables: tuple[str, ...]) -> tuple[tuple[str, int, bool], ...]:
    """The change token (store.table_version, the same stamp the request manager uses) of every table a plan reads, and
    whether an append to it is committing right now (store.table_writing; a store without it counts as not writing)."""
    writing = getattr(store, "table_writing", None)
    return tuple((name, store.table_version(name), bool(writing(name)) if writing is not None else False) for name in read_tables)


def _arith_tables_changed(before: tuple[tuple[str, int, bool], ...], after: tuple[tuple[str, int, bool], ...]) -> bool:
    """True when a table moved between the two reads, or was being written at the first one (rows can land unnoticed)."""
    return after != before or any(writing for _, _, writing in before)


@dataclass(frozen=True)
class ArithPlan:
    """An arithmetic measure: one MeasurePlan per distinct total and the tree that combines them (dax_arith).

    Every total runs its own plan (its own guards, stamps and refusals, unchanged; the first Refusal wins), is turned
    into a Num of the kind its plan carries, and the tree is evaluated by the engine's own rules. Nothing is cached
    between executes. A whole-number total outside the signed 64 bit range is refused: the combiner is the engine's
    only inside that range.
    """

    tree: tuple[Any, ...]
    leaf_plans: tuple[MeasurePlan, ...]
    table: str
    shape: str = "ARITH"
    untyped: tuple[bool, ...] = ()  # per total: CALCULATE([measure], ...), which has no static type in the engine
    min_max: tuple[bool, ...] = ()  # per total: a MIN or MAX of a column (a zero divisor of that kind is refused at execute)
    read_tables: tuple[str, ...] = ()  # physical store tables the totals read: their change tokens are checked per execute

    grouped = False

    def execute(self, store: Any) -> Decimal | Refusal | None:
        values: list[dax_arith.Num] = []
        before = _arith_table_versions(store, self.read_tables)
        for index, plan in enumerate(self.leaf_plans):
            result = plan.execute(store)
            if isinstance(result, Refusal):
                return result
            if index == 0 and ARITH_BETWEEN_LEAF_QUERIES is not None:
                ARITH_BETWEEN_LEAF_QUERIES()
            untyped = index < len(self.untyped) and self.untyped[index]
            flagged = index < len(self.min_max) and self.min_max[index]
            values.append(dax_arith.Num("unknown" if untyped else plan.num_kind, result, flagged))  # type: ignore[arg-type]
        if _arith_tables_changed(before, _arith_table_versions(store, self.read_tables)):
            return Refusal(REASON_PLAN_STALE)  # a table changed between the statements: the totals are not one time
        if not all(dax_arith.leaf_value_in_range(value) for value in values):
            return Refusal(dax_arith.REASON_ARITH_WHOLE_BEYOND_64)
        try:
            return dax_arith.bare_result(dax_arith.evaluate(self.tree, values).value)
        except dax_arith.ArithUnsupported as exc:
            return Refusal(exc.reason)


# ==============================================================================
# SECTION: GROUP-BY PLANNER (Stage C1b2): one visual axis column, the way a visual shows it
# ==============================================================================

REASON_GROUP_NON_ASCII_SPACE = (
    "the group-by column holds a non-ASCII whitespace cell; the engine treats it as blank in a key filter"
)
# Every BMP character that str.isspace accepts and that is not ASCII, as a regular expression class body
NON_ASCII_SPACE_CLASS = "".join(f"\\x{{{c:X}}}" for c in range(0x80, 0x10000) if chr(c).isspace())
REASON_GROUP_BY_SHAPE = "group_by must be one (table, column) pair"
REASON_GROUP_OWN_FILTER = (
    "the group-by column is also filtered by the measure: DAX replaces the outer filter, not checked yet"
)
REASON_GROUP_BY_TYPE = "group-by is only on text, date and boolean columns"
GROUP_BLANK_KEY = ""


@dataclass(frozen=True)
class GroupByPlan:
    """One GROUP BY SELECT and the rule that turns its rows into [(key text, value)] in SQL order.

    kind is "scalar" (rows are (key, value)) or "average" (rows are (key, sum, count)).
    """

    kind: str
    sql: str
    table: str
    shape: str
    group_column: str
    group_type: str
    value_type: str = "number"
    overrides: Mapping[str, Any] | None = field(default=None, compare=False, repr=False)
    in_guards: tuple[tuple[str, str], ...] = ()
    space_guards: tuple[tuple[str, str], ...] = ()
    refuse_fold_keys: bool = False
    date_guards: tuple[tuple[str, str], ...] = ()
    decimal_stamps: tuple[tuple[Any, ...], ...] = ()
    num_kind: str = "double"
    signed_zero_possible: bool = False
    iter_spec: _IterSpec | None = field(default=None, compare=False, repr=False)
    raw_scale: int = 4

    grouped = True

    def execute(self, store: Any) -> list[tuple[str, Decimal | dax_dates.DaxDateTime | None]] | Refusal:
        """Run the guard queries on every execute, then the GROUP BY.

        Keys are the strings the engine shows for VALUES(). A text group column holding a non-ASCII whitespace
        cell is refused: the engine's key filter `col = ""` also selects those cells, the store keeps them apart.
        A table dropped after planning makes a guard query fail: that is a stale plan (Refusal); any other store
        error propagates.
        """
        try:
            for guard in self.space_guards:
                t_q, c_q = quote_identifier(guard[0]), quote_identifier(guard[1])
                rows = table_fact(store, guard[0],
                    f"SELECT EXISTS (SELECT 1 FROM {t_q} WHERE regexp_matches({c_q}, '[{NON_ASCII_SPACE_CLASS}]'))"
                )
                if rows and rows[0][0]:
                    return Refusal(REASON_GROUP_NON_ASCII_SPACE)
        except StoreError as exc:
            if is_missing_table_error(exc):
                return Refusal(REASON_PLAN_STALE)
            raise
        refused = run_plan_guards(
            store, in_guards=self.in_guards, date_guards=self.date_guards, decimal_stamps=self.decimal_stamps
        )
        if refused is not None:
            return refused
        try:
            raw_rows = store.execute(self.sql)
        except StoreError as exc:
            if is_hugeint_overflow(exc):
                return Refusal(REASON_DECIMAL_OVERFLOW)
            raise
        out: list[tuple[str, Decimal | dax_dates.DaxDateTime | None]] = []
        if self.kind == "iter_const":
            assert self.iter_spec is not None
            for row in raw_rows:
                key = "" if row[0] is None else str(row[0])
                value = _eval_iter_const(self.iter_spec, int(row[1] or 0))
                if isinstance(value, Refusal):
                    return value
                out.append((key, value))
        elif self.kind == "iter_int":
            assert self.iter_spec is not None
            for row in raw_rows:
                key = "" if row[0] is None else str(row[0])
                out.append((key, _eval_iter_int(self.iter_spec.agg, row[1], row[2])))
        elif self.kind == "iter_double":
            assert self.iter_spec is not None
            singles: dict[Any, Decimal | None] = {}
            if any(row[3] == 1 and row[4] == 0 for row in raw_rows):
                by_group: dict[Any, list[tuple[Any, ...]]] = {}
                for srow in store.execute(self.iter_spec.single_sql):
                    by_group.setdefault(_hashable_group(srow[0]), []).append(srow[1:])
                for grp, grows in by_group.items():
                    sval = _eval_iter_rows(self.iter_spec, grows)
                    if isinstance(sval, Refusal):
                        return sval
                    singles[grp] = sval
            for row in raw_rows:
                key = "" if row[0] is None else str(row[0])
                grp = _hashable_group(row[1])
                if row[3] == 1 and row[4] == 0 and grp in singles:
                    value = singles[grp]
                else:
                    value = _eval_iter_double(self.iter_spec, row[2], row[3], row[4])
                    if isinstance(value, Refusal):
                        return value
                out.append((key, value))
        elif self.kind == "iter_divide":
            assert self.iter_spec is not None
            current_grp: Any = object()
            current_key = ""
            group_rows: list[tuple[Any, ...]] = []
            for row in raw_rows:
                grp = _hashable_group(row[1])
                if grp != current_grp or type(grp) is not type(current_grp):
                    if group_rows:
                        value = _eval_iter_rows(self.iter_spec, group_rows)
                        if isinstance(value, Refusal):
                            return value
                        out.append((current_key, value))
                    current_grp = grp
                    current_key = "" if row[0] is None else str(row[0])
                    group_rows = []
                group_rows.append(row[2:])
            if group_rows:
                value = _eval_iter_rows(self.iter_spec, group_rows)
                if isinstance(value, Refusal):
                    return value
                out.append((current_key, value))
        else:
            for row in raw_rows:
                key = "" if row[0] is None else str(row[0])
                if self.kind == "average":
                    divide = StoreResultLayer.divide_ratio if (self.overrides or {}).get("gb_avg_float") else StoreResultLayer.divide
                    value = divide(row[1], row[2], overrides=dict(self.overrides or {}))
                elif self.kind in ("decimal_sum", "decimal_average"):
                    value = _decimal_sum_28(
                        row[1], row[2], row[3], self.raw_scale, self.kind == "decimal_average", dict(self.overrides or {})
                    )
                    if isinstance(value, Refusal):
                        return value
                elif self.kind == "median":
                    value = _eval_median(row[1], row[2], row[3])
                elif self.kind == "whole_sum":
                    value = convert_result(row[1], self.value_type)
                    if isinstance(value, Decimal) and abs(value) >= Decimal(10) ** 28:
                        return Refusal(REASON_DECIMAL_28_DIGITS)
                else:
                    value = convert_result(row[1], self.value_type)
                out.append((key, value))
        if self.refuse_fold_keys and any(_in_item_folds_differently(key) for key, _ in out):
            return Refusal(REASON_IN_FOLD_EQ_MIX)
        return out


def _hashable_group(value: Any) -> Any:
    return tuple(value.values()) if isinstance(value, dict) else value


GROUP_DATE_GRAINS = ("year", "quarter", "month", "day")


def group_dictionary_sql(physical: str, column: str) -> str:
    """(folded value, spelling) of one text column over the WHOLE table, the spelling the one-column group-by shows."""
    g_col = quote_identifier(column)
    fold = fold_sql(g_col)
    return (
        f"SELECT {fold} AS g, {first_spelling_expr_sql(g_col, STORE_ORDER_COLUMN)} AS k "
        f"FROM {quote_identifier(physical)} GROUP BY {fold}"
    )


def boolean_dictionary_sql(physical: str, column: str) -> str:
    """(TRUE / FALSE group, spelling) of one yes/no column over the WHOLE table: the first cell text of each group, which
    is what the in-memory path shows (OI-264)."""
    g_col = quote_identifier(column)
    flag = _group_key_sql(g_col, "boolean", STORE_ORDER_COLUMN, {})[0]
    return (
        f"SELECT {flag} AS g, {first_spelling_expr_sql(g_col, STORE_ORDER_COLUMN)} AS k "
        f"FROM {quote_identifier(physical)} GROUP BY {flag}"
    )


# UX30: a cell whose number text is the cell without its closing zeros: digits, one point, at least 0.0001, below 1e15, and 0
_PLAIN_NUMBER = r"0(\.0*)?|-?[1-9][0-9]{0,14}(\.[0-9]*)?|-?0\.0{0,3}[1-9][0-9]*"
NUMBER_ODD_CELLS_MAX = 1_000_000


class NumberGrain(str):
    """The group grain "number" of a column that needs the number rule, with the cells SQL cannot write itself: `odd`
    is (cells, their number texts), each joined as one text."""

    odd: tuple[str, str] | None = None

    def __new__(cls, odd: tuple[str, str] | None) -> "NumberGrain":
        grain = super().__new__(cls, "number")
        grain.odd = odd
        return grain

    def __eq__(self, other: object) -> bool:
        return self.odd == other.odd if isinstance(other, NumberGrain) else str.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)

    __hash__ = str.__hash__


def _number_text_sql(g_col: str, odd: tuple[str, str] | None = None) -> str:
    """UX30 (number_rule): the one SQL form of the text of a cell's number. A plain cell loses its closing zeros here; any
    other cell takes the answer number_rule.py gave for it (`odd`), or stays as it is."""
    rest = g_col
    if odd is not None:
        rest = (
            f'COALESCE((SELECT "__m"."__t" FROM (SELECT unnest(string_split({odd[0]}, chr(31))) AS "__k", '
            f'unnest(string_split({odd[1]}, chr(31))) AS "__t") AS "__m" WHERE "__m"."__k" = {g_col}), {g_col})'
        )
    plain = number_cell_sql(g_col)  # a well-formed comma cell needs no lookup, however many there are
    return (
        f"CASE WHEN regexp_full_match({plain}, '{_PLAIN_NUMBER}') THEN CASE WHEN strpos({g_col}, '.') > 0 "
        f"THEN rtrim(rtrim({plain}, '0'), '.') ELSE {plain} END ELSE {rest} END"
    )


@functools.lru_cache(maxsize=8)
def _odd_number_cells(cells: tuple[str, ...]) -> tuple[bool, tuple[tuple[str, str], ...]]:
    """(one of them is exponent text or a zero with a minus, (cell, number text) of those written otherwise)."""
    marked, pairs = False, []
    for cell in cells:
        number = number_rule.number_of(cell)
        if number is None:
            continue
        marked = marked or "," in cell or "e" in cell or "E" in cell or (not number and cell.lstrip().startswith("-"))
        text = number_rule.number_text(number)
        if text != cell:
            pairs.append((cell, text))
    return marked, tuple(pairs)


def number_grain(store: Any, physical: str, column: str) -> NumberGrain | None:
    """UX30: the grain of a number column over the WHOLE table: NumberGrain when it needs the number rule (one number
    written in two ways, exponent text, or a zero with a minus), None when it does not. ValueError: a sentence for the
    user, when the column cannot be grouped."""
    g_col, table = quote_identifier(column), quote_identifier(physical)
    found = table_fact(store, physical, (
        f"SELECT DISTINCT {g_col} FROM {table} WHERE {g_col} IS NOT NULL "
        f"AND NOT regexp_full_match({number_cell_sql(g_col)}, '{_PLAIN_NUMBER}') LIMIT {NUMBER_ODD_CELLS_MAX + 1}"))
    if len(found) > NUMBER_ODD_CELLS_MAX:
        raise ValueError(f"The column '{column}' holds more than {NUMBER_ODD_CELLS_MAX:,} numbers written in unusual "
                         "ways, so a large table cannot group them.")
    marked, pairs = _odd_number_cells(tuple(str(cell) for (cell,) in found))
    odd = None
    if pairs:
        cells = _text_literal(chr(31).join(cell for cell, _ in pairs))
        texts = _text_literal(chr(31).join(text for _, text in pairs))
        if cells is None or texts is None or any(chr(31) in cell for cell, _ in pairs):
            raise ValueError(f"The column '{column}' holds a cell a large table cannot name, so it cannot group it.")
        odd = (cells, texts)
    if not marked:  # a comma cell alone needs the rule: its number is not its text
        marked = bool(table_fact(store, physical, f"SELECT 1 FROM {table} WHERE {grouped_cell_sql(g_col)} LIMIT 1"))
    if not marked:
        label = _number_text_sql('"__c"', odd)
        marked = bool(table_fact(store, physical, (
            f'SELECT 1 FROM (SELECT DISTINCT {g_col} AS "__c" FROM {table} WHERE {g_col} IS NOT NULL) AS "__d" '
            f"GROUP BY {label} HAVING count(*) > 1 LIMIT 1")))
    return NumberGrain(odd) if marked else None


def _multi_group_sql(resolved: list[tuple[Any, str | None]], overrides: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """The `_group_key_sql` answer for several grouping columns (or one date grain): the group is a struct of the
    folded members, the key its JSON text. Spellings are looked up from the whole column by the caller."""
    members = []
    for index, (column, grain) in enumerate(resolved):
        if grain == "raw":
            members.append(f"c{index} := {quote_identifier(column.column)}")
            continue
        if grain == "number":
            odd = getattr(grain, "odd", None)
            members.append(f"c{index} := {_number_text_sql(quote_identifier(column.column), odd)}")
            continue
        expr = _group_key_sql(quote_identifier(column.column), column.col_type, STORE_ORDER_COLUMN, overrides)[0]
        if grain and grain.startswith("parts:"):
            # UX11.5 drill: keep only the named date parts (y, q, m, d), so "Qtr 1" of every year is one group
            kept = grain[6:]
            year = f"year({expr})" if "y" in kept else "2000"
            # a quarter stands as a month of 31 days (1, 5, 7, 10), so a kept day 31 is still a date
            month = f"month({expr})" if "m" in kept else f"[1, 5, 7, 10][quarter({expr})]" if "q" in kept else "1"
            day = f"day({expr})" if "d" in kept else "1"
            expr = f"make_date({year}, {month}, {day})"
        elif grain and grain != "day":
            expr = f"CAST(date_trunc('{grain}', {expr}) AS DATE)"
        members.append(f"c{index} := {expr}")
    group = f"struct_pack({', '.join(members)})"
    return group, f"CAST(to_json(any_value({group})) AS VARCHAR)", f"MIN({STORE_ORDER_COLUMN})", "s.o"


def _group_key_sql(g_col: str, g_type: str, order_col: str, overrides: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """(group expression, key text expression, ORDER BY of the plain form, ORDER BY of the joined form).

    The joined form (used with a filter context) reads the group keys, their order and their spelling from a
    subquery `s` over the WHOLE table (the column dictionary does not change with a slicer) and the values from a
    subquery `v` over the filtered rows.
    """
    if g_type == "text":
        spelling_row = "rowid" if overrides.get("gb_order_rowid") else order_col
        group = g_col if overrides.get("gb_no_fold") else fold_sql(g_col)
        if overrides.get("gb_no_fold"):
            key = trim_sql(g_col)
        elif overrides.get("gb_last_spelling"):
            key = f"arg_max({trim_sql(g_col)}, {order_col})"
        else:
            key = first_spelling_expr_sql(g_col, spelling_row)
        first = f"MIN({spelling_row})"
        if overrides.get("gb_order_sorted"):
            return group, key, "1", "s.k"
        if overrides.get("gb_blank_last"):
            return group, key, f"({group} = '') , {first}", "(s.g = ''), s.o"
        return group, key, first, "s.o"
    if g_type == "date":
        cast = f"TRY_CAST(NULLIF({g_col}, '') AS DATE)"
        fmt = "%m/%d/%Y" if overrides.get("gb_date_zero_pad") else "%-m/%-d/%Y"
        nulls = "NULLS LAST" if overrides.get("gb_blank_last") else "NULLS FIRST"
        return cast, f"COALESCE(strftime({cast}, '{fmt}'), '')", f"{cast} {nulls}", f"s.g {nulls}"
    cell = f"UPPER(TRIM(COALESCE({g_col}, '')))"
    # OI-264: a blank cell is its own group (first), as in memory; it is not FALSE
    flag = f"(CASE WHEN {cell} = 'TRUE' THEN 'TRUE' WHEN {cell} = '' THEN '' ELSE 'FALSE' END)"
    direction = "DESC" if overrides.get("gb_bool_true_first") else "ASC"
    return flag, flag, f"{flag} {direction}", f"s.g {direction}"


def plan_group_by(
    expression: str,
    *,
    group_by: tuple[Any, ...],
    filter_context: tuple[str, ...] = (),
    home_table: str,
    tables: Mapping[str, Mapping[str, str]],
    store_tables: Mapping[str, str],
    column_meta: Mapping[tuple[str, str], ColumnMeta],
    measures: Mapping[str, str] | None = None,
    source_kind: str = "csv",
    overrides: Mapping[str, Any] | None = None,
) -> GroupByPlan | Refusal:
    """Plan one measure grouped by ONE text, date or boolean column, or refuse. Never raises for bad input.

    The result is the visual-axis answer: one (key, value) per group in the order the engine shows
    TOCSV(VALUES(col)): text keys by first appearance after the VertiPaq fold (first-seen spelling, the blank
    key at its first-seen place), dates ascending with the blank first and `m/d/yyyy` text, booleans blank,
    FALSE, TRUE. The value per key is that of CALCULATE(<measure>, <key filter>).
    """
    # UX11.2: group_by is (table, column), or a tuple of (table, column, grain) items (grain: a date's period or None)
    several = bool(isinstance(group_by, tuple) and group_by and all(isinstance(x, tuple) and len(x) == 3 for x in group_by))
    if not several and not (isinstance(group_by, tuple) and len(group_by) == 2 and all(isinstance(x, str) for x in group_by)):
        return Refusal(REASON_GROUP_BY_SHAPE)
    overrides = dict(overrides or {})
    if overrides.get("gb_drop_filter"):
        filter_context = ()  # mutant hook, inert by default
    probe = _Planner(home_table, tables, column_meta, overrides)
    groups: list[tuple[Any, str | None]] = []
    for item in (group_by if several else ((group_by[0], group_by[1], None),)):
        resolved = probe.resolve(("reference", item[0], item[1]))
        if isinstance(resolved, Refusal):
            return resolved
        # "raw": a map's Latitude / Longitude, grouped by the stored cell text (the in-memory path tells points apart so)
        if resolved.col_type not in ("text", "date", "boolean") and item[2] not in ("raw", "number"):
            return Refusal(REASON_GROUP_BY_TYPE)
        if item[2] is not None and item[2] not in ("raw", "number") and (resolved.col_type != "date" or (item[2] not in GROUP_DATE_GRAINS and not item[2].startswith("parts:"))):
            return Refusal(REASON_GROUP_BY_SHAPE)
        groups.append((resolved, item[2]))
    resolved_group = groups[0][0]
    # ALL / REMOVEFILTERS of a column that is not a grouping column only drops the outer filters on that column
    # (OI-706). One that clears a grouping column, the whole table, or sits inside arithmetic stays refused.
    try:
        clearing = has_clear_call(parse_expression(expression), {name.casefold(): body for name, body in (measures or {}).items()})
    except MeasureError as exc:
        return Refusal(str(exc))
    arith = _arith_parse(expression, home_table, tables, column_meta, measures, source_kind)
    if arith is not None:
        if isinstance(arith, Refusal):
            return arith
        if clearing:
            return Refusal(REASON_CLEAR_GROUPED)
        return _plan_group_by_arith(
            arith, group_by=group_by, filter_context=filter_context, home_table=home_table, tables=tables,
            store_tables=store_tables, column_meta=column_meta, measures=measures, source_kind=source_kind,
            overrides=overrides,
        )
    parts = _plan_parts(
        expression,
        filter_context=tuple(filter_context),
        blocked_columns=tuple((column.table, column.column) for column, _ in groups),
        home_table=home_table,
        tables=tables,
        store_tables=store_tables,
        column_meta=column_meta,
        measures=measures,
        source_kind=source_kind,
        overrides=overrides,
    )
    if isinstance(parts, Refusal):
        return parts
    if any(column.table.casefold() != parts.table.casefold() for column, _ in groups):
        return Refusal(f"the group-by column is on table '{resolved_group.table}', the measure on '{parts.table}'")
    grouped_names = {column.column.casefold() for column, _ in groups}
    if clearing and (not parts.clears or any(kind == "all" or col in grouped_names for kind, col in parts.clears)):
        return Refusal(REASON_CLEAR_GROUPED)
    if any((column.table.casefold(), column.column.casefold()) in parts.own_columns for column, _ in groups):
        # DAX replaces the group filter when the measure filters the group column itself (nested in NOT, || or IN too:
        # own_columns holds every column below the predicates). An own filter on ANOTHER column goes into the WHERE.
        return Refusal(REASON_GROUP_OWN_FILTER)
    in_guards = list(parts.in_guards)
    date_guards = list(parts.date_guards)
    for column, _ in groups:
        if column.col_type == "date" and (parts.physical, column.column) not in date_guards:
            date_guards.append((parts.physical, column.column))
    g_col = quote_identifier(resolved_group.column)
    group_sql, key_sql, order_plain, order_join = (
        _multi_group_sql(groups, overrides) if several
        else _group_key_sql(g_col, resolved_group.col_type, STORE_ORDER_COLUMN, overrides)
    )
    iter_spec: _IterSpec | None = None
    if parts.agg in ITERATOR_FUNCTIONS:
        assert parts.iter_expr is not None
        expr = parts.iter_expr
        col_map = {c[0].casefold(): c for c in parts.iter_cols}
        risky_zero = _has_risky_zero_product(expr)
        if not parts.iter_cols:
            value_exprs = ["COUNT(*)"]
            kind = "iter_const"
            iter_spec = _IterSpec(parts.agg, expr, parts.iter_row_kind, (), risky_zero=risky_zero)
            sql_text = ""
        elif _has_nonzero_divide(expr):
            kind = "iter_divide"
            iter_spec = _IterSpec(parts.agg, expr, parts.iter_row_kind, parts.iter_cols, risky_zero=risky_zero)
            col_selects = ", ".join(
                f"TRY_CAST(NULLIF({number_cell_sql(quote_identifier(col_name))}, '') AS "
                f"{'HUGEINT' if col_type == 'whole_number' else f'DECIMAL(38, {col_scale})'}) AS c{i}"
                for i, (col_name, col_type, col_scale) in enumerate(parts.iter_cols)
            )
            outer_cols = ", ".join(f"r.c{i}" for i in range(len(parts.iter_cols)))
            sql_text = (
                f"SELECT s.k, s.g, {outer_cols} FROM "
                f"(SELECT {group_sql} AS g, {key_sql} AS k, MIN({STORE_ORDER_COLUMN}) AS o FROM {parts.t_q} GROUP BY {group_sql}) s "
                f"JOIN (SELECT {group_sql} AS g, {STORE_ORDER_COLUMN} AS __rn_ord, {col_selects} FROM {parts.t_q} {parts.where_clause}) r "
                f"ON s.g IS NOT DISTINCT FROM r.g ORDER BY {order_join}, r.__rn_ord"
            )
        elif parts.iter_row_kind == "int":
            row_sql = _row_expr_to_int64_sql(expr, col_map)
            value_exprs = [f"SUM({row_sql})", f"COUNT({row_sql})"]
            kind = "iter_int"
            iter_spec = _IterSpec(parts.agg, expr, "int", parts.iter_cols, risky_zero=risky_zero)
            sql_text = ""
        else:
            dbl_sql = _row_expr_to_double_sql(expr, col_map)
            value_exprs = [
                f"{group_sql}",
                f"SUM(({dbl_sql}) ORDER BY {STORE_ORDER_COLUMN})",
                f"COUNT({dbl_sql})",
                f"COUNT(CASE WHEN isnan({dbl_sql}) THEN 1 END)",
            ]
            kind = "iter_double"
            col_selects = ", ".join(
                f"TRY_CAST(NULLIF({number_cell_sql(quote_identifier(col_name))}, '') AS "
                f"{'HUGEINT' if col_type == 'whole_number' else f'DECIMAL(38, {col_scale})'}) AS c{i}"
                for i, (col_name, col_type, col_scale) in enumerate(parts.iter_cols)
            )
            outer_cols = ", ".join(f"v.c{i}" for i in range(len(parts.iter_cols)))
            non_null_where = f"{parts.where_clause} AND" if parts.where_clause else "WHERE"
            single_sql = (
                f"SELECT s.g, {outer_cols} FROM "
                f"(SELECT {group_sql} AS g FROM {parts.t_q} GROUP BY {group_sql}) s "
                f"JOIN (SELECT {group_sql} AS g, {col_selects} FROM {parts.t_q} "
                f"{non_null_where} ({dbl_sql}) IS NOT NULL QUALIFY COUNT(*) OVER (PARTITION BY {group_sql}) = 1) v "
                f"ON s.g IS NOT DISTINCT FROM v.g"
            )
            iter_spec = _IterSpec(parts.agg, expr, "double", parts.iter_cols, single_sql=single_sql, risky_zero=risky_zero)
            if not parts.where_clause:
                sql_text = (
                    f"SELECT {key_sql} AS k, {', '.join(value_exprs)} FROM {parts.t_q} GROUP BY {group_sql} ORDER BY {order_plain}"
                )
            else:
                order_col_sql = f"MIN({STORE_ORDER_COLUMN})"
                v_exprs = value_exprs[1:]
                value_names = ", ".join(f"v.x{i}" for i in range(len(v_exprs)))
                value_cols = ", ".join(f"{expr_s} AS x{i}" for i, expr_s in enumerate(v_exprs))
                sql_text = (
                    f"SELECT s.k, s.g, {value_names} FROM "
                    f"(SELECT {group_sql} AS g, {key_sql} AS k, {order_col_sql} AS o FROM {parts.t_q} GROUP BY {group_sql}) s "
                    f"JOIN (SELECT {group_sql} AS g, {value_cols} FROM {parts.t_q} {parts.where_clause} GROUP BY {group_sql}) v "
                    f"ON s.g IS NOT DISTINCT FROM v.g ORDER BY {order_join}"
                )
    elif parts.agg in ("SUM", "AVERAGE") and parts.c_type == "decimal_number" and not (
        parts.overrides.get("m8_decimal_double") or parts.overrides.get("m8_prime_decimal_double")
        or (parts.agg == "AVERAGE" and parts.overrides.get("csv_avg_scale_3"))
    ):
        cast_c = f"TRY_CAST(NULLIF({number_cell_sql(parts.col)}, '') AS DECIMAL(38, {parts.scale}))"
        value_exprs = [f"SUM({cast_c})", f"COUNT({cast_c})", f"SUM(ABS({cast_c}))"]
        kind = "decimal_average" if parts.agg == "AVERAGE" else "decimal_sum"
        sql_text = ""
    elif parts.agg == "AVERAGE":
        cast_c = average_cast_sql(parts.col or "", parts.c_type, parts.scale, False, parts.overrides)
        value_exprs = [f"SUM({cast_c})", f"COUNT({cast_c})"]
        kind = "average"
        sql_text = ""
    elif parts.agg == "MEDIAN":
        # OI-547: the two middle values and the count of each group; the engine's arithmetic runs in Python, as for one value
        cast_c = f"TRY_CAST(NULLIF({number_cell_sql(parts.col)}, '') AS {f'DECIMAL(38, {parts.scale})' if parts.c_type == 'decimal_number' else 'HUGEINT'})"
        ordered = f"list_sort(list({cast_c}) FILTER (WHERE {cast_c} IS NOT NULL))"
        value_exprs = [f"list_extract({ordered}, (COUNT({cast_c}) + 1) // 2)",
                       f"list_extract({ordered}, COUNT({cast_c}) // 2 + 1)", f"COUNT({cast_c})"]
        kind = "median"
        sql_text = ""
    else:
        built = aggregate_sql(
            parts.agg, parts.col, parts.c_type, parts.where_clause, parts.scale,
            t_q=parts.t_q, is_parquet=False, overrides=parts.overrides,
        )
        suffix = f" FROM {parts.t_q} {parts.where_clause}"
        if not isinstance(built, str):
            return built if isinstance(built, Refusal) else Refusal(f"no SQL for {parts.agg}")
        if not (built.startswith("SELECT ") and built.endswith(suffix)):
            return Refusal(f"no group-by SQL for {parts.agg}")
        value_exprs = [built[len("SELECT "):-len(suffix)]]
        kind = "whole_sum" if (parts.agg == "SUM" and parts.c_type == "whole_number" and not parts.overrides.get("m4_whole_double")) else "scalar"
        sql_text = ""
    if not sql_text:
        if not parts.where_clause:
            sql_text = (
                f"SELECT {key_sql} AS k, {', '.join(value_exprs)} FROM {parts.t_q} GROUP BY {group_sql} ORDER BY {order_plain}"
            )
        else:
            order_col_sql = f"MIN({STORE_ORDER_COLUMN})"
            value_names = ", ".join(f"v.x{i}" for i in range(len(value_exprs)))
            value_cols = ", ".join(f"{expr_s} AS x{i}" for i, expr_s in enumerate(value_exprs))
            sql_text = (
                f"SELECT s.k, {value_names} FROM "
                f"(SELECT {group_sql} AS g, {key_sql} AS k, {order_col_sql} AS o FROM {parts.t_q} GROUP BY {group_sql}) s "
                f"JOIN (SELECT {group_sql} AS g, {value_cols} FROM {parts.t_q} {parts.where_clause} GROUP BY {group_sql}) v "
                f"ON s.g IS NOT DISTINCT FROM v.g ORDER BY {order_join}"
            )
    if clearing and parts.dropped_outer:
        # the groups on the visual are those the outer filters leave; the clear only changes each group's value
        universe = plan_group_by(
            f"COUNTROWS({dax_arith.quote_table(parts.table)})", group_by=group_by, filter_context=tuple(filter_context),
            home_table=home_table, tables=tables, store_tables=store_tables, column_meta=column_meta,
            source_kind=source_kind, overrides=overrides,
        )
        if isinstance(universe, Refusal):
            return universe
        sql_text = (
            f"SELECT * EXCLUDE (__n) FROM (SELECT *, row_number() OVER () AS __n FROM ({sql_text}) AS v) AS q "
            f"WHERE EXISTS (SELECT 1 FROM ({universe.sql}) AS u WHERE u.k IS NOT DISTINCT FROM q.k) ORDER BY __n"
        )
        in_guards = list(dict.fromkeys([*in_guards, *universe.in_guards]))
        date_guards = list(dict.fromkeys([*date_guards, *universe.date_guards]))
        parts = replace(parts, decimal_stamps=tuple(dict.fromkeys((*parts.decimal_stamps, *universe.decimal_stamps))))
    return GroupByPlan(
        kind=kind,
        sql=sql_text,
        table=parts.table,
        shape=f"{parts.shape}_by_{resolved_group.col_type}",
        group_column=resolved_group.column,
        group_type=resolved_group.col_type,
        value_type=parts.value_type,
        overrides=parts.overrides,
        in_guards=tuple(in_guards),
        space_guards=tuple((parts.physical, column.column) for column, _ in groups if column.col_type == "text"),
        refuse_fold_keys=parts.has_in and any(column.col_type == "text" for column, _ in groups),
        date_guards=tuple(date_guards),
        decimal_stamps=parts.decimal_stamps,
        num_kind=parts.num_kind,
        signed_zero_possible=parts.signed_zero_possible,
        iter_spec=iter_spec,
        raw_scale=parts.raw_scale,
    )


@dataclass(frozen=True)
class GroupedArithPlan:
    """An arithmetic measure grouped by one column: the group keys, and one GroupByPlan per distinct total.

    `universe` is the plan of COUNTROWS of the table with the same group column and filter context: it gives the keys
    and their order exactly as the engine shows VALUES() of the column (a group that has no row for a total's own
    filter is missing from that total's rows, the engine value of that total is blank there). The value of a key is the
    tree over the totals of that key; a key a total does not return is blank for that total. A key that a total
    returns and the universe does not, or a key twice, means the table changed between the queries: the plan is stale.
    """

    tree: tuple[Any, ...]
    universe: GroupByPlan
    leaf_plans: tuple[GroupByPlan, ...]
    table: str
    group_column: str
    group_type: str
    shape: str = "ARITH"
    untyped: tuple[bool, ...] = ()
    min_max: tuple[bool, ...] = ()  # per total: a MIN or MAX of a column; a zero divisor of that kind refuses the whole measure
    read_tables: tuple[str, ...] = ()  # physical store tables of the universe and of every total

    grouped = True

    def execute(self, store: Any) -> list[tuple[str, Decimal | None]] | Refusal:
        before = _arith_table_versions(store, self.read_tables)
        base = self.universe.execute(store)
        if isinstance(base, Refusal):
            return base
        keys = [key for key, _ in base]
        known = set(keys)
        if len(known) != len(keys):
            return Refusal(REASON_PLAN_STALE)
        per_total: list[dict[str, Any]] = []
        for index, plan in enumerate(self.leaf_plans):
            rows = plan.execute(store)
            if isinstance(rows, Refusal):
                return rows
            if index == 0 and ARITH_BETWEEN_LEAF_QUERIES is not None:
                ARITH_BETWEEN_LEAF_QUERIES()
            by_key: dict[str, Any] = {}
            for key, value in rows:
                if key in by_key or key not in known:
                    return Refusal(REASON_PLAN_STALE)
                by_key[key] = value
            per_total.append(by_key)
        if _arith_tables_changed(before, _arith_table_versions(store, self.read_tables)):
            return Refusal(REASON_PLAN_STALE)  # a table changed between the statements: the totals are not one time
        out: list[tuple[str, Decimal | None]] = []
        for key in keys:
            values = [
                dax_arith.Num(
                    "unknown" if index < len(self.untyped) and self.untyped[index] else plan.num_kind, by_key.get(key),
                    index < len(self.min_max) and self.min_max[index],
                )
                for index, (plan, by_key) in enumerate(zip(self.leaf_plans, per_total))
            ]
            if not all(dax_arith.leaf_value_in_range(value) for value in values):
                return Refusal(dax_arith.REASON_ARITH_WHOLE_BEYOND_64)
            try:
                value = dax_arith.bare_result(dax_arith.evaluate(self.tree, values).value)
            except dax_arith.ArithUnsupported as exc:
                return Refusal(exc.reason)
            out.append((key, value))
        return out


def _plan_group_by_arith(
    arith: dax_arith.ArithParse,
    *,
    group_by: tuple[str, str],
    filter_context: tuple[str, ...],
    home_table: str,
    tables: Mapping[str, Mapping[str, str]],
    store_tables: Mapping[str, str],
    column_meta: Mapping[tuple[str, str], ColumnMeta],
    measures: Mapping[str, str] | None,
    source_kind: str,
    overrides: Mapping[str, Any],
) -> GroupedArithPlan | Refusal:
    kwargs: dict[str, Any] = dict(
        group_by=group_by, filter_context=filter_context, home_table=home_table, tables=tables,
        store_tables=store_tables, column_meta=column_meta, measures=measures, source_kind=source_kind,
        overrides=overrides,
    )
    built: list[GroupByPlan] = []
    for leaf in arith.leaves:
        leaf_plan = plan_group_by(leaf.text, **kwargs)
        if isinstance(leaf_plan, Refusal):
            return leaf_plan
        if not isinstance(leaf_plan, GroupByPlan):
            return Refusal(dax_arith.REASON_ARITH_LEAF)
        if leaf_plan.value_type == "date":
            return Refusal(dax_arith.REASON_ARITH_DATE)
        built.append(leaf_plan)
    table = built[0].table
    universe = plan_group_by(f"COUNTROWS({dax_arith.quote_table(table)})", **{**kwargs, "measures": None})
    if isinstance(universe, Refusal):
        return universe
    if not isinstance(universe, GroupByPlan):
        return Refusal(dax_arith.REASON_ARITH_LEAF)
    return GroupedArithPlan(
        tree=arith.tree, universe=universe, leaf_plans=tuple(built), table=table,
        group_column=built[0].group_column, group_type=built[0].group_type,
        untyped=tuple(leaf.unknown for leaf in arith.leaves),
        min_max=tuple(leaf.min_max or plan.signed_zero_possible for leaf, plan in zip(arith.leaves, built)),
        read_tables=_physical_read_tables((table,), store_tables),
    )
