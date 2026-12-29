"""Proof tool for the store-side Power Query plan (analytics_studio/store/pq_plan.py).

For random tables and random step variants it compares the engine (`apply_transformations`, the
reference) with the table the store really builds (`create_table_as_select`), cell by cell.

Status of one variant:
  same               engine succeeded, the store table has the same headers, row count, cell text, dense __rn
  refused            engine succeeded, the plan refused BY NAME (no engine text claimed): allowed, never a wrong value
  engine-error-same  engine raised, the plan refused carrying exactly the engine's text
  differs / crash    anything else (the tool exits non-zero)

Rules enforced here:
  * engine raised -> the plan MUST carry the engine's text (a named refusal there is `differs`)
  * engine succeeded -> the plan may refuse by name, but never claim an engine error
  * big-count mode (--big-counts): tables of 100,001 to 150,000 rows, the engine run with its table-size limits
    raised (the store holds up to `pq_plan.STORE_MAX_ROWS` rows, the engine only 100,000), the plan given
    `max_count` and `row_count`. A count the store allows must be `same`; a count above the store limit must be
    `refused-by-name` with the store's text (limit and row count); the plan without `max_count` must still carry
    the engine's own 100,000 text.
  * floor: every op needs at least --floor `same` per run size, else exit non-zero (a plan that refuses
    everything cannot pass). Why 3: with the default 300 iterations an op sees hundreds of variants per
    run size and a large share are `same`; 3 is far below that yet not 0, so one lucky variant cannot
    hide a plan that refuses nearly everything.
"""

from __future__ import annotations

import argparse
import collections
import copy
import csv
import random
import re
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from analytics_studio import file_import, query_engine, transformations
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.power_query_values import PowerQueryCellError, cell_to_text
from analytics_studio.store import DuckStore, import_csv_to_store
from analytics_studio.store import pq_facts, pq_plan
from analytics_studio.transformations import apply_transformations

OPS = [
    "rename_column",
    "remove_column",
    "keep_columns",
    "reorder_columns",
    "duplicate_column",
    "keep_top_rows",
    "remove_top_rows",
    "filter_rows",
    "remove_duplicates",
    "remove_blank_rows",
    "trim_text",
    "clean_text",
    "replace_value",
]

# Slice E2a-1 part A: the value ops that need no column facts.
VALUE_OPS = ["filter_rows", "remove_duplicates", "remove_blank_rows", "trim_text", "clean_text", "replace_value"]
# Every filter operator the engine knows: the text ones must reach the floor; the typed ones are refused by name.
FILTER_OPERATOR_NAMES = (
    list(pq_plan.TEXT_FILTER_OPERATORS) + list(pq_plan.NUMERIC_FILTER_OPERATORS) + list(pq_plan.DATE_FILTER_OPERATORS)
)
TYPED_FILTER_OPERATORS = set(pq_plan.NUMERIC_FILTER_OPERATORS) | set(pq_plan.DATE_FILTER_OPERATORS)
NUMERIC_OPERATORS = list(pq_plan.NUMERIC_FILTER_OPERATORS)
# Slice E2a-2 S1: the only named refusals a numeric filter may give where the engine succeeded, each counted apart.
REFUSAL_KINDS = {
    "exotic-number": pq_plan.EXOTIC_NUMBER_TEXT,
    "value-digits": pq_plan.VALUE_DIGITS_TEXT,
    "run-cap": pq_plan.RUN_CAP_TEXT,
}
# Slice E2a-2 S3: the only named refusals a sort may give where the engine succeeded, each counted apart.
SORT_REFUSAL_KINDS = {
    "exotic-number": pq_plan.SORT_EXOTIC_NUMBER_TEXT,
    "run-cap": pq_plan.RUN_CAP_TEXT,
}
# Slice E2a-2 S5a: the only named refusals a date filter may give where the engine succeeded, each counted apart.
DATE_REFUSAL_KINDS = {
    "exotic-date": pq_plan.DATE_EXOTIC_TEXT,
    "extreme-date": pq_plan.DATE_EXTREME_TEXT,
    "date-run-cap": pq_plan.DATE_RUN_CAP_TEXT,
}
DATE_OPERATORS = list(pq_plan.DATE_FILTER_OPERATORS)
DATE_VALUE_OPERATORS = [name for name in DATE_OPERATORS if not name.startswith("is_")]
# The tool's own copy of the engine's TypeError text (aware against naive datetimes): an `engine-error-same` with this
# text is believed only because the engine really raised it on the same table.
DATE_TYPE_ERROR = "can't compare offset-naive and offset-aware datetimes"
POSITION_ERROR = re.compile(r"^Value .* in row \d+ of column .* is not a valid number\.$", re.S)

STATUSES = ["same", "refused", "engine-error-same", "differs", "crash"]
# Slice E2a-2 S5a fix 2 (plan 12.2 point 1b): a run-cap refusal where the engine raised the aware-versus-naive
# TypeError, believed only when the tool's own count shows more distinct unusual cells than the cap in force. It is a
# status of its own: never `same`, reported on its own line, and not one of the columns of the tables above.
CAP_REFUSED_ENGINE_RAISED = "cap-refused-engine-raised"
BIG_STATUSES = ["same", "refused-by-name", "engine-error-same", "differs", "crash"]
ROW_OPS = ["keep_top_rows", "remove_top_rows"]

# The engine's import limits that a table above 100,000 rows would hit; the store path has no such limit up to
# `pq_plan.STORE_MAX_ROWS` rows, so the reference run raises them (the app's own values are restored on every exit).
_RAISED_LIMITS = (
    (file_import, "MAX_DATA_ROWS", pq_plan.STORE_MAX_ROWS),
    (file_import, "MAX_CELLS", 100_000_000),
    (transformations, "MAX_DATA_ROWS", pq_plan.STORE_MAX_ROWS),
    (transformations, "MAX_CELLS", 100_000_000),
    (query_engine, "MAX_DATA_ROWS", pq_plan.STORE_MAX_ROWS),
    (query_engine, "MAX_CELLS", 100_000_000),
)


def engine_limit_snapshot() -> tuple[Any, ...]:
    """The current values of every engine limit `raised_engine_limits` touches (the leak test compares two)."""
    return tuple(getattr(module, name) for module, name, _ in _RAISED_LIMITS)


@contextmanager
def raised_engine_limits():
    """Run the real engine with its row and cell limits raised to the store's. Every constant is put back on
    every exit (normal, error, KeyboardInterrupt), because each patch is its own context-managed patch."""
    patches = [patch.object(module, name, value) for module, name, value in _RAISED_LIMITS]
    entered: list[Any] = []
    try:
        for one in patches:
            one.__enter__()
            entered.append(one)
        yield
    finally:
        for one in reversed(entered):
            one.__exit__(None, None, None)

# Header fragments: plain, unicode, case pairs (E-acute / e-acute), quotes, reserved prefix, control chars.
# The store import refuses the control-character, "__" and case-duplicate ones; the tool counts that and
# still runs the plan against the engine for them (plan-only, no table).
HDR_FRAGS = [
    "id", "name", "amt", "Date", "Col", "COL", "col", "select", "from", "1", "0", "-", "A", "a", "B", "b",
    "x y", "q\"q", "a,b", "a;b", "'q'", "é", "É", "ü", "日本", "İ", "ß", "SS",
    "__x", "__rn", "a\nb", "a\tb", "a\x01b", "a\x00b", "a\x7fb", "a\u0085b", "a b", " pad ", "", "  ",
    "y" * 60,
]

CLEAN_FRAGS = ["a", "b", "Q", "é", "É", "x y", "q\"q", "日本"]

CELLS = [
    "", "x", " pad ", "é", "q\"q", "a,b", "multi\nline", "0", "-1", "1.50", "N/A", "y" * 200, "  ",
    "日本", "'", "\"", "a\"b\"c", "line1\nline2\nline3", "É", "__rn", "NULL", "1e3", "007",
    "null", "\t", "a\tb", "\u00a0", "\u2003", "\u200b", "x\u00a0", "\u00a0x\u2003", "\x01", "ab\x7f", "\x85", "\x1f",
    "\x1fz", "\x0b", "\x0c", "\x1c", "\u3000y", "\u2028", "\ufeffz", "a\nb", "\n", "%", "_", "\\", "a%b", "a_b",
    "^x$", "(.*)", "[a-z]", "Aa", "aA", "AA", "aa", "  x  ", "x ", " x", "X", "x", "x\u00a0", "\u00a0",
]

NEWN = [
    "n", "N", "__rn", "__x", "x\ny", "x\ty", "x\x01y", "x\x00y", "x\x7fy", "", "  ", " padded ", "é",
    "É", "q\"q", "select", "a b", "A", "a", "b", "c", "y" * 300, "x" * 50, " z", 7, None, True,
    "Column 2", "日本", "İ", "ß", "SS", ["a"], 1.5,
]

CNT = [
    0, 1, 2, 3, 5, 100000, 100001, 1000000, -1, True, False, 1.0, "2", None, 10**30, 0.5, [], "",
]


def _case_variant(rnd: random.Random, s: str) -> str:
    c = rnd.random()
    if c < 0.2:
        return s.upper()
    if c < 0.4:
        return s.lower()
    if c < 0.5:
        return s.swapcase()
    return s


def gen_headers(rnd: random.Random) -> list[str]:
    n = rnd.choice([1, 1, 2, 3, 3, 4, 6, 8, 12, 30])
    out = []
    for _ in range(n):
        h = rnd.choice(HDR_FRAGS)
        if rnd.random() < 0.3:
            h += rnd.choice(HDR_FRAGS)
        out.append(_case_variant(rnd, h))
    return out


def gen_clean_headers(rnd: random.Random) -> list[str]:
    return [f"c{i}_{rnd.choice(CLEAN_FRAGS)}" for i in range(rnd.randint(1, 6))]


def gen_cell(rnd: random.Random) -> str:
    c = rnd.random()
    if c < 0.7:
        return rnd.choice(CELLS)
    if c < 0.85:
        return "".join(rnd.choice("ab cé\n\"',;") for _ in range(rnd.randint(1, 12)))
    return str(rnd.randint(-1000, 1000))


def _near_variants(rnd: random.Random, cell: str) -> list[str]:
    """The cell and values that differ from it only by case, a trailing space or a no-break space."""
    out = [cell]
    for variant in (cell.swapcase(), cell + " ", cell + "\u00a0", " " + cell):
        if rnd.random() < 0.5:
            out.append(variant)
    return out


def write_csv(path: Path, headers: list[str], nrows: int, rnd: random.Random, pooled: bool = False) -> None:
    """Write a random CSV. ``pooled`` draws every column from a small pool of cells and near variants of them
    (case, trailing or no-break space), so the table holds repeated and nearly repeated rows."""
    pools = [
        [v for base in (gen_cell(rnd) for _ in range(rnd.randint(1, 3))) for v in _near_variants(rnd, base)]
        + rnd.choice([[], [""], ["", ""], ["", "  "]])  # blank cells, so a step that drops columns leaves blank rows
        for _ in headers
    ] if pooled else None
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(headers)
        for _ in range(nrows):
            if pools is None:
                w.writerow([gen_cell(rnd) for _ in headers])
            else:
                w.writerow([rnd.choice(pool) for pool in pools])


def write_csv_no_blank_rows(path: Path, headers: list[str], nrows: int, rnd: random.Random) -> None:
    """Like write_csv, but the first cell of every row carries the row number, so the engine's parser (which drops
    rows whose cells are all blank) keeps exactly ``nrows`` rows."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(headers)
        for i in range(nrows):
            cells = [gen_cell(rnd) for _ in headers]
            cells[0] = f"{i}:{cells[0]}"
            w.writerow(cells)


def pick_col(rnd: random.Random, h: list[str]) -> Any:
    c = rnd.random()
    if c < 0.55:
        return rnd.choice(h)
    if c < 0.62:
        return _case_variant(rnd, rnd.choice(h))
    if c < 0.70:
        return " " + rnd.choice(h) + " "
    if c < 0.75:
        return "zz"
    if c < 0.78:
        return ""
    if c < 0.81:
        return "  "
    if c < 0.85:
        return None
    if c < 0.88:
        return 5
    if c < 0.90:
        return ["a"]
    return rnd.choice(h)


def pick_new(rnd: random.Random, h: list[str]) -> Any:
    c = rnd.random()
    if c < 0.25:
        return rnd.choice(h)
    if c < 0.35:
        return rnd.choice(h).upper()
    if c < 0.40:
        return rnd.choice(h).lower()
    if c < 0.45:
        return " " + rnd.choice(h) + " "
    return rnd.choice(NEWN)


def cols_list(rnd: random.Random, h: list[str]) -> Any:
    c = rnd.random()
    if c < 0.08:
        return []
    if c < 0.12:
        return "a"
    if c < 0.16:
        return None
    if c < 0.20:
        return tuple(rnd.sample(h, min(len(h), 2)))
    k = rnd.randint(1, min(len(h) + 1, 6))
    if rnd.random() < 0.5:
        return [rnd.choice(h) for _ in range(k)]  # may repeat names
    if rnd.random() < 0.5 and len(h) >= k:
        return rnd.sample(h, k)  # distinct valid names, random order
    return [pick_col(rnd, h) for _ in range(k)]


def pick_value(rnd: random.Random, rows: list[dict[str, Any]] | None, column: Any) -> Any:
    """A comparison or search text for a value op: a real cell, a piece of one, a case variant, a padded or
    LIKE-metacharacter text, the empty string, or a value of the wrong kind."""
    c = rnd.random()
    cells: list[str] = []
    if rows and isinstance(column, str) and column in rows[0]:
        cells = [r[column] for r in rows if isinstance(r.get(column), str)]
    if cells and c < 0.45:
        cell = rnd.choice(cells)
        k = rnd.random()
        if k < 0.35 or not cell:
            return cell
        if k < 0.5:
            return cell[: rnd.randint(0, len(cell))]
        if k < 0.65:
            return cell[rnd.randint(0, len(cell)):]
        if k < 0.75:
            return cell.upper()
        if k < 0.85:
            return cell.lower()
        if k < 0.92:
            return " " + cell
        return cell + "\u00a0"
    if c < 0.60:
        return rnd.choice(CELLS)
    if c < 0.68:
        return ""
    if c < 0.72:
        return rnd.choice(["a", "A", "x", "X", "é", "É", "1", "x ", " x"])
    if c < 0.76:
        return rnd.choice([None, 5, True, 1.5, ["a"], {"a": 1}])
    return rnd.choice(CELLS) + rnd.choice(["", "", "%", "_", "\\", "'", "\u00a0"])


FILTER_OPERATOR_CHOICES = FILTER_OPERATOR_NAMES + ["bogus", "", None, 5, "EQUALS", " equals"]


def gen_step(
    rnd: random.Random, h: list[str], nrows: int, op: str, rows: list[dict[str, Any]] | None = None,
    operator: str | None = None,
) -> Any:
    s: dict[Any, Any] = {"op": op}
    if op == "rename_column":
        s.update(column=pick_col(rnd, h), new_name=pick_new(rnd, h))
    elif op == "remove_column":
        s.update(column=pick_col(rnd, h))
    elif op == "duplicate_column":
        s.update(column=pick_col(rnd, h), new_name=pick_new(rnd, h))
    elif op in ("keep_columns", "reorder_columns"):
        s.update(columns=cols_list(rnd, h))
    elif op == "filter_rows":
        column = pick_col(rnd, h)
        if operator is not None:
            pass  # the caller cycles through the text operators so every one gets the same share of variants
        elif rnd.random() < 0.8:
            operator = rnd.choice(list(pq_plan.TEXT_FILTER_OPERATORS))
        else:
            operator = rnd.choice(FILTER_OPERATOR_CHOICES)
        if operator in ("is_blank", "is_not_blank", "is_null", "is_not_null") and rnd.random() < 0.85:
            value: Any = ""
        elif operator in pq_plan.NUMERIC_FILTER_OPERATORS and rnd.random() < 0.8:
            value = rnd.choice(["0", "1", "1.5", "-3", "10", "1e3", " 7 ", "abc", ""])
        elif operator in TYPED_FILTER_OPERATORS and rnd.random() < 0.8:
            value = rnd.choice(["2024-01-31", "2024-01-31 10:00:00", "2000-02-29", "abc", ""])
        else:
            value = pick_value(rnd, rows, column)
        s.update(column=column, operator=operator, value=value)
    elif op == "remove_duplicates":
        c = rnd.random()
        if c < 0.45:
            pass
        elif c < 0.9:
            s["columns"] = cols_list(rnd, h)
    elif op == "remove_blank_rows":
        pass
    elif op in ("trim_text", "clean_text"):
        s.update(column=pick_col(rnd, h))
    elif op == "replace_value":
        column = pick_col(rnd, h)
        s.update(column=column, value=pick_value(rnd, rows, column), replacement=pick_value(rnd, rows, column))
        if rnd.random() < 0.4:
            s["replacer"] = rnd.choice(["text", "text", "value", "bogus", None])
        if rnd.random() < 0.08:
            s["replacement"] = rnd.choice([None, 7, True, 2.5])
    else:
        if rnd.random() < 0.5:
            s.update(count=rnd.choice(CNT))
        else:
            s.update(count=rnd.choice([0, 1, nrows, max(0, nrows - 1), nrows + 1, nrows // 2, rnd.randint(0, nrows + 2)]))

    r = rnd.random()
    if r < 0.03:
        s["extra"] = 1
    elif r < 0.06:
        k = [key for key in s if key != "op"]
        if k:
            del s[rnd.choice(k)]
    elif r < 0.07:
        s["op"] = rnd.choice(["bogus", 5, None, ["rename_column"]])
    elif r < 0.08:
        del s["op"]
    elif r < 0.09:
        s[7] = "x"
    elif r < 0.10:
        return rnd.choice([None, [], "rename_column", 5, [s]])
    return s


def _stream_rows(store: DuckStore, sql: str):
    """The rows of one query, a chunk at a time; closing this generator closes the store's cursor at once."""
    chunks = store.iter_rows(sql, chunk_size=1000)
    try:
        for chunk in chunks:
            yield from chunk
    finally:
        chunks.close()


def read_numeric_facts(store: DuckStore, needs: Any, run_cap: int | None = None) -> Any:
    """Run the facts queries of a "needs facts" answer on the stored table it names, as the controller will:
    the two counts, then the odd cells streamed in row order (the reader stops at the first one that is no number)."""
    query = pq_facts.numeric_facts_query(needs.table, needs.column)
    counts = store.execute(query.counts_sql)
    return query.read(
        counts,
        lambda: _stream_rows(store, query.odd_sql),
        run_cap=pq_facts.RUN_CAP if run_cap is None else run_cap,
    )


def read_convert_facts(store: DuckStore, needs: Any, run_cap: int | None = None, cancel: Any = None) -> Any:
    """Run the convert facts queries of a "needs facts" answer (kind "convert_column") on the stored table it names, as
    the controller will: the four counts, then the distinct odd cells with ``LIMIT cap + 1``."""
    cap = pq_facts.CONVERT_RUN_CAP if run_cap is None else run_cap
    query = pq_facts.convert_facts_query(needs.table, needs.column, needs.target)
    counts = store.execute(query.counts_sql)
    return query.read(counts, lambda: store.execute(f"{query.odd_sql} LIMIT {cap + 1}"), run_cap=cap, cancel=cancel)


def read_date_facts(store: DuckStore, needs: Any, run_cap: int | None = None, cancel: Any = None) -> Any:
    """Run the date facts queries of a "needs facts" answer on the stored table it names, as the controller will:
    the three counts, then the odd cells in row order with ``LIMIT cap + 1`` (the reader never looks past that)."""
    cap = pq_facts.DATE_RUN_CAP if run_cap is None else run_cap
    query = pq_facts.date_facts_query(needs.table, needs.column)
    counts = store.execute(query.counts_sql)
    return query.read(counts, lambda: store.execute(f"{query.odd_sql} LIMIT {cap + 1}"), run_cap=cap, cancel=cancel)


class CollationError(RuntimeError):
    """The store does not order text as plain code points: the text sort would differ from the engine's."""


def require_code_point_order(store: DuckStore) -> None:
    """Fail loudly unless the store's default text ordering is the plain one. The engine sorts text as code points
    (``case_sensitive=True``); DuckDB's default ordering equals that only while ``default_collation`` is empty."""
    value = store.execute("SELECT current_setting('default_collation')")[0][0]
    if value != "":
        raise CollationError(
            f"the store's default_collation is {value!r}, not the empty setting: a text sort would not follow code points"
        )


def sort_refusal_kind(reason: str) -> str | None:
    """The kind of named refusal of a sort that ``reason`` is, or None."""
    for kind, text in SORT_REFUSAL_KINDS.items():
        if reason == text:
            return kind
    return None


def refusal_kind(reason: str) -> str | None:
    """The kind of named refusal of a numeric filter that ``reason`` is, or None."""
    for kind, text in REFUSAL_KINDS.items():
        if reason == text:
            return kind
    return None


def _rows_text(headers: list[str], rows: list[dict[str, Any]]) -> list[list[str]]:
    # The engine's own text boundary (TRUE/FALSE for booleans, isoformat with a T for datetimes), not str().
    return [[cell_to_text(row.get(h)) for h in headers] for row in rows]


def _two_stage_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Plan 13.11 (option B): the engine's rows with every error cell mapped to None, the table the store holds after a
    convert. A later step is then run by the engine on these rows (the two-stage reference)."""
    return [{h: (None if isinstance(v, PowerQueryCellError) else v) for h, v in dict(row).items()} for row in rows]


def check_step(
    cand_headers: list[str],
    cand_rows: list[dict[str, Any]],
    store: DuckStore,
    source_table: str,
    step: Any,
    target_table: str,
    keep: bool = False,
    *,
    big: bool = False,
    facts_run_cap: int | None = None,
    none_aware: bool = False,
    types: dict[str, str] | None = None,
) -> tuple[str, str, Any]:
    """Run one step on the engine and on the store. Returns (status, detail, derived) where derived is
    (headers, rows) of the engine result when status is 'same' and keep is True (the derived table then
    stays in the store; the caller drops it), else None."""
    if isinstance(step, dict) and step.get("op") == "sort_rows":
        require_code_point_order(store)
    engine_err: str | None = None
    engine_exc_type: str | None = None
    eng_headers: list[str] = []
    eng_rows: list[dict[str, Any]] = []
    try:
        cand = ImportCandidate("csv", list(cand_headers), [dict(r) for r in cand_rows], {}, [])
        text_sort = False
        if isinstance(step, dict) and step.get("op") == "sort_rows":
            # UX18.1 OI-371: as in the app, a column whose type is text sorts as text (both sides get the same type)
            if types is None:
                types = transformations.source_column_types(cand)
            text_sort = types.get(step.get("column")) == "text"
        if big:  # reference run with the engine's table-size limits raised to the store's
            with raised_engine_limits():
                res = apply_transformations(cand, [copy.deepcopy(step)], initial_types=types)
        else:
            res = apply_transformations(cand, [copy.deepcopy(step)], initial_types=types)
        eng_headers = list(res.headers)
        eng_rows = [dict(r) for r in res.rows]
    except Exception as exc:  # the engine's own refusal is the reference
        engine_err = str(exc)
        engine_exc_type = type(exc).__name__
    if none_aware:
        # Plan 13.11 (option B): the store writes NULL for a cell the engine cannot convert. The engine's error cell
        # is that same cell, so it is mapped to None here (the one tool rule, written apart from the plan's code).
        eng_rows = _two_stage_rows(eng_rows)
    eng_text = _rows_text(eng_headers, eng_rows)
    # F2-3: a NULL and an empty string both read as "" in text; with none_aware the NULL flags must match too
    eng_nulls = [[row.get(h) is None for h in eng_headers] for row in eng_rows]

    store_headers = [c for c, _ in store.columns(source_table)]

    def run_plan(facts: Any = None) -> Any:
        kwargs: dict[str, Any] = {}
        if big:
            kwargs.update(max_count=pq_plan.STORE_MAX_ROWS, row_count=len(cand_rows))
        if facts is not None:
            kwargs["facts"] = facts
        if text_sort:
            kwargs["text_sort"] = True
        return pq_plan.plan_step(source_table, store_headers, copy.deepcopy(step), **kwargs)

    # Exactly as the controller will: the pre-check without facts; a numeric filter answers "needs facts"; the facts
    # queries run on the stored table the new table is built from; then the plan again, now with the facts.
    try:
        plan_res = run_plan()
        if isinstance(plan_res, pq_plan.PlanNeedsFacts):
            if plan_res.kind == "date_column":
                facts = read_date_facts(store, plan_res, facts_run_cap)
            elif plan_res.kind == "convert_column":
                facts = read_convert_facts(store, plan_res, facts_run_cap)
            else:
                facts = read_numeric_facts(store, plan_res, facts_run_cap)
            plan_res = run_plan(facts)
    except Exception as exc:
        return "crash", f"plan_step raised {exc!r} for step {step!r}", None

    if isinstance(plan_res, pq_plan.PlanNeedsFacts):
        return "differs", f"the plan asked for facts again after it was given them: {plan_res.reason}", None
    if isinstance(plan_res, pq_plan.PlanRefusal):
        if plan_res.expected_error is None and plan_res.reason.endswith(pq_plan.NEEDS_TYPED_COLUMN_TEXT):
            # No operator is "refused as not planned yet" any more: the numeric and date filters and the sort are
            # planned from column facts, so this reason can only come from a pre-check that was never answered.
            return "differs", f"typed-column refusal for a planned step: {plan_res.reason}", None
        if big and engine_err is not None and plan_res.expected_error is None:
            # The one named refusal of big mode: a count above the store's own limit. The engine raised too (its
            # text names the raised limit); the store text must name the store limit and this table's rows.
            count = step.get("count") if isinstance(step, dict) else None
            limit_text = f"{pq_plan.STORE_MAX_ROWS:,}"
            rows_text = f"{len(cand_rows):,} rows"
            if (
                isinstance(count, int) and not isinstance(count, bool) and count > pq_plan.STORE_MAX_ROWS
                and limit_text in plan_res.reason and rows_text in plan_res.reason
            ):
                return "refused-by-name", plan_res.reason, None
            return "differs", (
                f"named refusal {plan_res.reason[:120]!r} is not the store-limit text for count {count!r} "
                f"(engine raised {engine_err[:80]!r})"
            ), None
        if engine_err is not None:
            if (
                plan_res.expected_error is None
                and plan_res.reason == pq_plan.DATE_RUN_CAP_TEXT
                and isinstance(step, dict) and step.get("op") == "filter_rows"
                and step.get("operator") in pq_plan.DATE_FILTER_OPERATORS
                and engine_exc_type == "TypeError" and engine_err == DATE_TYPE_ERROR
            ):
                # The written exception (plan 12.2 point 1b): believed ONLY because the tool's own count of distinct
                # unusual cells (never the plan's facts) is over the cap in force.
                cap = pq_facts.DATE_RUN_CAP if facts_run_cap is None else facts_run_cap
                column = step.get("column")
                distinct = distinct_unusual_date_cells(cand_rows, column) if isinstance(column, str) else 0
                if distinct > cap:
                    return CAP_REFUSED_ENGINE_RAISED, (
                        f"run-cap refusal where the engine raised the TypeError ({distinct} distinct unusual cells "
                        f"by the tool's own count, cap {cap})"
                    ), None
                return "differs", (
                    f"run-cap refusal where the engine raised the TypeError, but the tool counts only {distinct} "
                    f"distinct unusual cells, not more than the cap {cap}"
                ), None
            if plan_res.expected_error is None:
                return "differs", (
                    f"named refusal {plan_res.reason[:80]!r} but the engine raised {engine_err[:80]!r}"
                ), None
            if plan_res.expected_error != engine_err:
                return "differs", (
                    f"text differs: plan={plan_res.expected_error!r} engine={engine_err!r}"
                ), None
            return "engine-error-same", "engine text matched: " + engine_err, None
        if plan_res.expected_error is not None:
            return "differs", (
                f"plan claims engine error {plan_res.expected_error!r} but the engine succeeded"
            ), None
        if (
            isinstance(step, dict) and step.get("op") == "filter_rows"
            and step.get("operator") in pq_plan.NUMERIC_FILTER_OPERATORS
            and plan_res.reason not in REFUSAL_KINDS.values()
        ):
            return "differs", f"a numeric filter was refused with an unnamed reason: {plan_res.reason[:120]!r}", None
        if (
            isinstance(step, dict) and step.get("op") == "sort_rows"
            and plan_res.reason not in SORT_REFUSAL_KINDS.values()
        ):
            return "differs", f"a sort was refused with an unnamed reason: {plan_res.reason[:120]!r}", None
        if (
            isinstance(step, dict) and step.get("op") == "filter_rows"
            and step.get("operator") in pq_plan.DATE_FILTER_OPERATORS
            and plan_res.reason not in DATE_REFUSAL_KINDS.values()
        ):
            return "differs", f"a date filter was refused with an unnamed reason: {plan_res.reason[:120]!r}", None
        return "refused", plan_res.reason, None

    if engine_err is not None:
        return "differs", f"engine raised {engine_err!r} but the plan produced SQL", None

    try:
        store.create_table_as_select(target_table, plan_res.select_sql, expected_headers=plan_res.out_headers)
    except Exception as exc:
        return "differs", f"create_table_as_select failed: {exc}", None

    keep_table = False
    try:
        stored_cols = [c for c, _ in store.columns(target_table)]
        if stored_cols != eng_headers:
            return "differs", f"headers differ: engine={eng_headers} stored={stored_cols}", None
        q_cols = ", ".join(pq_plan.quote_identifier(h) for h in stored_cols)
        q_target = pq_plan.quote_identifier(target_table)
        raw = store.execute(f'SELECT {q_cols}, "__rn" FROM {q_target} ORDER BY "__rn"')
        stored_rows = [[("" if v is None else str(v)) for v in r[:-1]] for r in raw]
        stored_nulls = [[v is None for v in r[:-1]] for r in raw]
        rn = [r[-1] for r in raw]
        if len(stored_rows) != len(eng_text):
            return "differs", f"row count differs: engine={len(eng_text)} stored={len(stored_rows)}", None
        if rn != list(range(len(rn))):
            return "differs", f"__rn not dense: {rn[:10]}", None
        for i, (er, sr) in enumerate(zip(eng_text, stored_rows)):
            if er != sr:
                return "differs", f"row {i} differs: engine={er} stored={sr}", None
            if none_aware and eng_nulls[i] != stored_nulls[i]:
                return "differs", (
                    f"row {i} NULL flags differ (None against empty text): engine={eng_nulls[i]} "
                    f"stored={stored_nulls[i]}"
                ), None
        keep_table = keep
        return "same", "match", ((eng_headers, eng_rows) if keep else None)
    finally:
        if not keep_table:
            try:
                store.drop_table(target_table)
            except Exception:
                pass


class Tally:
    def __init__(self) -> None:
        self.by_op: dict[str, collections.Counter] = {op: collections.Counter() for op in [*OPS, "sort_rows", "convert_type"]}
        self.chains: collections.Counter = collections.Counter()
        self.by_operator: dict[str, collections.Counter] = {
            name: collections.Counter() for name in FILTER_OPERATOR_NAMES
        }
        self.import_refused = 0
        self.filter_cycle = 0  # next text filter operator to try (round robin)
        self.typed_cycle = 0  # next numeric or date filter operator to try (round robin)
        self.blank_removed = 0  # blank-row chains whose input really held an all-blank row
        self.numeric_cycle = 0  # next numeric operator to try (round robin)
        self.refusal_kinds: collections.Counter = collections.Counter()  # named refusals of numeric filters, by kind
        self.positioned = 0  # engine-error-same answers that carry a row position
        self.numeric_chains: collections.Counter = collections.Counter()  # numeric filters run after an earlier step
        self.numeric_kinds: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        self.plan_only: collections.Counter = collections.Counter()
        self.sort_kinds: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        self.sort_same: collections.Counter = collections.Counter()  # (direction, family) -> 'same' sorts
        self.sort_refusals: collections.Counter = collections.Counter()  # named refusals of a sort, by kind
        self.sort_chains: collections.Counter = collections.Counter()  # sorts after a step / steps after a sort
        self.date_ops: dict[str, collections.Counter] = {name: collections.Counter() for name in pq_plan.DATE_FILTER_OPERATORS}
        self.date_kinds: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        self.date_refusals: collections.Counter = collections.Counter()  # named refusals of date filters, by kind
        self.date_errors: collections.Counter = collections.Counter()  # engine errors of date filters, by kind
        self.date_chains: collections.Counter = collections.Counter()  # date filters run after an earlier step, by op
        self.date_cycle = 0  # next date operator to try (round robin)
        self.date_cap_cases: collections.Counter = collections.Counter()  # the three cases of the capped sweep mode
        self.convert_same = 0  # convert_type to text steps proven 'same'
        self.convert_refusals: collections.Counter = collections.Counter()  # named refusals of a convert, by type
        self.convert_errors: collections.Counter = collections.Counter()  # engine errors of convert steps, by text
        self.convert_chains: collections.Counter = collections.Counter()  # (later step kind, outcome) after a convert
        # E2b-2a: per target type, the statuses, "same-with-errors" and "refusal:<kind>" counts of the five rewriting types
        self.conv_new: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        self.conv_new_chains: collections.Counter = collections.Counter()  # earlier step kind -> converts after it
        # Clean-column chains after a convert to one of the five rewriting types: (type, kind, status) -> count.
        self.convert_clean_chains: collections.Counter = collections.Counter()
        # TASK 67 W2: (type, kind) -> `same` results whose kept rows are neither none nor all (non-empty partial results).
        self.convert_clean_partial: collections.Counter = collections.Counter()
        # G1a: the same for a converted column that holds NULL cells, and (type, kind) -> non-degenerate filter cases.
        self.convert_null_chains: collections.Counter = collections.Counter()
        self.convert_null_partial: collections.Counter = collections.Counter()
        # B1-2: the same for a converted column that holds unconvertible cells (NULL in the store), two-stage reference.
        self.convert_lossy_chains: collections.Counter = collections.Counter()
        self.convert_lossy_partial: collections.Counter = collections.Counter()
        self.failed = False

    def fail(self, msg: str) -> None:
        self.failed = True
        print("FAILED " + msg)


def _make_table(
    store: DuckStore, tmp: Path, name: str, headers: list[str], nrows: int, rnd: random.Random, tally: Tally,
    *, keep_every_row: bool = False, pooled: bool = False,
) -> tuple[list[str], list[dict[str, Any]]] | None:
    """Import a random CSV through the real import path. Returns (engine headers, engine rows) or None
    when the store import refuses the headers (counted; a plan-only check runs on them)."""
    path = tmp / f"{name}.csv"
    if keep_every_row:
        write_csv_no_blank_rows(path, headers, nrows, rnd)
    else:
        write_csv(path, headers, nrows, rnd, pooled)
    try:
        try:
            cand = parse_file(path)
        except Exception:
            tally.import_refused += 1
            return None
        try:
            import_csv_to_store(store, name, path, {})
        except Exception:
            tally.import_refused += 1
            _plan_only(cand, name, rnd, tally)
            return None
    finally:
        path.unlink(missing_ok=True)
    stored = [c for c, _ in store.columns(name)]
    if stored != list(cand.headers):
        tally.fail(f"import headers differ: engine={list(cand.headers)} stored={stored}")
        return None
    return list(cand.headers), [dict(r) for r in cand.rows]


def _plan_only(cand: Any, name: str, rnd: random.Random, tally: Tally) -> None:
    """The store cannot hold this table. Check the plan against the engine anyway: an engine error must
    be matched by text; a plan that produces SQL is only counted."""
    for _ in range(4):
        op = rnd.choice(OPS)
        step = gen_step(rnd, list(cand.headers), len(cand.rows), op)
        try:
            c2 = ImportCandidate("csv", list(cand.headers), [dict(r) for r in cand.rows], {}, [])
            apply_transformations(c2, [copy.deepcopy(step)])
            eng_err = None
        except Exception as exc:
            eng_err = str(exc)
        try:
            res = pq_plan.plan_step(name, list(cand.headers), copy.deepcopy(step))
        except Exception as exc:
            tally.fail(f"plan-only crash {exc!r} step={step!r}")
            continue
        if isinstance(res, pq_plan.PlanRefusal):
            if (
                eng_err is not None and res.expected_error != eng_err
                and not isinstance(res, pq_plan.PlanNeedsFacts)
            ):
                tally.fail(f"plan-only text differs plan={res.expected_error!r} engine={eng_err!r}")
            elif eng_err is None and res.expected_error is not None:
                tally.fail(f"plan-only claims engine error {res.expected_error!r}")
            tally.plan_only["refused" if eng_err is None else "engine-error-same"] += 1
        else:
            if eng_err is not None:
                tally.fail(f"plan-only SQL but engine raised {eng_err!r}")
            tally.plan_only["sql"] += 1


def _iters_for(size_index: int, iters: int) -> int:
    # Tables of 0, 1, 2, 5 rows are cheap; the big table (last) gets a smaller share.
    return max(3, iters // 20) if size_index == 5 else iters


def _run_seed(
    store: DuckStore, tmp: Path, rows: int, seed: int, iters: int, tally: Tally, ops: list[str] | None = None
) -> None:
    rnd = random.Random(seed * 1_000_003 + rows)
    sizes = [0, 1, 2, 5, 12, rows]
    for si, nrows in enumerate(sizes):
        for t_idx in range(2 if si < 5 else 1):
            hdrs = gen_headers(rnd)
            src = f"src_{rows}_{seed}_{si}_{t_idx}"
            pooled = rnd.random() < 0.5 or si == 4  # the 12-row tables always repeat their cells
            made = _make_table(store, tmp, src, hdrs, nrows, rnd, tally, pooled=pooled)
            if made is None:
                made = _make_table(store, tmp, src, gen_clean_headers(rnd), nrows, rnd, tally, pooled=pooled)
                if made is None:
                    continue
            headers, cand_rows = made
            per_table = max(1, _iters_for(si, iters) // (2 if si < 5 else 1))
            for op in (ops or OPS):
                for _ in range(per_table):
                    if op == "remove_blank_rows" and nrows > 0 and rnd.random() < 0.6:
                        _run_blank_chain(store, rnd, src, headers, cand_rows, tally, rows, seed)
                        continue
                    operator = None
                    if op == "filter_rows":
                        pick = rnd.random()
                        if pick < 0.7:
                            operator = pq_plan.TEXT_FILTER_OPERATORS[tally.filter_cycle % len(pq_plan.TEXT_FILTER_OPERATORS)]
                            tally.filter_cycle += 1
                        elif pick < 0.85:  # the typed operators get a fixed share too: they must always be refused by name
                            operator = (
                                pq_plan.NUMERIC_FILTER_OPERATORS + pq_plan.DATE_FILTER_OPERATORS
                            )[tally.typed_cycle % (len(pq_plan.NUMERIC_FILTER_OPERATORS) + len(pq_plan.DATE_FILTER_OPERATORS))]
                            tally.typed_cycle += 1
                    step = gen_step(rnd, headers, nrows, op, cand_rows, operator)
                    target = f"tgt_{rnd.randrange(10**9)}"
                    chain = rnd.random() < 0.5
                    if isinstance(step, dict) and step.get("op") == "filter_rows" and step.get("operator") in NUMERIC_OPERATORS:
                        # The numeric filters run in `_run_numeric_seed`, on columns built for them. The step is still
                        # drawn (and the chain flag) so that the variants of every other op stay what they were.
                        continue
                    if isinstance(step, dict) and step.get("op") == "filter_rows" and step.get("operator") in pq_plan.DATE_FILTER_OPERATORS:
                        continue  # likewise the date filters: `_run_date_seed` runs them on columns built for them
                    try:
                        status, detail, derived = check_step(headers, cand_rows, store, src, step, target, keep=chain)
                    except Exception as exc:
                        status, detail, derived = "crash", f"unexpected {exc!r}", None
                    tally.by_op[op][status] += 1
                    if op == "filter_rows" and isinstance(step, dict) and step.get("op") == "filter_rows":
                        operator = step.get("operator")
                        if isinstance(operator, str) and operator in tally.by_operator:
                            tally.by_operator[operator][status] += 1
                    if status in ("differs", "crash"):
                        tally.fail(f"variant {op} rows={nrows} seed={seed} step={step!r}: {detail}")
                    if derived is not None:
                        try:
                            _run_chain(store, rnd, target, derived, tally, rows, seed)
                        finally:
                            try:
                                store.drop_table(target)
                            except Exception:
                                pass
            store.drop_table(src)


def _run_blank_chain(
    store: DuckStore, rnd: random.Random, src: str, headers: list[str], cand_rows: list[dict[str, Any]],
    tally: Tally, rows: int, seed: int,
) -> None:
    """An imported table never holds an all-blank row (the import drops them), so remove_blank_rows only has work
    after a step that can make rows blank: keep a random subset of the columns, then remove the blank rows."""
    blanks = {h: sum(1 for r in cand_rows if r.get(h) in (None, "")) for h in headers}
    if rnd.random() < 0.7 and max(blanks.values()) > 0:
        # one column that holds blank cells: every row blank there is all-blank after the step
        subset = [rnd.choice([h for h in headers if blanks[h] == max(blanks.values())])]
    else:
        subset = rnd.sample(headers, rnd.randint(1, min(len(headers), 2) if rnd.random() < 0.5 else len(headers)))
    keep = {"op": "keep_columns", "columns": subset}
    d1 = f"blank_{rnd.randrange(10**9)}"
    try:
        status, detail, derived = check_step(headers, cand_rows, store, src, keep, d1, keep=True)
    except Exception as exc:
        status, detail, derived = "crash", f"unexpected {exc!r}", None
    tally.by_op["keep_columns"][status] += 1
    if status in ("differs", "crash"):
        tally.fail(f"blank chain keep_columns rows={rows} seed={seed} step={keep!r}: {detail}")
    if derived is None:
        return
    h1, r1 = derived
    d2 = f"blankout_{rnd.randrange(10**9)}"
    step2 = {"op": "remove_blank_rows"}
    try:
        status, detail, _ = check_step(h1, r1, store, d1, step2, d2)
    except Exception as exc:
        status, detail = "crash", f"unexpected {exc!r}"
    finally:
        try:
            store.drop_table(d1)
        except Exception:
            pass
    tally.by_op["remove_blank_rows"][status] += 1
    tally.blank_removed += 1 if len(r1) and any(not any(v not in (None, "") for v in row.values()) for row in r1) else 0
    if status in ("differs", "crash"):
        tally.fail(f"blank chain remove_blank_rows rows={rows} seed={seed} columns={subset!r}: {detail}")


def _run_chain(store: DuckStore, rnd: random.Random, d1: str, derived: Any, tally: Tally, rows: int, seed: int) -> None:
    h1, r1 = derived
    op2 = rnd.choice(OPS)
    step2 = gen_step(rnd, h1, len(r1), op2, r1)
    d2 = f"chain_{rnd.randrange(10**9)}"
    try:
        status, detail, _ = check_step(h1, r1, store, d1, step2, d2)
    except Exception as exc:
        status, detail = "crash", f"unexpected {exc!r}"
    tally.chains[status] += 1
    if status in ("differs", "crash"):
        tally.fail(f"chain {op2} rows={rows} seed={seed} step={step2!r}: {detail}")


# ----------------------------------------------------------------------------------------------------------------
# Slice E2a-2 S1: the numeric filters on generated number columns
# ----------------------------------------------------------------------------------------------------------------

# Plain forms (the store compares them exactly): signs, leading and trailing zeros, a bare point, plain spaces.
NUM_SAFE = [
    "0", "1", "-1", "5", "5.0", "05", "+5", "-0", "0.0", ".5", "5.", "+.5", "-.5", "  7  ", "10", "-3", "1.5",
    "3.14159", "007", "100", "99", "-99.99", "4.5", "5.5", "6", "4",
]
# Equal numbers in different forms, and numbers that differ only far behind the point (digits 11 to 18).
NUM_TIES = [
    "5", "5.0", "05", "+5", "5.00", "-0", "0", "0.0", "+0", ".5", "5.", "+.5", "4.9999999999999999",
    "5.000000000000000001", "4.999999999999999999", "4.9999999999", "5.0000000001", "4.99999999999",
    "5.00000000001", "1.0000000000123456", "1.0000000000123457", "1.0000000000123455",
]
# 18 integer digits and 18 fraction digits (the widest plain form), and the neighbours of the widest.
NUM_LONG = [
    "123456789012345678", "123456789012345679", "123456789012345677", "-123456789012345678",
    "999999999999999999", "999999999999999999.999999999999999999", "-999999999999999999.999999999999999999",
    "123456789012345678.123456789012345678", "123456789012345678.123456789012345679",
    "0.000000000000000001", "-0.000000000000000001", "0.999999999999999999", "100000000000000000",
]
# Not plain, but the engine reads them as numbers: the store refuses a column that holds one.
NUM_EXOTIC = [
    "1e5", "1E+2", "1_000", "\t5", " 5\t", " 5", "5 ", "５", "٣", "١٢٣", "5\n",
    "\n5", "12345678901234567890", "0.0000000000000000001", "1234567890123456789", "0.1234567890123456789",
    "+0005_0", "1e-3", "1e5 ", " 5",
]
# The engine rejects them: the first one in row order is reported with its row and its text in Python's quoting.
NUM_BAD = [
    "abc", "0x10", "NaN", "Infinity", "-Infinity", "nan", "inf", "1,5", "  ", "   ", "N/A", "5 5", "--5", "1e", "'",
    "\"", "it's", "say \"hi\"", "a\\b", "a\tb", " x", "a\x01b", "é", "日本", "\U0001f600", "NULL",
    "-", "+", ".", "1.2.3", "٣x", "5%", "$5", "1 000", "zzz", "Abc", "a\nb", "x y", "\x7f",
]
NUM_VALUES = [
    "0", "5", "-3", "10", "1.5", "3.14159", "+5", "5.0", "05", "-0", "0.0", ".5", "5.", "+.5", " 7 ", "\t5\n",
    "1e-18", "1e19", "1.00000000000000000000", "4.999999999999999999", "5.000000000000000001",
    "123456789012345678", "123456789012345678.123456789012345678", "1.0000000000123456", "1.0000000000123457",
    "-123456789012345678", "0.1234567890123456789", "1e-19", "1e20", "1e30", "1e999999999", "1e-999999999",
    "abc", "", "NaN", "Infinity", "-Infinity", " ", "0x10", "1_0", "1e2", "-1e1", "100000000000000000",
]
NUM_NORMAL_VALUES = ["5", "0", "-3", "1.5", "10", "4.999999999999999999", "123456789012345678", "1.0000000000123456"]
NUM_KINDS = [
    "safe", "ties", "long", "empties", "spaces", "exotic", "exotic_then_bad", "bad_first", "bad_mid", "bad_last",
    "two_bads", "bad_only", "text", "all_empty",
]
NUM_SAME_KINDS = ["safe", "ties", "long", "empties"]  # columns on which a normal value must give `same`


def _numeric_column(rnd: random.Random, kind: str, n: int) -> list[str]:
    def pool(cells: list[str]) -> list[str]:
        return [rnd.choice(cells) for _ in range(n)]

    def with_at(cells: list[str], position: int, value: str) -> list[str]:
        if cells:
            cells[max(0, min(position, n - 1))] = value
        return cells

    if kind == "safe":
        return pool(NUM_SAFE)
    if kind == "ties":
        return pool(NUM_TIES)
    if kind == "long":
        return pool(NUM_LONG)
    if kind == "empties":
        return [rnd.choice(["", "", rnd.choice(NUM_SAFE), rnd.choice(NUM_TIES)]) for _ in range(n)]
    if kind == "all_empty":
        return [""] * n
    if kind == "spaces":
        cells = pool(NUM_SAFE)
        for _ in range(rnd.randint(1, 2)):
            with_at(cells, rnd.randrange(max(1, n)), rnd.choice(["  ", "   ", " "]))
        return cells
    if kind == "exotic":
        cells = pool(NUM_SAFE)
        for _ in range(rnd.randint(1, 3)):
            with_at(cells, rnd.randrange(max(1, n)), rnd.choice(NUM_EXOTIC))
        return cells
    if kind == "exotic_then_bad":  # unusual numbers first: the engine still raises at the bad cell behind them
        cells = pool(NUM_SAFE)
        with_at(cells, n // 4, rnd.choice(NUM_EXOTIC))
        with_at(cells, n // 2, rnd.choice(NUM_EXOTIC))
        with_at(cells, (3 * n) // 4, rnd.choice(NUM_BAD))
        return cells
    if kind == "bad_first":
        return with_at(pool(NUM_SAFE), 0, rnd.choice(NUM_BAD))
    if kind == "bad_mid":
        return with_at(pool(NUM_SAFE), n // 2, rnd.choice(NUM_BAD))
    if kind == "bad_last":
        return with_at(pool(NUM_SAFE), n - 1, rnd.choice(NUM_BAD))
    if kind == "two_bads":  # the first bad cell in row order sorts AFTER the second one in text order
        low, high = sorted(rnd.sample(["abc", "Abc", "zzz", "N/A", "0x10", "x"], 2))
        cells = pool(NUM_SAFE)
        with_at(cells, n // 3, high)
        with_at(cells, (2 * n) // 3 + 1 if n > 2 else n - 1, low)
        return cells
    if kind == "bad_only":
        return pool(NUM_BAD)
    return pool(["abc", "Total", "x y", "N/A", "", "text"])  # "text"


def _make_numeric_table(
    store: DuckStore, tmp: Path, name: str, nrows: int, rnd: random.Random, tally: Tally,
) -> tuple[list[str], list[dict[str, Any]]] | None:
    """A table whose first column is a row id and whose other columns are one of each kind of number column,
    imported through the real import path. Returns the engine's headers and rows."""
    columns = {"id": [f"r{i}" for i in range(nrows)]}
    for kind in NUM_KINDS:
        columns["c_" + kind] = _numeric_column(rnd, kind, nrows)
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(columns))
        for i in range(nrows):
            w.writerow([columns[h][i] for h in columns])
    try:
        try:
            cand = parse_file(path)
            import_csv_to_store(store, name, path, {})
        except Exception as exc:
            tally.fail(f"numeric table {name} could not be imported: {exc!r}")
            return None
    finally:
        path.unlink(missing_ok=True)
    stored = [c for c, _ in store.columns(name)]
    if stored != list(cand.headers):
        tally.fail(f"numeric table import headers differ: engine={list(cand.headers)} stored={stored}")
        return None
    return list(cand.headers), [dict(r) for r in cand.rows]


def _numeric_value(rnd: random.Random, rows: list[dict[str, Any]], column: str) -> Any:
    c = rnd.random()
    if c < 0.55:
        return rnd.choice(NUM_VALUES)
    cells = [r.get(column) for r in rows if isinstance(r.get(column), str)]
    if c < 0.85 and cells:
        return rnd.choice(cells)
    return pick_value(rnd, rows, column)


def _note_numeric(tally: Tally, kind: str, operator: Any, status: str, detail: str) -> None:
    tally.by_op["filter_rows"][status] += 1
    if isinstance(operator, str) and operator in tally.by_operator:
        tally.by_operator[operator][status] += 1
    tally.numeric_kinds[kind][status] += 1
    if status == "refused":
        tally.refusal_kinds[refusal_kind(detail) or "unnamed"] += 1
    elif status == "engine-error-same" and POSITION_ERROR.match(detail.split(": ", 1)[-1]):
        tally.positioned += 1


_TARGETS = iter(range(10**12))

# The tool's own reading of "written in the plain form the store compares exactly" (not the plan's pattern object):
# plain spaces, a sign, at most 18 digits on each side of a point.
_TOOL_SAFE_CELL = re.compile(r"[ ]*[+-]?(?:[0-9]{1,18}(?:\.[0-9]{0,18})?|\.[0-9]{1,18})[ ]*")


def _holds_unusual_number(rows: list[dict[str, Any]], column: str) -> bool:
    """True when some non-empty cell of ``column`` is not in the plain form but is a finite number for Python."""
    from decimal import Decimal, InvalidOperation

    for row in rows:
        cell = row.get(column)
        if not isinstance(cell, str) or cell == "" or _TOOL_SAFE_CELL.fullmatch(cell) is not None:
            continue
        try:
            if Decimal(cell.strip()).is_finite():
                return True
        except (InvalidOperation, ValueError):
            continue
    return False


def _value_is_not_exact(value: Any) -> bool:
    """True when a filter value is not an exact DECIMAL(38,18): it needs a digit beyond the 18th after the point or is
    20 or more digits wide on the left. Worked out here from the value itself with fractions, not by the plan's rule."""
    from decimal import Decimal, InvalidOperation
    from fractions import Fraction

    try:
        number = Decimal(value.strip()) if isinstance(value, str) else Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        return False
    if not number.is_finite() or number == 0:
        return False
    if number.adjusted() > 19 or number.adjusted() < -18:
        return True  # 20 or more integer digits, or a non-zero digit beyond the 18th after the point
    scaled = Fraction(number) * 10**18
    return scaled.denominator != 1


def _unproven_refusal(
    kind: str, rows: list[dict[str, Any]], step: Any, detail: str, facts_run_cap: int | None
) -> str | None:
    """Why a named refusal of a numeric filter is NOT justified by the table and the step, or None when it is.

    The refusal text is only believed when its own condition is true in the data: a plan that refuses where nothing
    stops it would otherwise count as a harmless "refused" and hide a missing filter."""
    column = step.get("column") if isinstance(step, dict) else None
    value = step.get("value") if isinstance(step, dict) else None
    named = refusal_kind(detail)
    if kind in NUM_SAME_KINDS and value in NUM_NORMAL_VALUES:
        return f"refusal {detail[:80]!r} on a {kind} column with the normal value {value!r}"
    if named == "exotic-number":
        if not isinstance(column, str) or not _holds_unusual_number(rows, column):
            return f"exotic-number refusal but column {column!r} holds no unusual number"
    elif named == "value-digits":
        if not _value_is_not_exact(value):
            return f"value-digits refusal but the value {value!r} is exact"
    elif named == "run-cap":
        if facts_run_cap is None:
            return "run-cap refusal but no run cap was passed in"
    return None


def _numeric_case(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], src: str, step: Any,
    kind: str, label: str, *, keep: bool = False, facts_run_cap: int | None = None,
) -> Any:
    target = f"numt_{next(_TARGETS)}"
    try:
        status, detail, derived = check_step(
            headers, rows, store, src, step, target, keep=keep, facts_run_cap=facts_run_cap
        )
    except Exception as exc:
        status, detail, derived = "crash", f"unexpected {exc!r}", None
    if status == "refused":
        unproven = _unproven_refusal(kind, rows, step, detail, facts_run_cap)
        if unproven is not None:
            status, detail = "differs", unproven
    _note_numeric(tally, kind, step.get("operator") if isinstance(step, dict) else None, status, detail)
    if status in ("differs", "crash"):
        tally.fail(f"numeric {label} kind={kind} step={step!r}: {detail}")
    return (target, derived) if derived is not None else None


def _numeric_prestep(rnd: random.Random, nrows: int, column: str) -> dict[str, Any]:
    """A step run before the numeric filter, so the filter sees other rows in another order and its error
    position is no longer the position in the file."""
    c = rnd.random()
    if c < 0.25:
        return {"op": "keep_top_rows", "count": rnd.choice([0, 1, nrows, max(0, nrows - 1), nrows // 2, rnd.randint(0, nrows)])}
    if c < 0.5:
        return {"op": "remove_top_rows", "count": rnd.choice([0, 1, min(nrows, 2), nrows // 3, rnd.randint(0, nrows)])}
    if c < 0.7:
        return {"op": "remove_duplicates", "columns": [column]}
    if c < 0.85:
        return {"op": "filter_rows", "column": "id", "operator": rnd.choice(["does_not_end_with", "ends_with"]),
                "value": rnd.choice(["1", "2", "3", "0"])}
    return {"op": "filter_rows", "column": column, "operator": "is_not_blank", "value": ""}


def _run_numeric_seed(store: DuckStore, tmp: Path, rows: int, seed: int, iters: int, tally: Tally) -> None:
    rnd = random.Random(seed * 2_000_033 + rows)
    for si, nrows in enumerate([0, 1, 2, 5, 12, rows]):
        src = f"num_{rows}_{seed}_{si}"
        made = _make_numeric_table(store, tmp, src, nrows, rnd, tally)
        if made is None:
            continue
        headers, cand_rows = made
        # 1. every operator on the four kinds of column that always compare exactly, with a normal value
        for kind in NUM_SAME_KINDS:
            for operator in NUMERIC_OPERATORS:
                step = {"op": "filter_rows", "column": "c_" + kind, "operator": operator,
                        "value": rnd.choice(NUM_NORMAL_VALUES)}
                _numeric_case(store, tally, headers, cand_rows, src, step, kind, f"rows={nrows} seed={seed}")
        # 2. random column kinds, values and operators; a share of them after an earlier step
        for _ in range(max(10, _iters_for(si, iters) // 6)):
            operator = NUMERIC_OPERATORS[tally.numeric_cycle % len(NUMERIC_OPERATORS)]
            tally.numeric_cycle += 1
            kind = rnd.choice(NUM_KINDS)
            column = "c_" + kind if rnd.random() > 0.06 else rnd.choice(["zz", " c_safe ", "", "C_SAFE"])
            step = {"op": "filter_rows", "column": column, "operator": operator,
                    "value": _numeric_value(rnd, cand_rows, column)}
            if rnd.random() < 0.5 and nrows > 0:
                pre = _numeric_prestep(rnd, nrows, "c_" + kind)
                d1 = f"numpre_{rnd.randrange(10**9)}"
                try:
                    status, detail, derived = check_step(headers, cand_rows, store, src, pre, d1, keep=True)
                except Exception as exc:
                    status, detail, derived = "crash", f"unexpected {exc!r}", None
                tally.by_op[pre["op"]][status] += 1
                if status in ("differs", "crash"):
                    tally.fail(f"numeric prestep rows={nrows} seed={seed} step={pre!r}: {detail}")
                if derived is not None:
                    h1, r1 = derived
                    try:
                        _numeric_case(store, tally, h1, r1, d1, step, kind, f"after {pre!r} rows={nrows} seed={seed}")
                        tally.numeric_chains["run"] += 1
                    finally:
                        try:
                            store.drop_table(d1)
                        except Exception:
                            pass
                continue
            _numeric_case(store, tally, headers, cand_rows, src, step, kind, f"rows={nrows} seed={seed}")
        store.drop_table(src)
    _numeric_deliberate(store, tmp, seed, tally, rows)


def _numeric_deliberate(store: DuckStore, tmp: Path, seed: int, tally: Tally, rows: int) -> None:
    """Cases that must meet each named refusal of a numeric filter (the engine succeeds on all of them), so the
    floor of one example per refusal kind never depends on chance."""
    name = f"numdel_{rows}_{seed}"
    cells = {
        "id": [f"r{i}" for i in range(6)],
        "ok": ["1", "2", "3", "4", "5", ""],
        "ex": ["1", "2", "1e5", "3", "4", ""],
        "five": ["1e5", "1e6", "1e7", "1e8", "1e9", "2"],
    }
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(cells))
        for i in range(6):
            w.writerow([cells[h][i] for h in cells])
    try:
        cand = parse_file(path)
        import_csv_to_store(store, name, path, {})
    finally:
        path.unlink(missing_ok=True)
    headers, cand_rows = list(cand.headers), [dict(r) for r in cand.rows]
    for operator in NUMERIC_OPERATORS:
        step = {"op": "filter_rows", "column": "ex", "operator": operator, "value": "2"}
        _numeric_case(store, tally, headers, cand_rows, name, step, "deliberate-exotic", f"seed={seed}")
        step = {"op": "filter_rows", "column": "five", "operator": operator, "value": "5"}
        _numeric_case(store, tally, headers, cand_rows, name, step, "deliberate-cap", f"seed={seed}", facts_run_cap=2)
    for value in ("0.1234567890123456789", "1e30", "1e999999999", "1e20", "1e-19", "-1e30"):
        for operator in NUMERIC_OPERATORS:
            step = {"op": "filter_rows", "column": "ok", "operator": operator, "value": value}
            _numeric_case(store, tally, headers, cand_rows, name, step, "deliberate-digits", f"seed={seed}")
    store.drop_table(name)


# ----------------------------------------------------------------------------------------------------------------
# Slice E2a-2 S3: sort_rows on generated number and text columns
# ----------------------------------------------------------------------------------------------------------------

SORT_DIRECTIONS = ["asc", "desc"]
# Equal numbers in different forms (they must keep their original order) next to a few other numbers.
SORT_TIE_FORMS = [
    "5", "5.0", "05", "+5", "-0", "0", "0.0", ".5", "5.", "+0", "-0.0", "5.00", "  5  ", "+.5", "4", "6", "-5", "10", "9",
    "1.5", "05.50", "5.5",
]
SORT_CASE_WORDS = ["apple", "Apple", "APPLE", "Zebra", "zebra", "banana", "Banana", "aPPle", "ZEBRA", "b", "B", "a", "A"]
SORT_ACCENT_WORDS = ["é", "e", "É", "E", "ñ", "n", "ü", "u", "Éa", "ea", "eä", "ÿ", "z", "Z", "ß", "ss", "ı", "i", "I", "İ"]
# Code points above the surrogate range and astral ones (UTF-16 order would put the astral ones before U+E000).
SORT_ASTRAL_WORDS = [
    "\U0001f600", "a", "z", "\U0001d49c", "", "é", "日本", "\U0001f600x", "\U00010000", "퟿", "　a",
    "\U0010ffff", "Ａ", "A",
]
SORT_PUNCT_WORDS = ["!", "~", "_", "-", "a-b", "a_b", "a b", "a.b", "(x)", "[x]", "\"q\"", "'q'", "a\\b", "a\tb", " a", "a ", "~a", "{"]
SORT_DIGIT_WORDS = ["10", "9", "1a", "a1", "100", "2", "0x10", "1e5", "007", "7", "07", "1 000", "$5", "5%", "1,5", "-1", "+1"]
SORT_EQUAL_WORDS = ["same", "same", "same", "other", "same", "other"]
SORT_EXTRA_KINDS = [
    "ties_forms", "num_empties", "txt_case", "txt_accents", "txt_astral", "txt_punct", "txt_digits", "txt_long",
    "txt_equal", "txt_empties", "spaces_only", "mixed_word", "exotic_only",
]
SORT_KINDS = NUM_KINDS + SORT_EXTRA_KINDS
SORT_NUMERIC_KINDS = {"safe", "ties", "long", "empties", "all_empty", "ties_forms", "num_empties"}


# The engine reads a file of at most 500,000 cells: at the largest size some kinds are left out (each family remains).
SORT_CELL_BUDGET = 480_000
SORT_KINDS_LEFT_OUT_AT_SCALE = {"all_empty", "bad_last", "two_bads", "spaces", "txt_digits", "txt_empties", "exotic", "bad_mid"}


def _sort_kinds_for(nrows: int) -> list[str]:
    """The kinds of column a table of ``nrows`` rows gets: all of them while the file stays under the engine's cell limit."""
    if (len(SORT_KINDS) + 1) * nrows <= SORT_CELL_BUDGET:
        return list(SORT_KINDS)
    return [kind for kind in SORT_KINDS if kind not in SORT_KINDS_LEFT_OUT_AT_SCALE]


def _sort_family(kind: str) -> str:
    return "numeric" if kind in SORT_NUMERIC_KINDS else "text"


def _sort_column(rnd: random.Random, kind: str, n: int) -> list[str]:
    def pool(cells: list[str]) -> list[str]:
        return [rnd.choice(cells) for _ in range(n)]

    if kind in NUM_KINDS:
        return _numeric_column(rnd, kind, n)
    if kind == "ties_forms":
        return pool(SORT_TIE_FORMS)
    if kind == "num_empties":
        return [rnd.choice(["", rnd.choice(SORT_TIE_FORMS), rnd.choice(NUM_SAFE), rnd.choice(NUM_TIES)]) for _ in range(n)]
    if kind == "txt_case":
        return pool(SORT_CASE_WORDS)
    if kind == "txt_accents":
        return pool(SORT_ACCENT_WORDS)
    if kind == "txt_astral":
        return pool(SORT_ASTRAL_WORDS)
    if kind == "txt_punct":
        return pool(SORT_PUNCT_WORDS)
    if kind == "txt_digits":
        return pool(SORT_DIGIT_WORDS)
    if kind == "txt_long":
        return ["x" * rnd.choice([40, 80, 200]) + "".join(rnd.choice("abAB") for _ in range(rnd.randint(0, 6))) for _ in range(n)]
    if kind == "txt_equal":
        return pool(SORT_EQUAL_WORDS)
    if kind == "txt_empties":
        return [rnd.choice(["", "", rnd.choice(SORT_CASE_WORDS), rnd.choice(SORT_ACCENT_WORDS)]) for _ in range(n)]
    if kind == "spaces_only":
        return [rnd.choice(["  ", " ", rnd.choice(SORT_TIE_FORMS), rnd.choice(NUM_SAFE), "   "]) for _ in range(n)]
    if kind == "mixed_word":  # numbers plus one word: the column is text, so "10" sorts before "9"
        cells = pool(SORT_TIE_FORMS)
        if cells:
            cells[rnd.randrange(n)] = rnd.choice(["abc", "N/A", "x"])
        return cells
    if kind == "exotic_only":  # plain numbers and unusual forms, no word: refused by name
        cells = pool(NUM_SAFE)
        for _ in range(rnd.randint(1, 3)):
            if cells:
                cells[rnd.randrange(n)] = rnd.choice(NUM_EXOTIC)
        return cells
    raise ValueError(f"unknown sort column kind {kind!r}")


def _make_sort_table(
    store: DuckStore, tmp: Path, name: str, nrows: int, rnd: random.Random, tally: Tally, kinds: list[str],
) -> tuple[list[str], list[dict[str, Any]]] | None:
    """A table with a row id column and one column of each of ``kinds``, imported through the real import path."""
    columns = {"id": [f"r{i}" for i in range(nrows)]}
    for kind in kinds:
        columns["s_" + kind] = _sort_column(rnd, kind, nrows)
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(columns))
        for i in range(nrows):
            w.writerow([columns[h][i] for h in columns])
    try:
        try:
            cand = parse_file(path)
            import_csv_to_store(store, name, path, {})
        except Exception as exc:
            tally.fail(f"sort table {name} could not be imported: {exc!r}")
            return None
    finally:
        path.unlink(missing_ok=True)
    stored = [c for c, _ in store.columns(name)]
    if stored != list(cand.headers):
        tally.fail(f"sort table import headers differ: engine={list(cand.headers)} stored={stored}")
        return None
    return list(cand.headers), [dict(r) for r in cand.rows]


def _decimal_of(cell: str) -> Any:
    """The finite number Python reads in ``cell`` (spaces stripped), or None."""
    from decimal import Decimal, InvalidOperation

    try:
        number = Decimal(cell.strip())
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _holds_unparseable_cell(rows: list[dict[str, Any]], column: str) -> bool:
    """True when some non-empty cell of ``column`` is no number for Python (so the engine sorts the column as text)."""
    return any(
        isinstance(row.get(column), str) and row[column] != "" and _decimal_of(row[column]) is None for row in rows
    )


def _count_unusual(rows: list[dict[str, Any]], column: str) -> int:
    """How many non-empty cells of ``column`` are not in the plain form but are finite numbers for Python."""
    return sum(
        1 for row in rows
        if isinstance(row.get(column), str) and row[column] != "" and _TOOL_SAFE_CELL.fullmatch(row[column]) is None
        and _decimal_of(row[column]) is not None
    )


def _unproven_sort_refusal(
    rows: list[dict[str, Any]], step: Any, detail: str, facts_run_cap: int | None
) -> str | None:
    """Why a named refusal of a sort is NOT justified by the table, or None when it is (worked out from the cells with
    Python's own Decimal, not by the plan's rule). A column with a cell that is no number is text: never refused."""
    column = step.get("column") if isinstance(step, dict) else None
    named = sort_refusal_kind(detail)
    if not isinstance(column, str):
        return f"refusal {detail[:80]!r} for column {column!r}"
    if named is None:
        return f"unnamed sort refusal {detail[:80]!r}"
    if named == "exotic-number":
        if _holds_unparseable_cell(rows, column):
            return f"exotic-number refusal but column {column!r} holds a cell that is no number (a text sort)"
        if _count_unusual(rows, column) == 0:
            return f"exotic-number refusal but column {column!r} holds no unusual number"
    elif named == "run-cap":
        if facts_run_cap is None:
            return "run-cap refusal but no run cap was passed in"
        if _count_unusual(rows, column) <= facts_run_cap:
            return f"run-cap refusal but column {column!r} holds no more than {facts_run_cap} unusual numbers"
    return None


def _sort_case(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], src: str, step: Any,
    kind: str, label: str, *, keep: bool = False, facts_run_cap: int | None = None,
    types: dict[str, str] | None = None,
) -> Any:
    target = f"sortt_{next(_TARGETS)}"
    try:
        status, detail, derived = check_step(
            headers, rows, store, src, step, target, keep=keep, facts_run_cap=facts_run_cap, types=types
        )
    except CollationError:
        raise
    except Exception as exc:
        status, detail, derived = "crash", f"unexpected {exc!r}", None
    if status == "refused":
        unproven = _unproven_sort_refusal(rows, step, detail, facts_run_cap)
        if unproven is not None:
            status, detail = "differs", unproven
    tally.by_op["sort_rows"][status] += 1
    tally.sort_kinds[kind][status] += 1
    if status == "same" and isinstance(step, dict) and step.get("direction") in SORT_DIRECTIONS:
        tally.sort_same[(step["direction"], _sort_family(kind))] += 1
    elif status == "refused":
        tally.sort_refusals[sort_refusal_kind(detail) or "unnamed"] += 1
    if status in ("differs", "crash"):
        tally.fail(f"sort {label} kind={kind} step={step!r}: {detail}")
    return (target, derived) if derived is not None else None


def _sort_step(rnd: random.Random, column: str, direction: str | None = None) -> dict[str, Any]:
    return {"op": "sort_rows", "column": column, "direction": direction or rnd.choice(SORT_DIRECTIONS)}


def _invalid_sort_step(rnd: random.Random) -> dict[str, Any]:
    """A sort the engine refuses: the plan must carry the engine's own text, in the engine's order of checks."""
    step = _sort_step(rnd, "s_safe")
    pick = rnd.randrange(6)
    if pick == 0:
        step["column"] = rnd.choice(["zz", " s_safe ", "", "S_SAFE", "id2"])
    elif pick == 1:
        step["direction"] = rnd.choice(["ASC", "ascending", "", None, 5, " asc", "DESC", "up", True])
    elif pick == 2:
        step["column"], step["direction"] = "zz", "sideways"  # both wrong: the engine names the direction first
    elif pick == 3:
        step["extra"] = "x"
    elif pick == 4:
        del step["direction"]
    else:
        step["column"] = rnd.choice([None, 5, ["s_safe"]])
    return step


def _run_sort_seed(store: DuckStore, tmp: Path, rows: int, seed: int, iters: int, tally: Tally) -> None:
    require_code_point_order(store)
    rnd = random.Random(seed * 3_000_017 + rows)
    for si, nrows in enumerate([0, 1, 2, 5, 12, rows]):
        src = f"srt_{rows}_{seed}_{si}"
        kinds = _sort_kinds_for(nrows)
        made = _make_sort_table(store, tmp, src, nrows, rnd, tally, kinds)
        if made is None:
            continue
        headers, cand_rows = made
        # 1. every kind of column, both directions, straight on the imported table
        for kind in kinds:
            for direction in SORT_DIRECTIONS:
                step = _sort_step(rnd, "s_" + kind, direction)
                _sort_case(store, tally, headers, cand_rows, src, step, kind, f"rows={nrows} seed={seed}")
                # the same column untyped (an M query's "any"): the cells decide, so the numeric path stays swept
                _sort_case(store, tally, headers, cand_rows, src, step, kind, f"untyped rows={nrows} seed={seed}",
                           types={h: "any" for h in headers})
        # 2. random kinds and directions: after an earlier row step (so __rn is no longer the file order), before a
        #    later step (a second sort is stable on the first one's order), and invalid sorts
        for _ in range(max(10, _iters_for(si, iters) // 6)):
            kind = rnd.choice(kinds)
            column = "s_" + kind
            step = _sort_step(rnd, column)
            roll = rnd.random()
            if roll < 0.08:
                step = _invalid_sort_step(rnd)
                _sort_case(store, tally, headers, cand_rows, src, step, "invalid", f"rows={nrows} seed={seed}")
                continue
            if roll < 0.5 and nrows > 0:
                pre = _numeric_prestep(rnd, nrows, column)
                d1 = f"srtpre_{rnd.randrange(10**9)}"
                try:
                    status, detail, derived = check_step(headers, cand_rows, store, src, pre, d1, keep=True)
                except Exception as exc:
                    status, detail, derived = "crash", f"unexpected {exc!r}", None
                tally.by_op[pre["op"]][status] += 1
                if status in ("differs", "crash"):
                    tally.fail(f"sort prestep rows={nrows} seed={seed} step={pre!r}: {detail}")
                if derived is not None:
                    h1, r1 = derived
                    try:
                        _sort_case(store, tally, h1, r1, d1, step, kind, f"after {pre!r} rows={nrows} seed={seed}")
                        tally.sort_chains["after a row step"] += 1
                    finally:
                        try:
                            store.drop_table(d1)
                        except Exception:
                            pass
                continue
            if roll < 0.8 and nrows > 0:
                made2 = _sort_case(
                    store, tally, headers, cand_rows, src, step, kind, f"first of two rows={nrows} seed={seed}", keep=True
                )
                if made2 is None:
                    continue
                d1, (h1, r1) = made2
                try:
                    if rnd.random() < 0.5:  # a second sort on another column: stable on the first one's order
                        kind2 = rnd.choice(kinds)
                        step2 = _sort_step(rnd, "s_" + kind2)
                        _sort_case(store, tally, h1, r1, d1, step2, kind2, f"second sort rows={nrows} seed={seed}")
                        tally.sort_chains["sort after a sort"] += 1
                    else:
                        step2 = {"op": rnd.choice(ROW_OPS), "count": rnd.choice([0, 1, 2, nrows // 2, nrows, nrows + 1])}
                        d2 = f"srtnext_{rnd.randrange(10**9)}"
                        try:
                            status, detail, _ = check_step(h1, r1, store, d1, step2, d2)
                        except Exception as exc:
                            status, detail = "crash", f"unexpected {exc!r}"
                        tally.by_op[step2["op"]][status] += 1
                        tally.sort_chains["row step after a sort"] += 1
                        if status in ("differs", "crash"):
                            tally.fail(f"row step after a sort rows={nrows} seed={seed} step={step2!r}: {detail}")
                finally:
                    try:
                        store.drop_table(d1)
                    except Exception:
                        pass
                continue
            _sort_case(store, tally, headers, cand_rows, src, step, kind, f"rows={nrows} seed={seed}")
        store.drop_table(src)
    _sort_deliberate(store, tmp, seed, tally, rows)


def _sort_deliberate(store: DuckStore, tmp: Path, seed: int, tally: Tally, rows: int) -> None:
    """Cases that must meet each named refusal of a sort (the engine succeeds on all of them), so the floor of one
    example per refusal kind never depends on chance; and a column of equal numbers in other forms."""
    name = f"srtdel_{rows}_{seed}"
    cells = {
        "id": [f"r{i}" for i in range(6)],
        "ok": ["3", "1", "2", "1.0", "", "02"],
        "ex": ["3", "1", "1e5", "2", "", "1"],
        "five": ["1e5", "1e6", "1e7", "1e8", "1e9", "2"],
        "ex_word": ["1e5", "x", "1", "2", "", "1e6"],
    }
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(cells))
        for i in range(6):
            w.writerow([cells[h][i] for h in cells])
    try:
        cand = parse_file(path)
        import_csv_to_store(store, name, path, {})
    finally:
        path.unlink(missing_ok=True)
    headers, cand_rows = list(cand.headers), [dict(r) for r in cand.rows]
    for direction in SORT_DIRECTIONS:
        _sort_case(store, tally, headers, cand_rows, name, _sort_step(None, "ex", direction), "deliberate-exotic", f"seed={seed}")
        _sort_case(store, tally, headers, cand_rows, name, _sort_step(None, "five", direction), "deliberate-cap",
                   f"seed={seed}", facts_run_cap=2)
        _sort_case(store, tally, headers, cand_rows, name, _sort_step(None, "ok", direction), "deliberate-ties", f"seed={seed}")
        _sort_case(store, tally, headers, cand_rows, name, _sort_step(None, "ex_word", direction), "deliberate-text", f"seed={seed}")
    store.drop_table(name)



# ----------------------------------------------------------------------------------------------------------------
# Slice E2a-2 S5a: the six date filters on generated date columns
# ----------------------------------------------------------------------------------------------------------------

# Cells the store compares exactly: the safe form with a real calendar date (any mix of date, hh:mm, hh:mm:ss, a
# fraction of 3 or 6 digits, a space or T before the time, plain spaces around).
DATE_SAFE = [
    "2026-01-05", "2026-01-06", "2026-01-04", "2026-01-05 10:00", "2026-01-05T10:00:00", "2026-01-05 10:00:00.123",
    "2026-01-05T23:59:59.999999", "2024-02-29", "2000-02-29", "2026-01-05 00:00:00", "2026-01-05T10:00",
    "0001-01-01", "9999-12-31 23:59:59.999999", "9999-12-31", "  2026-01-06  ", "2026-01-05 10:00:00.500",
    "2026-01-05 10:00:00.000001", "2026-01-05 23:59:59", "2026-01-05 00:00:00.000", "2026-12-31", "2026-01-01",
    "2026-01-05 09:59:59", "2026-01-05 10:00:01", "1999-12-31 23:59", "0004-02-29", "2026-01-05  ",
]
# Equal moments written in different forms, and a few distinct ones: ties for earliest and latest.
DATE_TIES = [
    "2026-01-05", "2026-01-05 00:00:00", "2026-01-05T00:00", "  2026-01-05  ", "2026-01-05 00:00:00.000",
    "2026-01-05T00:00:00.000000", "2026-01-09", "2026-01-09 00:00:00.000", "2026-01-09T00:00:00.000000",
    "2026-01-07", "2026-01-09 00:00", "2026-01-05 00:00:00.000001", "2026-01-08 23:59:59.999999",
]
# Safe form, but not a date for the engine (nor for the store's calendar test): dropped, never an error.
DATE_INVALID = [
    "2026-02-30", "2026-02-29", "1900-02-29", "2026-13-01", "2026-00-10", "2026-04-31", "2026-01-05 23:59:60",
    "2026-01-05 10:60", "2026-01-00", "2026-01-32", "2023-02-29 10:00", "2026-01-05 10:00:60", "2026-06-31 10:00:00.123",
    "2026-01-05 10:99:00", "2026-01-05 10:00:99",
]
DATE_YEAR0 = ["0000-01-01", "0000-12-31", "0000-01-01 10:00", "0000-02-29", "0000-06-15 12:00:00.123"]
# Hour 24 forms (some read by this Python as the next day) and fractions of every length.
DATE_HOUR24 = [
    "2026-01-05T24:00:00", "2026-01-05 24:00", "2026-01-05 24:00:00", "2026-12-31 24:00:00", "2026-01-05T24:00:00.000",
    "2026-01-05 24:00:01", "2024-02-29 24:00", "9999-12-31 24:00:00",
]
DATE_FRACTIONS = [
    f"2026-01-05{sep}10:00:00.{digits}" for sep in (" ", "T")
    for digits in (
        "1", "12", "1234", "12345", "1234567", "12345678", "123456789",
        "9999995", "99999949", "999999500", "9999999", "999999999",  # 7 to 9 digits near rounding up
    )
]
# Forms the engine reads but the store does not compare exactly: refused by name when the filter value is a naive date.
DATE_ODD = [
    "20260105", "2026-W01-1", "2026-W02-3", "2026-W53-7", "2026-01-05T10", "2026-01-05Z", "2026-01-06+04:00",
    "2026-01-05t10:00", "2026-01-05x10:00", "2026-01-05_10:00", "2026-01-05  10:00", "2026-01-05\n", "\n2026-01-05",
    "2026-01-05\t", " 2026-01-05 ", "2026-01-05 10:00", " 2026-01-05 ", "2026-01-05 10",
    "20260105T100000", "2026-01-05T10:00:00.1", "2026-01-05 10:00:00.1234",
    # Unicode whitespace around a date (Python's strip() removes it, the store's safe form does not allow it)
    "\u00a02026-01-05", "2026-01-05\u00a0", "\u20032026-01-05 10:00", "\u30002026-01-05", "2026-01-05\u2028",
    "\x1f2026-01-05", "2026-01-05\x1f", "\x852026-01-05", "2026-01-05\x85",
    # a comma fraction, fractions of 7 to 9 digits
    "2026-01-05T10:00:00,5", "2026-01-05 10:00:00,123456", "2026-01-05T10:00:00.9999995",
    # a lowercase z: this engine does not read it (the cell is ignored, never an aware cell)
    "2026-01-05T10:00:00z",
]
# Cells with a time zone: the engine makes them AWARE datetimes (compared with a naive one it raises a TypeError).
DATE_AWARE = [
    "2026-01-05T10:00:00Z", "2026-01-05 10:00:00+04:00", "2026-01-05T00:00:00-05:00", "2026-01-05T10:00:00+00:00",
    "2026-01-05 10:00Z", "2026-01-05T10:00:00.5Z", "  2026-01-05T10:00:00Z ", "0001-01-01T00:00:00+23:59",
    "9999-12-31T23:59:59-23:59", "2026-01-06T00:00:00Z",
    # offsets in other writings
    "2026-01-05T10:00:00+0400", "2026-01-05T10:00:00+04", "2026-01-05T10:00:00-00:00",
    "2026-01-05 10:00:00.9999995Z", "2026-01-05T10:00:00.123456789+04:00",
]
DATE_TXT = [
    "abc", "Total", "", "  ", "N/A", "2026", "12345678", "20261301", "1e5", "2026-1-5", "05/01/2026", "x 2026-01-05",
    "5", "10.5", "-", "٢٠٢٦-٠١-٠٥", "２０２６-01-05", "2026-01", "202601", "2026-001",
]
DATE_KINDS = [
    "safe", "ties", "safe_invalid", "empties", "year0", "hour24", "fractions", "odd", "aware", "aware_only",
    "aware_all", "mixed", "txt", "unparseable", "numbers", "all_empty",
]
# Columns of the capped sweep mode: more DISTINCT unusual cells than the cap, then an aware or a naive cell after them.
# The four ``cap_many_junk_*`` columns hold many more unusual cells than the cap, so the aware cell is likely beyond the
# scan (the scan of the store has no row order: each column gives its own, independent chance).
DATE_CAP_KINDS = [
    "cap_junk_aware", "cap_junk_naive", "cap_junk_only", "cap_all_aware",
    "cap_many_junk_a", "cap_many_junk_b", "cap_many_junk_c", "cap_many_junk_d",
]
DATE_SAME_KINDS = ["safe", "ties", "safe_invalid", "empties", "year0"]  # columns on which a normal value gives `same`
DATE_NORMAL_VALUES = [
    "2026-01-05", "2026-01-05 10:00:00", "2026-01-05T10:00:00.5", "  2026-01-05", "2026-01-06", "2026-01-05 10:00:00.123",
    "0001-01-01", "9999-12-31", "2024-02-29", "2026-01-05 00:00:00", "2026-01-05\n", "2026-01-04", "2026-01-05 10:00",
    "2026-01-09", "2026-01-07", "2026-01-05 00:00:00.000001", "2026-01-05 ",
]
DATE_ODD_VALUES = [
    "20260105", "2026-W01-1", "2026-01-05Z", "2026-01-06+04:00", "2026-01-05T10", "2026-01-05T24:00:00", "2026-01-05t10:00",
    "2026-01-05 10:00:00.1234567", "2026-01-05 10:00:00.9999995", "\u00a02026-01-05", "\u30002026-01-05 ",
    "2026-01-05T10:00:00,5", "2026-01-05T10:00:00z",
]
DATE_AWARE_VALUES = [
    "2026-01-06T00:00:00Z", "2026-01-05T00:00:00+04:00", "2026-01-05T10:00:00-05:00", "0001-01-01T00:00:00+23:59",
    "2026-01-05T10:00:00+0400", "2026-01-05T10:00:00+04", "2026-01-05T10:00:00-00:00",
]
DATE_BAD_VALUES = ["abc", "", "2026-1-5", "2026-02-30", " ", "0000-01-01", "2026-01-05 25:00", "5", "2026-01-05 10:00:00.", "12/31/2026"]


def _cap_column(rnd: random.Random, kind: str, n: int, cap: int) -> list[str]:
    """Cells in row order: more than ``cap`` distinct unusual cells first, then (by kind) an aware cell, a naive
    unusual cell, nothing, or only aware cells; the rest of the rows (when the table is long enough) are safe dates, so
    that an aware value, and earliest or latest, meet naive cells too. The scan of the store has no row order: which
    of the unusual cells it reads first is not decided here, the sweep classes each case by what really happened."""
    if kind == "cap_all_aware":
        unusual = [f"2026-01-05T10:{i % 60:02d}:{i // 60 % 60:02d}Z" for i in range(cap + 1 + rnd.randint(0, 2))]
    else:
        count = cap + 1 + rnd.randint(0, 2)
        if kind.startswith("cap_many_junk"):
            count = max(cap + 1, min(n - 2, 8 * (cap + 1)))
        tag = rnd.randrange(10**9)
        unusual = [f"junk-{tag}-{i}" for i in range(count)]
        if kind in ("cap_junk_aware",) or kind.startswith("cap_many_junk"):
            unusual.append(rnd.choice(DATE_AWARE))
        elif kind == "cap_junk_naive":
            unusual.append(rnd.choice(["20260105", "2026-W01-1", "2026-01-05T10", "20260106"]))
    cells = unusual[:n]
    while len(cells) < n:
        cells.append(rnd.choice(DATE_SAFE))
    return cells


def _date_column(rnd: random.Random, kind: str, n: int, cap: int | None = None) -> list[str]:
    if kind in DATE_CAP_KINDS:
        return _cap_column(rnd, kind, n, 2 if cap is None else cap)

    def pool(cells: list[str]) -> list[str]:
        return [rnd.choice(cells) for _ in range(n)]

    def sprinkle(cells: list[str], extras: list[str], count: int) -> list[str]:
        if cells:
            for _ in range(count):
                cells[rnd.randrange(n)] = rnd.choice(extras)
        return cells

    if kind == "safe":
        return pool(DATE_SAFE)
    if kind == "ties":
        return pool(DATE_TIES)
    if kind == "safe_invalid":
        return pool(DATE_SAFE + DATE_INVALID)
    if kind == "empties":
        return [rnd.choice(["", "", rnd.choice(DATE_SAFE), rnd.choice(DATE_TIES)]) for _ in range(n)]
    if kind == "year0":
        return pool(DATE_SAFE + DATE_YEAR0)
    if kind == "hour24":
        return sprinkle(pool(DATE_SAFE), DATE_HOUR24, rnd.randint(1, 2))
    if kind == "fractions":
        return sprinkle(pool(DATE_SAFE), DATE_FRACTIONS, rnd.randint(1, 2))
    if kind == "odd":
        return sprinkle(pool(DATE_SAFE), DATE_ODD, rnd.randint(1, 3))
    if kind == "aware":
        return sprinkle(pool(DATE_SAFE), DATE_AWARE, rnd.randint(1, 2))
    if kind == "aware_only":
        return pool(DATE_AWARE + DATE_TXT)
    if kind == "aware_all":
        return pool(DATE_AWARE)
    if kind == "mixed":
        return pool(DATE_SAFE + DATE_INVALID + DATE_ODD + DATE_AWARE + DATE_TXT + DATE_HOUR24 + DATE_FRACTIONS)
    if kind == "txt":
        return pool(DATE_TXT)
    if kind == "unparseable":
        return pool(DATE_INVALID + DATE_YEAR0 + [c for c in DATE_TXT if c.strip() and not c.strip().isdigit()][:12])
    if kind == "numbers":
        return pool(["1", "2", "10", "2.5", "-3", "0", "100", "1e3", "007"])
    return [""] * n  # all_empty


def _make_date_table(
    store: DuckStore, tmp: Path, name: str, nrows: int, rnd: random.Random, tally: Tally,
    cap: int | None = None,
) -> tuple[list[str], list[dict[str, Any]]] | None:
    """A table whose first column is a row id and whose other columns are one of each kind of date column,
    imported through the real import path. Returns the engine's headers and rows."""
    columns = {"id": [f"r{i}" for i in range(nrows)]}
    for kind in DATE_KINDS + (DATE_CAP_KINDS if cap is not None else []):
        columns["c_" + kind] = _date_column(rnd, kind, nrows, cap)
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(columns))
        for i in range(nrows):
            w.writerow([columns[h][i] for h in columns])
    try:
        try:
            cand = parse_file(path)
            import_csv_to_store(store, name, path, {})
        except Exception as exc:
            tally.fail(f"date table {name} could not be imported: {exc!r}")
            return None
    finally:
        path.unlink(missing_ok=True)
    stored = [c for c, _ in store.columns(name)]
    if stored != list(cand.headers):
        tally.fail(f"date table import headers differ: engine={list(cand.headers)} stored={stored}")
        return None
    return list(cand.headers), [dict(r) for r in cand.rows]


def _date_value(rnd: random.Random, rows: list[dict[str, Any]], column: str) -> Any:
    c = rnd.random()
    if c < 0.55:
        return rnd.choice(DATE_NORMAL_VALUES)
    if c < 0.63:
        return rnd.choice(DATE_ODD_VALUES)
    if c < 0.77:
        return rnd.choice(DATE_AWARE_VALUES)
    if c < 0.85:
        return rnd.choice(DATE_BAD_VALUES)
    cells = [r.get(column) for r in rows if isinstance(r.get(column), str)]
    if cells:
        return rnd.choice(cells)
    return rnd.choice(DATE_NORMAL_VALUES)


def _date_step(rnd: random.Random, rows: list[dict[str, Any]], column: Any, operator: str) -> dict[str, Any]:
    step: dict[str, Any] = {"op": "filter_rows", "column": column, "operator": operator}
    if operator.startswith("is_"):
        roll = rnd.random()
        step["value"] = "" if roll < 0.9 else rnd.choice(["2026-01-05", "x", "5"])
        if roll > 0.97:
            step["parameter"] = "p"
    else:
        step["value"] = _date_value(rnd, rows, column if isinstance(column, str) else "")
    return step


# The tool's own reading of "written in the safe form" (not the plan's pattern object, and built differently): plain
# digits and separators, then a year and an hour range test done with int().
_TOOL_SAFE_DATE = re.compile(
    r"[ ]*([0-9]{4})-[0-9]{2}-[0-9]{2}(?:[ T]([0-9]{2}):[0-9]{2}(?::[0-9]{2}(?:\.(?:[0-9]{3}|[0-9]{6}))?)?)?[ ]*"
)


def _tool_date_class(cell: Any) -> str:
    """One of "empty", "safe", "invalid", "naive", "aware", "ignored" for a cell, worked out here with the engine's own
    reader but the tool's own safe form: "safe" and "invalid" are in the safe form (a real or an impossible
    calendar date); "naive", "aware" and "ignored" are the unusual forms (parsed without or with a time zone, or not
    at all)."""
    if cell is None or cell == "":
        return "empty"
    cell = str(cell)
    match = _TOOL_SAFE_DATE.fullmatch(cell)
    parsed = transformations._parse_row_date_or_datetime(cell)
    if match is not None and int(match.group(1)) >= 1 and (match.group(2) is None or int(match.group(2)) <= 23):
        return "invalid" if parsed is None else "safe"
    if parsed is None:
        return "ignored"
    return "aware" if transformations._to_comparable_datetime(parsed).tzinfo is not None else "naive"


def _date_counts(rows: list[dict[str, Any]], column: str) -> collections.Counter:
    return collections.Counter(_tool_date_class(row.get(column)) for row in rows)


def distinct_unusual_date_cells(rows: list[dict[str, Any]], column: str) -> int:
    """How many DISTINCT non-empty cells of ``column`` are not in the safe form, counted here with the tool's own
    Python (``_tool_date_class``), never with the plan's facts or SQL."""
    return len({
        str(row.get(column)) for row in rows
        if _tool_date_class(row.get(column)) in ("naive", "aware", "ignored")
    })


# The three cases the capped sweep mode must meet (floors of 3 each), counted by `_note_date`.
CAP_CASE_RAISED = "cap refusal where the engine raised the TypeError (believed by the tool's own count)"
CAP_CASE_SUCCESS = "cap refusal where the engine succeeded (allowed named refusal)"
CAP_CASE_PROVED = "TypeError given with more distinct unusual cells than the cap (proved by the scanned cells)"
CAP_CASE_FLOOR = 3


def date_refusal_kind(reason: str) -> str | None:
    """The kind of named refusal of a date filter that ``reason`` is, or None."""
    for kind, text in DATE_REFUSAL_KINDS.items():
        if reason == text:
            return kind
    return None


def _step_value_is_aware(step: Any) -> bool | None:
    """True when the step's filter value is a time-zone-aware datetime, False when naive, None when it does not parse."""
    parsed = transformations._parse_row_date_or_datetime(step.get("value")) if isinstance(step, dict) else None
    if parsed is None:
        return None
    return transformations._to_comparable_datetime(parsed).tzinfo is not None


def _unproven_date_refusal(
    rows: list[dict[str, Any]], step: Any, detail: str, facts_run_cap: int | None
) -> str | None:
    """Why a named refusal of a date filter is NOT justified by the table and the step, or None when it is (the cells
    are classed here with the tool's own code: see ``_tool_date_class``)."""
    column = step.get("column") if isinstance(step, dict) else None
    operator = step.get("operator") if isinstance(step, dict) else None
    named = date_refusal_kind(detail)
    if named is None:
        return f"unnamed date refusal {detail[:80]!r}"
    if not isinstance(column, str):
        return f"refusal {detail[:80]!r} for column {column!r}"
    counts = _date_counts(rows, column)
    naive_total = counts["safe"] + counts["naive"]
    aware = counts["aware"]
    odd_total = distinct_unusual_date_cells(rows, column)
    value_operator = operator in DATE_VALUE_OPERATORS
    if named == "exotic-date":
        if not value_operator:
            return f"exotic-date refusal for {operator!r}, which has its own refusal text"
        value_aware = _step_value_is_aware(step)
        if value_aware is None:
            return f"exotic-date refusal but the value {step.get('value')!r} is no date"
        if value_aware:
            if aware == 0 or naive_total > 0:
                return f"exotic-date refusal for an aware value but column {column!r} holds {dict(counts)}"
        elif counts["naive"] == 0 or aware > 0:
            return f"exotic-date refusal for a naive value but column {column!r} holds {dict(counts)}"
    elif named == "extreme-date":
        if value_operator:
            return f"extreme-date refusal for the value operator {operator!r}"
        if not (counts["naive"] > 0 or aware > 0) or (naive_total > 0 and aware > 0):
            return f"extreme-date refusal but column {column!r} holds {dict(counts)}"
    elif named == "date-run-cap":
        if facts_run_cap is None:
            return "date-run-cap refusal but no run cap was passed in"
        if odd_total <= facts_run_cap:
            return f"date-run-cap refusal but column {column!r} holds only {odd_total} distinct unusual non-empty cells"
    return None


def _note_date(tally: Tally, kind: str, step: Any, status: str, detail: str) -> None:
    operator = step.get("operator") if isinstance(step, dict) else None
    tally.by_op["filter_rows"][status] += 1
    if isinstance(operator, str) and operator in tally.by_operator:
        tally.by_operator[operator][status] += 1
    if isinstance(operator, str) and operator in tally.date_ops:
        tally.date_ops[operator][status] += 1
    tally.date_kinds[kind][status] += 1
    if status == "refused":
        tally.date_refusals[date_refusal_kind(detail) or "unnamed"] += 1
    elif status == "engine-error-same":
        text = detail.split(": ", 1)[-1]
        if text == DATE_TYPE_ERROR:
            if operator in ("is_earliest", "is_latest"):
                tally.date_errors["type error, earliest or latest"] += 1
            elif _step_value_is_aware(step):
                tally.date_errors["type error, aware value"] += 1
            else:
                tally.date_errors["type error, naive value"] += 1
        elif text.startswith("Transformation step"):
            tally.date_errors["value or step error"] += 1
        else:
            tally.date_errors["other error"] += 1


def _note_cap_cases(tally: Tally, status: str, detail: str, beyond_cap: bool) -> None:
    """Count the three cases of the capped sweep mode (``beyond_cap``: the table holds more distinct unusual cells than
    the cap in force, by the tool's own count)."""
    if status == "refused" and date_refusal_kind(detail) == "date-run-cap":
        tally.date_cap_cases[CAP_CASE_SUCCESS] += 1
    elif status == CAP_REFUSED_ENGINE_RAISED:
        tally.date_cap_cases[CAP_CASE_RAISED] += 1
    elif status == "engine-error-same" and beyond_cap and detail.split(": ", 1)[-1] == DATE_TYPE_ERROR:
        tally.date_cap_cases[CAP_CASE_PROVED] += 1


def _date_case(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], src: str, step: Any,
    kind: str, label: str, *, keep: bool = False, facts_run_cap: int | None = None,
) -> Any:
    target = f"datet_{next(_TARGETS)}"
    try:
        status, detail, derived = check_step(
            headers, rows, store, src, step, target, keep=keep, facts_run_cap=facts_run_cap
        )
    except Exception as exc:
        status, detail, derived = "crash", f"unexpected {exc!r}", None
    if status == "refused":
        unproven = _unproven_date_refusal(rows, step, detail, facts_run_cap)
        if unproven is not None:
            status, detail = "differs", unproven
    beyond_cap = False
    column = step.get("column") if isinstance(step, dict) else None
    if facts_run_cap is not None and isinstance(column, str):
        beyond_cap = distinct_unusual_date_cells(rows, column) > facts_run_cap
    _note_date(tally, kind, step, status, detail)
    _note_cap_cases(tally, status, detail, beyond_cap)
    if status in ("differs", "crash"):
        tally.fail(f"date {label} kind={kind} step={step!r}: {detail}")
    return (target, derived) if derived is not None else None


def _date_prestep(rnd: random.Random, nrows: int, column: str) -> dict[str, Any]:
    """A step run before the date filter, so the filter sees other rows in another order (a sort included: a new
    ``__rn`` that is no longer the file order)."""
    if rnd.random() < 0.2:
        return {"op": "sort_rows", "column": rnd.choice(["id", column]), "direction": rnd.choice(["asc", "desc"])}
    return _numeric_prestep(rnd, nrows, column)


def _run_date_seed(
    store: DuckStore, tmp: Path, rows: int, seed: int, iters: int, tally: Tally, date_run_cap: int | None = None,
) -> None:
    """One seed of the date filters. ``date_run_cap`` (the capped sweep mode) is passed to the facts reader and to the
    plan for every generated case, and the generator adds the columns of ``DATE_CAP_KINDS``; None is the normal run."""
    require_code_point_order(store)
    kinds = DATE_KINDS + (DATE_CAP_KINDS if date_run_cap is not None else [])
    rnd = random.Random(seed * 4_000_037 + rows)
    for si, nrows in enumerate([0, 1, 2, 5, 12, rows]):
        src = f"dat_{rows}_{seed}_{si}"
        made = _make_date_table(store, tmp, src, nrows, rnd, tally, date_run_cap)
        if made is None:
            continue
        headers, cand_rows = made
        # 1. every operator on the columns that always compare exactly, with a normal value
        for kind in DATE_SAME_KINDS:
            for operator in DATE_OPERATORS:
                step = _date_step(rnd, cand_rows, "c_" + kind, operator)
                if operator in DATE_VALUE_OPERATORS:
                    step["value"] = rnd.choice(DATE_NORMAL_VALUES)
                else:
                    step["value"] = ""
                    step.pop("parameter", None)
                _date_case(store, tally, headers, cand_rows, src, step, kind, f"rows={nrows} seed={seed}",
                           facts_run_cap=date_run_cap)
        # 1b. capped sweep mode: every operator on every capped column, with a naive and with an aware value
        if date_run_cap is not None:
            for kind in DATE_CAP_KINDS:
                for operator in DATE_OPERATORS:
                    for aware in (False, True):
                        step = _date_step(rnd, cand_rows, "c_" + kind, operator)
                        if operator in DATE_VALUE_OPERATORS:
                            step["value"] = rnd.choice(DATE_AWARE_VALUES if aware else DATE_NORMAL_VALUES)
                        else:
                            if aware:
                                continue
                            step["value"] = ""
                            step.pop("parameter", None)
                        _date_case(store, tally, headers, cand_rows, src, step, kind, f"rows={nrows} seed={seed}",
                                   facts_run_cap=date_run_cap)
        # 2. random kinds, values and operators; a share of them after an earlier step
        for _ in range(max(10, _iters_for(si, iters) // 6)):
            operator = DATE_OPERATORS[tally.date_cycle % len(DATE_OPERATORS)]
            tally.date_cycle += 1
            kind = rnd.choice(kinds)
            column = "c_" + kind if rnd.random() > 0.06 else rnd.choice(["zz", " c_safe ", "", "C_SAFE", "id"])
            step = _date_step(rnd, cand_rows, column, operator)
            if rnd.random() < 0.5 and nrows > 0:
                pre = _date_prestep(rnd, nrows, "c_" + kind)
                d1 = f"datepre_{rnd.randrange(10**9)}"
                try:
                    status, detail, derived = check_step(headers, cand_rows, store, src, pre, d1, keep=True)
                except Exception as exc:
                    status, detail, derived = "crash", f"unexpected {exc!r}", None
                tally.by_op[pre["op"]][status] += 1
                if status in ("differs", "crash"):
                    tally.fail(f"date prestep rows={nrows} seed={seed} step={pre!r}: {detail}")
                if derived is not None:
                    h1, r1 = derived
                    try:
                        _date_case(store, tally, h1, r1, d1, step, kind, f"after {pre!r} rows={nrows} seed={seed}",
                                   facts_run_cap=date_run_cap)
                        tally.date_chains[pre["op"]] += 1
                    finally:
                        try:
                            store.drop_table(d1)
                        except Exception:
                            pass
                continue
            _date_case(store, tally, headers, cand_rows, src, step, kind, f"rows={nrows} seed={seed}",
                       facts_run_cap=date_run_cap)
        store.drop_table(src)
    _date_deliberate(store, tmp, seed, tally, rows)


def _date_deliberate(store: DuckStore, tmp: Path, seed: int, tally: Tally, rows: int) -> None:
    """Cases that must meet each named refusal and each engine error of the date filters (the engine succeeds, or
    raises, on all of them), so the floors never depend on chance."""
    name = f"datdel_{rows}_{seed}"
    cells = {
        "id": [f"r{i}" for i in range(6)],
        "ok": ["2026-01-05", "2026-01-06 10:00", "2026-01-07T10:00:00.123", "", "2026-01-05", "2026-01-08"],
        "aw": ["2026-01-05T10:00:00Z", "x", "2026-01-06T10:00:00+04:00", "", "2026-01-05T10:00:00Z", "abc"],
        "mix": ["2026-01-05", "2026-01-06T10:00:00Z", "2026-01-07", "", "x", "2026-01-08 10:00"],
        "ex": ["2026-01-05", "20260106", "2026-01-07", "", "2026-W02-3", "2026-01-08 24:00"],
        "five": ["20260105", "20260106", "20260107", "20260108", "20260109", "2026-01-05"],
        "none": ["x", "2026-02-30", "", "abc", "0000-01-01", "2026"],
        "nums": ["1", "2", "3", "", "4", "5"],
    }
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(cells))
        for i in range(6):
            w.writerow([cells[h][i] for h in cells])
    try:
        cand = parse_file(path)
        import_csv_to_store(store, name, path, {})
    finally:
        path.unlink(missing_ok=True)
    headers, cand_rows = list(cand.headers), [dict(r) for r in cand.rows]

    def case(column: str, operator: str, value: str, label: str, cap: int | None = None) -> None:
        step = {"op": "filter_rows", "column": column, "operator": operator, "value": value}
        _date_case(store, tally, headers, cand_rows, name, step, label, f"seed={seed}", facts_run_cap=cap)

    for operator in DATE_OPERATORS:
        value = "" if operator.startswith("is_") else "2026-01-06"
        aware_value = "" if operator.startswith("is_") else "2026-01-06T00:00:00Z"
        case("ok", operator, value, "deliberate-same")
        case("none", operator, value, "deliberate-unparseable")
        case("nums", operator, value, "deliberate-numbers")
        case("aw", operator, value, "deliberate-aware-cells")  # naive value / earliest on aware cells only
        case("aw", operator, aware_value, "deliberate-aware-value")
        case("ok", operator, aware_value, "deliberate-aware-value-naive-cells")
        case("mix", operator, value, "deliberate-mixed")
        case("mix", operator, aware_value, "deliberate-mixed-aware-value")
        case("ex", operator, value, "deliberate-exotic")
        case("ex", operator, aware_value, "deliberate-exotic-aware-value")
        case("five", operator, value, "deliberate-cap", cap=2)
        case("ok", operator, "abc" if not operator.startswith("is_") else "2026-01-05", "deliberate-value-error")
        case("ok", operator, "" if not operator.startswith("is_") else "x", "deliberate-value-error")
        case("zz", operator, value, "deliberate-missing-column")
    store.drop_table(name)



# --- Slice E2b-1: convert_type to text -------------------------------------------------------------------------------
# The engine's text conversion is the identity on a text cell, so the cells never change: the store keeps the cell
# text and only the column's model type changes (the controller's part). Every other target type is a named refusal;
# each one is believed only because the engine's own call succeeds on the same table.
# The types that stay refused by name (E2b-2a plans date, datetime, whole_number, decimal_number and boolean).
CONVERT_OTHER_TYPES = ["number", "time", "any"]
CONVERT_SORT_KINDS = ["safe", "num_empties", "txt_case", "mixed_word"]
CONVERT_DATE_KINDS = ["safe", "aware"]
# The texts of the engine's model-type rules a later step meets on a column typed text (the controller applies them
# through column_types_after_steps; the plan itself never sees a model type).
CONVERT_RULE_PREFIXES = ("Date filter on column ", )
CONVERT_LATER_KINDS = [
    "sort asc", "sort desc", "numeric filter", "text filter equals", "text filter contains", "blank filter",
    "date filter", "remove_blank_rows", "remove_duplicates", "keep_top_rows", "remove_top_rows", "trim_text",
    "clean_text", "replace_value", "rename_column", "duplicate_column", "remove_column",
]

# --- Clean-column chains after a convert to one of the five rewriting types ----------------------------------------
# Every generated converted column is CLEAN: no blanks, no error cells, every source cell is a safe form of the target
# type. Source cells come from CONV_POOLS[target]["safe"]. The later steps use the engine's real shapes (matching
# analytics_studio.project.STORE_DERIVED_STEP_FIELDS). Nothing here changes production code; this is proof-tool only.
CONVERT_CLEAN_CHAIN_DATE_FILTER_OPERATORS = list(pq_plan.DATE_FILTER_OPERATORS)
CONVERT_CLEAN_CHAIN_REQUIRED_DATE_FILTER_OPERATORS = list(pq_plan.DATE_FILTER_OPERATORS)
CONVERT_CLEAN_CHAIN_NUMERIC_OPERATORS = [
    "equals", "not_equals", "greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal",
]
# The numeric operators on a non-numeric converted column raise in the engine. Count them once per operator per type;
# do not compare the Python-repr error text.
CONVERT_CLEAN_CHAIN_NUMERIC_KNOWN_OPERATORS = list(pq_plan.NUMERIC_FILTER_OPERATORS)
CONVERT_CLEAN_CHAIN_NUMERIC_VALUE = "987654321"  # far value chosen not to match generated cells
CONVERT_CLEAN_CHAIN_NUMERIC_KNOWN_VALUE = "1"
CONVERT_CLEAN_CHAIN_NUMERIC_CELL_KIND = "cell"  # matching value: equals matches, not_equals drops a row
CONVERT_CLEAN_CHAIN_NUMERIC_BETWEEN_KIND = "between"  # threshold strictly between smallest and largest cell
CONVERT_CLEAN_CHAIN_NUMERIC_ZEROS_KIND = "zeros"  # decimal value with extra zeros, same numeric value in another spelling
CONVERT_CLEAN_CHAIN_NUMERIC_FAR_KIND = "far"  # CONVERT_CLEAN_CHAIN_NUMERIC_VALUE, matching no cell
CONVERT_CLEAN_CHAIN_NUMERIC_KINDS = (
    CONVERT_CLEAN_CHAIN_NUMERIC_CELL_KIND,
    CONVERT_CLEAN_CHAIN_NUMERIC_BETWEEN_KIND,
    CONVERT_CLEAN_CHAIN_NUMERIC_FAR_KIND,
)
CONVERT_CLEAN_CHAIN_COMMON_KINDS = [
    "rename_column",
    "duplicate_column",
    "remove_column",
    "keep_columns",
    "reorder_columns",
    "keep_top_rows",
    "remove_top_rows",
    "remove_blank_rows",
    "sort_rows:asc",
    "sort_rows:desc",
    "convert_type:text",
    "trim_text",
    "clean_text",
    "remove_duplicates:other",
]
KNOWN_REFUSED_BY_CONTROLLER = "known-refused-by-controller"
ENGINE_ERROR_KNOWN = "engine-error-known"
# TASK 67 W2 (c): a convert after a convert is refused by the controller's step-log tracker, not `same`.
REFUSED_BY_TRACKER = "refused-by-tracker"
CONVERT_CLEAN_CHAIN_STATUSES = list(STATUSES) + [KNOWN_REFUSED_BY_CONTROLLER, ENGINE_ERROR_KNOWN, REFUSED_BY_TRACKER]
# TASK 67 W2 (a): non-canonical spellings in equals / not_equals on a converted column. The controller refuses every
# value-comparing filter on a converted non-text column; the store plan compares the cell TEXT, so each spelling still
# differs from the engine (measured: `01` matches nothing in the store and two cells in the engine). The sweep asserts
# that difference: a plan that matches the engine fails the run, so this list is updated when the plan is fixed.
CONVERT_SPELLED_VALUES = {"whole_number": ["01", "+1", "1.0", "-0"], "boolean": ["true", "True", "false"]}
# TASK 67 W2 (b): the named refusals a clean later step may return, as (type, kind). A named refusal on a clean chain
# step that is not listed here fails the sweep. Empty: the clean chains must be `same` or a known kind above.
CONVERT_CLEAN_ALLOWED_REFUSALS: frozenset = frozenset()
# TASK 67 W4 (d): two chained later steps after a convert, run on the clean and on the null-bearing table.
CONVERT_PAIR_SHAPES = ("clean", "null")



def _make_convert_table(
    store: DuckStore, tmp: Path, name: str, nrows: int, rnd: random.Random, tally: Tally,
) -> tuple[list[str], list[dict[str, Any]]] | None:
    """A row id column plus numeric, text and date columns, imported through the real import path."""
    columns = {"id": [f"r{i}" for i in range(nrows)]}
    for kind in CONVERT_SORT_KINDS:
        columns["s_" + kind] = _sort_column(rnd, kind, nrows)
    for kind in CONVERT_DATE_KINDS:
        columns["c_" + kind] = _date_column(rnd, kind, nrows)
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(columns))
        for i in range(nrows):
            w.writerow([columns[h][i] for h in columns])
    try:
        try:
            cand = parse_file(path)
            import_csv_to_store(store, name, path, {})
        except Exception as exc:
            tally.fail(f"convert table {name} could not be imported: {exc!r}")
            return None
    finally:
        path.unlink(missing_ok=True)
    stored = [c for c, _ in store.columns(name)]
    if stored != list(cand.headers):
        tally.fail(f"convert table import headers differ: engine={list(cand.headers)} stored={stored}")
        return None
    return list(cand.headers), [dict(r) for r in cand.rows]


def _convert_step(column: Any, type_name: Any = "text") -> dict[str, Any]:
    return {"op": "convert_type", "column": column, "type": type_name}


def _convert_case(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], src: str, step: Any,
    label: str, *, keep: bool = False,
) -> Any:
    """One convert_type step: the engine and the store compared by check_step. A convert to text must also leave every
    cell as it was (engine side); a convert to another type must be a named refusal with the one sentence, and only
    where the engine succeeded."""
    target = f"cnvt_{next(_TARGETS)}"
    try:
        status, detail, derived = check_step(headers, rows, store, src, step, target, keep=keep or True)
    except Exception as exc:
        status, detail, derived = "crash", f"unexpected {exc!r}", None
    type_name = step.get("type") if isinstance(step, dict) else None
    if status == "same" and derived is not None:
        if _rows_text(derived[0], derived[1]) != _rows_text(headers, rows) or list(derived[0]) != list(headers):
            status, detail = "differs", "a convert to text changed a cell or a header on the engine side"
    if status == "refused":
        expected = pq_plan.convert_type_refusal_text(transformations.canonical_column_type(type_name)) \
            if isinstance(type_name, str) else None
        if type_name == "text" or detail != expected:
            status, detail = "differs", f"a convert was refused with an unexpected reason: {detail[:120]!r}"
        else:
            tally.convert_refusals[type_name] += 1
    elif status == "engine-error-same":
        tally.convert_errors[detail[:60]] += 1
    tally.by_op["convert_type"][status] += 1
    if status in ("differs", "crash"):
        tally.fail(f"convert_type {label} step={step!r}: {detail}")
    if status == "same":
        tally.convert_same += 1
    if not keep and derived is not None:
        try:
            store.drop_table(target)
        except Exception:
            pass
        return None
    return (target, derived) if derived is not None else None


def _convert_model_type_rule(headers: list[str], rows: list[dict[str, Any]], steps: list[dict[str, Any]]) -> str | None:
    """The engine's own model-type error for ``steps`` run in one call on a table whose columns the app would type
    (infer_column_types), or None. Only the column types are asked for: no rows are converted."""
    try:
        transformations.column_types_after_steps(
            headers, steps, initial_types=transformations.infer_column_types(headers, rows)
        )
    except Exception as exc:
        return str(exc)
    return None


def _later_step(rnd: random.Random, kind: str, column: str, cells: list[Any], headers: list[str]) -> dict[str, Any]:
    texts = [c for c in cells if isinstance(c, str) and c != ""]
    pick = rnd.choice(texts) if texts else "a"
    if kind == "sort asc":
        return {"op": "sort_rows", "column": column, "direction": "asc"}
    if kind == "sort desc":
        return {"op": "sort_rows", "column": column, "direction": "desc"}
    if kind == "numeric filter":
        return {"op": "filter_rows", "column": column,
                "operator": rnd.choice(list(pq_plan.NUMERIC_FILTER_OPERATORS)), "value": rnd.choice(["1", "2.5", "0", "-1"])}
    if kind == "text filter equals":
        return {"op": "filter_rows", "column": column, "operator": "equals", "value": pick}
    if kind == "text filter contains":
        return {"op": "filter_rows", "column": column, "operator": "contains", "value": pick[:2]}
    if kind == "blank filter":
        return {"op": "filter_rows", "column": column, "operator": rnd.choice(["is_blank", "is_not_blank"]), "value": ""}
    if kind == "date filter":
        return {"op": "filter_rows", "column": column, "operator": rnd.choice(["date_before", "date_after"]),
                "value": rnd.choice(["2026-01-05", "2020-06-30"])}
    if kind == "remove_blank_rows":
        return {"op": "remove_blank_rows"}
    if kind == "remove_duplicates":
        return {"op": "remove_duplicates", "columns": [column]}
    if kind == "keep_top_rows":
        return {"op": "keep_top_rows", "count": rnd.randint(0, 5)}
    if kind == "remove_top_rows":
        return {"op": "remove_top_rows", "count": rnd.randint(0, 3)}
    if kind == "trim_text":
        return {"op": "trim_text", "column": column}
    if kind == "clean_text":
        return {"op": "clean_text", "column": column}
    if kind == "replace_value":
        return {"op": "replace_value", "column": column, "value": pick, "replacement": "q"}
    if kind == "rename_column":
        return {"op": "rename_column", "column": column, "new_name": column + "_new"}
    if kind == "duplicate_column":
        return {"op": "duplicate_column", "column": column, "new_name": column + "_copy"}
    if kind == "remove_column":
        return {"op": "remove_column", "column": column}
    raise ValueError(f"unknown later step kind {kind!r}")


def _convert_chain(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], src: str, derived: Any,
    derived_table: str, convert: dict[str, Any], later: dict[str, Any], kind: str, label: str,
) -> None:
    """``later`` after the convert: the engine's one-call answer for [convert, later] against the store's answer for
    ``later`` on the derived table. The store plan never sees a model type: where the engine's one-call answer is the
    model-type rule (a date filter on a column typed text), that rule is the answer (counted, and the engine's text is
    checked); otherwise the rows (compared under cell_to_text) or the error must be the same."""
    d_headers, d_rows = derived
    target = f"cnvl_{next(_TARGETS)}"
    engine_rows_text: list[list[str]] | None = None
    engine_err: str | None = None
    try:
        cand = ImportCandidate("csv", list(headers), [dict(r) for r in rows], {}, [])
        res = apply_transformations(cand, [copy.deepcopy(convert), copy.deepcopy(later)])
        engine_rows_text = _rows_text(list(res.headers), [dict(r) for r in res.rows])
        engine_headers = list(res.headers)
    except Exception as exc:
        engine_err = str(exc)
    try:
        # the derived table keeps the types in effect after the convert (the controller's previous_types)
        after_convert = transformations.column_types_after_steps(
            headers, [convert],
            initial_types=transformations.source_column_types(ImportCandidate("csv", list(headers), rows, {}, [])),
        )
        status, detail, kept = check_step(d_headers, d_rows, store, derived_table, later, target, keep=True,
                                          types=after_convert)
    except Exception as exc:
        status, detail, kept = "crash", f"unexpected {exc!r}", None
    outcome = status
    if status in ("differs", "crash"):
        tally.fail(f"convert chain {label} {kind} later={later!r}: {detail}")
    elif (
        engine_err is None and later.get("operator") in pq_plan.DATE_FILTER_OPERATORS
    ):
        tally.fail(f"convert chain {label} {kind} later={later!r}: a date filter after a convert to text did not "
                   f"meet the engine's text-column rule")
    elif engine_err is not None and engine_err.startswith(CONVERT_RULE_PREFIXES):
        # The model-type rule: the engine's one-call answer is the error. The same rule must come from the
        # controller's pre-check call (column_types_after_steps with the app's inferred types) as well.
        rule = _convert_model_type_rule(headers, rows, [convert, later])
        if later.get("operator") not in pq_plan.DATE_FILTER_OPERATORS or rule != engine_err:
            tally.fail(f"convert chain {label} {kind}: unexpected model-type rule {engine_err!r} (pre-check {rule!r})")
        outcome = "rule"
    elif engine_err is not None:
        if status != "engine-error-same" or detail != "engine text matched: " + engine_err.replace("step 2", "step 1"):
            tally.fail(
                f"convert chain {label} {kind} later={later!r}: the one-call engine raised {engine_err!r} but the "
                f"store side said {status} ({detail[:100]!r})"
            )
    elif status == "same" and kept is not None:
        if engine_headers != list(kept[0]) or engine_rows_text != _rows_text(kept[0], kept[1]):
            tally.fail(f"convert chain {label} {kind} later={later!r}: the one-call engine rows differ from the "
                       f"engine rows on the derived table")
    elif status == "engine-error-same":
        tally.fail(f"convert chain {label} {kind} later={later!r}: the step raised on the derived table "
                   f"({detail[:100]!r}) but the one-call engine answer succeeded")
    elif status == "refused":
        pass  # a named refusal where the engine succeeded is allowed
    if outcome in ("same", "rule", "engine-error-same", "refused"):
        tally.convert_chains[(kind, outcome)] += 1
    if status == "same":
        try:
            store.drop_table(target)
        except Exception:
            pass


def _convert_clean_one_call(
    headers: list[str], rows: list[dict[str, Any]], convert: dict[str, Any], later: dict[str, Any],
) -> tuple[list[str], list[dict[str, Any]], str | None]:
    """The engine's one-call answer for [convert, later]; no store plan is consulted."""
    try:
        res = apply_transformations(
            ImportCandidate("csv", list(headers), [dict(r) for r in rows], {}, []),
            [copy.deepcopy(convert), copy.deepcopy(later)],
        )
        return list(res.headers), [dict(r) for r in res.rows], None
    except Exception as exc:
        return [], [], str(exc)


def _convert_clean_kinds_for_type(type_name: str) -> list[str]:
    """Later-step kinds required for this converted type. Kind names are stable proof-tool names, not engine ops."""
    kinds = list(CONVERT_CLEAN_CHAIN_COMMON_KINDS)
    if type_name in ("date", "datetime"):
        kinds.extend(f"filter_rows:{op}" for op in CONVERT_CLEAN_CHAIN_DATE_FILTER_OPERATORS)
    if type_name in ("whole_number", "decimal_number"):
        numeric_kinds = tuple(CONVERT_CLEAN_CHAIN_NUMERIC_KINDS)
        if type_name == "decimal_number":
            numeric_kinds = numeric_kinds + (CONVERT_CLEAN_CHAIN_NUMERIC_ZEROS_KIND,)
        for operator in CONVERT_CLEAN_CHAIN_NUMERIC_OPERATORS:
            for value_kind in numeric_kinds:
                kinds.append(f"filter_rows:{operator}:{value_kind}")
    if type_name in ("date", "datetime", "boolean"):
        kinds.extend(f"filter_rows:{op}" for op in CONVERT_CLEAN_CHAIN_NUMERIC_KNOWN_OPERATORS)
    if type_name == "decimal_number":
        kinds.append("remove_duplicates:converted")  # known-refused-by-controller; equality is not asserted
    else:
        kinds.append("remove_duplicates:converted")
    for spelled in CONVERT_SPELLED_VALUES.get(type_name, []):
        for operator in ("equals", "not_equals"):
            kinds.append(f"filter_rows:{operator}:spelling:{spelled}")
    return kinds


def _is_spelled_kind(kind: str) -> bool:
    parts = kind.split(":")
    return len(parts) == 4 and parts[0] == "filter_rows" and parts[2] == "spelling"


def _tracker_refuses_second_convert(convert: dict[str, Any], later: dict[str, Any]) -> bool:
    """True when the controller's step-log tracker holds the column after ``convert`` and a later convert of it."""
    from analytics_studio.controller import StudioController

    tracked = StudioController._store_converted_columns({"derived": {"steps": [convert, later]}})
    return later.get("column") in tracked


def _controller_refuses_converted_decimal_equals(type_name: str, kind: str) -> bool:
    """True when the controller's generic non-text value-comparing filter refusal covers this case.

    Pure check against the controller's own rule: replay a minimal converted step-log through
    ``StudioController._store_converted_columns``; the operator is in
    ``StudioController._VALUE_COMPARING_FILTER_OPERATORS``; and the converted type is not text.
    """
    if not kind.startswith("filter_rows:"):
        return False
    parts = kind.split(":")
    operator = parts[1] if len(parts) > 1 else ""
    from analytics_studio.controller import StudioController

    if operator not in StudioController._VALUE_COMPARING_FILTER_OPERATORS:
        return False
    converted = _convert_step("v", type_name)
    later = {"op": "filter_rows", "column": "v", "operator": operator, "value": ""}
    store_record = {"derived": {"steps": [converted, later]}}
    tracked = StudioController._store_converted_columns(store_record)
    converted_type = tracked.get("v")
    return converted_type is not None and converted_type != "text"


def _convert_clean_required_status(type_name: str, kind: str) -> str:
    if kind == "convert_type:text":
        return REFUSED_BY_TRACKER
    if _is_spelled_kind(kind):
        return KNOWN_REFUSED_BY_CONTROLLER
    operator = kind.split(":")[1] if kind.startswith("filter_rows:") else ""
    if operator in CONVERT_CLEAN_CHAIN_NUMERIC_KNOWN_OPERATORS and type_name in ("date", "datetime", "boolean"):
        return ENGINE_ERROR_KNOWN
    if kind == "remove_duplicates:converted" and type_name == "decimal_number":
        return KNOWN_REFUSED_BY_CONTROLLER
    if (
        type_name == "decimal_number"
        and operator in ("equals", "not_equals")
        and _controller_refuses_converted_decimal_equals(type_name, kind)
    ):
        # refused by the controller's generic non-text value-comparing filter refusal
        return KNOWN_REFUSED_BY_CONTROLLER
    return "same"


def _decimal_filter_text(value: Decimal) -> str:
    """A plain decimal string for a numeric filter value, never an exponent."""
    return format(value, "f")


def _numeric_cells(converted_rows: list[dict[str, Any]], column: str = "v") -> list[tuple[str, Decimal]]:
    """Cells of the converted numeric column in order, as (cell text, numeric value)."""
    cells: list[tuple[str, Decimal]] = []
    for row in converted_rows:
        raw = row.get(column)
        if raw is None:
            continue
        text = cell_to_text(raw)
        if text == "":
            continue
        try:
            number = Decimal(text)
        except Exception:
            continue
        cells.append((text, number))
    return cells


def _numeric_cell_value(cells: list[tuple[str, Decimal]]) -> str:
    """One cell value occurring in the column; equals matches it and not_equals drops at least one row."""
    if not cells:
        return "0"
    for text, number in cells:
        if any(number != other for _, other in cells):
            return text
    return cells[0][0]


def _between_value(cells: list[tuple[str, Decimal]]) -> str:
    """A threshold strictly between the smallest and largest numeric cell."""
    if not cells:
        return "0"
    numbers = [number for _, number in cells]
    low = min(numbers)
    high = max(numbers)
    if low == high:
        return _decimal_filter_text(low)
    threshold = (low + high) / Decimal(2)
    if threshold <= low or threshold >= high:
        threshold = low + (high - low) / Decimal(2)
    return _decimal_filter_text(threshold)


def _has_extra_zeros(spelling: str, pool: list[str], number: Decimal) -> bool:
    """A pool spelling has extra zeros relative to another pool spelling of the same numeric value."""
    stripped = spelling.strip()
    for other in pool:
        if other == spelling:
            continue
        try:
            other_number = Decimal(other.strip())
        except Exception:
            continue
        if other_number == number and other.strip() != stripped and len(stripped) > len(other.strip()):
            return True
    return False


def _decimal_extra_zeros_value(cells: list[tuple[str, Decimal]]) -> str | None:
    """A pool value written with extra zeros whose numeric value occurs in the column; None if no such cell."""
    numbers = {number for _, number in cells}
    pool = CONV_POOLS["decimal_number"]["safe"]
    for spelling in pool:
        try:
            number = Decimal(spelling.strip())
        except Exception:
            continue
        if number in numbers and _has_extra_zeros(spelling, pool, number):
            return spelling
    return None


def _numeric_filter_value(
    value_kind: str, cells: list[tuple[str, Decimal]], type_name: str = "decimal_number",
) -> str:
    if value_kind == CONVERT_CLEAN_CHAIN_NUMERIC_CELL_KIND:
        return _numeric_cell_value(cells)
    if value_kind == CONVERT_CLEAN_CHAIN_NUMERIC_BETWEEN_KIND:
        return _between_value(cells)
    if value_kind == CONVERT_CLEAN_CHAIN_NUMERIC_ZEROS_KIND and type_name == "decimal_number":
        return _decimal_extra_zeros_value(cells) or "1.50"
    return CONVERT_CLEAN_CHAIN_NUMERIC_VALUE


def _convert_clean_later(
    kind: str, converted_headers: list[str], nrows: int, converted_rows: list[dict[str, Any]], type_name: str,
) -> dict[str, Any]:
    """One real engine step shape for a later step on a converted column named ``v``."""
    other = "other"
    converted = "v"
    if kind == "rename_column":
        return {"op": "rename_column", "column": converted, "new_name": "v_new"}
    if kind == "duplicate_column":
        return {"op": "duplicate_column", "column": converted, "new_name": "v_copy"}
    if kind == "remove_column":
        return {"op": "remove_column", "column": other}
    if kind == "keep_columns":
        return {"op": "keep_columns", "columns": list(converted_headers)}
    if kind == "reorder_columns":
        return {"op": "reorder_columns", "columns": list(reversed(converted_headers))}
    if kind == "keep_top_rows":
        return {"op": "keep_top_rows", "count": min(5, nrows)}
    if kind == "remove_top_rows":
        return {"op": "remove_top_rows", "count": max(0, min(2, nrows - 1))}
    if kind == "remove_blank_rows":
        return {"op": "remove_blank_rows"}
    if kind == "sort_rows:asc":
        return {"op": "sort_rows", "column": converted, "direction": "asc"}
    if kind == "sort_rows:desc":
        return {"op": "sort_rows", "column": converted, "direction": "desc"}
    if kind == "convert_type:text":
        return {"op": "convert_type", "column": converted, "type": "text"}
    if kind == "trim_text":
        return {"op": "trim_text", "column": other}
    if kind == "clean_text":
        return {"op": "clean_text", "column": other}
    if kind == "remove_duplicates:other":
        return {"op": "remove_duplicates", "columns": [other]}
    if kind == "remove_duplicates:converted":
        return {"op": "remove_duplicates", "columns": [converted]}
    if kind.startswith("filter_rows:"):
        rest = kind[len("filter_rows:"):]
        operator, _, value_kind = rest.partition(":")
        if operator in CONVERT_CLEAN_CHAIN_DATE_FILTER_OPERATORS and not value_kind:
            value = "" if operator in ("is_earliest", "is_latest") else "2026-01-05"
            return {"op": "filter_rows", "column": converted, "operator": operator, "value": value}
        if operator in CONVERT_CLEAN_CHAIN_NUMERIC_OPERATORS and value_kind.startswith("spelling:"):
            value = value_kind[len("spelling:"):]
            return {"op": "filter_rows", "column": converted, "operator": operator, "value": value}
        if operator in CONVERT_CLEAN_CHAIN_NUMERIC_OPERATORS and value_kind:
            cells = _numeric_cells(converted_rows, converted)
            value = _numeric_filter_value(value_kind, cells, type_name)
            if value_kind == CONVERT_CLEAN_CHAIN_NUMERIC_FAR_KIND and operator in ("less_than", "less_than_or_equal"):
                value = "-" + CONVERT_CLEAN_CHAIN_NUMERIC_VALUE  # preserve the original far case for less-than operators
            return {"op": "filter_rows", "column": converted, "operator": operator, "value": value}
        if operator in CONVERT_CLEAN_CHAIN_NUMERIC_KNOWN_OPERATORS and not value_kind:
            return {"op": "filter_rows", "column": converted, "operator": operator, "value": CONVERT_CLEAN_CHAIN_NUMERIC_KNOWN_VALUE}
    raise ValueError(f"unknown clean chain kind {kind!r}")


def _convert_clean_chain(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], converted_table: str,
    converted_headers: list[str], converted_rows: list[dict[str, Any]], convert: dict[str, Any], later: dict[str, Any],
    kind: str, label: str, type_name: str,
) -> None:
    """Compare store `later` on the materialised converted table with the engine's one-call [convert, later]."""
    target = f"cnvc_{next(_TARGETS)}"
    one_headers, one_rows, one_err = _convert_clean_one_call(headers, rows, convert, later)
    status = "crash"
    detail = ""
    kept: Any = None
    try:
        status, detail, kept = check_step(converted_headers, converted_rows, store, converted_table, later, target, keep=True)
    except Exception as exc:
        status, detail, kept = "crash", f"unexpected {exc!r}", None
    count_status = status
    try:
        if status == "refused" and one_err is None and (type_name, kind) not in CONVERT_CLEAN_ALLOWED_REFUSALS:
            # TASK 67 W2 (b): a clean step the engine runs must not be refused by name unless the table allows it.
            tally.fail(f"convert clean chain {label} {kind} later={later!r}: a named refusal on a clean step "
                       f"({detail!r}) not in CONVERT_CLEAN_ALLOWED_REFUSALS; differs")
        if status in ("differs", "crash"):
            tally.fail(f"convert clean chain {label} {kind} later={later!r}: {detail}")
        elif one_err is not None and status != "engine-error-same":
            tally.fail(f"convert clean chain {label} {kind} later={later!r}: one-call engine raised {one_err!r} "
                       f"but store said {status}; differs")
            count_status = "differs"
        elif one_err is None and status == "engine-error-same":
            tally.fail(f"convert clean chain {label} {kind} later={later!r}: store raised on the converted table "
                       f"but the one-call engine succeeded; differs")
            count_status = "differs"
        elif status == "same":
            if kept is None:
                tally.fail(f"convert clean chain {label} {kind} later={later!r}: no kept engine table; differs")
                count_status = "differs"
            elif one_err is not None or one_headers != list(kept[0]) or \
                    _rows_text(one_headers, one_rows) != _rows_text(list(kept[0]), kept[1]):
                tally.fail(f"convert clean chain {label} {kind} later={later!r}: the one-call engine rows differ "
                           f"from the engine rows on the converted table; differs")
                count_status = "differs"
            elif kept[1] and len(kept[1]) < len(converted_rows):
                # TASK 67 W2: a matching value keeps some rows and drops others: a non-empty partial result.
                tally.convert_clean_partial[(type_name, kind)] += 1
        if kind == "convert_type:text" and count_status == "same":
            # TASK 67 W2 (c): the controller refuses a convert after a convert (the tracker holds the column).
            if not _tracker_refuses_second_convert(convert, later):
                tally.fail(f"convert clean chain {label} {kind}: the step-log tracker does not refuse a second convert; differs")
                count_status = "differs"
            else:
                count_status = REFUSED_BY_TRACKER
        if count_status in CONVERT_CLEAN_CHAIN_STATUSES:
            tally.convert_clean_chains[(type_name, kind, count_status)] += 1
    finally:
        try:
            store.drop_table(target)
        except Exception:
            pass


def _convert_clean_numeric_known(
    tally: Tally, headers: list[str], rows: list[dict[str, Any]], convert: dict[str, Any], later: dict[str, Any],
    kind: str, label: str, type_name: str,
) -> None:
    """Known engine error on a non-numeric converted column; count once per operator per type, do not compare texts."""
    _one_headers, _one_rows, one_err = _convert_clean_one_call(headers, rows, convert, later)
    if one_err is None:
        tally.fail(f"convert clean chain {label} {kind} later={later!r}: engine did not raise; differs")
        tally.convert_clean_chains[(type_name, kind, "differs")] += 1
        return
    tally.convert_clean_chains[(type_name, kind, ENGINE_ERROR_KNOWN)] += 1


def _convert_clean_spelled_known(
    store: DuckStore, tally: Tally, converted_table: str, converted_headers: list[str],
    converted_rows: list[dict[str, Any]], later: dict[str, Any], kind: str, label: str, type_name: str,
) -> None:
    """TASK 67 W2 (a): a non-canonical spelling in equals / not_equals on a converted whole number or boolean column.
    The controller refuses it (value comparison on a converted non-text column; asserted here through the tracker).
    The store plan still differs from the engine on it: counted as known-refused-by-controller, and that difference is
    asserted. A plan that matches the engine fails the run instead."""
    if not _controller_refuses_converted_decimal_equals(type_name, kind):
        tally.fail(f"convert clean chain {label} {kind}: the controller's tracker does not refuse this kind; differs")
        return
    target = f"cnvsp_{next(_TARGETS)}"
    status, detail = "crash", ""
    try:
        status, detail, _kept = check_step(converted_headers, converted_rows, store, converted_table, later, target, keep=True)
    except Exception as exc:
        status, detail = "crash", f"unexpected {exc!r}"
    finally:
        try:
            store.drop_table(target)
        except Exception:
            pass
    if status != "differs":
        tally.fail(f"convert clean chain {label} {kind} later={later!r}: the plan is {status} ({detail!r}) against the "
                   f"engine, but this spelling is a known plan difference; the known list needs an update; differs")
        return
    tally.convert_clean_chains[(type_name, kind, KNOWN_REFUSED_BY_CONTROLLER)] += 1


def _run_convert_clean_chains(
    store: DuckStore, tmp: Path, rows: int, seed: int, tally: Tally,
) -> None:
    """For each rewriting target type, build a CLEAN converted column and run every required later step."""
    require_code_point_order(store)
    nrows = max(rows, 4)
    for type_index, type_name in enumerate(CONVERT_NEW_TYPES):
        safe = list(CONV_POOLS[type_name]["safe"])
        if type_name == "decimal_number":
            # Still safe cells from CONV_POOLS, but keep this clean proof table inside the store's exact
            # DECIMAL(38,18) comparison domain so a known-safe cell cannot become a named exotic-number refusal.
            safe = safe[:14]
        rnd = random.Random(seed * 7_000_003 + nrows + type_index)
        offset = rnd.randrange(len(safe))
        cells = [safe[(i + offset) % len(safe)] for i in range(nrows)]
        rnd.shuffle(cells)
        if nrows >= 2:
            cells[1] = cells[0]  # guarantee a tie for sort_rows on the converted column; still a safe clean cell
        if type_name == "decimal_number" and nrows >= 1:
            # A safe-pool pair with the same numeric value in two spellings for filter_rows:*:zeros.
            cells[0] = "1.5"
            if nrows >= 2:
                cells[1] = cells[0]
        if type_name == "whole_number" and nrows >= 3:
            # TASK 67 W2: the spelled values (01, +1, 1.0, -0) need a cell 1 and a cell 0; cells 1 and 2 keep a sort tie.
            cells[0], cells[1], cells[2] = "0", "1", "1"
        if type_name == "boolean" and nrows >= 3:
            cells[0], cells[1], cells[2] = "true", "false", "false"  # TASK 67 W2: the spelled values need both
        headers = ["id", "other", "v"]
        cand_rows = [
            {"id": f"r{i}", "other": f"t{i % 3}", "v": cells[i]}
            for i in range(nrows)
        ]
        src = f"cnvclean_{rows}_{seed}_{type_name}"
        converted_table = f"cnvclean_conv_{rows}_{seed}_{type_name}"
        store.create_table(src, [(h, "text") for h in headers])
        store.append_rows(src, [[r[h] for h in headers] for r in cand_rows])
        convert = _convert_step("v", type_name)
        label = f"rows={nrows} seed={seed} type={type_name}"
        try:
            status, detail, derived = check_step(headers, cand_rows, store, src, convert, converted_table, keep=True)
        except Exception as exc:
            status, detail, derived = "crash", f"unexpected {exc!r}", None
        if status != "same" or derived is None:
            tally.fail(f"convert clean chain {label}: the convert to {type_name} was not same ({status} {detail!r}); differs")
            try:
                store.drop_table(src)
            except Exception:
                pass
            continue
        converted_headers, converted_rows = derived
        try:
            for kind in _convert_clean_kinds_for_type(type_name):
                later = _convert_clean_later(kind, converted_headers, nrows, converted_rows, type_name)
                if kind == "remove_duplicates:converted" and type_name == "decimal_number":
                    # Slice E2b-2b section 13.1/13.2: decimal converted-key dedupe is known wrong in the store.
                    # This is counted; equality is deliberately NOT asserted and no store plan is needed.
                    _one_headers, _one_rows, one_err = _convert_clean_one_call(headers, cand_rows, convert, later)
                    if one_err is None:
                        tally.convert_clean_chains[(type_name, kind, KNOWN_REFUSED_BY_CONTROLLER)] += 1
                    else:
                        tally.fail(f"convert clean chain {label} {kind} later={later!r}: engine raised {one_err!r}; differs")
                    continue
                if (
                    type_name == "decimal_number"
                    and kind.startswith(("filter_rows:equals:", "filter_rows:not_equals:"))
                    and _controller_refuses_converted_decimal_equals(type_name, kind)
                ):
                    # Converted decimal + equals/not_equals: refused by the controller's generic non-text
                    # value-comparing filter refusal; count, do not compare.
                    tally.convert_clean_chains[(type_name, kind, KNOWN_REFUSED_BY_CONTROLLER)] += 1
                    continue
                if kind.startswith("filter_rows:") and kind.split(":")[1] in CONVERT_CLEAN_CHAIN_NUMERIC_KNOWN_OPERATORS \
                        and type_name in ("date", "datetime", "boolean"):
                    _convert_clean_numeric_known(tally, headers, cand_rows, convert, later, kind, label, type_name)
                    continue
                if _is_spelled_kind(kind):
                    _convert_clean_spelled_known(store, tally, converted_table, converted_headers, converted_rows,
                                                 later, kind, label, type_name)
                    continue
                _convert_clean_chain(
                    store, tally, headers, cand_rows, converted_table, converted_headers, converted_rows,
                    convert, later, kind, label, type_name,
                )
        finally:
            for name in (converted_table, src):
                try:
                    store.drop_table(name)
                except Exception:
                    pass


# --- TASK 67 W4 (plan 13.12): two chained later steps after a convert, on a clean and on a null-bearing table -------------

def _convert_pair_kinds(type_name: str) -> list[tuple[str, str]]:
    """(first kind, second kind) pairs after a convert to ``type_name``: sort then keep top, remove top then sort,
    remove blanks then dedupe, and a filter then a dedupe for the types a filter can run on."""
    pairs = [
        ("sort_rows:desc", "keep_top_rows"),
        ("remove_top_rows", "sort_rows:asc"),
        ("remove_blank_rows", "remove_duplicates:other"),
    ]
    if type_name in ("date", "datetime") and "date_on_or_after" in CONVERT_CLEAN_CHAIN_DATE_FILTER_OPERATORS:
        # the date pool can be reduced by callers (the required-date floor then reports it); never build a kind outside it
        pairs.append(("filter_rows:date_on_or_after", "remove_duplicates:other"))
    if type_name in ("whole_number", "decimal_number"):
        pairs.append(("filter_rows:less_than_or_equal:between", "remove_duplicates:other"))
    return pairs


def _convert_pair_one_call(
    headers: list[str], rows: list[dict[str, Any]], convert: dict[str, Any], first: dict[str, Any], second: dict[str, Any],
) -> tuple[list[str], list[dict[str, Any]], str | None]:
    """The engine's one-call answer for [convert, first, second]; no store plan is consulted."""
    try:
        res = apply_transformations(
            ImportCandidate("csv", list(headers), [dict(r) for r in rows], {}, []),
            [copy.deepcopy(convert), copy.deepcopy(first), copy.deepcopy(second)],
        )
        return list(res.headers), [dict(r) for r in res.rows], None
    except Exception as exc:
        return [], [], str(exc)


def _convert_pair_run(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], base_table: str,
    base_headers: list[str], base_rows: list[dict[str, Any]], convert: dict[str, Any], first_kind: str, second_kind: str,
    label: str, type_name: str, nrows: int, shape: str,
) -> None:
    """The store runs the first step on the converted table and the second on the first step's table. The second step's
    store answer must equal the engine's second step on the engine's first-step rows, and the engine's one call of
    [convert, first, second] must give the same rows as that chain (both are checked, never assumed)."""
    tag = next(_TARGETS)
    first_table, second_table = f"cnvpr1_{tag}", f"cnvpr2_{tag}"
    kind = f"{first_kind}+{second_kind}:{shape}"
    try:
        first = _convert_clean_later(first_kind, base_headers, nrows, base_rows, type_name)
        try:
            status1, detail1, kept1 = check_step(base_headers, base_rows, store, base_table, first, first_table, keep=True)
        except Exception as exc:
            status1, detail1, kept1 = "crash", f"unexpected {exc!r}", None
        if status1 != "same" or kept1 is None:
            tally.fail(f"convert pair chain {label} {kind} first={first!r}: the first step is {status1} ({detail1!r}); differs")
            return
        second = _convert_clean_later(second_kind, kept1[0], nrows, kept1[1], type_name)
        try:
            status2, detail2, kept2 = check_step(kept1[0], kept1[1], store, first_table, second, second_table, keep=True)
        except Exception as exc:
            status2, detail2, kept2 = "crash", f"unexpected {exc!r}", None
        if status2 != "same" or kept2 is None:
            tally.fail(f"convert pair chain {label} {kind} second={second!r}: the second step is {status2} ({detail2!r}); differs")
            return
        one_headers, one_rows, one_err = _convert_pair_one_call(headers, rows, convert, first, second)
        if one_err is not None or one_headers != list(kept2[0]) or \
                _rows_text(one_headers, one_rows) != _rows_text(list(kept2[0]), kept2[1]):
            tally.fail(f"convert pair chain {label} {kind}: the one call of [convert, {first_kind}, {second_kind}] "
                       f"differs from the chained engine rows (one-call error {one_err!r}); differs")
            return
        tally.convert_clean_chains[(type_name, kind, "same")] += 1
    finally:
        for name in (first_table, second_table):
            try:
                store.drop_table(name)
            except Exception:
                pass


def _run_convert_pair_chains(store: DuckStore, tmp: Path, rows: int, seed: int, tally: Tally) -> None:
    """For each rewriting type, a clean and a null-bearing converted table, and each pair of later steps on it."""
    require_code_point_order(store)
    nrows = max(rows, 4)
    for type_index, type_name in enumerate(CONVERT_NEW_TYPES):
        for shape in CONVERT_PAIR_SHAPES:
            if shape == "clean":
                rnd = random.Random(seed * 11_000_009 + nrows + type_index)
                safe = list(CONV_POOLS[type_name]["safe"])
                if type_name == "decimal_number":
                    safe = safe[:14]
                offset = rnd.randrange(len(safe))
                cells = [safe[(i + offset) % len(safe)] for i in range(nrows)]
                rnd.shuffle(cells)
                if type_name == "whole_number":
                    cells[0], cells[1], cells[2] = "0", "1", "1"  # a 0 and a 1 for the sort ties and the pairs
                elif type_name == "boolean":
                    cells[0], cells[1], cells[2] = "true", "false", "false"
                else:
                    cells[1] = cells[0]
            else:
                cells = _null_shape_cells(type_name, nrows, seed, type_index)
            headers = ["id", "other", "v"]
            cand_rows = [{"id": f"r{i}", "other": f"t{i % 3}", "v": cells[i]} for i in range(nrows)]
            src = f"cnvpair_src_{rows}_{seed}_{type_name}_{shape}"
            base = f"cnvpair_base_{rows}_{seed}_{type_name}_{shape}"
            store.create_table(src, [(h, "text") for h in headers])
            store.append_rows(src, [[r[h] for h in headers] for r in cand_rows])
            convert = _convert_step("v", type_name)
            label = f"rows={nrows} seed={seed} type={type_name} shape={shape}"
            try:
                try:
                    status, detail, derived = check_step(headers, cand_rows, store, src, convert, base, keep=True)
                except Exception as exc:
                    status, detail, derived = "crash", f"unexpected {exc!r}", None
                if status != "same" or derived is None:
                    tally.fail(f"convert pair chain {label}: the convert to {type_name} was not same ({status} {detail!r}); differs")
                    continue
                base_headers, base_rows = derived
                for first_kind, second_kind in _convert_pair_kinds(type_name):
                    _convert_pair_run(store, tally, headers, cand_rows, base, base_headers, base_rows, convert,
                                      first_kind, second_kind, label, type_name, nrows, shape)
            finally:
                for name in (base, src):
                    try:
                        store.drop_table(name)
                    except Exception:
                        pass


# --- Slice G1a: chains over a converted column that holds NULL cells ----------------------------------------------------
# The converted column holds a NULL for every null-class source cell: blank text, spaces-only text, `null` in any letter
# case with spaces around it and, for whole and decimal numbers only, tab-only and U+00A0-only text. A tab-only or a
# U+00A0-only cell is an ERROR cell for a convert to boolean, date or datetime, so those three types never get it here:
# only cells that become NULL are used. The later steps are the clean chains' steps plus the four blank and null filters
# on the converted column and the no-key-list remove_duplicates. The controller refuses equals and not_equals on a
# non-text converted column, so those two operators are NOT run in this shape (no case and no floor). The store plan is
# compared with the engine's one-call answer NONE-AWARE: a NULL and an empty string are different cells here.
CONVERT_NULL_CHAIN_EXTRA_NULL_CELLS = {"whole_number": ["\t", " "], "decimal_number": ["\t", " "]}
CONVERT_NULL_CHAIN_BASE_NULL_CELLS = ["", " ", "  ", "null", "NULL", " Null "]
CONVERT_NULL_CHAIN_FILTER_NULL_KINDS = [
    "filter_rows:is_null", "filter_rows:is_not_null", "filter_rows:is_blank", "filter_rows:is_not_blank",
]
CONVERT_NULL_CHAIN_NO_KEY_KIND = "remove_duplicates:no-key-list"
CONVERT_NULL_CHAIN_KNOWN_OPERATORS = [
    op for op in CONVERT_CLEAN_CHAIN_NUMERIC_KNOWN_OPERATORS if op not in ("equals", "not_equals")
]
CONVERT_NULL_CHAIN_NUMERIC_OPERATORS = [
    op for op in CONVERT_CLEAN_CHAIN_NUMERIC_OPERATORS if op not in ("equals", "not_equals")
]
# The kinds every type must meet (at least one case): the four null filters, the no-key dedupe, the converted dedupe.
CONVERT_NULL_CHAIN_REQUIRED_KINDS = CONVERT_NULL_CHAIN_FILTER_NULL_KINDS + [
    CONVERT_NULL_CHAIN_NO_KEY_KIND, "remove_duplicates:converted",
]
# The kinds that must also have a non-degenerate case (0 < rows kept < rows of the converted table) per type.
CONVERT_NULL_CHAIN_PARTIAL_KINDS = ("filter_rows:is_null", "filter_rows:is_not_null", "filter_rows:is_blank")


def _null_class_cells(type_name: str) -> list[str]:
    """The source cells that become NULL in a convert to ``type_name`` (no tab-only or U+00A0-only cell for the
    three types where those are error cells)."""
    cells = list(CONVERT_NULL_CHAIN_BASE_NULL_CELLS) + list(CONVERT_NULL_CHAIN_EXTRA_NULL_CELLS.get(type_name, []))
    return cells


def _null_shape_cells(type_name: str, nrows: int, seed: int, type_index: int) -> list[str]:
    """Source cells for one null-shape table: at least 30% null-class cells, the first and the last cell null, and the
    same null spelling in the first and the last cell (a tie among null cells). Seeded and deterministic."""
    rnd = random.Random(seed * 9_000_017 + nrows * 13 + type_index)
    safe = list(CONV_POOLS[type_name]["safe"])
    if type_name == "decimal_number":
        safe = safe[:14]  # the same exact-domain slice as the clean chains
    nulls = _null_class_cells(type_name)
    n_null = max(2, -(-nrows * 3 // 10))  # ceiling of 30 per cent, at least two
    cells = [rnd.choice(safe) for _ in range(nrows - n_null)] + [rnd.choice(nulls) for _ in range(n_null)]
    rnd.shuffle(cells)
    tie = rnd.choice(nulls)
    cells[0] = tie
    cells[-1] = tie
    return cells


def _convert_null_chain_kinds_for_type(type_name: str) -> list[str]:
    """Later-step kinds for a converted column with NULL cells. Same stable names as the clean chains."""
    kinds = list(CONVERT_CLEAN_CHAIN_COMMON_KINDS)
    kinds.extend(CONVERT_NULL_CHAIN_FILTER_NULL_KINDS)
    kinds.append(CONVERT_NULL_CHAIN_NO_KEY_KIND)
    if type_name in ("date", "datetime"):
        kinds.extend(f"filter_rows:{op}" for op in CONVERT_CLEAN_CHAIN_DATE_FILTER_OPERATORS)
    if type_name in ("whole_number", "decimal_number"):
        numeric_kinds = tuple(CONVERT_CLEAN_CHAIN_NUMERIC_KINDS)
        if type_name == "decimal_number":
            numeric_kinds = numeric_kinds + (CONVERT_CLEAN_CHAIN_NUMERIC_ZEROS_KIND,)
        for operator in CONVERT_NULL_CHAIN_NUMERIC_OPERATORS:
            for value_kind in numeric_kinds:
                kinds.append(f"filter_rows:{operator}:{value_kind}")
    if type_name in ("date", "datetime", "boolean"):
        kinds.extend(f"filter_rows:{op}" for op in CONVERT_NULL_CHAIN_KNOWN_OPERATORS)
    kinds.append("remove_duplicates:converted")  # decimal: known-refused-by-controller, equality not asserted
    return kinds


def _convert_null_chain_required_status(type_name: str, kind: str) -> str:
    operator = kind.split(":")[1] if kind.startswith("filter_rows:") else ""
    if operator in CONVERT_NULL_CHAIN_KNOWN_OPERATORS and type_name in ("date", "datetime", "boolean"):
        return ENGINE_ERROR_KNOWN
    if kind == "remove_duplicates:converted" and type_name == "decimal_number":
        return KNOWN_REFUSED_BY_CONTROLLER
    return "same"


def _convert_null_later(
    kind: str, converted_headers: list[str], nrows: int, converted_rows: list[dict[str, Any]], type_name: str,
) -> dict[str, Any]:
    """One engine step for a later kind on the converted column ``v`` (the null filters and the no-key dedupe here,
    every other kind from the clean chains)."""
    if kind in CONVERT_NULL_CHAIN_FILTER_NULL_KINDS:
        return {"op": "filter_rows", "column": "v", "operator": kind.split(":")[1], "value": ""}
    if kind == CONVERT_NULL_CHAIN_NO_KEY_KIND:
        return {"op": "remove_duplicates"}
    return _convert_clean_later(kind, converted_headers, nrows, converted_rows, type_name)


def _null_flags(headers: list[str], rows: list[dict[str, Any]]) -> list[list[bool]]:
    return [[row.get(h) is None for h in headers] for row in rows]


def _convert_null_chain(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], converted_table: str,
    converted_headers: list[str], converted_rows: list[dict[str, Any]], convert: dict[str, Any], later: dict[str, Any],
    kind: str, label: str, type_name: str,
) -> None:
    """Store `later` on the materialised converted table (NONE-AWARE) against the engine's one-call [convert, later]."""
    target = f"cnvn_{next(_TARGETS)}"
    one_headers, one_rows, one_err = _convert_clean_one_call(headers, rows, convert, later)
    status = "crash"
    detail = ""
    kept: Any = None
    try:
        status, detail, kept = check_step(
            converted_headers, converted_rows, store, converted_table, later, target, keep=True, none_aware=True,
        )
    except Exception as exc:
        status, detail, kept = "crash", f"unexpected {exc!r}", None
    count_status = status
    try:
        if status in ("differs", "crash"):
            tally.fail(f"convert null chain {label} {kind} later={later!r}: {detail}")
        elif one_err is not None and status != "engine-error-same":
            tally.fail(f"convert null chain {label} {kind} later={later!r}: one-call engine raised {one_err!r} "
                       f"but store said {status}; differs")
            count_status = "differs"
        elif one_err is None and status == "engine-error-same":
            tally.fail(f"convert null chain {label} {kind} later={later!r}: store raised on the converted table "
                       f"but the one-call engine succeeded; differs")
            count_status = "differs"
        elif status == "same":
            if kept is None:
                tally.fail(f"convert null chain {label} {kind} later={later!r}: no kept engine table; differs")
                count_status = "differs"
            elif one_err is not None or one_headers != list(kept[0]) or \
                    _rows_text(one_headers, one_rows) != _rows_text(list(kept[0]), kept[1]) or \
                    _null_flags(one_headers, one_rows) != _null_flags(list(kept[0]), kept[1]):
                tally.fail(f"convert null chain {label} {kind} later={later!r}: the one-call engine rows differ "
                           f"from the engine rows on the converted table (text or NULL flags); differs")
                count_status = "differs"
            elif kind in CONVERT_NULL_CHAIN_PARTIAL_KINDS and 0 < len(kept[1]) < len(converted_rows):
                nulls_kept = sum(1 for row in kept[1] if row.get("v") is None)
                if kind == "filter_rows:is_not_null" and nulls_kept == 0:
                    tally.convert_null_partial[(type_name, kind)] += 1
                elif kind != "filter_rows:is_not_null" and nulls_kept > 0:
                    tally.convert_null_partial[(type_name, kind)] += 1
        if count_status in CONVERT_CLEAN_CHAIN_STATUSES:
            tally.convert_null_chains[(type_name, kind, count_status)] += 1
    finally:
        try:
            store.drop_table(target)
        except Exception:
            pass


def _convert_null_numeric_known(
    tally: Tally, headers: list[str], rows: list[dict[str, Any]], convert: dict[str, Any], later: dict[str, Any],
    kind: str, label: str, type_name: str,
) -> None:
    """Known engine error on a non-numeric converted column; counted once per operator per type, texts not compared."""
    _one_headers, _one_rows, one_err = _convert_clean_one_call(headers, rows, convert, later)
    if one_err is None:
        tally.fail(f"convert null chain {label} {kind} later={later!r}: engine did not raise; differs")
        tally.convert_null_chains[(type_name, kind, "differs")] += 1
        return
    tally.convert_null_chains[(type_name, kind, ENGINE_ERROR_KNOWN)] += 1


def _run_convert_null_chains(
    store: DuckStore, tmp: Path, rows: int, seed: int, tally: Tally,
) -> None:
    """For each rewriting target type, build a converted column with NULL cells and run every null-shape later step."""
    require_code_point_order(store)
    nrows = max(rows, 4)
    for type_index, type_name in enumerate(CONVERT_NEW_TYPES):
        cells = _null_shape_cells(type_name, nrows, seed, type_index)
        nulls = set(_null_class_cells(type_name))
        null_count = sum(1 for c in cells if c in nulls)
        label = f"null-class rows={nrows} seed={seed} type={type_name}"
        if null_count * 100 < 25 * nrows or cells[0] not in nulls or cells[-1] not in nulls:
            tally.fail(f"convert null chain {label}: the generated table breaks the null-shape rules; differs")
            continue
        headers = ["id", "other", "v"]
        cand_rows = [{"id": f"r{i}", "other": f"t{i % 3}", "v": cells[i]} for i in range(nrows)]
        src = f"cnvnull_{rows}_{seed}_{type_name}"
        converted_table = f"cnvnull_conv_{rows}_{seed}_{type_name}"
        store.create_table(src, [(h, "text") for h in headers])
        store.append_rows(src, [[r[h] for h in headers] for r in cand_rows])
        convert = _convert_step("v", type_name)
        try:
            status, detail, derived = check_step(
                headers, cand_rows, store, src, convert, converted_table, keep=True, none_aware=True,
            )
        except Exception as exc:
            status, detail, derived = "crash", f"unexpected {exc!r}", None
        if status != "same" or derived is None:
            tally.fail(f"convert null chain {label}: the convert to {type_name} was not same ({status} {detail!r}); differs")
            try:
                store.drop_table(src)
            except Exception:
                pass
            continue
        converted_headers, converted_rows = derived
        try:
            for kind in _convert_null_chain_kinds_for_type(type_name):
                later = _convert_null_later(kind, converted_headers, nrows, converted_rows, type_name)
                if kind == "remove_duplicates:converted" and type_name == "decimal_number":
                    # Slice E2b-2b section 13.1/13.2: decimal converted-key dedupe is known wrong in the store.
                    _one_headers, _one_rows, one_err = _convert_clean_one_call(headers, cand_rows, convert, later)
                    if one_err is None:
                        tally.convert_null_chains[(type_name, kind, KNOWN_REFUSED_BY_CONTROLLER)] += 1
                    else:
                        tally.fail(f"convert null chain {label} {kind} later={later!r}: engine raised {one_err!r}; differs")
                    continue
                if kind.startswith("filter_rows:") and kind.split(":")[1] in CONVERT_NULL_CHAIN_KNOWN_OPERATORS \
                        and type_name in ("date", "datetime", "boolean"):
                    _convert_null_numeric_known(tally, headers, cand_rows, convert, later, kind, label, type_name)
                    continue
                _convert_null_chain(
                    store, tally, headers, cand_rows, converted_table, converted_headers, converted_rows,
                    convert, later, kind, label, type_name,
                )
        finally:
            for name in (converted_table, src):
                try:
                    store.drop_table(name)
                except Exception:
                    pass


# --- Slice B1-2: chains over a converted column that holds unconvertible cells (plan 13.11, option B) -------------------
# The converted column holds a NULL for every unconvertible cell (the engine's error cell, mapped to None) as well as for
# the null-class cells. The reference for a later step is the engine run in TWO stages: the convert, every error cell
# mapped to None, then the later step on that table. A one-call engine answer raises on a filter or a sort over an error
# cell, and the store never holds one, so the one-call answer is not the reference here. The later steps are the null
# chains' steps; the store plan is compared NONE-AWARE, exactly as in the null chains.
CONVERT_LOSSY_MIN_UNCONVERTIBLE_PERCENT = 20  # the table holds at least this share of unconvertible cells


def _lossy_cells(type_name: str, nrows: int, seed: int, type_index: int) -> list[str]:
    """Source cells for one lossy table: at least 25 per cent unconvertible cells (from the fail pool), at least two
    null-class cells, and safe cells for the rest. Seeded and deterministic."""
    rnd = random.Random(seed * 9_100_019 + nrows * 17 + type_index)
    safe = list(CONV_POOLS[type_name]["safe"])
    if type_name == "decimal_number":
        safe = safe[:14]  # the same exact-domain slice as the clean chains
    fails = list(CONV_POOLS[type_name]["fail"])
    nulls = _null_class_cells(type_name)
    n_fail = max(2, -(-nrows // 4))  # ceiling of 25 per cent, above the 20 per cent floor
    n_null = max(2, -(-nrows // 5))
    cells = [rnd.choice(fails) for _ in range(n_fail)] + [rnd.choice(nulls) for _ in range(n_null)]
    cells += [rnd.choice(safe) for _ in range(nrows - len(cells))]
    rnd.shuffle(cells)
    return cells


def _lossy_reference(
    converted_headers: list[str], converted_rows: list[dict[str, Any]], later: dict[str, Any],
) -> tuple[list[str], list[dict[str, Any]], str | None]:
    """The engine's answer for ``later`` on the converted table (error cells already mapped to None): stage two."""
    try:
        res = apply_transformations(
            ImportCandidate("csv", list(converted_headers), [dict(r) for r in converted_rows], {}, []),
            [copy.deepcopy(later)],
        )
        return list(res.headers), [dict(r) for r in res.rows], None
    except Exception as exc:
        return [], [], str(exc)


def _convert_lossy_chain(
    store: DuckStore, tally: Tally, converted_table: str, converted_headers: list[str],
    converted_rows: list[dict[str, Any]], later: dict[str, Any], kind: str, label: str, type_name: str,
) -> None:
    """Store ``later`` on the materialised converted table (NONE-AWARE) against the two-stage engine reference."""
    target = f"cnvlossy_{next(_TARGETS)}"
    ref_headers, ref_rows, ref_err = _lossy_reference(converted_headers, converted_rows, later)
    status = "crash"
    detail = ""
    kept: Any = None
    try:
        status, detail, kept = check_step(
            converted_headers, converted_rows, store, converted_table, later, target, keep=True, none_aware=True,
        )
    except Exception as exc:
        status, detail, kept = "crash", f"unexpected {exc!r}", None
    count_status = status
    try:
        if status in ("differs", "crash"):
            tally.fail(f"convert lossy chain {label} {kind} later={later!r}: {detail}")
        elif ref_err is not None and status != "engine-error-same":
            tally.fail(f"convert lossy chain {label} {kind} later={later!r}: the two-stage engine raised {ref_err!r} "
                       f"but store said {status}; differs")
            count_status = "differs"
        elif ref_err is None and status == "engine-error-same":
            tally.fail(f"convert lossy chain {label} {kind} later={later!r}: store raised on the converted table "
                       f"but the two-stage engine succeeded; differs")
            count_status = "differs"
        elif status == "same":
            if kept is None:
                tally.fail(f"convert lossy chain {label} {kind} later={later!r}: no kept engine table; differs")
                count_status = "differs"
            elif ref_headers != list(kept[0]) or _rows_text(ref_headers, ref_rows) != _rows_text(list(kept[0]), kept[1]) \
                    or _null_flags(ref_headers, ref_rows) != _null_flags(list(kept[0]), kept[1]):
                tally.fail(f"convert lossy chain {label} {kind} later={later!r}: the two-stage engine rows differ "
                           f"from the store rows (text or NULL flags); differs")
                count_status = "differs"
            elif kind in CONVERT_NULL_CHAIN_PARTIAL_KINDS and 0 < len(kept[1]) < len(converted_rows):
                tally.convert_lossy_partial[(type_name, kind)] += 1
        if count_status in CONVERT_CLEAN_CHAIN_STATUSES:
            tally.convert_lossy_chains[(type_name, kind, count_status)] += 1
    finally:
        try:
            store.drop_table(target)
        except Exception:
            pass


def _convert_lossy_numeric_known(
    tally: Tally, converted_headers: list[str], converted_rows: list[dict[str, Any]], later: dict[str, Any],
    kind: str, label: str, type_name: str,
) -> None:
    """Known engine error on a non-numeric converted column (two-stage reference); counted once per operator and type."""
    _h, _r, ref_err = _lossy_reference(converted_headers, converted_rows, later)
    if ref_err is None:
        tally.fail(f"convert lossy chain {label} {kind} later={later!r}: the two-stage engine did not raise; differs")
        tally.convert_lossy_chains[(type_name, kind, "differs")] += 1
        return
    tally.convert_lossy_chains[(type_name, kind, ENGINE_ERROR_KNOWN)] += 1


def _run_convert_lossy_chains(store: DuckStore, tmp: Path, rows: int, seed: int, tally: Tally) -> None:
    """For each rewriting target type, build a converted column with unconvertible and NULL cells and run every
    null-shape later step on it (the two-stage reference)."""
    require_code_point_order(store)
    nrows = max(rows, 8)
    for type_index, type_name in enumerate(CONVERT_NEW_TYPES):
        cells = _lossy_cells(type_name, nrows, seed, type_index)
        fails = set(CONV_POOLS[type_name]["fail"])
        nulls = set(_null_class_cells(type_name))
        fail_count = sum(1 for c in cells if c in fails)
        null_count = sum(1 for c in cells if c in nulls)
        label = f"lossy rows={nrows} seed={seed} type={type_name}"
        if fail_count * 100 < CONVERT_LOSSY_MIN_UNCONVERTIBLE_PERCENT * nrows or null_count < 2:
            tally.fail(f"convert lossy chain {label}: the generated table breaks the lossy shape rules; differs")
            continue
        headers = ["id", "other", "v"]
        cand_rows = [{"id": f"r{i}", "other": f"t{i % 3}", "v": cells[i]} for i in range(nrows)]
        src = f"cnvlossy_{rows}_{seed}_{type_name}"
        converted_table = f"cnvlossy_conv_{rows}_{seed}_{type_name}"
        store.create_table(src, [(h, "text") for h in headers])
        store.append_rows(src, [[r[h] for h in headers] for r in cand_rows])
        convert = _convert_step("v", type_name)
        try:
            status, detail, derived = check_step(
                headers, cand_rows, store, src, convert, converted_table, keep=True, none_aware=True,
            )
            if status != "same" or derived is None:
                tally.fail(f"convert lossy chain {label}: the convert to {type_name} was not same ({status} "
                           f"{detail!r}); differs")
                continue
            converted_headers, converted_rows = derived
            for kind in _convert_null_chain_kinds_for_type(type_name):
                later = _convert_null_later(kind, converted_headers, nrows, converted_rows, type_name)
                if kind == "remove_duplicates:converted" and type_name == "decimal_number":
                    # Slice E2b-2b section 13.1/13.2: decimal converted-key dedupe is known wrong in the store.
                    _h, _r, ref_err = _lossy_reference(converted_headers, converted_rows, later)
                    if ref_err is None:
                        tally.convert_lossy_chains[(type_name, kind, KNOWN_REFUSED_BY_CONTROLLER)] += 1
                    else:
                        tally.fail(f"convert lossy chain {label} {kind} later={later!r}: engine raised {ref_err!r}; differs")
                    continue
                if kind.startswith("filter_rows:") and kind.split(":")[1] in CONVERT_NULL_CHAIN_KNOWN_OPERATORS \
                        and type_name in ("date", "datetime", "boolean"):
                    _convert_lossy_numeric_known(tally, converted_headers, converted_rows, later, kind, label, type_name)
                    continue
                _convert_lossy_chain(store, tally, converted_table, converted_headers, converted_rows, later, kind,
                                     label, type_name)
        except Exception as exc:
            tally.fail(f"convert lossy chain {label}: unexpected {exc!r}; differs")
        finally:
            for name in (converted_table, src):
                try:
                    store.drop_table(name)
                except Exception:
                    pass


def _run_convert_seed(store: DuckStore, tmp: Path, rows: int, seed: int, iters: int, tally: Tally) -> None:
    require_code_point_order(store)
    rnd = random.Random(seed * 5_000_011 + rows)
    for si, nrows in enumerate([0, 1, 3, 12, rows]):
        src = f"cnv_{rows}_{seed}_{si}"
        made = _make_convert_table(store, tmp, src, nrows, rnd, tally)
        if made is None:
            continue
        headers, cand_rows = made
        # 1. a convert to text of every column: the engine's cells never change; the store gives the same rows
        for column in headers:
            _convert_case(store, tally, headers, cand_rows, src, _convert_step(column), f"rows={nrows} seed={seed}")
        # 2. every other target type: a named refusal, believed only because the engine's call succeeds
        for type_name in CONVERT_OTHER_TYPES:
            _convert_case(store, tally, headers, cand_rows, src, _convert_step(rnd.choice(headers), type_name),
                          f"rows={nrows} seed={seed}")
        # 3. invalid steps: the engine's own text, in the engine's order of checks
        bad = [
            _convert_step("nope"), _convert_step(""), _convert_step("  "), _convert_step(headers[0], "Text"),
            _convert_step(headers[0], " text"), _convert_step(headers[0], "string"), _convert_step(headers[0], ""),
            _convert_step(5), _convert_step(headers[0], 5), _convert_step(headers[0], None),
            {"op": "convert_type", "column": headers[0]}, {"op": "convert_type", "type": "text"},
            {"op": "convert_type", "column": headers[0], "type": "text", "extra": 1},
            _convert_step(" " + headers[0]),
        ]
        for step in bad:
            _convert_case(store, tally, headers, cand_rows, src, step, f"rows={nrows} seed={seed} invalid")
        if nrows >= 3:
            # 4. convert to text, then every later step kind (only the sizes that hold real data)
            for column in ["s_safe", "s_num_empties", "s_txt_case", "s_mixed_word", "c_safe", "c_aware"]:
                step = _convert_step(column)
                kept = _convert_case(store, tally, headers, cand_rows, src, step, f"rows={nrows} seed={seed}", keep=True)
                if kept is None:
                    continue
                derived_table, derived = kept
                cells = [r.get(column) for r in cand_rows]
                for kind in CONVERT_LATER_KINDS:
                    if nrows > 400 and rnd.random() < 0.6:
                        continue  # the big tables run a share of the later steps per column; the floors still hold
                    later = _later_step(rnd, kind, column, cells, headers)
                    _convert_chain(store, tally, headers, cand_rows, src, derived, derived_table, step, later, kind,
                                   f"rows={nrows} seed={seed} column={column}")
                store.drop_table(derived_table)
        store.drop_table(src)


# --- Slice E2b-2a: convert_type to date, datetime, whole_number, decimal_number and boolean -------------------------
# The engine rewrites the cells and writes an error cell for every cell it cannot convert (an empty cell included). The
# store converts the cells written in the safe form of the type and writes the error cell itself (the row number is the
# position in the step input). Where the store cannot do that exactly it refuses by name; each refusal is believed only
# when its condition is true in the data, worked out here with the tool's own code and the engine's own conversion.
# UX12.6: "duration" (UX12.3, OI-102) is planned by the store but not swept here. The engine this sweep compares with
# refuses a whole convert-to-duration step for a text it has no answer for ("x", "null", a signed form), so the pools'
# fail / null / odd cells cannot be compared cell by cell. The store against the engine and plain Python for duration
# is covered only by tests/test_ux12_duration.py: the shown cells there are compared with the in-memory engine, and only the
# summed days with plain Python (OI-236).
CONVERT_DIFF_EXCLUDED_TYPES = frozenset({"duration"})
CONVERT_NEW_TYPES = [t for t in pq_plan.CONVERT_PLANNED_TYPES if t not in CONVERT_DIFF_EXCLUDED_TYPES]
# Plan 13.11 (option B): the error-cell refusal is retired (an unconvertible cell is NULL in the store, never a refusal),
# so it is no longer a named kind here; a plan that refuses with that text is a `differs` ("unexpected reason").
CONVERT_NEW_REFUSAL_KINDS = {
    "unusual-form": pq_plan.CONVERT_UNUSUAL_TEXT,
    "run-cap": pq_plan.CONVERT_RUN_CAP_TEXT,
    "converted-again": pq_plan.CONVERT_AGAIN_TEXT,
}
# Plan 13.11 (option B): each target type must hold a `same` case with each of these source cells (the floor is in the
# sweep). The time-part text and the 1,000 / 2026-13-45 / yes cells are unconvertible: they become NULL.
CONVERT_NEW_REQUIRED_SAME_EXAMPLES = {
    "date": ["2026-13-45"],
    "boolean": ["yes"],
    "whole_number": ["1.000,50"],  # UX3.2: "1,000" is a number now (Power BI measured); this one is still an error
    "decimal_number": ["1.000,50"],
}
CONVERT_NEW_CAP = 5  # the facts run cap of the cap cases (the real cap, a million, cannot be met by a generator)
# The tool's own safe forms (Python's re, written apart from the plan's patterns).
# F2-3: the safe form of a convert to date is the date-only text; time-part text is an error cell (see CONV_POOLS).
_TOOL_CONV_DATE_ONLY = re.compile(r"[ ]*[0-9]{4}-[0-9]{2}-[0-9]{2}[ ]*")
# F2-3: text with a time of day (one space or an uppercase T, HH:MM, optional seconds and a fraction of 3 or 6
# digits); for a convert to date these are error cells, counted by the same-with-time-part floor.
_TOOL_CONV_TIME_PART = re.compile(r"[ ]*[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{3}|\.[0-9]{6})?)?[ ]*")
# UX3.2 (DT-004): the whole part may carry en-US thousands groups ("1,234.50"; measured: "1,000" is a number in Power BI).
_TOOL_CONV_WHOLE = re.compile(r"[ ]*[+-]?(?:[0-9]{1,18}|[0-9]{1,3}(?:,[0-9]{3}){1,5})[ ]*")
_TOOL_CONV_DECIMAL = re.compile(r"[ ]*[+-]?(?:[0-9]{1,30}|[0-9]{1,3}(?:,[0-9]{3}){1,9})(?:\.[0-9]{1,30})?[ ]*")
_TOOL_CONV_BOOLEAN = re.compile(r"[ ]*(?:true|false)[ ]*", re.I | re.A)
# F2-3: the tool's own null-cell rule for the five types, written out here (the engine's helper is not imported):
# text of only U+0020 spaces (or nothing), and null in any letter case with U+0020 spaces around it.
_TOOL_NULL_SPACES = re.compile(r" *", re.A)
_TOOL_NULL_WORD = re.compile(r" *null *", re.I | re.A)
# Whole and decimal numbers also take text made only of the measured whitespace set (TASK 69): U+0009-U+000D,
# U+0085, U+00A0, U+1680, U+2000-U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+0020.
_TOOL_NULL_WHITESPACE = re.compile("[\t\n\x0b\x0c\r\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000 ]*")
_TOOL_NULL_TYPES = frozenset({"whole_number", "decimal_number", "boolean", "date", "datetime"})
CONV_POOLS: dict[str, dict[str, list[str]]] = {
    "date": {
        "safe": ["2026-01-05", " 2026-01-05 ", "0001-01-01", "9999-12-31", "2024-02-29", "0099-12-31",
                 "2026-01-05", "2026-01-05"],
        # F2-3: text with a time of day is an error cell for a convert to date (the engine and the store agree, and
        # Power BI reports an error), so those cells are in "fail" below. The odd cells are date-only forms the engine
        # reads after trimming, or as 8 digits.
        "odd": ["\t2026-01-05", "20260105", "\n2026-01-05", "2026-01-05\t", "2026-01-05\xa0", "12/31/2026", "Jan 5 2026"],
        # F2-3: blank, spaces-only and null text give null for a convert to date (the same in the engine and the store)
        "null": ["", " ", "  ", "null", "NULL", " Null ", " NULL  "],
        "fail": ["x", "N/A", "-", "2026-02-30", "0000-01-01", "2026-13-01", "2026-13-45", "31/12/2026", "sept 5 2026",
                 "2026-01-05 25:00", "not a date", "2026-01-05 10:00:00.", "TRUE", "5", "2026-01-05 10:60",
                 "2026-01-05 23:59:60", "2026-01-05T23:59:60",
                 # F2-3: text with a time of day (error cells)
                 "2026-01-05 10:00", "2026-01-05T10:00:00", "2026-01-05 10:00:00.123", "2026-01-05T23:59:59.123456",
                 "2026-12-31 00:00:00.000", "2026-01-05 10:00:30", "2026-01-05T23:59:59", "2026-01-05 10:00:30.500",
                 "2026-01-05T24:00", "2026-01-05 24:00", "2026-01-05T24:00:00", "2026-01-05 24:00:00",
                 "2026-01-05 10:00:30.5", "2026-01-05T23:00:00-05:00", "2026-01-05T10:00:00+04:00",
                 "2026-01-05T10:00:00Z", "2026-01-05t10:00:00", "2026-01-05 10:00:00.1234567", "2026-01-05 10:00:00.5",
                 # F2-3: a tab, a no-break space or a padded null is an error cell (not null)
                 "\t", " null\t", " "],
        "complex": ["naïve", "it's", "a\\b", "x" * 121, "日本", "2026-02-30é", "tab\there", "line\nbreak"],
    },
    "datetime": {
        "safe": ["2026-01-05", "2026-01-05 10:00", "2026-01-05T10:00:00", "2026-01-05 10:00:00.500",
                 "2026-01-05T10:00:00.000", "2026-01-05 10:00:00.000000", "2026-01-05 10:00:00.000001",
                 "0001-01-01 00:00:00.123456", "9999-12-31T23:59:59.999999", " 2026-01-05 10:00 ", "0099-12-31",
                 "2026-01-05 10:00:00", "2026-01-05 10:00:00",
                 # seconds that are not zero, with no fraction and with a zero fraction of three digits
                 "2026-01-05 10:00:30", "2026-01-05T23:59:59", "0009-06-01T23:59:30", "2026-01-05 10:00:30.000"],
        "odd": ["2026-01-05T24:00", "2026-01-05 24:00", "2026-01-05T24:00:00", "2026-01-05 24:00:00",
                "1969-06-30T24:00", "2026-01-05 10:00:30.5",  # hour 24 (the next day for the engine); one-digit fraction
                "2026-01-05T10:00:00+04:00", "2026-01-05T06:00:00Z", "2026-01-05 10:00:00.5",
                "2026-01-05 10:00:00.1234567", "2026-01-05 10:00:00.123456789", "2026-01-05t10:00",
                "2026-01-05T10:00:00-00:30", "\t2026-01-05", "12/31/2026",
                "2026-01-05 10:00:00."],  # OI-375: a value in the saved answers (tests/pq_convert_answers.json)
        # F2-3: blank, spaces-only and null text are null (the engine and the store); a tab, a no-break space or a
        # padded null is an error cell
        "null": ["", " ", "  ", "null", " NULL ", " Null "],
        "fail": ["x", "N/A", "2026-02-30 10:00", "2026-01-05 25:00", "0000-01-01 00:00:00", "2026-01-05 10:60",
                 "sept 5 2026", "TRUE", "5", "-", "\t", " null\t", "\u00a0",
                 "2026-01-05 23:59:60", "2026-01-05T23:59:60"],
        "complex": ["naïve", "it's", "a\\b", "x" * 121, "日本", "2026-01-05 10:00é", "tab\there"],
    },
    "whole_number": {
        "safe": ["5", "-3", "+4", "007", "0", "-0", "+0", "999999999999999999", "-999999999999999999", " 12 ",
                 "123456789012345678", "000000000000000001", "10", "5", "5", "1,000", "-1,234,567"],
        "odd": ["12,34", "1,5", "5.0", "1e3", "1.5", "2.5", "0.5", "1_000", "٣", "\t5", "5 ", "+.5", "1E+2",
                "9223372036854775807.4", "1234567890123456789", "00000000000000000001", "-0.0", "9223372036854775807",
                "-9223372036854775808"],
        # F2-3: blank, spaces-only and null text, and the measured whitespace-only text, are null for whole numbers
        "null": ["", " ", "  ", "null", "NULL", " Null ", "\t", "\u3000", "\u2028", " \t "],
        "fail": ["9223372036854775808", "-9223372036854775809", "x", "1 2", "1.000,50", "12abc", "NaN", "Infinity",
                 "--5", "1.2.3", "9999999999999999999999", "-", "+", "null\t", "\u200b", "\x1c"],
        "complex": ["5é", "it's", "a\\b", "9" * 121, "日本", "tab\there"],
    },
    "decimal_number": {
        "safe": ["1.5", "1.50", "2", "2.0", "0.10", "0.1", "-0", "0", "0.00", "-0.0", "000", "007", "+5", "-007.50",
                 "0.000001", "123456789012345678901234567890", "0.123456789012345678901234567890", " 3.14 ",
                 "0.0000000000000000000000000000", "-0.000000", "00.5", "1.0000001", "1.5", "2",
                 " -3.14", "  -0.5 ", " +2 ", " -94", "1,234.50", "1,000"],  # spaces before a minus or a plus sign
        "odd": ["12,34", "1,5", "\t-7", ".5", "5.", "1e3", "1E-5", "1_000", "0.0000001", "-0.00000012", "+.5", "00.0000001", "٣.٥", "\t5",
                "1234567890123456789012345678901", "1e400", "0.0000010000000000000000000000001", "9" * 300,
                "0." + "0" * 340 + "1"],
        # F2-3: as for whole numbers (the measured whitespace-only text is null)
        "null": ["", " ", "  ", "null", " NULL ", "\t", "\u3000", "\u2028"],
        "fail": ["x", "1.000,50", "1.2.3", "NaN", "Infinity", "12abc", "--1", "1e", "$5", "-", "+", ".", "null\t", "\x1c"],
        "complex": ["5é", "it's", "a\\b", "9" * 120 + "x", "日本", "tab\there", "9" * 310],
    },
    "boolean": {
        "safe": ["true", "TRUE", "True", "false", "FALSE", "fAlSe", " true ", "tRuE", "false", "true"],
        "odd": ["\ttrue", "true ", "falſe", "\nfalse"],
        # F2-3: blank, spaces-only and null text are null; a tab, a no-break space or a padded null is an error cell
        "null": ["", " ", "  ", "null", " NULL ", " Null "],
        "fail": ["yes", "1", "0", "T", "tru", "truee", "no", "y", "TRUE1", "-", "\t", " null\t", "\u00a0",
                 "N/A", "2026-01-05"],
        "complex": ["trué", "it's", "a\\b", "x" * 121, "日本", "tab\there"],
    },
}
CONV_AGAIN_CELLS = [
    "Error: Cannot convert value 'x' in row 3 of column 'c' to date.",
    "Error: Cannot convert value '' in row 1 of column 'c' to whole_number.",
]
CONV_COLUMN_KINDS = ["clean", "clean_err", "all_error", "all_empty", "odd_mix", "complex_err", "cap", "again"]


def _conv_new_column(rnd: random.Random, typ: str, kind: str, n: int) -> list[str]:
    pool = CONV_POOLS[typ]
    safe, odd, fail, complex_ = pool["safe"], pool["odd"], pool["fail"], pool["complex"]
    null = pool["null"]
    if kind == "clean":
        cells = [rnd.choice(safe) for _ in range(n)]
    elif kind == "clean_err":
        cells = [rnd.choice(safe) if rnd.random() < 0.6 else (rnd.choice(fail) if rnd.random() < 0.7 else rnd.choice(null))
                 for _ in range(n)]
        if n >= 2:
            cells[rnd.randrange(n)] = rnd.choice(fail)
            cells[rnd.randrange(n)] = rnd.choice(null)
    elif kind == "all_error":
        cells = [rnd.choice(fail + null) for _ in range(n)]
    elif kind == "all_empty":
        cells = [""] * n
    elif kind == "odd_mix":
        cells = [rnd.choice(safe) if rnd.random() < 0.7 else rnd.choice(fail + null) for _ in range(n)]
        if n >= 1:
            cells[rnd.randrange(n)] = rnd.choice(odd)
    elif kind == "complex_err":
        cells = [rnd.choice(safe) if rnd.random() < 0.7 else rnd.choice(fail + null) for _ in range(n)]
        if n >= 1:
            cells[rnd.randrange(n)] = rnd.choice(complex_)
    elif kind == "cap":
        cells = [rnd.choice(safe) for _ in range(n)]
        # more distinct failing cells than the cap, and (a scan that stopped at the cap must not hide them) three
        # unusual forms the engine converts
        junk = [f"j{i}" for i in range(CONVERT_NEW_CAP + 4)] + rnd.sample(odd, min(3, len(odd)))
        for i in range(min(n, len(junk))):
            cells[i] = junk[i]
        rnd.shuffle(cells)
    elif kind == "again":
        cells = [rnd.choice(safe) for _ in range(n)]
        if n >= 1:
            cells[rnd.randrange(n)] = rnd.choice(CONV_AGAIN_CELLS)
    else:
        raise ValueError(f"unknown convert column kind {kind!r}")
    return cells


def _tool_null_cell(text: str, typ: str) -> bool:
    """F2-3: True when the text cell becomes null in a convert to ``typ`` (the tool's own rule; see _TOOL_NULL_SPACES)."""
    if typ not in _TOOL_NULL_TYPES:
        return False
    if _TOOL_NULL_SPACES.fullmatch(text) is not None or _TOOL_NULL_WORD.fullmatch(text) is not None:
        return True
    return typ in ("whole_number", "decimal_number") and _TOOL_NULL_WHITESPACE.fullmatch(text) is not None


def _tool_convert_class(cell: Any, typ: str) -> str:
    """One of "null", "safe", "parses", "fails" for a cell converted to ``typ``, worked out here: the tool's own null and
    safe forms, then the engine's own conversion for every other non-empty cell."""
    if cell is None or _tool_null_cell(str(cell), typ):
        return "null"
    cell = str(cell)
    safe = False
    if typ == "date":
        safe = _tool_date_class(cell) == "safe" and _TOOL_CONV_DATE_ONLY.fullmatch(cell) is not None
    elif typ == "datetime":
        safe = _tool_date_class(cell) == "safe"
    elif typ == "whole_number":
        safe = _TOOL_CONV_WHOLE.fullmatch(cell) is not None
    elif typ == "decimal_number":
        safe = _TOOL_CONV_DECIMAL.fullmatch(cell) is not None
        if safe:
            value = transformations._parse_number(transformations._without_grouping_commas(cell))
            safe = not (value != 0 and abs(value) < Decimal("0.000001"))
    elif typ == "boolean":
        safe = _TOOL_CONV_BOOLEAN.fullmatch(cell) is not None
    if safe:
        return "safe"
    try:
        transformations._convert_value(cell, typ, 1, "c")
    except transformations.TransformationError:
        return "fails"
    except Exception:
        return "parses"  # the engine would raise it out of the whole step; the plan refuses by name
    return "parses"


def _unproven_convert_refusal(
    reason: str, rows: list[dict[str, Any]], column: str, typ: str, cap: int,
) -> str | None:
    """None when the named refusal ``reason`` is true of the data (the tool's own count), else the problem."""
    cells = [row.get(column) for row in rows]
    classes = collections.Counter(_tool_convert_class(c, typ) for c in cells)
    odd = {str(c) for c in cells if _tool_convert_class(c, typ) in ("parses", "fails")}
    if reason == pq_plan.CONVERT_UNUSUAL_TEXT:
        return None if classes["parses"] > 0 else "no cell the engine converts outside the safe form"
    if reason == pq_plan.CONVERT_RUN_CAP_TEXT:
        return None if len(odd) > cap else f"only {len(odd)} distinct odd cells, not more than the cap {cap}"
    if reason == pq_plan.CONVERT_AGAIN_TEXT:
        return None if any(str(c).startswith("Error: Cannot convert value") for c in cells if c is not None) else (
            "no cell starts with the engine's error text"
        )
    return "not one of the named convert refusals"


def _convert_new_case(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], src: str, step: Any,
    label: str, *, facts_run_cap: int | None = None, keep: bool = False,
) -> Any:
    """One convert_type step to one of the five rewriting types: the engine and the store compared by check_step."""
    target = f"cnvn_{next(_TARGETS)}"
    try:
        status, detail, derived = check_step(headers, rows, store, src, step, target, keep=True,
                                             facts_run_cap=facts_run_cap, none_aware=True)
    except Exception as exc:
        status, detail, derived = "crash", f"unexpected {exc!r}", None
    typ = step.get("type") if isinstance(step, dict) else None
    column = step.get("column") if isinstance(step, dict) else None
    counted = typ if typ in CONVERT_NEW_TYPES else "other"
    cap = pq_facts.CONVERT_RUN_CAP if facts_run_cap is None else facts_run_cap
    if status == "same" and derived is not None and isinstance(column, str):
        # Plan 13.11 (option B): an unconvertible source cell is NULL in the store (the engine's error cell is None in the
        # reference), so the count is the tool's own class of the source cell, not the engine's text.
        source_cells = [r.get(column) for r in rows]
        if typ in CONVERT_NEW_TYPES and any(
            c is not None and _tool_convert_class(c, typ) == "fails" for c in source_cells
        ):
            tally.conv_new[counted]["same-with-errors"] += 1
        for example in CONVERT_NEW_REQUIRED_SAME_EXAMPLES.get(typ, ()):
            if any(c is not None and str(c) == example for c in source_cells):
                tally.conv_new[counted]["same-example:" + example] += 1
        if typ in CONVERT_NEW_TYPES and any(
            c is not None and _tool_convert_class(c, typ) == "null" for c in source_cells
        ):
            tally.conv_new[counted]["same-with-nulls"] += 1
        if typ == "date" and any(
            c is not None and _TOOL_CONV_TIME_PART.fullmatch(str(c)) is not None
            and _tool_convert_class(c, typ) == "fails" for c in source_cells
        ):
            tally.conv_new[counted]["same-with-time-part"] += 1
    if status == "refused":
        kinds = CONVERT_NEW_REFUSAL_KINDS
        kind = next((k for k, text in kinds.items() if text == detail), None)
        if kind is None or counted == "other" or not isinstance(column, str):
            status, detail = "differs", f"a convert was refused with an unexpected reason: {detail[:120]!r}"
        else:
            problem = _unproven_convert_refusal(detail, rows, column, typ, cap)
            if problem is not None:
                status, detail = "differs", f"unproven refusal {kind}: {problem}"
            else:
                tally.conv_new[counted]["refusal:" + kind] += 1
    elif status == "engine-error-same":
        tally.convert_errors[detail[:60]] += 1
    tally.conv_new[counted][status] += 1
    tally.by_op["convert_type"][status] += 1
    if status in ("differs", "crash"):
        tally.fail(f"convert_type {typ} {label} step={step!r}: {detail}")
    if not keep and derived is not None:
        try:
            store.drop_table(target)
        except Exception:
            pass
        return None
    return (target, derived) if derived is not None else None


def _make_convert_new_table(
    store: DuckStore, tmp: Path, name: str, nrows: int, rnd: random.Random, tally: Tally,
    types: list[str] | None = None, kinds: list[str] | None = None,
) -> tuple[list[str], list[dict[str, Any]]] | None:
    """An id column plus one column per type and kind of column, imported through the real import path."""
    columns = {"id": [f"r{i}" for i in range(nrows)]}
    for typ in types or CONVERT_NEW_TYPES:
        for kind in kinds or CONV_COLUMN_KINDS:
            columns[f"{typ}_{kind}"] = _conv_new_column(rnd, typ, kind, nrows)
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(columns))
        for i in range(nrows):
            w.writerow([columns[h][i] for h in columns])
    try:
        try:
            cand = parse_file(path)
            import_csv_to_store(store, name, path, {})
        except Exception as exc:
            tally.fail(f"convert table {name} could not be imported: {exc!r}")
            return None
    finally:
        path.unlink(missing_ok=True)
    stored = [c for c, _ in store.columns(name)]
    if stored != list(cand.headers):
        tally.fail(f"convert table import headers differ: engine={list(cand.headers)} stored={stored}")
        return None
    return list(cand.headers), [dict(r) for r in cand.rows]


def _convert_new_chain(
    store: DuckStore, tally: Tally, headers: list[str], rows: list[dict[str, Any]], src: str, pre: dict[str, Any],
    step: dict[str, Any], label: str,
) -> None:
    """``pre`` (a sort, a row dropping step, a filter) on the source, then the convert on the derived table: the error
    cells carry the row number in the step input, so the store's dense ``__rn`` must give the engine's positions. The
    engine's one-call answer for [pre, convert] must equal its answer for the convert on the derived rows."""
    d1 = f"cnvpre_{next(_TARGETS)}"
    try:
        status, detail, derived = check_step(headers, rows, store, src, pre, d1, keep=True)
    except Exception as exc:
        status, detail, derived = "crash", f"unexpected {exc!r}", None
    tally.by_op[pre["op"]][status] += 1
    if status in ("differs", "crash"):
        tally.fail(f"convert prestep {label} step={pre!r}: {detail}")
    if derived is None:
        return
    h1, r1 = derived
    try:
        kept = _convert_new_case(store, tally, h1, r1, d1, step, f"after {pre['op']} {label}", keep=True)
        tally.conv_new_chains[pre["op"]] += 1
        if kept is not None:
            target, (h2, r2) = kept
            try:
                one_call = apply_transformations(
                    ImportCandidate("csv", list(headers), [dict(r) for r in rows], {}, []),
                    [copy.deepcopy(pre), copy.deepcopy(step)],
                )
                if list(one_call.headers) != list(h2) or _rows_text(list(one_call.headers), _two_stage_rows(one_call.rows)) != _rows_text(h2, r2):
                    tally.fail(f"convert chain {label}: the one-call engine answer for {pre!r} then {step!r} differs "
                               f"from the engine answer on the derived rows")
            except Exception as exc:
                tally.fail(f"convert chain {label}: the one-call engine raised {exc!r} for {pre!r} then {step!r}")
            finally:
                try:
                    store.drop_table(target)
                except Exception:
                    pass
    finally:
        try:
            store.drop_table(d1)
        except Exception:
            pass


def _run_convert_new_seed(store: DuckStore, tmp: Path, rows: int, seed: int, iters: int, tally: Tally) -> None:
    require_code_point_order(store)
    rnd = random.Random(seed * 6_000_017 + rows)
    for si, nrows in enumerate([0, 1, 3, 12, rows]):
        big = nrows > 400
        # one table with every type's columns; a big table is split by type (the import has a cell limit)
        groups = [[t] for t in CONVERT_NEW_TYPES] if big else [list(CONVERT_NEW_TYPES)]
        for gi, group in enumerate(groups):
            src = f"cnn_{rows}_{seed}_{si}_{gi}"
            made = _make_convert_new_table(store, tmp, src, nrows, rnd, tally, types=group)
            if made is None:
                continue
            headers, cand_rows = made
            for typ in group:
                for kind in CONV_COLUMN_KINDS:
                    column = f"{typ}_{kind}"
                    targets = [typ] if big else [typ, rnd.choice(CONVERT_NEW_TYPES)]
                    for target in dict.fromkeys(targets):
                        _convert_new_case(store, tally, headers, cand_rows, src, _convert_step(column, target),
                                          f"rows={nrows} seed={seed} column={column}")
                    if kind == "cap":
                        _convert_new_case(store, tally, headers, cand_rows, src, _convert_step(column, typ),
                                          f"rows={nrows} seed={seed} column={column} cap", facts_run_cap=CONVERT_NEW_CAP)
            if nrows >= 3:
                # chains: a sort, a row dropping step, a filter or a duplicate removal first, then the convert
                for _ in range(max(10, iters // 10) // len(groups) + 1):
                    typ = rnd.choice(group)
                    column = f"{typ}_{rnd.choice(CONV_COLUMN_KINDS)}"
                    if rnd.random() < 0.35:
                        pre = {"op": "sort_rows", "column": rnd.choice(["id", column]), "direction": rnd.choice(["asc", "desc"])}
                    else:
                        pre = _numeric_prestep(rnd, nrows, column)
                    _convert_new_chain(store, tally, headers, cand_rows, src, pre, _convert_step(column, typ),
                                       f"rows={nrows} seed={seed} column={column}")
            store.drop_table(src)
    _convert_new_deliberate(store, tmp, seed, tally, rows)


def _convert_new_deliberate(store: DuckStore, tmp: Path, seed: int, tally: Tally, rows: int) -> None:
    """Cases that must meet the engine errors and the column-name rules of a convert, so the floors never depend on
    chance: a missing column and a bad type spelling for each type, and column names the error text cannot copy."""
    name = f"cnndel_{rows}_{seed}"
    names = ["id", "plain", "a b", 'q"q', "it's", "é", "back\\slash", "x" * 125]
    cells = {"id": ["r0", "r1", "r2", "r3"]}
    for h in names[1:]:
        cells[h] = ["5", "true", "", "2026-01-05"]
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(cells))
        for i in range(4):
            w.writerow([cells[h][i] for h in cells])
    try:
        cand = parse_file(path)
        import_csv_to_store(store, name, path, {})
    finally:
        path.unlink(missing_ok=True)
    headers, cand_rows = list(cand.headers), [dict(r) for r in cand.rows]
    for typ in CONVERT_NEW_TYPES:
        for column in headers:
            _convert_new_case(store, tally, headers, cand_rows, name, _convert_step(column, typ), f"deliberate name {column[:12]!r}")
        _convert_new_case(store, tally, headers, cand_rows, name, _convert_step("missing", typ), "deliberate missing column")
        _convert_new_case(store, tally, headers, cand_rows, name, _convert_step("", typ), "deliberate empty column")
        _convert_new_case(store, tally, headers, cand_rows, name, _convert_step("plain", typ.upper()), "deliberate bad spelling")
        _convert_new_case(store, tally, headers, cand_rows, name,
                          {"op": "convert_type", "column": "plain", "type": typ, "extra": 1}, "deliberate extra key")
    store.drop_table(name)
    _convert_new_example_cells(store, tmp, seed, tally, rows)


def _convert_new_example_cells(store: DuckStore, tmp: Path, seed: int, tally: Tally, rows: int) -> None:
    """Plan 13.11 (option B): the unconvertible cells named in CONVERT_NEW_REQUIRED_SAME_EXAMPLES, each type in its own
    column (plus the date time-part text), so each `same` floor holds by construction and not by chance."""
    name = f"cnnex_{rows}_{seed}"
    columns: dict[str, list[str]] = {"id": [f"r{i}" for i in range(5)]}
    safe_cell = {"date": "2026-01-05", "datetime": "2026-01-05 10:00", "whole_number": "5", "decimal_number": "1.5",
                 "boolean": "true"}
    for typ in CONVERT_NEW_TYPES:
        extra = ["2026-01-05 10:00"] if typ == "date" else []
        values = list(CONVERT_NEW_REQUIRED_SAME_EXAMPLES.get(typ, [])) + extra + [safe_cell[typ], "", "x"]
        columns[f"ex_{typ}"] = (values + [""] * 5)[:5]
    path = tmp / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(columns))
        for i in range(5):
            w.writerow([columns[h][i] for h in columns])
    try:
        cand = parse_file(path)
        import_csv_to_store(store, name, path, {})
    finally:
        path.unlink(missing_ok=True)
    headers, cand_rows = list(cand.headers), [dict(r) for r in cand.rows]
    for typ in CONVERT_NEW_TYPES:
        _convert_new_case(store, tally, headers, cand_rows, name, _convert_step(f"ex_{typ}", typ),
                          f"deliberate unconvertible cells {typ}")
    store.drop_table(name)


def _wide_tables(store: DuckStore, tally: Tally, ops: list[str] | None = None) -> None:
    """512 columns and 513 columns (store table made directly, because the import refuses 513): every
    op on the real engine and the real create_table_as_select."""
    for n in (512, 513):
        headers = [f"c{i}" for i in range(n)]
        name = f"wide{n}"
        store.create_table(name, [(c, "text") for c in headers])
        row1 = [str(i) for i in range(n)]
        row2 = ["", "b"] + ["z"] * (n - 2)
        store.append_rows(name, [row1, row2])
        rows = [dict(zip(headers, row1)), dict(zip(headers, row2))]
        steps = [
            {"op": "rename_column", "column": "c0", "new_name": "x0"},
            {"op": "remove_column", "column": "c1"},
            {"op": "duplicate_column", "column": "c0", "new_name": "dup"},
            {"op": "keep_columns", "columns": ["c3", "c1"]},
            {"op": "reorder_columns", "columns": ["c3", "c1"]},
            {"op": "keep_top_rows", "count": 1},
            {"op": "remove_top_rows", "count": 1},
            {"op": "filter_rows", "column": "c1", "operator": "contains", "value": "b"},
            {"op": "remove_duplicates"},
            {"op": "remove_duplicates", "columns": ["c2", "c3"]},
            {"op": "remove_blank_rows"},
            {"op": "trim_text", "column": "c0"},
            {"op": "clean_text", "column": "c1"},
            {"op": "replace_value", "column": "c1", "value": "b", "replacement": "B"},
            {"op": "filter_rows", "column": "c0", "operator": "greater_than", "value": "0"},
            {"op": "filter_rows", "column": "c1", "operator": "less_than_or_equal", "value": "5"},
            {"op": "sort_rows", "column": "c0", "direction": "asc"},
            {"op": "sort_rows", "column": "c1", "direction": "desc"},
            {"op": "convert_type", "column": "c0", "type": "text"},
        ]
        for step in steps:
            if ops is not None and step["op"] not in ops:
                continue
            status, detail, _ = check_step(headers, rows, store, name, step, f"w_out_{n}")
            tally.by_op[step["op"]][status] += 1
            print(f"  {n}-column table {step['op']}: {status}")
            if status in ("differs", "crash"):
                tally.fail(f"{n}-column {step['op']}: {detail}")
        if ops is None or "date_filters" in ops:
            for step in (
                {"op": "filter_rows", "column": "c0", "operator": "date_before", "value": "2024-01-01"},
                {"op": "filter_rows", "column": "c1", "operator": "is_earliest", "value": ""},
                {"op": "filter_rows", "column": "c2", "operator": "is_latest", "value": ""},
            ):
                status, detail, _ = check_step(headers, rows, store, name, step, f"w_out_{n}")
                tally.by_op[step["op"]][status] += 1
                print(f"  {n}-column table {step['operator']}: {status}")
                if status in ("differs", "crash"):
                    tally.fail(f"{n}-column {step['operator']}: {detail}")
        store.drop_table(name)


def run_sweeps(
    rows_list: list[int],
    seeds_by_rows: dict[int, list[int]],
    iters: int = 300,
    min_floor: int = 3,
    ops: list[str] | None = None,
    date_run_cap: int | None = None,
) -> int:
    started = time.time()
    failed = False
    with_sort = ops is None or "sort_rows" in ops
    with_date = ops is None or "date_filters" in ops
    with_convert = ops is None or "convert_type" in ops
    seed_ops = None if ops is None else [op for op in ops if op in OPS]  # the earlier ops; [] when only sorts run
    tmp_root = Path(tempfile.mkdtemp())
    limits_before = engine_limit_snapshot()
    try:
        for rows in rows_list:
            seeds = seeds_by_rows.get(rows, [1])
            tally = Tally()
            t0 = time.time()
            for seed in seeds:
                store = DuckStore(str(tmp_root / f"s_{rows}_{seed}.db"))
                if seed_ops is None or seed_ops:
                    _run_seed(store, tmp_root, rows, seed, iters, tally, seed_ops)
                if ops is None or "filter_rows" in ops:
                    _run_numeric_seed(store, tmp_root, rows, seed, iters, tally)
                if with_sort:
                    _run_sort_seed(store, tmp_root, rows, seed, iters, tally)
                if with_date:
                    _run_date_seed(store, tmp_root, rows, seed, iters, tally, date_run_cap)
                if with_convert:
                    _run_convert_seed(store, tmp_root, rows, seed, iters, tally)
                    _run_convert_new_seed(store, tmp_root, rows, seed, iters, tally)
                    _run_convert_clean_chains(store, tmp_root, rows, seed, tally)
                    _run_convert_pair_chains(store, tmp_root, rows, seed, tally)
                    _run_convert_null_chains(store, tmp_root, rows, seed, tally)
                    _run_convert_lossy_chains(store, tmp_root, rows, seed, tally)
            print(f"\nrun size rows={rows} seeds={seeds} iters={iters} per op per small table size "
                  f"({time.time() - t0:.1f} s)")
            print(f"{'op':20s} " + " ".join(f"{s:>17s}" for s in STATUSES))
            for op in (OPS if seed_ops is None else seed_ops) + (["sort_rows"] if with_sort else []):
                c = tally.by_op[op]
                print(f"{op:20s} " + " ".join(f"{c[s]:17d}" for s in STATUSES))
                if c["same"] < min_floor and op != "sort_rows":  # the sort has its own floors, per direction and family
                    tally.fail(f"FLOOR: op {op} has {c['same']} 'same' < floor {min_floor} at rows={rows}")
            if ops is None or "filter_rows" in ops:
                print("filter_rows per operator (every operator must reach its floor; the typed ones in their own sections):")
                print(f"  {'operator':24s} " + " ".join(f"{s:>17s}" for s in STATUSES))
            for name in (FILTER_OPERATOR_NAMES if (ops is None or "filter_rows" in ops) else []):
                c = tally.by_operator[name]
                print(f"  {name:24s} " + " ".join(f"{c[s]:17d}" for s in STATUSES))
                if name in pq_plan.TEXT_FILTER_OPERATORS and c["same"] < min_floor:
                    tally.fail(f"FLOOR: filter_rows operator {name} has {c['same']} 'same' < floor {min_floor} at rows={rows}")
                if name in NUMERIC_OPERATORS and c["same"] < min_floor:
                    tally.fail(f"FLOOR: filter_rows numeric operator {name} has {c['same']} 'same' < floor {min_floor} at rows={rows}")
            if ops is None or "filter_rows" in ops:
                print("numeric filters (facts flow) per kind of column:")
                for kind in sorted(tally.numeric_kinds):
                    c = tally.numeric_kinds[kind]
                    print(f"  {kind:24s} " + " ".join(f"{c[st]:17d}" for st in STATUSES))
                print(f"numeric filters: named refusals by kind {dict(tally.refusal_kinds)}; "
                      f"engine errors with a row position {tally.positioned}; "
                      f"run after an earlier step {tally.numeric_chains['run']}")
                if min_floor > 0:
                    for kind in REFUSAL_KINDS:
                        if tally.refusal_kinds[kind] < 1:
                            tally.fail(f"FLOOR: numeric filter refusal kind {kind} met 0 times at rows={rows}")
                    if tally.positioned < 3:
                        tally.fail(f"FLOOR: only {tally.positioned} engine errors with a row position < 3 at rows={rows}")
                    if tally.numeric_chains["run"] < 1:
                        tally.fail(f"FLOOR: no numeric filter ran after an earlier step at rows={rows}")
            if with_date:
                print("date filters (facts flow), per operator (floor: 'same' per operator, from the date columns only):")
                print(f"  {'operator':24s} " + " ".join(f"{st:>17s}" for st in STATUSES))
                for name in DATE_OPERATORS:
                    c = tally.date_ops[name]
                    print(f"  {name:24s} " + " ".join(f"{c[st]:17d}" for st in STATUSES))
                print("date filters per kind of column:")
                for kind in sorted(tally.date_kinds):
                    c = tally.date_kinds[kind]
                    print(f"  {kind:34s} " + " ".join(f"{c[st]:17d}" for st in STATUSES))
                print(f"date filters: named refusals by kind {dict(tally.date_refusals)}; "
                      f"engine errors by kind {dict(tally.date_errors)}; run after an earlier step {dict(tally.date_chains)}")
                print(f"date filters: {CAP_REFUSED_ENGINE_RAISED} (cap refusal where the engine raised, believed only "
                      f"by the tool's own count) = {sum(tally.date_ops[n][CAP_REFUSED_ENGINE_RAISED] for n in DATE_OPERATORS)}")
                if date_run_cap is not None:
                    print(f"date filters, capped sweep mode (date run cap {date_run_cap}): "
                          + "; ".join(f"{name} = {tally.date_cap_cases[name]}" for name in (CAP_CASE_RAISED, CAP_CASE_SUCCESS, CAP_CASE_PROVED)))
                    if min_floor > 0:
                        for name in (CAP_CASE_RAISED, CAP_CASE_SUCCESS, CAP_CASE_PROVED):
                            if tally.date_cap_cases[name] < CAP_CASE_FLOOR:
                                tally.fail(f"FLOOR: capped sweep case {name!r} met {tally.date_cap_cases[name]} times < "
                                           f"{CAP_CASE_FLOOR} at rows={rows}")
                if min_floor > 0:
                    for name in DATE_OPERATORS:
                        if tally.date_ops[name]["same"] < min_floor:
                            tally.fail(
                                f"FLOOR: date operator {name} has {tally.date_ops[name]['same']} 'same' < floor "
                                f"{min_floor} at rows={rows}"
                            )
                    for kind in DATE_REFUSAL_KINDS:
                        if tally.date_refusals[kind] < 1:
                            tally.fail(f"FLOOR: date filter refusal kind {kind} met 0 times at rows={rows}")
                    for kind in ("type error, naive value", "type error, aware value", "type error, earliest or latest"):
                        if tally.date_errors[kind] < 1:
                            tally.fail(f"FLOOR: no engine-error-same of the kind {kind!r} at rows={rows}")
                    if tally.date_errors["value or step error"] < 2:
                        tally.fail(f"FLOOR: only {tally.date_errors['value or step error']} value errors < 2 at rows={rows}")
                    if sum(tally.date_chains.values()) < 1:
                        tally.fail(f"FLOOR: no date filter ran after an earlier step at rows={rows}")
                    if tally.date_chains["sort_rows"] < 1:
                        tally.fail(f"FLOOR: no date filter ran after a sort at rows={rows}")
            if with_convert:
                c = tally.by_op["convert_type"]
                print(f"convert_type to text: same {tally.convert_same}; all outcomes "
                      + " ".join(f"{st}={c[st]}" for st in STATUSES))
                print(f"convert_type named refusals by type {dict(tally.convert_refusals)}; engine errors "
                      f"{len(tally.convert_errors)} kinds, {sum(tally.convert_errors.values())} in all")
                print("convert_type then a later step (outcome counts; 'rule' is the engine's model-type rule):")
                for kind in CONVERT_LATER_KINDS:
                    print(f"  {kind:24s} " + " ".join(
                        f"{o}={tally.convert_chains[(kind, o)]}" for o in ("same", "rule", "engine-error-same", "refused")))
                print("convert_type to the rewriting types (facts flow), per target:")
                print(f"  {'type':16s} " + " ".join(f"{st:>17s}" for st in STATUSES) + "  same-with-errors  refusals")
                for typ in CONVERT_NEW_TYPES:
                    c = tally.conv_new[typ]
                    refusals = {k: c["refusal:" + k] for k in CONVERT_NEW_REFUSAL_KINDS}
                    print(f"  {typ:16s} " + " ".join(f"{c[st]:17d}" for st in STATUSES)
                          + f"  {c['same-with-errors']:17d}  {refusals}")
                print(f"convert_type rewriting types, run after an earlier step: {dict(tally.conv_new_chains)}")
                print("convert_type clean chains on a clean converted column, per type:")
                for typ in CONVERT_NEW_TYPES:
                    cc = tally.convert_clean_chains
                    counts = {s: sum(cc[(typ, kind, s)] for kind in _convert_clean_kinds_for_type(typ))
                              for s in CONVERT_CLEAN_CHAIN_STATUSES}
                    print(f"  {typ:16s} " + " ".join(f"{s}={counts[s]}" for s in CONVERT_CLEAN_CHAIN_STATUSES))
                print("convert_type clean chains per type per kind:")
                for typ in CONVERT_NEW_TYPES:
                    kinds = {
                        kind: {s: tally.convert_clean_chains[(typ, kind, s)] for s in CONVERT_CLEAN_CHAIN_STATUSES
                               if tally.convert_clean_chains[(typ, kind, s)]}
                        for kind in _convert_clean_kinds_for_type(typ)
                    }
                    print(f"  {typ:16s} {kinds}")
                print("convert_type null-class chains (NULL cells in the converted column), per type:")
                for typ in CONVERT_NEW_TYPES:
                    cc = tally.convert_null_chains
                    counts = {s: sum(cc[(typ, kind, s)] for kind in _convert_null_chain_kinds_for_type(typ))
                              for s in CONVERT_CLEAN_CHAIN_STATUSES}
                    print(f"  {typ:16s} " + " ".join(f"{s}={counts[s]}" for s in CONVERT_CLEAN_CHAIN_STATUSES))
                print("convert_type null-class chains per type per kind:")
                for typ in CONVERT_NEW_TYPES:
                    kinds = {
                        kind: {s: tally.convert_null_chains[(typ, kind, s)] for s in CONVERT_CLEAN_CHAIN_STATUSES
                               if tally.convert_null_chains[(typ, kind, s)]}
                        for kind in _convert_null_chain_kinds_for_type(typ)
                    }
                    print(f"  {typ:16s} {kinds}")
                print("convert_type null-class non-degenerate filter cases (0 < kept < all, NULLs as the kind needs):")
                for typ in CONVERT_NEW_TYPES:
                    print(f"  {typ:16s} " + " ".join(
                        f"{kind}={tally.convert_null_partial[(typ, kind)]}" for kind in CONVERT_NULL_CHAIN_PARTIAL_KINDS))
                print("convert_type lossy chains (unconvertible cells in the converted column, two-stage reference), per type:")
                for typ in CONVERT_NEW_TYPES:
                    cc = tally.convert_lossy_chains
                    counts = {s: sum(cc[(typ, kind, s)] for kind in _convert_null_chain_kinds_for_type(typ))
                              for s in CONVERT_CLEAN_CHAIN_STATUSES}
                    print(f"  {typ:16s} " + " ".join(f"{s}={counts[s]}" for s in CONVERT_CLEAN_CHAIN_STATUSES))
                print("convert_type lossy chains per type per kind:")
                for typ in CONVERT_NEW_TYPES:
                    kinds = {
                        kind: {s: tally.convert_lossy_chains[(typ, kind, s)] for s in CONVERT_CLEAN_CHAIN_STATUSES
                               if tally.convert_lossy_chains[(typ, kind, s)]}
                        for kind in _convert_null_chain_kinds_for_type(typ)
                    }
                    print(f"  {typ:16s} {kinds}")
                print("convert_type lossy chains non-degenerate filter cases (0 < kept < all):")
                for typ in CONVERT_NEW_TYPES:
                    print(f"  {typ:16s} " + " ".join(
                        f"{kind}={tally.convert_lossy_partial[(typ, kind)]}" for kind in CONVERT_NULL_CHAIN_PARTIAL_KINDS))
                if min_floor > 0:
                    for typ in CONVERT_NEW_TYPES:
                        c = tally.conv_new[typ]
                        if c["same"] < min_floor:
                            tally.fail(f"FLOOR: convert to {typ} has {c['same']} 'same' < floor {min_floor} at rows={rows}")
                        if c["same-with-errors"] < 2:
                            tally.fail(f"FLOOR: convert to {typ} has {c['same-with-errors']} 'same' with unconvertible cells (NULL in the store) < 2 at rows={rows}")
                        for kind in CONVERT_NEW_REFUSAL_KINDS:
                            # UX31 OI-755: an odd cell the engine converts is converted now, so the pools need not meet it
                            if kind != "unusual-form" and c["refusal:" + kind] < 1:
                                tally.fail(f"FLOOR: convert to {typ} met no named refusal of the kind {kind} at rows={rows}")
                        if c["same-with-nulls"] < 1:
                            tally.fail(f"FLOOR: convert to {typ} has no 'same' case with a null cell at rows={rows}")
                        if typ == "date" and c["same-with-time-part"] < 1:
                            tally.fail(f"FLOOR: convert to date has no 'same' case with a time-of-day text cell at rows={rows}")
                        for example in CONVERT_NEW_REQUIRED_SAME_EXAMPLES.get(typ, ()):
                            if c["same-example:" + example] < 1:
                                tally.fail(f"FLOOR: convert to {typ} has no 'same' case with the unconvertible cell "
                                           f"{example!r} (NULL in the store) at rows={rows}")
                    if tally.by_op["convert_type"]["engine-error-same"] < 2:
                        tally.fail(f"FLOOR: fewer than 2 convert_type engine errors matched at rows={rows}")
                    for pre_op in ("sort_rows", "keep_top_rows", "remove_top_rows"):
                        if tally.conv_new_chains[pre_op] < 1:
                            tally.fail(f"FLOOR: no convert to a rewriting type ran after {pre_op} at rows={rows}")
                if min_floor > 0:
                    if tally.convert_same < min_floor:
                        tally.fail(f"FLOOR: convert_type to text has {tally.convert_same} 'same' < floor {min_floor} at rows={rows}")
                    for type_name in CONVERT_OTHER_TYPES:
                        if tally.convert_refusals[type_name] < 1:
                            tally.fail(f"FLOOR: convert_type to {type_name} met no named refusal at rows={rows}")
                    if sum(tally.convert_errors.values()) < 1:
                        tally.fail(f"FLOOR: no convert_type engine error was matched at rows={rows}")
                    for kind in CONVERT_LATER_KINDS:
                        proven = tally.convert_chains[(kind, "same")] + tally.convert_chains[(kind, "rule")]
                        if proven < min_floor:
                            tally.fail(f"FLOOR: later step {kind!r} after a convert has {proven} proven chains < floor "
                                       f"{min_floor} at rows={rows}")
                if min_floor > 0:
                    # Clean-column chains: one `same` per type per allowed later step; two new statuses have explicit
                    # per-type floors where they apply. Nothing here is allowed to hide a `differs` or `crash`.
                    for typ in CONVERT_NEW_TYPES:
                        for kind in _convert_clean_kinds_for_type(typ):
                            required = _convert_clean_required_status(typ, kind)
                            got = tally.convert_clean_chains[(typ, kind, required)]
                            if got < 1:
                                message = f"FLOOR: convert type {typ} later step {kind!r} has {got} {required!r} "
                                if kind.startswith("filter_rows:") and kind.split(":")[1] in CONVERT_CLEAN_CHAIN_DATE_FILTER_OPERATORS:
                                    message = f"FLOOR: date filter {kind!r} on {typ} has {got} {required!r} "
                                tally.fail(message + f"< floor 1 at rows={rows}")
                    # Matching-value floor: a `same` for the far value alone does not satisfy it.
                    for typ in ("whole_number", "decimal_number"):
                        if typ not in CONVERT_NEW_TYPES:
                            continue
                        for operator in CONVERT_CLEAN_CHAIN_NUMERIC_OPERATORS:
                            kind = f"filter_rows:{operator}:{CONVERT_CLEAN_CHAIN_NUMERIC_CELL_KIND}"
                            if operator in ("equals", "not_equals") and _controller_refuses_converted_decimal_equals(typ, kind):
                                # equals/not_equals on converted decimal is known-refused, not `same`; floor below.
                                continue
                            got = tally.convert_clean_chains[(typ, kind, "same")]
                            if got < 1:
                                tally.fail(f"FLOOR: numeric filter {kind!r} on {typ} has {got} 'same' with a matching "
                                           f"value < floor 1 at rows={rows}")
                    # TASK 67 W2: a matching value on a clean converted number keeps some rows and drops others (a non-empty
                    # partial result), for every numeric kind whose required status is `same`.
                    for typ in ("whole_number", "decimal_number"):
                        if typ not in CONVERT_NEW_TYPES:
                            continue
                        for operator in CONVERT_CLEAN_CHAIN_NUMERIC_OPERATORS:
                            kind = f"filter_rows:{operator}:{CONVERT_CLEAN_CHAIN_NUMERIC_CELL_KIND}"
                            if _convert_clean_required_status(typ, kind) != "same":
                                continue
                            got = tally.convert_clean_partial[(typ, kind)]
                            if got < 1:
                                tally.fail(f"FLOOR: numeric filter {kind!r} on {typ} has {got} non-empty partial 'same' "
                                           f"results with a matching value < floor 1 at rows={rows}")
                    # TASK 67 W4: every pair of later steps after a convert is `same` on the clean and the null-bearing table.
                    for typ in CONVERT_NEW_TYPES:
                        for first_kind, second_kind in _convert_pair_kinds(typ):
                            for shape in CONVERT_PAIR_SHAPES:
                                kind = f"{first_kind}+{second_kind}:{shape}"
                                got = tally.convert_clean_chains[(typ, kind, "same")]
                                if got < 1:
                                    tally.fail(f"FLOOR: convert pair {kind!r} on {typ} has {got} 'same' < floor 1 at rows={rows}")
                    # Floor: converted decimal + equals / not_equals has at least one known-refused case each.
                    if "decimal_number" in CONVERT_NEW_TYPES:
                        decimal_kinds = _convert_clean_kinds_for_type("decimal_number")
                        for operator in ("equals", "not_equals"):
                            refused = sum(
                                tally.convert_clean_chains[("decimal_number", kind, KNOWN_REFUSED_BY_CONTROLLER)]
                                for kind in decimal_kinds
                                if kind.startswith(f"filter_rows:{operator}:")
                            )
                            if refused < 1:
                                tally.fail(f"FLOOR: numeric filter filter_rows:{operator} on decimal_number has "
                                           f"{refused} {KNOWN_REFUSED_BY_CONTROLLER!r} < floor 1 at rows={rows}")
                    # The date-filter pool can be reduced by callers; removing it entirely must not make the floor pass.
                    for typ in ("date", "datetime"):
                        for operator in CONVERT_CLEAN_CHAIN_REQUIRED_DATE_FILTER_OPERATORS:
                            kind = f"filter_rows:{operator}"
                            got = tally.convert_clean_chains[(typ, kind, "same")]
                            if got < 1:
                                tally.fail(f"FLOOR: date filter {kind!r} on {typ} has {got} 'same' < floor 1 at rows={rows}")
                    for typ in CONVERT_NEW_TYPES:
                        cc = tally.convert_clean_chains
                        kinds = _convert_clean_kinds_for_type(typ)
                        for status in (KNOWN_REFUSED_BY_CONTROLLER, ENGINE_ERROR_KNOWN):
                            got = sum(cc[(typ, kind, status)] for kind in kinds)
                            if got < 1 and any(_convert_clean_required_status(typ, kind) == status for kind in kinds):
                                tally.fail(f"FLOOR: convert type {typ} met no {status!r} at rows={rows}")
                    for typ in CONVERT_NEW_TYPES:
                        for status in ("differs", "crash"):
                            got = sum(tally.convert_clean_chains[(typ, kind, status)]
                                      for kind in _convert_clean_kinds_for_type(typ))
                            if got:
                                tally.fail(f"FLOOR: convert type {typ} clean chains have {got} {status!r} at rows={rows}")
                    # G1a: the null-class shape. Every type meets every required kind with its own status (at least one
                    # case), the non-degenerate filter cases, and no differs or crash. The required kinds are a constant
                    # list, so a kind dropped from the per-type list still fails here.
                    for typ in CONVERT_NEW_TYPES:
                        for kind in CONVERT_NULL_CHAIN_REQUIRED_KINDS:
                            required = _convert_null_chain_required_status(typ, kind)
                            got = tally.convert_null_chains[(typ, kind, required)]
                            if got < 1:
                                tally.fail(f"FLOOR: convert null chain {typ} kind {kind!r} has {got} {required!r} "
                                           f"< floor 1 at rows={rows}")
                        for kind in _convert_null_chain_kinds_for_type(typ):
                            required = _convert_null_chain_required_status(typ, kind)
                            got = tally.convert_null_chains[(typ, kind, required)]
                            if got < 1:
                                tally.fail(f"FLOOR: convert null chain {typ} kind {kind!r} has {got} {required!r} "
                                           f"< floor 1 at rows={rows}")
                        for kind in CONVERT_NULL_CHAIN_PARTIAL_KINDS:
                            if tally.convert_null_partial[(typ, kind)] < 1:
                                tally.fail(f"FLOOR: convert null chain {typ} filter {kind!r} met no non-degenerate "
                                           f"case (0 < kept < all) at rows={rows}")
                        for status in ("differs", "crash"):
                            got = sum(tally.convert_null_chains[(typ, kind, status)]
                                      for kind in _convert_null_chain_kinds_for_type(typ))
                            if got:
                                tally.fail(f"FLOOR: convert null chain {typ} has {got} {status!r} at rows={rows}")
                    # B1-2: the lossy shape. Every type meets every null-shape later step with its own status (at least
                    # one case) and the non-degenerate filter cases, and no differs or crash.
                    for typ in CONVERT_NEW_TYPES:
                        for kind in _convert_null_chain_kinds_for_type(typ):
                            required = _convert_null_chain_required_status(typ, kind)
                            got = tally.convert_lossy_chains[(typ, kind, required)]
                            if got < 1:
                                tally.fail(f"FLOOR: convert lossy chain {typ} kind {kind!r} has {got} {required!r} "
                                           f"< floor 1 at rows={rows}")
                        for kind in CONVERT_NULL_CHAIN_PARTIAL_KINDS:
                            if tally.convert_lossy_partial[(typ, kind)] < 1:
                                tally.fail(f"FLOOR: convert lossy chain {typ} filter {kind!r} met no non-degenerate "
                                           f"case (0 < kept < all) at rows={rows}")
                        for status in ("differs", "crash"):
                            got = sum(tally.convert_lossy_chains[(typ, kind, status)]
                                      for kind in _convert_null_chain_kinds_for_type(typ))
                            if got:
                                tally.fail(f"FLOOR: convert lossy chain {typ} has {got} {status!r} at rows={rows}")
            if with_sort:
                print("sort_rows per kind of column:")
                for kind in sorted(tally.sort_kinds):
                    c = tally.sort_kinds[kind]
                    print(f"  {kind:24s} " + " ".join(f"{c[st]:17d}" for st in STATUSES))
                print("sort_rows 'same' per direction and column family: " + ", ".join(
                    f"{direction}/{family}={tally.sort_same[(direction, family)]}"
                    for direction in SORT_DIRECTIONS for family in ("numeric", "text")))
                print(f"sort_rows named refusals by kind {dict(tally.sort_refusals)}; chains {dict(tally.sort_chains)}")
                if min_floor > 0:
                    for direction in SORT_DIRECTIONS:
                        for family in ("numeric", "text"):
                            if tally.sort_same[(direction, family)] < min_floor:
                                tally.fail(
                                    f"FLOOR: sort {direction} on {family} columns has "
                                    f"{tally.sort_same[(direction, family)]} 'same' < floor {min_floor} at rows={rows}"
                                )
                    for kind in SORT_REFUSAL_KINDS:
                        if tally.sort_refusals[kind] < 1:
                            tally.fail(f"FLOOR: sort refusal kind {kind} met 0 times at rows={rows}")
                    for chain in ("after a row step", "sort after a sort", "row step after a sort"):
                        if tally.sort_chains[chain] < 1:
                            tally.fail(f"FLOOR: no sort chain of the kind {chain!r} ran at rows={rows}")
            if seed_ops is None or seed_ops:
                print("chains (second op on a derived table): " + ", ".join(f"{s}={tally.chains[s]}" for s in STATUSES))
                if tally.chains["same"] < min_floor:
                    tally.fail(f"FLOOR: chains have {tally.chains['same']} 'same' < floor {min_floor} at rows={rows}")
            if seed_ops is None or seed_ops:
                print(f"remove_blank_rows chains whose input held an all-blank row: {tally.blank_removed}")
            if tally.blank_removed < min_floor and (ops is None or "remove_blank_rows" in ops):
                tally.fail(f"FLOOR: only {tally.blank_removed} remove_blank_rows chains met an all-blank row < floor {min_floor}")
            print(f"store import refused the generated headers {tally.import_refused} times; "
                  f"plan-only checks on those: {dict(tally.plan_only)}")
            failed = failed or tally.failed
        wt = Tally()
        print("\nwide tables (real engine, real create_table_as_select):")
        _wide_tables(DuckStore(str(tmp_root / "wide.db")), wt, ops)
        failed = failed or wt.failed
        if engine_limit_snapshot() != limits_before:
            print(f"FAILED the engine limits leaked: before={limits_before} after={engine_limit_snapshot()}")
            failed = True
        print(f"\ntotal {time.time() - started:.1f} s; result: {'FAILED' if failed else 'ok'}")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    return 1 if failed else 0


def big_counts_for(rows: int) -> list[int]:
    """The counts the big-count mode runs for a table of ``rows`` rows (duplicates removed, order kept)."""
    wanted = [
        0, 1, rows - 1, rows, rows + 1, 100_000, 100_001, 120_000,
        pq_plan.STORE_MAX_ROWS - 1, pq_plan.STORE_MAX_ROWS, pq_plan.STORE_MAX_ROWS + 1, 10**7,
        -1, -100_001,
    ]
    return list(dict.fromkeys(wanted))


def _check_default_text(store: DuckStore, source: str, headers: list[str], rows: int, tally: Tally) -> None:
    """The plan without `max_count` (the E0 default) still carries the engine's own 100,000 text, and the real,
    un-raised engine says exactly that for a count above 100,000."""
    for op in ROW_OPS:
        for count in (100_001, rows + 1, pq_plan.STORE_MAX_ROWS + 1):
            step = {"op": op, "count": count}
            try:
                apply_transformations(ImportCandidate("csv", list(headers), [], {}, []), [copy.deepcopy(step)])
                tally.fail(f"default {op} count={count}: the real engine accepted the count")
                continue
            except Exception as exc:
                engine_text = str(exc)
            res = pq_plan.plan_step(source, headers, copy.deepcopy(step))
            if not isinstance(res, pq_plan.PlanRefusal) or res.expected_error != engine_text:
                tally.fail(f"default {op} count={count}: plan={res!r} engine={engine_text!r}")
            else:
                tally.by_op[op]["engine-error-same"] += 1


def _run_big_seed(store: DuckStore, tmp: Path, rows: int, seed: int, tally: Tally) -> None:
    rnd = random.Random(seed * 1_000_003 + rows)
    headers = gen_clean_headers(rnd)
    src = f"big_{rows}_{seed}"
    with raised_engine_limits():  # the reference table is read by the engine's own parser
        made = _make_table(store, tmp, src, headers, rows, rnd, tally, keep_every_row=True)
    if made is None:
        tally.fail(f"the store import refused the clean headers {headers!r} at rows={rows} seed={seed}")
        return
    headers, cand_rows = made
    if len(cand_rows) != rows:
        tally.fail(f"imported {len(cand_rows)} rows, wanted {rows}")
        return
    _check_default_text(store, src, headers, rows, tally)
    for op in ROW_OPS:
        for count in big_counts_for(rows):
            step = {"op": op, "count": count}
            target = f"bigt_{rnd.randrange(10**9)}"
            chain = 0 <= count <= pq_plan.STORE_MAX_ROWS and rnd.random() < 0.5
            try:
                status, detail, derived = check_step(headers, cand_rows, store, src, step, target, keep=chain, big=True)
            except Exception as exc:
                status, detail, derived = "crash", f"unexpected {exc!r}", None
            tally.by_op[op][status] += 1
            above = count > pq_plan.STORE_MAX_ROWS
            valid = 0 <= count <= pq_plan.STORE_MAX_ROWS
            if status in ("differs", "crash"):
                tally.fail(f"big {op} rows={rows} seed={seed} count={count}: {detail}")
            elif valid and status != "same":
                tally.fail(f"big {op} rows={rows} seed={seed} count={count}: expected same, got {status} ({detail})")
            elif above and status != "refused-by-name":
                tally.fail(f"big {op} rows={rows} seed={seed} count={count}: expected refused-by-name, got {status}")
            elif count < 0 and status != "engine-error-same":
                tally.fail(f"big {op} rows={rows} seed={seed} count={count}: expected engine-error-same, got {status}")
            if derived is not None:
                try:
                    _run_big_chain(store, rnd, target, derived, tally, rows, seed)
                finally:
                    try:
                        store.drop_table(target)
                    except Exception:
                        pass
    store.drop_table(src)


def _run_big_chain(store: DuckStore, rnd: random.Random, d1: str, derived: Any, tally: Tally, rows: int, seed: int) -> None:
    """A second row step on a derived table of up to 150,000 rows (counts around its new size)."""
    h1, r1 = derived
    n = len(r1)
    op2 = rnd.choice(ROW_OPS)
    count2 = rnd.choice([0, 1, n, max(0, n - 1), n + 1, n // 2, 100_001, 120_000])
    d2 = f"bigchain_{rnd.randrange(10**9)}"
    step2 = {"op": op2, "count": count2}
    try:
        status, detail, _ = check_step(h1, r1, store, d1, step2, d2, big=True)
    except Exception as exc:
        status, detail = "crash", f"unexpected {exc!r}"
    tally.chains[status] += 1
    if status != "same":
        tally.fail(f"big chain {op2} rows={rows} seed={seed} count={count2}: expected same, got {status} ({detail})")


def run_big_counts(rows: int, seeds: list[int], min_floor: int = 3) -> int:
    """Big-count mode for one table size: every seed, keep and remove top rows, the counts of `big_counts_for`."""
    if not 100_001 <= rows <= pq_plan.STORE_MAX_ROWS:
        print(f"big-count mode needs --rows from 100,001 to {pq_plan.STORE_MAX_ROWS:,} (got {rows})")
        return 2
    started = time.time()
    tmp_root = Path(tempfile.mkdtemp())
    tally = Tally()
    before = engine_limit_snapshot()
    try:
        for seed in seeds:
            store = DuckStore(str(tmp_root / f"b_{rows}_{seed}.db"))
            _run_big_seed(store, tmp_root, rows, seed, tally)
        if engine_limit_snapshot() != before:
            tally.fail(f"the engine limits leaked: before={before} after={engine_limit_snapshot()}")
        print(f"\nbig-count run rows={rows} seeds={seeds} ({time.time() - started:.1f} s)")
        print(f"{'op':20s} " + " ".join(f"{s:>17s}" for s in BIG_STATUSES))
        for op in ROW_OPS:
            c = tally.by_op[op]
            print(f"{op:20s} " + " ".join(f"{c[s]:17d}" for s in BIG_STATUSES))
            if c["same"] < min_floor:
                tally.fail(f"FLOOR: op {op} has {c['same']} 'same' < floor {min_floor} at rows={rows}")
            if c["refused-by-name"] < 1:
                tally.fail(f"op {op} never met the store limit text at rows={rows}")
        print("chains (second row step on a derived table): " + ", ".join(f"{s}={tally.chains[s]}" for s in BIG_STATUSES))
        print(f"result: {'FAILED' if tally.failed else 'ok'}")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    return 1 if tally.failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Power Query store plan proof tool")
    parser.add_argument("--rows", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--seeds", default=None, help="seed range such as 1-10 (overrides --seed)")
    parser.add_argument("--iters", type=int, default=300, help="iterations per op per table size (default 300)")
    parser.add_argument("--floor", type=int, default=3, help="minimum 'same' per op per run size (default 3)")
    parser.add_argument("--ops", choices=["all", "value", "sort", "date", "convert"], default="all",
                        help="all ops (default), only the six value ops of slice E2a-1, only sort_rows, "
                             "only the six date filter operators, or only convert_type")
    parser.add_argument("--date-run-cap", type=int, default=None, metavar="N",
                        help="capped sweep mode (needs --ops date): the date facts reader and the plan use a run cap "
                             "of N distinct unusual cells instead of 1,000,000, and the generator adds columns with "
                             "more unusual cells than that; three floors for the cap cases (default: not capped)")
    parser.add_argument("--big-counts", action="store_true",
                        help="big-count mode: a table of --rows rows (100,001 to the store limit), engine limits "
                             "raised, keep and remove top rows with counts around and above 100,000")
    parser.add_argument("--full-sweep", action="store_true",
                        help="rows 30 seeds 1-10, 400 seeds 1-10, 2000 seeds 1-5, 20000 seeds 1-2")
    args = parser.parse_args()
    if args.date_run_cap is not None and (args.ops != "date" or args.date_run_cap < 0 or args.big_counts or args.full_sweep):
        parser.error("--date-run-cap needs --ops date, a cap of 0 or more, and neither --big-counts nor --full-sweep")
    if args.big_counts:
        lo, _, hi = (args.seeds or str(args.seed if args.seed is not None else 1)).partition("-")
        sys.exit(run_big_counts(args.rows if args.rows is not None else 100_001,
                                list(range(int(lo), int(hi or lo) + 1)), min_floor=args.floor))
    if args.full_sweep:
        rows_list = [30, 400, 2000, 20000]
        seeds_by_rows = {30: list(range(1, 11)), 400: list(range(1, 11)), 2000: list(range(1, 6)), 20000: [1, 2]}
    else:
        rows = args.rows if args.rows is not None else 30
        rows_list = [rows]
        if args.seeds:
            lo, _, hi = args.seeds.partition("-")
            seeds = list(range(int(lo), int(hi or lo) + 1))
        else:
            seeds = [args.seed if args.seed is not None else 1]
        seeds_by_rows = {rows: seeds}
    sys.exit(run_sweeps(rows_list, seeds_by_rows, iters=args.iters, min_floor=args.floor,
                        ops={"value": VALUE_OPS, "sort": ["sort_rows"], "date": ["date_filters"], "convert": ["convert_type"]}.get(args.ops),
                        date_run_cap=args.date_run_cap))


if __name__ == "__main__":
    main()
