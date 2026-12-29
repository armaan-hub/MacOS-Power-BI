"""Column facts for the numeric filters of the store plan (pure: SQL text builders and a reader, no store access).

A numeric filter (greater than and so on) decides from the cells of the WHOLE column what the engine would do:
it raises "Value 'x' in row N of column 'c' is not a valid number." at the first non-empty cell that is no number,
it compares numbers exactly (Python ``Decimal``), and it drops empty cells. The store compares with DECIMAL(38,18),
which is exact only for cells written in a plain form, so the plan needs three facts about the column:

1. how many non-empty cells it holds and how many of them are written in the SAFE form (plain digits, a sign, a
   point, plain spaces around: at most 18 digits on each side of the point);
2. the first non-empty cell, in row order, that the engine's own ``_parse_number`` rejects (with its ``__rn``);
3. whether any other cell (not safe, but the engine accepts it, for example "1e5" or "1_000") exists.

The facts are read from the table the new table is built from (an immutable derived table), so they cannot go stale
between the facts queries and the CREATE TABLE AS SELECT; the plan carries the facts it used.

Empty means NULL or the empty text only. A cell of spaces is NOT empty: the engine raises on it.
"""

from __future__ import annotations

import re
from datetime import timedelta
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Callable, Iterable, Sequence

from analytics_studio.store.pq_plan import (  # noqa: F401
    CONVERT_ERROR_PREFIX,
    CONVERT_PLANNED_TYPES,
    SAFE_DATE_PATTERN,
    _convert_value_sql,
    convert_null_sql,
    convert_safe_sql,
    date_cell_ok_sql,
    number_cell_sql,
    quote_identifier,
)

# The safe grammar. Used with regexp_full_match (the whole cell must match; Python's "$" also matches before a
# trailing newline, so no "$"-style test is used for the decision).
SAFE_NUMBER_PATTERN = r"^[ ]*[+-]?([0-9]{1,18}(\.[0-9]{0,18})?|\.[0-9]{1,18})[ ]*$"
# OI-763: the exponent text Change Type to Decimal number writes ("1E+3") that CAST to DECIMAL(38,18) reads exactly:
# one leading digit, at most 8 fraction digits, an exponent from -10 to +18
_SAFE_EXPONENT_CELL = re.compile(r"-?[0-9](\.[0-9]{0,8})?E(\+(1[0-8]|[0-9])|-(10|[0-9]))")

# The longest run of cells that are not safe but parse (seen before the first cell that does not parse) that the
# reader examines. More than this refuses by name: a column with that many unusual number forms is not compared.
RUN_CAP = 100_000

# OI-703: a plain decimal or exponent cell; other odd forms keep the refusal of a Whole number convert
_DECIMAL_OR_EXPONENT_CELL = re.compile(r" *[+-]?(([0-9]+\.[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+) *")
# OI-764: "1,234.50" to Whole number and "2026-01-05 08:30:00.5" to Date/time take the engine's answer too.
# Not hour 24: Power BI fails "2026-01-05 24:00:00.000" (pq_convert_answers.json), the engine gives the next day.
_GROUPED_DECIMAL_CELL = re.compile(r" *[+-]?[0-9]{1,3}(,[0-9]{3})+\.[0-9]* *")
_FRACTION_MOMENT_CELL = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T]([01][0-9]|2[0-3]):[0-9]{2}:[0-9]{2}\.[0-9]{1,6}")
_NUMBER_CELL = re.compile(r"\s*[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?\s*")
_EXPONENT_CELL = re.compile(r"\s*[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)[eE][+-]?[0-9]+\s*")


@dataclass(frozen=True)
class NumericFacts:
    """What the reader found for one column of one table.

    ``first_bad_rn`` and ``first_bad_cell`` name the first non-empty cell (lowest ``__rn``) that the engine does not
    accept as a number, or are None. ``exotic`` counts the cells before it that are not safe but parse.
    ``run_capped`` is True when the run of such cells went over the cap (the scan stopped there: nothing is known
    about cells after it).
    """

    table: str
    column: str
    non_empty: int
    safe: int
    first_bad_rn: int | None
    first_bad_cell: str | None
    exotic: int
    run_capped: bool
    exponent: int = 0  # OI-763: how many of the exotic cells are exact exponent text


@dataclass(frozen=True)
class NumericFactsQuery:
    """The SQL of the facts for one column and the reader that turns the answers into ``NumericFacts``.

    ``counts_sql`` returns one row: (non-empty cells, safe cells). ``odd_sql`` returns (``__rn``, cell) of every
    non-empty cell that is not safe, in ``__rn`` order; run it only when the two counts differ.
    """

    table: str
    column: str
    counts_sql: str
    odd_sql: str

    def read(
        self,
        counts_rows: Sequence[Sequence[Any]],
        odd_rows: Callable[[], Iterable[Sequence[Any]]],
        *,
        run_cap: int = RUN_CAP,
    ) -> NumericFacts:
        """Build the facts from the answer of ``counts_sql`` and a function that returns the rows of ``odd_sql``.

        ``odd_rows`` is called only when there are cells that are not safe, and is read lazily in row order; the
        scan stops at the first cell that ``_parse_number`` rejects (a generator is closed if it has ``close``).
        """
        from analytics_studio import transformations as engine

        if len(counts_rows) != 1 or len(counts_rows[0]) != 2:
            raise ValueError("The counts query must return exactly one row of two numbers.")
        non_empty, safe = int(counts_rows[0][0]), int(counts_rows[0][1])
        first_bad_rn: int | None = None
        first_bad_cell: str | None = None
        exotic = exponent = 0
        run_capped = False
        if non_empty > safe:
            rows = iter(odd_rows())
            known: dict[str, bool] = {}
            try:
                for rn, cell in rows:
                    verdict = known.get(cell)
                    if verdict is None:
                        try:
                            engine._parse_number(cell)
                            verdict = True
                        except Exception:  # the engine's own verdict decides, whatever the exception class
                            verdict = False
                        known[cell] = verdict
                    if not verdict:
                        first_bad_rn, first_bad_cell = int(rn), str(cell)
                        break
                    exotic += 1
                    exponent += bool(_SAFE_EXPONENT_CELL.fullmatch(cell))
                    if exotic > run_cap:
                        run_capped = True
                        break
            finally:
                close = getattr(rows, "close", None)
                if callable(close):
                    close()
        return NumericFacts(
            table=self.table,
            column=self.column,
            non_empty=non_empty,
            safe=safe,
            first_bad_rn=first_bad_rn,
            first_bad_cell=first_bad_cell,
            exotic=exotic,
            run_capped=run_capped,
            exponent=exponent,
        )


def numeric_facts_query(table_name: str, column: str) -> NumericFactsQuery:
    """The facts queries for ``column`` of ``table_name`` (a store table with the hidden dense ``__rn`` column)."""
    q_table = quote_identifier(table_name)
    q_col = quote_identifier(column)
    pattern = "'" + SAFE_NUMBER_PATTERN.replace("'", "''") + "'"
    non_empty = f"{q_col} IS NOT NULL AND {q_col} <> ''"
    safe = f"regexp_full_match({q_col}, {pattern})"
    counts_sql = (
        f"SELECT count(*) FILTER (WHERE {non_empty}), "
        f"count(*) FILTER (WHERE {non_empty} AND {safe}) FROM {q_table}"
    )
    odd_sql = (
        f'SELECT "__rn", {q_col} FROM {q_table} WHERE {non_empty} AND NOT {safe} ORDER BY "__rn"'
    )
    return NumericFactsQuery(table=table_name, column=column, counts_sql=counts_sql, odd_sql=odd_sql)


def without_commas(query: NumericFactsQuery) -> NumericFactsQuery:
    """UX31: the facts of a number column, whose cells are read with their thousands commas taken out."""
    q_table, q_col = quote_identifier(query.table), quote_identifier(query.column)
    cells = f'(SELECT "__rn", {number_cell_sql(q_col)} AS {q_col} FROM {q_table}) AS "__cells"'
    return replace(query, counts_sql=query.counts_sql.replace(f"FROM {q_table}", f"FROM {cells}"),
                   odd_sql=query.odd_sql.replace(f"FROM {q_table}", f"FROM {cells}"))


# ----------------------------------------------------------------------------------------------------------------
# Date facts (slice E2a-2 S5a): the six date filter operators
# ----------------------------------------------------------------------------------------------------------------
#
# The engine reads a cell with ``_parse_row_date_or_datetime`` (Python's ``date.fromisoformat``, then
# ``datetime.fromisoformat``): a cell that does not parse is never an error and never matches. The store compares
# only cells written in the SAFE form below, after a per-row calendar test with the store's own TIMESTAMP cast; every
# other non-empty cell is read here with the engine's own functions and classed as ignored (does not parse), naive
# or aware (it carries an offset). The two kinds of unusual-but-parseable cell decide the plan's answer:
# aware against naive is an ENGINE error, and an unusual naive form is refused by name.

# The most DISTINCT unusual-form cells (non-empty, not safe) that the date reader looks at; the scan has no natural
# stop (a cell that does not parse is ignored), so a column with more distinct unusual cells than this is refused by
# name, never silently. The same placeholder written a million times ("-", "N/A") counts once.
DATE_RUN_CAP = 1_000_000


@dataclass(frozen=True)
class DateFacts:
    """What the reader found for one column of one table.

    ``safe_ok`` counts the cells that are safe AND pass the calendar test. ``odd_naive`` and ``odd_aware`` count the
    DISTINCT non-empty cells that are not safe but that the engine parses (a datetime without, or with, a time zone);
    the plan only asks whether each is zero. Unusual cells that do not parse are ignored (``odd_ignored``, also
    distinct cells). ``capped`` is True when more than the cap of distinct unusual cells exist (the scan stopped
    there: the two odd counts are lower bounds). ``non_empty`` is the count of non-empty cells when known (it lets
    the plan check that the counts fit).
    """

    table: str
    column: str
    safe_ok: int
    odd_naive: int
    odd_aware: int
    capped: bool
    non_empty: int | None = None
    odd_ignored: int = 0


@dataclass(frozen=True)
class DateFactsQuery:
    """The SQL of the date facts for one column and the reader that turns the answers into ``DateFacts``.

    ``counts_sql`` returns one row of three numbers: non-empty cells, cells that match the safe form, and cells that
    are safe_ok. ``odd_sql`` returns one row per DISTINCT non-empty cell that is not safe, each row holding that one
    cell value (no row position, no order promise: the engine's answer depends only on which kinds of cell exist);
    run it only when the first two counts differ, with ``LIMIT cap + 1``.
    """

    table: str
    column: str
    counts_sql: str
    odd_sql: str

    def read(
        self,
        counts_rows: Sequence[Sequence[Any]],
        odd_rows: Callable[[], Iterable[Sequence[Any]]],
        *,
        run_cap: int = DATE_RUN_CAP,
        cancel: Any = None,
    ) -> DateFacts:
        """Build the facts from the answer of ``counts_sql`` and a function that returns the rows of ``odd_sql``.

        Every distinct odd cell is read (up to ``run_cap`` of them; one more sets ``capped``): a cell that comes
        again does not count again, whatever the order. Each row holds exactly one cell value. ``cancel`` is a
        callable that returns True, or an object with ``is_set()``; it is checked first (before the counts are used)
        and then before every cell: when set the reader stops with ``ImportCancelledError``. Anything else (a plain
        bool for example) raises ``TypeError``. Each distinct cell is parsed once.
        """
        from analytics_studio import transformations as engine
        from analytics_studio.file_import import ImportCancelledError

        check = getattr(cancel, "is_set", None)
        if cancel is not None and not callable(check) and not callable(cancel):
            raise TypeError(
                f"cancel must be a callable that returns True when the work is cancelled or an object with an "
                f"is_set() method, not {type(cancel).__name__}."
            )

        def cancelled() -> bool:
            if cancel is None:
                return False
            return bool(check()) if callable(check) else bool(cancel())

        if cancelled():
            raise ImportCancelledError("Operation canceled.")
        if len(counts_rows) != 1 or len(counts_rows[0]) != 3:
            raise ValueError("The counts query must return exactly one row of three numbers.")
        non_empty, safe, safe_ok = (int(v) for v in counts_rows[0])
        odd_naive = odd_aware = odd_ignored = 0
        capped = False
        if non_empty > safe:
            rows = iter(odd_rows())
            seen: set[str] = set()
            try:
                for row in rows:
                    if cancelled():
                        raise ImportCancelledError("Operation canceled.")
                    if isinstance(row, str):
                        cell = row
                    elif len(row) == 1:
                        cell = row[0]
                    else:
                        raise ValueError("Each row of the odd cells query must hold exactly one cell value.")
                    if cell in seen:
                        continue
                    if len(seen) >= run_cap:
                        capped = True
                        break
                    seen.add(cell)
                    parsed = engine._parse_row_date_or_datetime(cell)
                    if parsed is None:
                        odd_ignored += 1
                    elif engine._to_comparable_datetime(parsed).tzinfo is not None:
                        odd_aware += 1
                    else:
                        odd_naive += 1
            finally:
                close = getattr(rows, "close", None)
                if callable(close):
                    close()
        return DateFacts(
            table=self.table,
            column=self.column,
            safe_ok=safe_ok,
            odd_naive=odd_naive,
            odd_aware=odd_aware,
            capped=capped,
            non_empty=non_empty,
            odd_ignored=odd_ignored,
        )


def date_facts_query(table_name: str, column: str) -> DateFactsQuery:
    """The date facts queries for ``column`` of ``table_name`` (a store table with the hidden dense ``__rn`` column)."""
    q_table = quote_identifier(table_name)
    q_col = quote_identifier(column)
    pattern = "'" + SAFE_DATE_PATTERN.replace("'", "''") + "'"
    non_empty = f"{q_col} IS NOT NULL AND {q_col} <> ''"
    safe = f"regexp_full_match({q_col}, {pattern})"
    counts_sql = (
        f"SELECT count(*) FILTER (WHERE {non_empty}), "
        f"count(*) FILTER (WHERE {non_empty} AND {safe}), "
        f"count(*) FILTER (WHERE {date_cell_ok_sql(q_col)}) FROM {q_table}"
    )
    # DISTINCT cells, compared as plain bytes whatever the connection's collation (two cells that differ only in case,
    # such as "...T10:00" and "...t10:00", are different cells for the engine). No order is promised.
    odd_sql = f'SELECT DISTINCT {q_col} COLLATE "BINARY" FROM {q_table} WHERE {non_empty} AND NOT {safe}'
    return DateFactsQuery(table=table_name, column=column, counts_sql=counts_sql, odd_sql=odd_sql)


# ----------------------------------------------------------------------------------------------------------------
# Convert facts (slice E2b-2a): convert_type to date, datetime, whole_number, decimal_number or boolean
# ----------------------------------------------------------------------------------------------------------------
#
# The engine converts a cell with ``_convert_value``; a cell that cannot be converted (an empty cell included) does
# not stop the step: it becomes an error cell ("Error: Cannot convert value 'x' in row 3 of column 'c' to date.").
# The store converts only cells written in the SAFE form of the target type and writes the error cell itself for the
# others. Every non-empty cell that is not safe is read here, once per distinct value, with the engine's own
# ``_convert_value``: it converts (class "parses": an unusual form the store does not convert exactly yet) or it
# fails (class "fails": an error cell; option B, plan 13.11: the store writes NULL for it, not the error text).

# The most DISTINCT odd cells (non-empty, not safe) the convert reader looks at; beyond it the reader stops and sets
# ``capped`` (the plan refuses by name, never silently).
CONVERT_RUN_CAP = 1_000_000
# How many unusual cells the facts keep as samples (sorted, for a message).
CONVERT_SAMPLES = 5


@dataclass(frozen=True)
class ConvertFacts:
    """What the reader found for one column of one table for one target type.

    ``non_empty``, ``empty`` (NULL or the empty text), ``safe_ok`` (non-empty cells in the safe form of the target)
    and ``already_error`` (cells that start with the engine's error text) are counts of CELLS. ``unusual`` and
    ``fails`` count DISTINCT odd cells: ``unusual`` those the engine converts, ``fails`` those it does not;
    ``inexact`` is always 0 since option B (kept so the shape and its tests stay). ``capped`` is True when more than
    the cap of distinct odd cells exist (the scan stopped there: the counts are lower bounds).
    """

    table: str
    column: str
    target: str
    non_empty: int
    empty: int
    safe_ok: int
    already_error: int
    unusual: int
    fails: int
    inexact: int
    capped: bool
    unusual_samples: tuple[str, ...] = ()
    # (odd cell, the engine's answer): Duration microseconds (OI-221), or the cell text of a date or whole number
    answers: tuple[tuple[str, int | str], ...] = ()
    split: bool = False  # fix37 refused the column and one number would be stored as two texts
    split_plain: bool = False  # OI-785


# The most odd Duration cells the facts keep an answer for (OI-221: as many as the scan reads; the plan joins them as ONE
# text above CONVERT_JOIN_ABOVE, it does not write a line for each).
CONVERT_ANSWER_CAP = CONVERT_RUN_CAP
# A row of a decimal number odd_sql that starts so is not an odd cell: it is the stored text of a safe cell whose number
# an odd cell of the column also holds ...
_TWIN_ROW = "\x01twin\x01"
# ... or it says that two safe cells of one number have two stored texts.
_SAFE_SPLIT_ROW = "\x01split\x01"


@dataclass(frozen=True)
class ConvertFactsQuery:
    """The SQL of the convert facts for one column and target, and the reader that builds ``ConvertFacts``.

    ``counts_sql`` returns one row of four numbers: non-empty cells, empty cells, safe_ok cells, cells that start
    with the error text. ``odd_sql`` returns one row per DISTINCT non-empty cell that is not safe_ok, each row
    holding that one cell value (no position, no order promise); run it only when non-empty exceeds safe_ok, with
    ``LIMIT cap + 1``.
    """

    table: str
    column: str
    target: str
    counts_sql: str
    odd_sql: str

    def read(
        self,
        counts_rows: Sequence[Sequence[Any]],
        odd_rows: Callable[[], Iterable[Sequence[Any]]],
        *,
        run_cap: int = CONVERT_RUN_CAP,
        cancel: Any = None,
    ) -> ConvertFacts:
        """Build the facts from the answer of ``counts_sql`` and a function that returns the rows of ``odd_sql``.

        ``cancel`` is a callable that returns True, or an object with ``is_set()``; it is checked first (before the
        counts are used) and then before every cell: when set the reader stops with ``ImportCancelledError``.
        Anything else raises ``TypeError``. Each distinct cell is classified once.
        """
        from analytics_studio import transformations as engine
        from analytics_studio.file_import import ImportCancelledError
        from analytics_studio.power_query_values import cell_to_text

        check = getattr(cancel, "is_set", None)
        if cancel is not None and not callable(check) and not callable(cancel):
            raise TypeError(
                f"cancel must be a callable that returns True when the work is cancelled or an object with an "
                f"is_set() method, not {type(cancel).__name__}."
            )

        def cancelled() -> bool:
            if cancel is None:
                return False
            return bool(check()) if callable(check) else bool(cancel())

        if cancelled():
            raise ImportCancelledError("Operation canceled.")
        if len(counts_rows) != 1 or len(counts_rows[0]) != 4:
            raise ValueError("The counts query must return exactly one row of four numbers.")
        non_empty, empty, safe_ok, already_error = (int(v) for v in counts_rows[0])
        unusual = fails = 0
        samples: list[str] = []
        answers: list[tuple[str, int]] = []
        capped = False
        # decimal number: the odd cells' values; fix37 refused the column when one of them had no plain digits
        twins: list[str] = []
        odd_values: list[Decimal] = []
        newly_allowed = safe_split = False
        seen: set[str] = set()
        if non_empty > safe_ok:
            rows = iter(odd_rows())
            try:
                for row in rows:
                    if cancelled():
                        raise ImportCancelledError("Operation canceled.")
                    if isinstance(row, str):
                        cell = row
                    elif len(row) == 1:
                        cell = row[0]
                    else:
                        raise ValueError("Each row of the odd cells query must hold exactly one cell value.")
                    if cell.startswith(_TWIN_ROW):
                        twins.append(cell.removeprefix(_TWIN_ROW))
                        continue
                    if cell == _SAFE_SPLIT_ROW:
                        safe_split = True
                        continue
                    if cell in seen:
                        continue
                    if len(seen) >= run_cap:
                        capped = True
                        break
                    seen.add(cell)
                    if self.target.startswith("text_"):
                        # OI-743: the answer is the small table's own text of the cell; a cell that is no value stays
                        value = engine._read_cell(cell, self.target.removeprefix("text_"), 1, self.column)
                        if value is None or isinstance(value, str):
                            fails += 1
                        else:
                            unusual += 1
                            answers.append((cell, engine._new_step_text(value)))
                        continue
                    try:
                        value = engine._convert_value(cell, self.target, 1, self.column)
                    except engine.UnsupportedTextConversion:
                        # no measured answer (a negative duration): the in-memory step is refused too, never a null
                        unusual += 1
                        if len(samples) < CONVERT_SAMPLES:
                            samples.append(cell)
                    except engine.TransformationError:
                        fails += 1
                    except Exception:
                        # The engine would raise this out of the whole step (not make an error cell): count the cell
                        # as an unusual form so that the plan refuses by name.
                        unusual += 1
                        if len(samples) < CONVERT_SAMPLES:
                            samples.append(cell)
                    else:
                        unusual += 1
                        if len(samples) < CONVERT_SAMPLES:
                            samples.append(cell)
                        if self.target == "duration" and isinstance(value, timedelta) and len(answers) < CONVERT_ANSWER_CAP:
                            answers.append((cell, value // timedelta(microseconds=1)))
                        elif (
                            # OI-629: an exponent cell as its exact digits (no double); a huge or tiny one has none
                            self.target == "decimal_number" and len(answers) < CONVERT_ANSWER_CAP
                            and _NUMBER_CELL.fullmatch(cell)
                        ):
                            # OI-714: every number cell has an answer (the small table's text is made by the plan);
                            # the exact plain digits only for an exponent cell that is not huge or tiny (OI-629)
                            looks = _EXPONENT_CELL.fullmatch(cell)
                            exact = looks and -30 < value.adjusted() < 30
                            answers.append((cell, format(value, "f") if exact else ""))
                            odd_values.append(value)
                            newly_allowed = newly_allowed or not exact or "E" in str(value)
                        elif (self.target == "whole_number" and len(answers) < CONVERT_ANSWER_CAP
                              and (_DECIMAL_OR_EXPONENT_CELL.fullmatch(cell) or _GROUPED_DECIMAL_CELL.fullmatch(cell))):
                            answers.append((cell, cell_to_text(value)))  # OI-703: "2.5", "1e3" beside text
                        elif (
                            self.target in ("date", "datetime")
                            and len(answers) < CONVERT_ANSWER_CAP
                            # OI-447: month-name text to Date takes the engine's answer too
                            and (
                                (self.target == "date" and cell.strip()[:1].isalpha())
                                or not engine.date_text_read_before_oi322(cell, self.target)
                                or (self.target == "datetime" and _FRACTION_MOMENT_CELL.fullmatch(cell))
                            )
                        ):
                            answers.append((cell, cell_to_text(value)))  # OI-322
            finally:
                close = getattr(rows, "close", None)
                if callable(close):
                    close()
        split = split_plain = False
        if newly_allowed:
            # a large visual groups by stored text: two texts of one number would show it as two items
            # OI-760: a large visual leaves trailing decimal zeros out of a number's group
            # (dax_sql._number_text_sql), so "2.5" beside "2.50" is one item; "1E+3" beside "1000" is two
            texts = {re.sub(r"(\.[0-9]*[1-9])0+$|\.0*$", r"\1", text)
                     for text in (*map(str, odd_values), *twins)}  # str: the stored text
            numbers = set(odd_values)
            numbers.update(map(Decimal, twins))
            split = safe_split or len(numbers) < len(texts)
            # OI-785: the same test on the texts a step marked pbi_decimal writes ("1e3" is "1000")
            texts = {re.sub(r"(\.[0-9]*[1-9])0+$|\.0*$", r"\1", text)
                     for text in (*(str(engine._plain_decimal(value)) for value in odd_values), *twins)}
            split_plain = safe_split or len(numbers) < len(texts)
        # the query's LIMIT counts the twin and split rows too
        capped = capped or len(seen) + len(twins) + safe_split > run_cap
        return ConvertFacts(
            table=self.table,
            column=self.column,
            target=self.target,
            non_empty=non_empty,
            empty=empty,
            safe_ok=safe_ok,
            already_error=already_error,
            unusual=unusual,
            fails=fails,
            inexact=0,  # option B (plan 13.11): no failing cell is refused for its error text any more; kept for the shape
            capped=capped,
            unusual_samples=tuple(sorted(samples)),
            answers=tuple(sorted(answers)),
            split=split,
            split_plain=split_plain,
        )


def convert_facts_query(table_name: str, column: str, target: str) -> ConvertFactsQuery:
    """The convert facts queries for ``column`` of ``table_name`` (a store table with the hidden dense ``__rn``
    column) and ``target``, one of ``CONVERT_PLANNED_TYPES``."""
    if target.removeprefix("text_") not in CONVERT_PLANNED_TYPES:
        raise ValueError(f"The convert facts are for {', '.join(CONVERT_PLANNED_TYPES)}, not {target!r}.")
    q_table = quote_identifier(table_name)
    q_col = quote_identifier(column)
    # Slice F2-2: a null cell (blank, space-only, or null text; see convert_null_sql) is empty, not an error cell, and
    # the plan writes a real SQL NULL for it.
    null_cell = convert_null_sql(target, q_col)
    non_empty = f"{q_col} IS NOT NULL AND NOT {null_cell}"
    safe = convert_safe_sql(target, q_col)
    prefix = "'" + CONVERT_ERROR_PREFIX.replace("'", "''") + "'"
    counts_sql = (
        f"SELECT count(*) FILTER (WHERE {non_empty}), "
        f"count(*) FILTER (WHERE {q_col} IS NULL OR {null_cell}), "
        f"count(*) FILTER (WHERE {non_empty} AND {safe}), "
        f"count(*) FILTER (WHERE starts_with({q_col}, {prefix})) FROM {q_table}"
    )
    # DISTINCT cells, compared as plain bytes whatever the connection's collation. No order is promised.
    odd_sql = f'SELECT DISTINCT {q_col} COLLATE "BINARY" FROM {q_table} WHERE {non_empty} AND NOT {safe}'
    if target == "decimal_number":
        # the twin rows: safe cells with the number of an odd cell (the reader compares them exactly)
        number = f"TRY_CAST(replace(trim({q_col}), ',', '') AS DOUBLE)"
        odd_number = f"TRY_CAST(regexp_replace({q_col}, '[^0-9eE.+-]', '', 'g') AS DOUBLE)"
        stored = _convert_value_sql(target, q_col)
        safe_cells = f"FROM {q_table} WHERE {non_empty} AND {safe}"
        odd_sql += (
            f" UNION ALL SELECT DISTINCT chr(1) || 'twin' || chr(1) || ({stored}) {safe_cells} "
            f"AND {number} IN (SELECT {odd_number} FROM {q_table} WHERE {non_empty} AND NOT {safe})"
        )
        # one row when safe cells alone hold "-0" and "0" (trailing zeros aside): their label is not the small table's
        key = "CASE WHEN contains(v, '.') THEN rtrim(rtrim(v, '0'), '.') ELSE v END"
        odd_sql += (
            f" UNION ALL SELECT chr(1) || 'split' || chr(1) FROM (SELECT DISTINCT {key} AS k FROM "
            f"(SELECT DISTINCT {stored} AS v {safe_cells})) WHERE k IN ('-0', '0') HAVING count(*) > 1"
        )
    return ConvertFactsQuery(table=table_name, column=column, target=target, counts_sql=counts_sql, odd_sql=odd_sql)

