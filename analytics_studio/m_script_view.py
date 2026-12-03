"""Step preview for a whole ``let ... in`` script step (Applied Steps for scripts, backend only).

``step_names`` lists the bindings of a script in written order. ``preview_step`` shows the value of one binding: the
whole script runs with the source bound to the input table and ``in <name>`` as the body, so a binding may read a
later one. The result is display only (a ``ScriptPreview``, never an ``ImportCandidate``), so it cannot be stored.

Exact or refused, as the step itself: an error of the whole value, an engine gap anywhere (also one hidden by
``try``, or in a lazy cell or item) raises ``TransformationError``. A genuine M error in a cell shows as a
``PowerQueryCellError``. At most the first ``PREVIEW_LIMIT`` rows or items are read.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from analytics_studio.m_custom_column import MStorageRefused, m_to_cell
from analytics_studio.m_engine import ast as A
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import Env, evaluate, root_env
from analytics_studio.m_script_step import _gap_text, _script_bindings, input_rows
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


def step_names(script: str, source_binding: str) -> list[str]:
    """Every binding name of the script in written order (the source first), unquoted."""
    node, _ = _script_bindings(script, source_binding)
    return [binding.name for binding in node.bindings]


def _cell(item: Any) -> Any:
    """One cell or item as the preview shows it. A gap raised here refuses the preview."""
    try:
        value = V.force(item)
    except V.MError as err:
        if "is not supported by this engine yet" in (err.message or ""):
            raise TransformationError(err.message or _gap_text()) from err
        return PowerQueryCellError(reason=err.reason, message=err.message or "")
    for cls, text in _NESTED_TEXT:
        if isinstance(value, cls):
            return text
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


def preview_step(candidate: Any, script: str, source_binding: str, column_types: dict[str, str],
                 name: str) -> ScriptPreview:
    """The value of binding ``name`` of the script, run on the candidate. Raises TransformationError when refused."""
    node, rest = _script_bindings(script, source_binding)
    if name not in [binding.name for binding in node.bindings]:
        raise TransformationError(f"The M script has no step named {name}.")
    headers, kinds, rows = input_rows(candidate, column_types)
    scope = Env({source_binding: V.Table(tuple(zip(headers, kinds)), tuple(rows))}, root_env())
    whole = A.LetExpr(bindings=rest.bindings, body=A.Identifier(name=name))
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
        raise TransformationError(f"Internal evaluation error ({type(exc).__name__}).") from exc
    try:
        shape, out_headers, out_rows = _shape_of(value)
    except TransformationError:
        raise
    except RecursionError as exc:
        raise TransformationError("The M script is nested too deeply for this engine.") from exc
    except Exception as exc:  # noqa: BLE001 - an engine bug is a refusal, never a shown value
        raise TransformationError(f"Internal evaluation error ({type(exc).__name__}).") from exc
    # A gap noted anywhere in the run (a try may have hidden it, a lazy cell may have raised it) refuses the preview.
    if V.engine_gap_count() != gaps_before:
        raise TransformationError(_gap_text())
    return ScriptPreview(headers=out_headers, rows=out_rows, shape=shape)
