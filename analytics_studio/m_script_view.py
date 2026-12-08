"""Step preview for a whole ``let ... in`` script step (Applied Steps for scripts, backend only).

``step_names`` lists the bindings of a script in written order. ``preview_step`` shows the value of one binding: the
bindings it reaches (the binding itself and every binding its value names, directly or through others) run with the
source bound to the input table and ``in <name>`` as the body, so a binding may read a later one. Bindings the
requested one does not reach are not checked or run, so a bad name in them does not refuse an earlier step.
``binding_expression`` gives one binding's expression text as written.

The result is display only (a ``ScriptPreview``, never an ``ImportCandidate``), so it cannot be stored.

Exact or refused, as the step itself: a syntax error refuses everything; an error of the whole value, an engine gap
anywhere (also one hidden by ``try``, or in a lazy cell or item), or a name the reached bindings read that nothing in
the script binds raises ``TransformationError``. A genuine M error in a cell shows as a ``PowerQueryCellError``. At
most the first ``PREVIEW_LIMIT`` rows or items are read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from analytics_studio.m_custom_column import MStorageRefused, _identifier_names, m_to_cell, unbound_names
from analytics_studio.m_engine import ast as A
from analytics_studio.m_engine import budget as B
from analytics_studio.m_engine import clock as C  # CLK1: one clock sample per evaluation
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.live_source_names import is_gap_message
from analytics_studio.m_engine.evaluator import Env, evaluate, root_env
from analytics_studio.m_script_step import (
    _app_type_of_kind,
    _gap_text,
    _duration_days,
    duration_columns_of,
    input_rows,
    parse_script,
    refuse_duration_reads,
    pending_refusal,
    unbound_refusal,
)
from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.transformations import TransformationError

PREVIEW_LIMIT = 1000

# A value shown as text in a cell: a nested structure is not a stored cell.
_NESTED_TEXT = (
    (V.Table, "[Table]"), (V.List, "[List]"), (V.Record, "[Record]"),
    (V.Binary, "[Binary]"), (V.Function, "[Function]"), (V.TypeValue, "[Type]"),
)


@dataclass(frozen=True)
class ScriptPreview:
    """The value of one script binding for display. ``shape`` is "table", "list", "record" or "value"."""

    headers: list[str]
    rows: list[dict]
    shape: str
    # Header to app type name ("any" for a kind the app cannot store, and for every header of a non-table shape).
    column_types: dict[str, str] = field(default_factory=dict)


def step_names(script: str, source_binding: str) -> list[str]:
    """Every binding name of the script in written order (the source first), unquoted. Parse only."""
    node = parse_script(script, source_binding)
    return [binding.name for binding in node.bindings]


def binding_expression(script: str, source_binding: str, name: str) -> str:
    """The expression of binding ``name`` as the script writes it (its text after ``=``, comments removed).

    The text comes from ``power_query_m._script_binding_texts`` (the editor's own split of the bindings). Its items are
    matched by position to the parsed bindings, and the written name is matched before the ``=``.
    """
    from analytics_studio.power_query_m import PowerQueryMScriptError, _script_binding_texts

    node = parse_script(script, source_binding)
    names = [binding.name for binding in node.bindings]
    if name not in names:
        raise TransformationError(f"The M script has no step named {name}.")
    try:
        texts = _script_binding_texts(script)
    except PowerQueryMScriptError as exc:
        raise TransformationError(f"The M script's bindings cannot be read: {exc}") from exc
    if len(texts) != len(names):
        raise TransformationError("The M script's bindings cannot be read. This is not supported by this engine yet.")
    text = texts[names.index(name)]
    for written in (name, '#"' + name.replace('"', '""') + '"'):
        if text.startswith(written) and text[len(written):].lstrip().startswith("="):
            return text[len(written):].lstrip()[1:].strip()
    raise TransformationError(f"The text of step {name} cannot be read. This is not supported by this engine yet.")


# Comments that may follow the body name without changing the step (line and block comments).
_COMMENT = re.compile(r"//[^\r\n]*|/\*.*?\*/", re.DOTALL)


def shows_steps(script: str, source_binding: str) -> bool:
    """True when Applied Steps shows one row per binding: the ``in`` body is a plain name equal to the last binding.

    Only white space and comments may follow that name. Any other body (``@name``, an expression, a parenthesised name)
    shows the whole script as one step. A parse failure is False.
    """
    try:
        node = parse_script(script, source_binding)
    except TransformationError:
        return False
    body = node.body
    if not isinstance(body, A.Identifier) or body.inclusive or body.at < 0:
        return False
    if body.name != node.bindings[-1].name:
        return False
    return not _COMMENT.sub("", script[body.at + body.width:]).strip()


def _cell(item: Any) -> Any:
    """One cell or item as the preview shows it. A gap raised here refuses the preview."""
    try:
        value = V.force(item)
    except V.MError as err:
        if is_gap_message(err.message or ""):
            raise TransformationError(err.message or _gap_text()) from err
        return PowerQueryCellError(reason=err.reason, message=err.message or "")
    for cls, text in _NESTED_TEXT:
        if isinstance(value, cls):
            return text
    if isinstance(value, V.Duration):  # WIRE1: a duration column shows its days, the same value the store holds
        return _duration_days(value)
    try:
        return m_to_cell(value)
    except MStorageRefused:
        return f"[{V.type_display(value)}]"


def _shape_of(value: V.MValue) -> tuple[str, list[str], list[dict]]:
    """The shape, headers and rows of a forced value; cells are read only for the first PREVIEW_LIMIT rows."""
    if isinstance(value, V.Table):
        headers = [name for name, _ in value.columns]
        rows = [{name: _cell(cell) for name, cell in zip(headers, row)} for row in value.rows[:PREVIEW_LIMIT]]
        return "table", headers, rows
    if isinstance(value, V.List):
        return "list", ["List"], [{"List": _cell(item)} for item in value.items[:PREVIEW_LIMIT]]
    if isinstance(value, V.Record):
        rows = [{"Name": name, "Value": _cell(item)} for name, item in value.fields[:PREVIEW_LIMIT]]
        return "record", ["Name", "Value"], rows
    return "value", ["Value"], [{"Value": _cell(value)}]


def _reached(node: A.LetExpr, name: str) -> A.LetExpr:
    """The let that evaluates ``name``: every binding it reaches, in written order, with ``in name`` as the body."""
    wanted = {name}
    grew = True
    while grew:
        grew = False
        for binding in node.bindings[1:]:
            if binding.name in wanted:
                for identifier in _identifier_names(binding.value):
                    if identifier not in wanted:
                        wanted.add(identifier)
                        grew = True
    bindings = tuple(binding for binding in node.bindings[1:] if binding.name in wanted)
    return A.LetExpr(bindings=bindings, body=A.Identifier(name=name))


def _preview_column_types(value: V.MValue, headers: list[str]) -> dict[str, str]:
    """Header to app type name, from the table's M kinds. A kind the app cannot store gives "any", never a refusal."""
    kinds = dict(value.columns) if isinstance(value, V.Table) else {}
    types: dict[str, str] = {}
    for header in headers:
        try:
            types[header] = _app_type_of_kind(kinds[header])
        except (KeyError, TransformationError):
            types[header] = "any"
    return types


def preview_step(candidate: Any, script: str, source_binding: str, column_types: dict[str, str],
                 name: str) -> ScriptPreview:
    """The value of binding ``name`` of the script, run on the candidate. Raises TransformationError when refused."""
    node = parse_script(script, source_binding)
    if name not in [binding.name for binding in node.bindings]:
        raise TransformationError(f"The M script has no step named {name}.")
    whole = _reached(node, name)
    # Only the bindings this step reaches are checked: a bad name in a later, unreached binding is not this step's.
    unbound = unbound_names(whole, {source_binding})
    if unbound:
        raise unbound_refusal(unbound)
    pending = pending_refusal(whole)
    if pending:  # the old refusal for a function user scripts do not run yet (see m_script_step.pending_refusal)
        raise TransformationError(pending)
    refuse_duration_reads(candidate, whole)
    headers, kinds, rows = input_rows(candidate, column_types)
    try:
        with C.begin_evaluation(), B.limit(input_rows=len(rows), input_cells=len(rows) * len(headers),
                     input_chars=B.text_chars(candidate.rows)):  # LIM1: the evaluation and the preview cells share one budget
            scope = Env({source_binding: V.Table(tuple(zip(headers, kinds)), tuple(rows))}, root_env())
            gaps_before = V.engine_gap_count()
            try:
                value = V.force(evaluate(whole, scope))
            except V.MError as err:
                if V.engine_gap_count() != gaps_before:
                    raise TransformationError(_gap_text()) from err
                raise TransformationError(err.message or err.reason) from err
            except TransformationError:
                raise
            except RecursionError as exc:
                raise TransformationError("The M script is nested too deeply for this engine.") from exc
            except Exception as exc:  # noqa: BLE001 - an engine bug is a refusal, never a shown value
                raise TransformationError("Internal evaluation error.") from exc
            try:
                shape, out_headers, out_rows = _shape_of(value)
            except TransformationError:
                raise
            except RecursionError as exc:
                raise TransformationError("The M script is nested too deeply for this engine.") from exc
            except Exception as exc:  # noqa: BLE001 - an engine bug is a refusal, never a shown value
                raise TransformationError("Internal evaluation error.") from exc
            # A gap noted anywhere in the run (a try may have hidden it, a lazy cell may have raised it) refuses the preview.
            if V.engine_gap_count() != gaps_before:
                raise TransformationError(_gap_text())
            return ScriptPreview(headers=out_headers, rows=out_rows, shape=shape,
                                 column_types=_preview_column_types(value, out_headers))
    except B.EvaluationLimit as stop:
        raise TransformationError(B.refusal_text(stop)) from None
