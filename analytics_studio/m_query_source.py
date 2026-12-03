"""A query whose whole table comes from its own M script (S1): Enter Data and ``#table`` heads, no file and no stored rows.

The script is a whole ``let ... in`` expression. It runs on the M engine with the root environment only: no file,
folder, web or database function is provided, and a name the script reads that nothing binds is refused before the run.
The table type the engine gives the result is the column types of the source (``ImportCandidate.column_types``); they
are never guessed from the values, so text stays text until a Changed Type step.

Exact or refused: a refusal raises ``TransformationError`` (with line and column when the parser gives them) and
nothing is stored. Engine gaps are counted before the run and after every cell is forced, as in ``m_script_step``.
"""

from __future__ import annotations

from analytics_studio.file_import import MAX_CELLS, MAX_DATA_ROWS, ImportCandidate
from analytics_studio.m_custom_column import unbound_identifiers, unbound_names
from analytics_studio.m_engine import ast as A
from analytics_studio.m_engine import budget as B
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate, root_env
from analytics_studio.m_engine.lexer import MSyntaxError
from analytics_studio.m_engine.parser import parse
from analytics_studio.m_script_step import _gap_text, _with_position, stored_table
from analytics_studio.project import MAX_M_SCRIPT_LENGTH


READ_TOO_DEEP = "This query has too many brackets inside each other to be read. Simplify it."
READ_NUMBER_TOO_LONG = "This query contains a number that is too long to be read."
READ_FAILED = "This query could not be read. Check it for unusual syntax."
# Missing functions that a script query cannot call yet, with their own refusal text (Csv.Document is in the engine)
MISSING_FUNCTION_REFUSALS = {
    "File.Contents": "Reading files from a query is not supported yet (File.Contents). Use Get Data to import the file.",
    "Excel.Workbook": "Reading files from a query is not supported yet (Excel.Workbook). Use Get Data to import the file.",
    "Web.Contents": "Reading from the web inside a query is not supported yet. Use Get Data > Web.",
}


def _refuse(message: str) -> Exception:
    from analytics_studio.transformations import TransformationError  # local: transformations imports m_script_step

    return TransformationError(message)


def _gap_refusal() -> str:
    """The refusal for the last engine gap; a missing file or web function gets its own wording."""
    message = _gap_text()
    for name, text in MISSING_FUNCTION_REFUSALS.items():
        if message == f"The function {name} is not supported by this engine yet.":
            return text
    return message



def _parse_let(script: str) -> A.LetExpr:
    """The parsed let expression. A syntax error carries its line and column; a non-let script is refused."""
    try:
        node = parse(script)
    except MSyntaxError as exc:
        error = _refuse(f"The M script has a syntax error: {exc.message}")
        error.line, error.column = exc.line, exc.column  # the editor shows the position
        raise error from exc
    if not isinstance(node, A.LetExpr) or not node.bindings:
        raise _refuse("The M script must be a let expression.")
    return node


def _evaluate_table(node: A.LetExpr, script: str) -> V.Table:
    """The engine's table for the script. Any engine gap, error or non-table result refuses the query."""
    gaps_before = V.engine_gap_count()
    try:
        value = evaluate(node, root_env())
    except V.MError as err:
        if V.engine_gap_count() != gaps_before or "is not supported by this engine yet" in (err.message or ""):
            raise _refuse(_gap_refusal() if V.engine_gap_count() != gaps_before else err.message or _gap_refusal())
        raise _refuse(f"The M script failed: {err.message or err.reason}") from err
    except RecursionError as exc:
        raise _refuse("The M script is nested too deeply for this engine.") from exc
    except Exception as exc:  # noqa: BLE001 - an engine bug is a refusal, never a stored value
        raise _refuse(f"Internal evaluation error ({type(exc).__name__}).") from exc
    if V.engine_gap_count() != gaps_before:
        raise _refuse(_gap_refusal())
    if not isinstance(value, V.Table):
        raise _refuse("The M script must return a table.")
    return value


def _checked_let(script: str) -> A.LetExpr:
    """The parsed let expression, with every name bound. Any failure of the reader is a refusal, never an escape."""
    from analytics_studio.transformations import TransformationError  # local: see _refuse

    try:
        node = _parse_let(script)
        unbound = unbound_names(node, ())
        if unbound:
            # the offset is that of the first unbound occurrence, so the editor can show where the name is read
            offsets = [
                identifier.at for identifier in unbound_identifiers(node, ())
                if identifier.name == unbound[0] and identifier.at >= 0
            ]
            error = _refuse(
                f"The M script refers to {unbound[0]}. A query written as a script cannot read other queries or "
                "parameters yet."
            )
            raise _with_position(error, script, min(offsets, default=-1))
    except TransformationError:
        raise
    except RecursionError as exc:
        raise _refuse(READ_TOO_DEEP) from exc
    except ValueError as exc:  # Python's limit on the digits of an integer
        raise _refuse(READ_NUMBER_TOO_LONG) from exc
    except Exception as exc:  # noqa: BLE001 - a reader failure is a refusal, never an escape
        raise _refuse(READ_FAILED) from exc
    return node


def evaluate_m_query(script: str, source_id: str, name: str) -> ImportCandidate:
    """The table a query script returns, as a candidate of kind ``m_query``. Raises TransformationError when refused."""
    from analytics_studio.transformations import _check_candidate_limits

    if not isinstance(script, str) or len(script) > MAX_M_SCRIPT_LENGTH or "\0" in script:
        raise _refuse(
            f"A query script must be text of at most {MAX_M_SCRIPT_LENGTH:,} characters with no null characters."
        )
    node = _checked_let(script)
    try:
        with B.limit():  # LIM1: a query has no input rows; its evaluation and its stored rows share one budget
            table = _evaluate_table(node, script)
            # Rows are read only up to the limit: one row past the row or cell limit is enough for _check_candidate_limits
            # to refuse the table, so a huge table is never read to the end.
            column_count = max(1, len(table.columns))
            max_rows = min(MAX_DATA_ROWS, MAX_CELLS // column_count) + 1
            headers, app_types, rows = stored_table(table, max_rows=max_rows)
    except B.EvaluationLimit as stop:
        raise _refuse(B.refusal_text(stop)) from None
    _check_candidate_limits(headers, rows)
    return ImportCandidate(
        kind="m_query",
        headers=headers,
        rows=rows,
        options={"name": name},
        notices=[],
        source_id=source_id,
        column_types=dict(zip(headers, app_types)),
    )

