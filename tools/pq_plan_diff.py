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
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

from analytics_studio import file_import, query_engine, transformations
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.store import DuckStore, import_csv_to_store
from analytics_studio.store import pq_plan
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

STATUSES = ["same", "refused", "engine-error-same", "differs", "crash"]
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


def _rows_text(headers: list[str], rows: list[dict[str, Any]]) -> list[list[str]]:
    return [[("" if row.get(h) is None else str(row.get(h))) for h in headers] for row in rows]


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
) -> tuple[str, str, Any]:
    """Run one step on the engine and on the store. Returns (status, detail, derived) where derived is
    (headers, rows) of the engine result when status is 'same' and keep is True (the derived table then
    stays in the store; the caller drops it), else None."""
    engine_err: str | None = None
    eng_headers: list[str] = []
    eng_rows: list[dict[str, Any]] = []
    try:
        cand = ImportCandidate("csv", list(cand_headers), [dict(r) for r in cand_rows], {}, [])
        if big:  # reference run with the engine's table-size limits raised to the store's
            with raised_engine_limits():
                res = apply_transformations(cand, [copy.deepcopy(step)])
        else:
            res = apply_transformations(cand, [copy.deepcopy(step)])
        eng_headers = list(res.headers)
        eng_rows = [dict(r) for r in res.rows]
    except Exception as exc:  # the engine's own refusal is the reference
        engine_err = str(exc)
    eng_text = _rows_text(eng_headers, eng_rows)

    store_headers = [c for c, _ in store.columns(source_table)]
    try:
        if big:
            plan_res = pq_plan.plan_step(
                source_table, store_headers, copy.deepcopy(step),
                max_count=pq_plan.STORE_MAX_ROWS, row_count=len(cand_rows),
            )
        else:
            plan_res = pq_plan.plan_step(source_table, store_headers, copy.deepcopy(step))
    except Exception as exc:
        return "crash", f"plan_step raised {exc!r} for step {step!r}", None

    if isinstance(plan_res, pq_plan.PlanRefusal):
        if plan_res.expected_error is None and plan_res.reason.endswith(pq_plan.NEEDS_TYPED_COLUMN_TEXT):
            # The one named refusal that may meet an engine error: numeric and date filters need the whole column
            # (the engine decides from the cells, so it may raise on a cell). Only for those operators, and only
            # after the plan has carried every engine error that does not depend on the cells.
            operator = step.get("operator") if isinstance(step, dict) else None
            if isinstance(step, dict) and step.get("op") == "filter_rows" and operator in TYPED_FILTER_OPERATORS:
                return "refused", plan_res.reason, None
            return "differs", f"typed-column refusal for a step that is not a typed filter: {plan_res.reason}", None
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
            if plan_res.expected_error is None:
                return "differs", (
                    f"named refusal {plan_res.reason[:80]!r} but the engine raised {engine_err[:80]!r}"
                ), None
            if plan_res.expected_error != engine_err:
                return "differs", (
                    f"text differs: plan={plan_res.expected_error!r} engine={engine_err!r}"
                ), None
            return "engine-error-same", "engine text matched", None
        if plan_res.expected_error is not None:
            return "differs", (
                f"plan claims engine error {plan_res.expected_error!r} but the engine succeeded"
            ), None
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
        rn = [r[-1] for r in raw]
        if len(stored_rows) != len(eng_text):
            return "differs", f"row count differs: engine={len(eng_text)} stored={len(stored_rows)}", None
        if rn != list(range(len(rn))):
            return "differs", f"__rn not dense: {rn[:10]}", None
        for i, (er, sr) in enumerate(zip(eng_text, stored_rows)):
            if er != sr:
                return "differs", f"row {i} differs: engine={er} stored={sr}", None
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
        self.by_op: dict[str, collections.Counter] = {op: collections.Counter() for op in OPS}
        self.chains: collections.Counter = collections.Counter()
        self.by_operator: dict[str, collections.Counter] = {
            name: collections.Counter() for name in FILTER_OPERATOR_NAMES
        }
        self.import_refused = 0
        self.filter_cycle = 0  # next text filter operator to try (round robin)
        self.typed_cycle = 0  # next numeric or date filter operator to try (round robin)
        self.blank_removed = 0  # blank-row chains whose input really held an all-blank row
        self.plan_only: collections.Counter = collections.Counter()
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
                and not (res.expected_error is None and res.reason.endswith(pq_plan.NEEDS_TYPED_COLUMN_TEXT))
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
        ]
        for step in steps:
            if ops is not None and step["op"] not in ops:
                continue
            status, detail, _ = check_step(headers, rows, store, name, step, f"w_out_{n}")
            tally.by_op[step["op"]][status] += 1
            print(f"  {n}-column table {step['op']}: {status}")
            if status in ("differs", "crash"):
                tally.fail(f"{n}-column {step['op']}: {detail}")
        store.drop_table(name)


def run_sweeps(
    rows_list: list[int],
    seeds_by_rows: dict[int, list[int]],
    iters: int = 300,
    min_floor: int = 3,
    ops: list[str] | None = None,
) -> int:
    started = time.time()
    failed = False
    tmp_root = Path(tempfile.mkdtemp())
    limits_before = engine_limit_snapshot()
    try:
        for rows in rows_list:
            seeds = seeds_by_rows.get(rows, [1])
            tally = Tally()
            t0 = time.time()
            for seed in seeds:
                store = DuckStore(str(tmp_root / f"s_{rows}_{seed}.db"))
                _run_seed(store, tmp_root, rows, seed, iters, tally, ops)
            print(f"\nrun size rows={rows} seeds={seeds} iters={iters} per op per small table size "
                  f"({time.time() - t0:.1f} s)")
            print(f"{'op':20s} " + " ".join(f"{s:>17s}" for s in STATUSES))
            for op in (ops or OPS):
                c = tally.by_op[op]
                print(f"{op:20s} " + " ".join(f"{c[s]:17d}" for s in STATUSES))
                if c["same"] < min_floor:
                    tally.fail(f"FLOOR: op {op} has {c['same']} 'same' < floor {min_floor} at rows={rows}")
            print("filter_rows per operator (text operators must reach the floor; typed ones are refused by name):")
            print(f"  {'operator':24s} " + " ".join(f"{s:>17s}" for s in STATUSES))
            for name in (FILTER_OPERATOR_NAMES if (ops is None or "filter_rows" in ops) else []):
                c = tally.by_operator[name]
                print(f"  {name:24s} " + " ".join(f"{c[s]:17d}" for s in STATUSES))
                if name in pq_plan.TEXT_FILTER_OPERATORS and c["same"] < min_floor:
                    tally.fail(f"FLOOR: filter_rows operator {name} has {c['same']} 'same' < floor {min_floor} at rows={rows}")
                if name in TYPED_FILTER_OPERATORS and c["same"] > 0:
                    tally.fail(f"filter_rows operator {name} is typed but {c['same']} variants came out 'same'")
            print("chains (second op on a derived table): " + ", ".join(f"{s}={tally.chains[s]}" for s in STATUSES))
            if tally.chains["same"] < min_floor:
                tally.fail(f"FLOOR: chains have {tally.chains['same']} 'same' < floor {min_floor} at rows={rows}")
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
    parser.add_argument("--ops", choices=["all", "value"], default="all",
                        help="all ops (default) or only the six value ops of slice E2a-1")
    parser.add_argument("--big-counts", action="store_true",
                        help="big-count mode: a table of --rows rows (100,001 to the store limit), engine limits "
                             "raised, keep and remove top rows with counts around and above 100,000")
    parser.add_argument("--full-sweep", action="store_true",
                        help="rows 30 seeds 1-10, 400 seeds 1-10, 2000 seeds 1-5, 20000 seeds 1-2")
    args = parser.parse_args()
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
                        ops=(VALUE_OPS if args.ops == "value" else None)))


if __name__ == "__main__":
    main()
