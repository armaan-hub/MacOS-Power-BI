"""The ``m_script`` step (Task 111, m-script-101): a whole ``let ... in`` M script run on the M engine.

The script's first binding names the source (``source_binding``, "Source" in the editor). That binding's own
expression is not evaluated: the name is bound to the input candidate as a typed M table, each cell read as its
column's type (the same typed cells a custom column reads, see ``transformations._typed_rows_for_formula``). The
remaining bindings run on the M engine and the result must be a table.

Exact or refused: the result is converted back to an ``ImportCandidate`` only when every column has a type the app
can store and every cell is a value of that type. A genuine M cell error becomes a ``PowerQueryCellError`` cell. A
table-level M error, an engine gap ("... is not supported by this engine yet.") or anything the table cannot hold
raises ``TransformationError`` and the step is refused; no value is guessed.

The output column types (``output_types``) are the table type the engine gives the script: they are read by running
the script on the same columns with no rows, because the engine's column types do not depend on the rows.
"""

from __future__ import annotations

import datetime as _dt
from collections.abc import Callable
from decimal import Decimal
from itertools import islice
from typing import Any

from analytics_studio.m_custom_column import (
    MStorageRefused,
    cell_to_m,
    m_to_cell,
    unbound_identifiers,
    unbound_names,
)
from analytics_studio.m_engine import ast as A
from analytics_studio.m_engine import budget as B
from analytics_studio.m_engine import clock as C  # CLK1: one clock sample per evaluation
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import Env, evaluate, root_env
from analytics_studio.m_engine.live_source_names import gap_message, is_gap_message
from analytics_studio.m_engine.lexer import MSyntaxError
from analytics_studio.m_engine.parser import parse
from analytics_studio.power_query_values import PowerQueryCellError

# app model type -> the M column kind (the Table.Schema TypeName a Changed Type step gives it)
_KIND_OF_APP_TYPE = {
    "text": "text~Text.Type~1",
    "whole_number": "number~Int64.Type~1",
    "decimal_number": "number~Number.Type~1",
    "boolean": "logical~Logical.Type~1",
    "date": "date~Date.Type~1",
    "datetime": "datetime~DateTime.Type~1",
    "time": "time~Time.Type~1",
    "any": "any",
}
_APP_TYPE_OF_BASE = {
    "text": "text", "logical": "boolean", "date": "date", "datetime": "datetime", "time": "time", "any": "any",
    # WIRE1: Power BI loads a duration column as a double number of days (MEASURED); an all-null column is blank
    "duration": "decimal_number", "null": "any",
}
_MIXED_DURATION_REFUSAL = "A column that holds durations together with other values cannot be stored."
_UNREAD_DURATION_REFUSAL = "A step that reads a duration column of an earlier step is not supported yet."
# Functions that read every column of a row: a step that calls one may read a duration column without naming it.
_IMPLICIT_ROW_FUNCTIONS = frozenset({"Record.ToList", "Record.FieldValues", "Table.ToRecords", "Table.ToRows",
                                     "Table.ToColumns", "Table.ColumnNames", "Record.ToTable"})


class DurationDays(Decimal):
    """WIRE1: a stored duration (its days). The subclass marks the cell so a later script step can refuse to read it."""

_NUMBER_TYPE_NAMES = {"Number.Type": "decimal_number", "Currency.Type": "decimal_number",
                      "Percentage.Type": "decimal_number", "Int64.Type": "whole_number",
                      "Int8.Type": "whole_number", "Int16.Type": "whole_number", "Int32.Type": "whole_number",
                      "Byte.Type": "whole_number"}  # the integer TypeNames of Parquet.Document columns (APP2)


def _refuse(message: str) -> Exception:
    from analytics_studio.transformations import TransformationError  # local: transformations imports this module

    return TransformationError(message)


def _app_type_of_kind(kind: str) -> str:
    """The app model type of an M column kind; a kind the app cannot store is refused."""
    base, _, rest = kind.partition("~")
    type_name = rest.split("~")[0] if rest else ""
    if base == "number":
        if type_name == "":
            return "decimal_number"
        if type_name in _NUMBER_TYPE_NAMES:
            return _NUMBER_TYPE_NAMES[type_name]
        raise _refuse(f"A {type_name} column cannot be stored by a Power Query script step.")
    if base in _APP_TYPE_OF_BASE:
        return _APP_TYPE_OF_BASE[base]
    raise _refuse(f"A {base} column cannot be stored by a Power Query script step.")


def _kind_of_app_type(app_type: str) -> str:
    kind = _KIND_OF_APP_TYPE.get(app_type)
    if kind is None:
        raise _refuse(f"The column type {app_type!r} is not supported by a Power Query script step.")
    return kind


def parse_script(script: str, source_binding: str) -> A.LetExpr:
    """The parsed let expression of the script. Parse and source-binding checks only; names are not checked here."""
    try:
        node = parse(script)
    except MSyntaxError as exc:
        error = _refuse(f"The M script has a syntax error: {exc.message}")
        error.line, error.column = exc.line, exc.column  # the editor shows the position
        raise error from exc
    if not isinstance(node, A.LetExpr) or not node.bindings:
        raise _refuse("The M script must be a let expression.")
    if node.bindings[0].name != source_binding:
        raise _refuse(f"The first binding of the M script must be {source_binding}.")
    return node


def unbound_refusal(unbound: tuple[str, ...]) -> Exception:
    """The refusal for a name the script reads that nothing in the script binds (the first one named)."""
    return _refuse(f"The M script refers to {unbound[0]}, which is not bound in the script. "
                   "A script step cannot read other queries or parameters; this is not supported by this engine yet.")


def _script_bindings(script: str, source_binding: str) -> tuple[A.LetExpr, A.LetExpr]:
    """The parsed script and the let expression that runs its bindings after the source binding."""
    node = parse_script(script, source_binding)
    rest = A.LetExpr(bindings=tuple(node.bindings[1:]), body=node.body)
    # The engine sees only the source and the script's own names. Any other name would read as an error that a
    # try ... otherwise hides, so the step is refused before it runs (the source binding's own expression is not run).
    unbound = unbound_names(rest, {source_binding})
    if unbound:
        raise _with_position(unbound_refusal(unbound), script, _unbound_offset(rest, {source_binding}, unbound[0]))
    return node, rest


def _unbound_offset(node: Any, scope: set[str], name: str) -> int:
    """The smallest source offset of an occurrence of ``name`` that the script reads unbound (-1 when unknown).

    Only the unbound occurrences count: a bound name with the same spelling (a let name, a lambda parameter, a record
    field) elsewhere in the script is not the one the message is about.
    """
    offsets = [
        identifier.at for identifier in unbound_identifiers(node, scope)
        if identifier.name == name and identifier.at >= 0
    ]
    return min(offsets, default=-1)


def _with_position(error: Exception, script: str, offset: int) -> Exception:
    """Attach the offset, and the 1-based line and column of ``offset`` in ``script``, to the refusal.

    ``offset`` indexes the text the step runs (the stored script), so the editor maps it to its own text.
    """
    if offset >= 0:
        error.offset = offset  # type: ignore[attr-defined]
        before = script[:offset]
        error.line = before.count("\n") + 1  # type: ignore[attr-defined]
        error.column = offset - (before.rfind("\n") + 1) + 1  # type: ignore[attr-defined]
    return error


def _typed_cell(value: Any) -> V.MValue:
    """One typed cell of the input as an M value. A cell that did not convert refuses the step."""
    from analytics_studio.m_custom_column import UnconvertedCell  # local: keeps the import graph acyclic

    if isinstance(value, UnconvertedCell):
        raise _refuse(f"A cell cannot be read by the Power Query script: {value.message}")
    return cell_to_m(value)


def _gap_text() -> str:
    """The refusal text for a gap that was hidden: the most recent gap's own text, or the generic one."""
    return V.last_engine_gap_message() or "The M script uses a function that is not supported by this engine yet."


def pending_refusal(node: Any) -> Any:
    """The old refusal text for a script that names a function user scripts do not run yet (PENDING_FUNCTIONS), or
    None. The text is the one the engine gave before it knew the function (the gap text), so nothing changes."""
    from analytics_studio.m_custom_column import PENDING_FUNCTIONS, _identifier_names  # local: avoids an import cycle

    for name in sorted(set(_identifier_names(node))):
        if name in PENDING_FUNCTIONS:
            return gap_message(name)
    return None


def _run(script: str, source_binding: str, headers: list[str], kinds: list[str], rows: list[tuple]) -> V.MValue:
    """Evaluate the script with the source bound to a table of ``rows`` (cells already M values)."""
    node, rest = _script_bindings(script, source_binding)
    pending = pending_refusal(rest)
    if pending:
        raise _refuse(pending)
    table = V.Table(tuple(zip(headers, kinds)), tuple(rows))
    scope = Env({source_binding: table}, root_env())
    gaps_before = V.engine_gap_count()
    try:
        value = evaluate(rest, scope)
    except V.MError as err:
        if V.engine_gap_count() != gaps_before or is_gap_message(err.message or ""):
            # a gap noted during this evaluation names the refusal, even when the error that surfaced is another text
            raise _refuse(_gap_text() if V.engine_gap_count() != gaps_before else err.message or _gap_text())
        raise _refuse(f"The M script failed: {err.message or err.reason}") from err
    except RecursionError as exc:
        raise _refuse("The M script is nested too deeply for this engine.") from exc
    except Exception as exc:  # noqa: BLE001 - an engine bug is a refusal, never a stored value
        raise _refuse("Internal evaluation error.") from exc
    if V.engine_gap_count() != gaps_before:
        raise _refuse(_gap_text())
    if not isinstance(value, V.Table):
        raise _refuse("The M script must return a table.")
    return value


def output_types(headers: list[str], column_types: dict[str, str], script: str, source_binding: str) -> dict[str, str]:
    """The app types of the script's output columns, from the engine's table type (no rows are read)."""
    kinds = [_kind_of_app_type(column_types.get(header, "text")) for header in headers]
    try:
        with C.begin_evaluation(), B.limit():  # LIM1: no rows are read here
            table = _run(script, source_binding, headers, kinds, [])
    except B.EvaluationLimit as stop:
        raise _refuse(B.refusal_text(stop)) from None
    return {name: _app_type_of_kind(kind) for name, kind in table.columns}


def input_rows(candidate: Any, column_types: dict[str, str]) -> tuple[list[str], list[str], list[tuple]]:
    """The input's headers, their M kinds and its typed cells (one tuple per row) as a script reads them.

    Shared by run_m_script and the step preview (m_script_view). Refuses when the candidate's columns differ from the
    column types of the steps before, and when a cell does not convert.
    """
    from analytics_studio.transformations import TransformationError, _typed_rows_for_formula

    headers = list(candidate.headers)
    # The column types are followed from the steps before; they name the columns the engine expects. A step that
    # changes the names (demote, transpose, promote) leaves them unknown here, so the script could read other names.
    if list(column_types) != headers:
        raise TransformationError(
            "A script step cannot follow a step whose column names are not known in advance. "
            "This is not supported by this engine yet."
        )
    typed = _typed_rows_for_formula(candidate.rows, {header: column_types.get(header, "text") for header in headers})
    kinds = [_kind_of_app_type(column_types.get(header, "text")) for header in headers]
    rows = [tuple(_typed_cell(row.get(header)) for header in headers) for row in typed]
    return headers, kinds, rows


def stored_table(
    table: V.Table,
    zero_row: Callable[[], V.Table] | None = None,
    max_rows: int | None = None,
) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    """The headers, app types and stored rows of an engine result table. Raises TransformationError when refused.

    ``zero_row`` (run_m_script only) runs the script with no rows: its column names and types must match, or the
    result depends on the data. ``max_rows`` reads at most that many rows (the caller then refuses the size).
    """
    from analytics_studio.transformations import TransformationError

    out_headers = [name for name, _ in table.columns]
    out_types = [_app_type_of_kind(kind) for _, kind in table.columns]
    if zero_row is not None:
        # The table type is also read with no rows (output_types, used to type the step afterwards). When the data run
        # and the zero-row run disagree, the script's columns depend on the data: that is refused, never stored.
        zero_row_columns = [(name, _app_type_of_kind(kind)) for name, kind in zero_row().columns]
        if list(zip(out_headers, out_types)) != zero_row_columns:
            raise TransformationError(
                "The M script's column names or types depend on the data. This is not supported by this engine yet."
            )
    # Table rows are lazy: the cells (and any try/otherwise around an engine gap) are evaluated here, after _run
    # returned. An engine gap hit in a cell must refuse the step, so the counter is compared after the cells too.
    gaps_before_rows = V.engine_gap_count()
    source_rows = table.rows if max_rows is None else islice(table.rows, max_rows)
    try:
        forced_rows = [[_forced_cell(cell) for cell in row] for row in source_rows]
        stored_columns: list[list[Any]] = []
        for index, app_type in enumerate(out_types):
            column = [row[index] for row in forced_rows]
            if app_type == "any":
                _refuse_mixed_durations(column)
            stored_columns.append([_stored_cell(forced, app_type) for forced in column])
        out_rows = [
            {name: stored_columns[index][row_index] for index, name in enumerate(out_headers)}
            for row_index in range(len(forced_rows))
        ]
    except TransformationError as exc:
        if V.engine_gap_count() != gaps_before_rows and not is_gap_message(str(exc)):
            raise _refuse(_gap_text()) from exc
        raise
    except RecursionError as exc:
        raise _refuse("The M script is nested too deeply for this engine.") from exc
    except Exception as exc:  # noqa: BLE001 - an engine bug is a refusal, never a stored value
        raise _refuse("Internal evaluation error.") from exc
    if V.engine_gap_count() != gaps_before_rows:
        raise _refuse(_gap_text())
    return out_headers, out_types, out_rows


def run_m_script(candidate: Any, script: str, source_binding: str, column_types: dict[str, str]) -> Any:
    """The candidate after the script (an ImportCandidate). Raises TransformationError when the step is refused."""
    from analytics_studio.file_import import ImportCandidate

    refuse_duration_reads(candidate, parse_script(script, source_binding))
    marked_in = duration_columns_of(candidate)
    headers, kinds, rows = input_rows(candidate, column_types)
    try:
        with C.begin_evaluation(), B.limit(input_rows=len(rows), input_cells=len(rows) * len(headers),
                     input_chars=B.text_chars(candidate.rows)):  # LIM1: one budget for the data run, the zero-row run and the cells
            table = _run(script, source_binding, headers, kinds, rows)
            out_headers, _, out_rows = stored_table(
                table, zero_row=lambda: _run(script, source_binding, headers, kinds, [])
            )
    except B.EvaluationLimit as stop:
        raise _refuse(B.refusal_text(stop)) from None
    # WIRE1: the duration columns of the result: duration kind, durations stored, or a duration column of the input
    from analytics_studio.m_engine.table_fns import _base  # the base kind, not the TypeName (a nullable duration too)
    kind_durations = {name for name, kind in table.columns if _base(kind) == "duration"}
    stored_durations = {h for h in out_headers if any(isinstance(row.get(h), DurationDays) for row in out_rows)}
    duration_headers = tuple(h for h in out_headers if h in kind_durations | stored_durations | marked_in)
    return ImportCandidate(
        kind=candidate.kind,
        headers=out_headers,
        rows=out_rows,
        options=dict(candidate.options),
        notices=list(candidate.notices),
        source_id=candidate.source_id,
        duration_headers=duration_headers,
    )


def _forced_cell(cell: Any) -> tuple[Any, Any]:
    """A table cell forced once: (value, None), or (None, error) for a genuine M error."""
    try:
        return V.force(cell), None
    except V.MError as err:
        if is_gap_message(err.message or ""):
            raise _refuse(err.message or "The M script uses a function that is not supported by this engine yet.")
        return None, err


def _duration_days(value: V.Duration) -> DurationDays:
    """WIRE1 (MEASURED): a duration loads as a double number of days, the correctly rounded ticks / 864e9."""
    from fractions import Fraction

    return DurationDays(repr(float(Fraction(value.ticks, V.TICKS_PER_DAY))))


def duration_columns_of(candidate: Any) -> set[str]:
    """The columns of a candidate that hold durations from an earlier script step (marked, or holding DurationDays)."""
    marked = set(getattr(candidate, "duration_headers", ()) or ())
    for header in candidate.headers:
        if header not in marked and any(isinstance(row.get(header), DurationDays) for row in candidate.rows):
            marked.add(header)
    return marked & set(candidate.headers)


def _script_names(node: Any) -> tuple[set[str], bool]:
    """The column names a script names (text literals, field selectors, projections) and whether it reads whole rows."""
    import dataclasses

    names: set[str] = set()
    implicit = False
    stack: list[Any] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            stack.extend(item)
            continue
        if isinstance(item, A.TextLiteral):
            names.add(item.value)
        elif isinstance(item, (A.FieldSelector, A.FieldAccess)):
            names.add(item.name)
        elif isinstance(item, A.Projection):
            names.update(item.names)
        elif isinstance(item, A.Identifier) and (item.name == "_" or item.name in _IMPLICIT_ROW_FUNCTIONS):
            implicit = True
        if dataclasses.is_dataclass(item) and not isinstance(item, type):
            stack.extend(getattr(item, field.name) for field in dataclasses.fields(item))
    return names, implicit


def refuse_duration_reads(candidate: Any, node: Any) -> None:
    """Refuses a script that may read a duration column of an earlier step (WIRE1, conservative).

    A stored duration is a number to the next step, so `[D] - #duration(...)` would silently fail. The step is refused
    when it names such a column (field selector, text literal, projection) or reads whole rows. A step that does not
    name the column is not refused.
    """
    marked = duration_columns_of(candidate)
    if not marked:
        return
    names, implicit = _script_names(node)
    hit = sorted(marked & names)
    if hit:
        raise _refuse(f"{_UNREAD_DURATION_REFUSAL} Column: {hit[0]}.")
    if implicit:
        raise _refuse(_UNREAD_DURATION_REFUSAL)


def _refuse_mixed_durations(column: list[tuple[Any, Any]]) -> None:
    """A column of kind any that holds durations is stored only when every non-null cell is a duration (WIRE1).

    A cell that no column can store (datetimezone, list, ...) is the blocker reported, and it wins over the mixing.
    """
    if not any(isinstance(value, V.Duration) for value, _ in column):
        return
    other = [value for value, err in column if err is None and value is not None
             and not isinstance(value, (V.Null, V.Duration))]
    errors = any(err is not None for _, err in column)
    if not other and not errors:
        return
    for value in other:
        try:
            m_to_cell(value)
        except MStorageRefused as exc:
            raise _refuse(str(exc)) from exc
    raise _refuse(_MIXED_DURATION_REFUSAL)


def _stored_cell(forced: tuple[Any, Any], app_type: str) -> Any:
    """A table cell as the app stores it. A genuine M error is an error cell; a value of the wrong type is refused."""
    value, err = forced
    if err is not None:
        return PowerQueryCellError(reason=err.reason, message=err.message or "")
    if isinstance(value, V.Duration) and app_type in ("decimal_number", "any"):
        stored: Any = _duration_days(value)
    else:
        try:
            stored = m_to_cell(value)
        except MStorageRefused as exc:
            raise _refuse(str(exc)) from exc
    if stored is None:
        return None
    if app_type == "whole_number":
        if not isinstance(stored, Decimal) or stored != stored.to_integral_value():
            raise _refuse("A whole-number column holds a value that is not a whole number.")
        return int(stored)
    if app_type == "decimal_number":
        if not isinstance(stored, Decimal):
            raise _refuse("A number column holds a value that is not a number.")
        return stored
    if app_type == "boolean":
        if not isinstance(stored, bool):
            raise _refuse("A logical column holds a value that is not logical.")
        return stored
    if app_type in ("text", "date", "datetime", "time"):
        expected = {"text": str, "date": _dt.date, "datetime": _dt.datetime, "time": _dt.time}[app_type]
        # a datetime is a date too: an exact type test keeps a date column from holding a datetime
        if type(stored) is not expected:
            raise _refuse(f"A {app_type} column holds a value of another type.")
        return stored
    return stored  # any: the value as the engine gives it, a value this table can store
