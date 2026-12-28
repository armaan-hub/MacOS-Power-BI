"""Power Query M formulas in custom columns, evaluated by the M engine (``analytics_studio/m_engine``).

``transformations._add_custom_column`` keeps its small evaluator for every formula that
``power_query_expression.compile_expression`` accepts. A formula that evaluator rejects is tried here:
``compile_m_formula`` parses it as ``each <formula>`` and ``evaluate_m_formula`` runs it on one row.

Exact-or-refuse: a row's answer is either the engine's answer (a value, or a genuine M error with its
reason and message) or ``MFormulaRefused`` when the engine has no measured answer for it (an engine
"is not supported by this engine yet" gap, an internal error, or a value this table model cannot store).
A refusal aborts the whole custom-column step; no guessed value is ever stored.
"""

from __future__ import annotations

import contextvars
from analytics_studio.power_query_values import INF_CELL, NAN_CELL, NEG_INF_CELL

import datetime as _dt
import math
import re
from dataclasses import dataclass, fields, is_dataclass
from decimal import Decimal
from typing import Any, Iterable, Iterator

from analytics_studio.m_engine import ast as A
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.canonical import number_text, number_text_of
from analytics_studio.m_engine.evaluator import apply_function, evaluate, root_env
from analytics_studio.m_engine.lexer import MSyntaxError
from analytics_studio.m_engine.parser import parse
from analytics_studio.m_engine.live_source_names import gap_message, is_gap_message
from analytics_studio.m_engine.pbi_library_names import PBI_LIBRARY_NAMES
from analytics_studio.m_engine.stdlib import GLOBALS
from analytics_studio.m_engine.values import MError, Thunk
from analytics_studio.power_query_expression import ExpressionError as PowerQueryExpressionError
from analytics_studio.power_query_values import PowerQueryCellError

# Functions the engine implements for the workbook tests but user scripts (queries, steps, previews, custom columns)
# do not run yet: until the app wiring lands, a script that names one keeps its old refusal (XL2a gate).
PENDING_FUNCTIONS = frozenset({"Excel.Workbook"})


class MFormulaRefused(Exception):
    """The M engine has no measured Power BI answer for this formula or row; the step must be refused."""


class MStorageRefused(MFormulaRefused):
    """The engine has Power BI's answer but a custom-column cell cannot hold it (an infinite number, a list, a
    record, a duration, ...). No other evaluator may be tried: its answer for the same row would differ."""


class MUntypedCellRefused(MStorageRefused):
    """A cell is not a value of its column's type, so Power BI's Changed Type step gives an error for it. The
    formula reads that cell and Power BI's answer for it is not measured here: the step is refused."""


@dataclass(frozen=True)
class UnconvertedCell:
    """A cell that did not convert to its column's type. Reading it refuses the formula (see MUntypedCellRefused)."""

    message: str


_UNKNOWN_IMPORT = re.compile(r"^The import (\S+) matches no exports\.")


@dataclass(frozen=True)
class CompiledMFormula:
    """A parsed ``each`` formula: its function value and the Power BI library names it cannot run yet."""

    expression: str
    function: V.Function
    unsupported: tuple[str, ...]  # refusal messages for the names this engine cannot run
    unknown: tuple[str, ...]  # names that are neither Power Query library names nor bound by the formula
    # OI-688: the columns the formula reads by ``[name]``; None when it uses the row record ``_`` itself
    row_fields: frozenset[str] | None = None


def compile_m_formula(expression: str, *, app_names: Iterable[str] = ()) -> CompiledMFormula:
    """Parse ``each <expression>``; a syntax error raises ``PowerQueryExpressionError`` with the parser's message.

    ``app_names`` are the app's own parameters and saved functions. The M engine does not see them, so a formula
    that refers to one is refused at evaluation instead of reading an unknown name as a Power Query error."""
    if not isinstance(expression, str) or not expression.strip():
        raise PowerQueryExpressionError("Enter a custom-column formula.")
    try:
        node = parse("each " + expression)
    except MSyntaxError as exc:
        raise _syntax_error(exc, expression) from exc
    except RecursionError as exc:
        raise PowerQueryExpressionError("The expression is nested too deeply.") from exc
    if not isinstance(node, A.EachExpr):
        raise PowerQueryExpressionError("Enter a custom-column formula.")
    names = set(_identifier_names(node))
    unknown = unbound_names(node)
    unsupported = [
        gap_message(name)
        for name in sorted(names) if (name not in GLOBALS and name in PBI_LIBRARY_NAMES) or name in PENDING_FUNCTIONS
    ]
    unsupported += [
        f"{name} is an app parameter or saved function, which custom columns do not pass to the M engine yet."
        for name in sorted(names & set(app_names))
    ]
    function = evaluate(node, root_env())
    return CompiledMFormula(expression, function, tuple(unsupported), unknown, _row_fields(node))


def _row_fields(node: Any) -> frozenset[str] | None:
    """The names of every ``[name]`` selector under ``node``; None when ``_`` is named (the whole row may be read)."""
    selected: set[str] = set()
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, A.Identifier) and item.name == "_":
            return None
        if isinstance(item, A.FieldSelector):
            selected.add(item.name)
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif is_dataclass(item) and not isinstance(item, type):
            stack.extend(getattr(item, field.name) for field in fields(item))
    return frozenset(selected)


def _syntax_error(exc: MSyntaxError, expression: str) -> PowerQueryExpressionError:
    """The parser's error with its place in ``expression`` (the parser read ``each `` in front of it)."""
    error = PowerQueryExpressionError(exc.message)
    if exc.position is not None:
        position = max(0, exc.position - len("each "))
        before = expression[:position]
        error.position = position
        error.line = before.count("\n") + 1
        error.column = position - (before.rfind("\n") + 1) + 1
    return error


def evaluate_m_formula(compiled: CompiledMFormula, row: dict[str, Any], *, nested: bool = False) -> Any:
    """Run one compiled formula on one row (the row is the record ``_``) and return the stored cell value.

    The cells must already be values of their column types (see ``transformations``: Power BI's Changed Type step
    runs before custom columns). Returns ``m_to_cell`` of the result, or a ``PowerQueryCellError`` for a genuine
    M error. Raises ``MFormulaRefused`` when the engine has no measured answer for the formula or the row.
    """
    if compiled.unsupported:
        raise MFormulaRefused(compiled.unsupported[0])
    gaps_before = V.engine_gap_count()
    try:
        record = _row_record(row)
        result = apply_function(compiled.function, [record])
        cell = m_to_nested(result) if nested else m_to_cell(result)
    except MFormulaRefused:
        raise
    except MError as err:
        if V.engine_gap_count() != gaps_before:
            raise MFormulaRefused(_gap_message(err)) from err
        source_cell = getattr(err, "source_cell", None)
        if isinstance(source_cell, PowerQueryCellError):
            return source_cell
        if _is_refusal(err):
            raise MFormulaRefused(err.message or "The formula is not supported by this engine yet.") from err
        return PowerQueryCellError(reason=err.reason, message=err.message or "")
    except RecursionError as exc:
        raise MFormulaRefused("The evaluation is nested too deeply for this engine.") from exc
    except Exception as exc:  # noqa: BLE001 - an engine bug is a refusal, never a stored value
        raise MFormulaRefused("Internal evaluation error.") from exc
    if V.engine_gap_count() != gaps_before:
        # An engine gap was hit and hidden by try ... otherwise (or a similar catch): the value is a guess.
        raise MFormulaRefused(_gap_text())
    return cell


def _gap_text() -> str:
    """The text of the most recent hidden engine gap (it names the function when the gap does), else the generic one."""
    return V.last_engine_gap_message() or "The formula uses a function that is not supported by this engine yet."


def _gap_message(err: MError) -> str:
    message = err.message or ""
    if is_gap_message(message):
        return message
    return _gap_text()


def usable_m_formula(expression: str, app_names: Iterable[str] = ()) -> CompiledMFormula | None:
    """The compiled formula when the M engine can in principle run it (it parses, every name is a library
    function this engine has, a field selector or bound by the formula, and no app parameter is used);
    otherwise None."""
    try:
        compiled = compile_m_formula(expression, app_names=app_names)
    except PowerQueryExpressionError:
        return None
    if compiled.unknown or compiled.unsupported:
        return None
    return compiled


def cell_to_m(value: Any) -> Any:
    """An app cell as an M value. A cell error becomes a thunk that raises the M error when it is read."""
    if value is None:
        return V.Null()
    if isinstance(value, PowerQueryCellError):
        return _error_thunk(value)
    if isinstance(value, UnconvertedCell):
        raise MUntypedCellRefused(value.message)
    if isinstance(value, bool):
        return V.Logical(value)
    if isinstance(value, Decimal):
        return _decimal_number(value)
    if isinstance(value, int):
        # A whole-number cell is an Int64 value after Power BI's Changed Type step; Value.Type reads that subtype.
        # A double cannot hold every Int64: the exact digits are kept, as _decimal_number keeps a decimal's digits.
        as_double = float(value)
        digits = str(value)
        exact = digits if number_text(as_double) != digits else None
        return V.Number(as_double, exact=exact, subtype="Int64")
    if isinstance(value, float):
        return V.Number(value)
    if isinstance(value, str):
        return V.Text(value)
    if isinstance(value, _dt.datetime):
        _refuse_zone(value)
        return V.DateTime(_ticks_of_day(value.time()) + (value.date().toordinal() - 1) * V.TICKS_PER_DAY)
    if isinstance(value, _dt.date):
        return V.Date(value)
    if isinstance(value, _dt.time):
        _refuse_zone(value)
        return V.Time(_ticks_of_day(value))
    if isinstance(value, _dt.timedelta):  # UX8.3 B: a duration cell
        return V.make_duration(((value.days * 86400 + value.seconds) * 1_000_000 + value.microseconds) * 10)
    raise MFormulaRefused("A cell of this type is not supported by custom columns.")


KEEP_NONFINITE: contextvars.ContextVar[bool] = contextvars.ContextVar("keep_nonfinite", default=False)


def m_to_nested(value: Any, depth: int = 0) -> Any:
    """UX8.3 C: ``m_to_cell`` that also keeps a Record as a NestedRecord and a List as a NestedList (a Transform > JSON result)."""
    from analytics_studio.power_query_values import MAX_NESTED_DEPTH, NestedList, NestedRecord

    if depth > MAX_NESTED_DEPTH:
        raise MStorageRefused("The nested values go deeper than the supported depth.")
    if isinstance(value, V.Record):
        return NestedRecord((name, m_to_nested(V.force(item), depth + 1)) for name, item in value.fields)
    if isinstance(value, V.List):
        return NestedList(m_to_nested(V.force(item), depth + 1) for item in value.items)
    return m_to_cell(value)


def m_to_cell(value: Any) -> Any:
    """An M value as the app's cell representation. Any kind other than null, logical, number, text,
    date, datetime and time is refused, and so is a number that is not finite."""
    if isinstance(value, V.Null):
        return None
    if isinstance(value, V.Logical):
        return value.value
    if isinstance(value, V.Number):
        if not math.isfinite(value.value):
            if KEEP_NONFINITE.get():  # UX18.2: only the Scientific commands set this
                if math.isnan(value.value):
                    return NAN_CELL
                return INF_CELL if value.value > 0 else NEG_INF_CELL
            raise MStorageRefused("A non-finite number cannot be stored in a custom column.")
        return Decimal(number_text_of(value))
    if isinstance(value, V.Text):
        return value.value
    if isinstance(value, V.Date):
        return value.value
    if isinstance(value, V.Time):
        return _time_of_ticks(value.ticks)
    if isinstance(value, V.Duration):  # UX8.3 B: stored as a timedelta (microseconds); a finer duration is refused
        if value.ticks % 10:
            raise MStorageRefused("A duration finer than a microsecond cannot be stored in a custom column.")
        micro = value.ticks // 10
        try:
            return _dt.timedelta(microseconds=micro)
        except OverflowError as exc:
            raise MStorageRefused("The duration is outside the supported range.") from exc
    if isinstance(value, V.DateTime):
        days, rest = divmod(value.ticks, V.TICKS_PER_DAY)
        try:
            day = _dt.date.fromordinal(days + 1)
        except (ValueError, OverflowError) as exc:
            raise MStorageRefused("The datetime is outside the supported range.") from exc
        return _dt.datetime.combine(day, _time_of_ticks(rest))
    if isinstance(value, V.MValue):
        if isinstance(value, V.List):  # FIX28d: items are lazy; an engine refusal inside one surfaces as that refusal
            for item in value.items:
                try:
                    V.force(item)
                except MError as err:
                    if is_gap_message(err.message):
                        raise MStorageRefused(err.message) from err
        raise MStorageRefused(f"A {V.kind_of(value)} value cannot be stored in a custom column.")
    raise MStorageRefused("This value cannot be stored in a custom column.")


# ---- helpers -----------------------------------------------------------------

def _is_refusal(err: MError) -> bool:
    message = err.message or ""
    if is_gap_message(message):
        return True
    match = _UNKNOWN_IMPORT.match(message)
    return bool(match and match.group(1) in PBI_LIBRARY_NAMES and match.group(1) not in GLOBALS)


def _identifier_names(node: Any) -> Iterator[str]:
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, A.Identifier):
            yield item.name
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif is_dataclass(item) and not isinstance(item, type):
            stack.extend(getattr(item, field.name) for field in fields(item))


def unbound_names(node: Any, scope: Iterable[str] = ()) -> tuple[str, ...]:
    """The sorted names of ``unbound_identifiers`` (see there)."""
    return tuple(sorted({identifier.name for identifier in unbound_identifiers(node, scope)}))


def unbound_identifiers(node: Any, scope: Iterable[str] = ()) -> tuple[A.Identifier, ...]:
    """The identifier nodes (each with its own source offset) the formula reads that nothing in scope binds, that
    are not a Power Query library name (GLOBALS or PBI_LIBRARY_NAMES) and that are not ``_`` or ``#shared``. A let name is in scope in its own let
    (also in its initializer, so ``@x`` works), a lambda parameter in its body, a record field in the other fields.
    A name bound only in an inner scope does not excuse the same name outside it."""
    found: list[A.Identifier] = []
    stack: list[tuple[Any, frozenset[str]]] = [(node, frozenset(scope))]
    while stack:
        item, inner = stack.pop()
        if isinstance(item, A.Identifier):
            if item.name not in inner and item.name not in GLOBALS and item.name not in PBI_LIBRARY_NAMES \
                    and item.name not in ("_", "#shared"):
                found.append(item)
        elif isinstance(item, A.LetExpr):
            inner = inner | {binding.name for binding in item.bindings}
            stack.extend((binding.value, inner) for binding in item.bindings)
            stack.append((item.body, inner))
        elif isinstance(item, A.FunctionLiteral):
            inner = inner | {param.name for param in item.params}
            stack.extend((child, inner) for child in (item.params, item.return_type, item.body))
        elif isinstance(item, A.RecordExpr):
            inner = inner | {field.name for field in item.fields}
            stack.extend((field.value, inner) for field in item.fields)
        elif isinstance(item, (list, tuple)):
            stack.extend((child, inner) for child in item)
        elif is_dataclass(item) and not isinstance(item, type):
            stack.extend((getattr(item, field.name), inner) for field in fields(item))
    return tuple(found)


def _bound_names(node: Any) -> Iterator[str]:
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, (A.LetBinding, A.Param)):
            yield item.name
        if isinstance(item, (list, tuple)):
            stack.extend(item)
        elif is_dataclass(item) and not isinstance(item, type):
            stack.extend(getattr(item, field.name) for field in fields(item))


def _row_record(row: dict[str, Any]) -> V.Record:
    fields_: list[tuple[str, Any]] = []
    for name, value in row.items():
        if isinstance(value, UnconvertedCell):
            # Only a formula that reads this cell is refused; the others still get their answers.
            fields_.append((str(name), _refusal_thunk(value.message)))
        else:
            fields_.append((str(name), cell_to_m(value)))
    return V.Record(tuple(fields_))


def _refusal_thunk(message: str) -> Thunk:
    def refuse() -> V.MValue:
        raise MUntypedCellRefused(message)
    return Thunk(refuse)


def _error_thunk(cell: PowerQueryCellError) -> Thunk:
    def raise_error() -> V.MValue:
        err = MError(cell.reason, cell.message)
        err.source_cell = cell
        raise err
    return Thunk(raise_error)


def _decimal_number(value: Decimal) -> V.Number:
    if not value.is_finite():
        raise MFormulaRefused("A non-finite decimal cannot be read by the M engine.")
    as_double = float(value)
    plain = format(value, "f")
    exact = plain if plain != number_text(as_double) else None
    return V.Number(as_double, exact=exact)


def _ticks_of_day(value: _dt.time) -> int:
    seconds = value.hour * 3600 + value.minute * 60 + value.second
    return seconds * V.TICKS_PER_SECOND + value.microsecond * 10


def _time_of_ticks(ticks: int) -> _dt.time:
    seconds, sub = divmod(ticks, V.TICKS_PER_SECOND)
    if sub % 10:
        raise MStorageRefused("A time finer than a microsecond cannot be stored in a custom column.")
    hour, rest = divmod(seconds, 3600)
    minute, second = divmod(rest, 60)
    return _dt.time(hour, minute, second, sub // 10)


def _refuse_zone(value: Any) -> None:
    if value.tzinfo is not None:
        raise MFormulaRefused("Time zones cannot be read by custom columns.")
