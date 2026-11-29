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

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence

from analytics_studio.store.pq_plan import quote_identifier

# The safe grammar. Used with regexp_full_match (the whole cell must match; Python's "$" also matches before a
# trailing newline, so no "$"-style test is used for the decision).
SAFE_NUMBER_PATTERN = r"^[ ]*[+-]?([0-9]{1,18}(\.[0-9]{0,18})?|\.[0-9]{1,18})[ ]*$"

# The longest run of cells that are not safe but parse (seen before the first cell that does not parse) that the
# reader examines. More than this refuses by name: a column with that many unusual number forms is not compared.
RUN_CAP = 100_000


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
        exotic = 0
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
