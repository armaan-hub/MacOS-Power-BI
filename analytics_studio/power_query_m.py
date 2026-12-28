"""Safe, bounded Power Query M transformations for the local table engine.

This module accepts a linear ``let ... in`` query using a deliberately small
set of ``Table.*`` operations. It translates supported calls to the same
validated steps used by the visual Transform Data editor; user text is never
executed as Python or sent to an M runtime.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
import re
import unicodedata
from decimal import Decimal, DecimalException
from typing import Any, Callable, Literal

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from analytics_studio.file_import import ImportCandidate
from analytics_studio.dialog_theme import apply_light_dialog_theme
from analytics_studio.import_preview_dialog import ImportPreviewTableModel
from analytics_studio.m_code_editor import MCodeEditor
from analytics_studio.m_custom_column import evaluate_m_formula, usable_m_formula
from analytics_studio.m_engine import budget as B
from analytics_studio.m_engine import clock as C
from analytics_studio.m_engine.pbi_library_names import PBI_LIBRARY_NAMES
from analytics_studio.power_query_expression import (
    ExpressionError,
    compile_expression,
    expression_value_to_text,
)
from analytics_studio.transformations import (
    max_row_count,
    GROUP_AGGREGATION_M_TYPES_FOLDED,
    MixedAnyType,
    TransformationError,
    apply_transformations,
    canonical_column_type,
    column_types_after_steps,
    validate_steps,
)
from analytics_studio.power_query_step_names import assign_step_names
from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.m_engine.values import volatile_call_count
from analytics_studio.query_engine import QueryError, append_candidates


MAX_M_SCRIPT_LENGTH = 32_000
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_M_KEYWORDS = frozenset({
    "and", "as", "each", "else", "error", "false", "if", "in", "is", "let",
    "meta", "not", "null", "or", "otherwise", "section", "shared", "then",
    "true", "try", "type",
})


def _is_regular_identifier(text: str) -> bool:
    return bool(_IDENTIFIER.fullmatch(text)) and text not in _M_KEYWORDS
_CALL = re.compile(r"([A-Za-z_][A-Za-z0-9_.]*)\s*\((.*)\)\Z", re.DOTALL)
_LIVE_EVALUATION_ROWS = 5000
_M_LOCALE_TYPES = {"whole_number", "decimal_number", "date", "datetime", "time"}


class PowerQueryMScriptError(ValueError):
    """Invalid or unsupported local Power Query M subset script.

    ``line`` and ``column`` (1-based) locate the problem in the script text when
    the parser can tell; otherwise they are ``None``.
    """

    line: int | None = None
    column: int | None = None


def _m_column_types_after_steps(
    steps: list[dict[str, Any]],
    initial_column_types: dict[str, str] | None,
) -> dict[str, str]:
    initial_types = dict(initial_column_types or {})
    return column_types_after_steps(
        list(initial_types), steps, initial_types=initial_types
    )


def parse_m_script(
    script: str,
    query_name: str,
    *,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    initial_column_types: dict[str, str] | None = None,
    script_fallback: ScriptFallbackMode = "legacy",
    applied_steps: list[dict[str, Any]] | None = None,
    source_preamble: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Translate a linear supported M query into replayable local steps."""
    return parse_m_query_script(
        script,
        query_name,
        parameter_names=parameter_names,
        query_functions=query_functions,
        initial_column_types=initial_column_types,
        script_fallback=script_fallback,
        applied_steps=applied_steps,
        source_preamble=source_preamble,
    )[1]


def parse_m_query_script(
    script: str,
    query_name: str,
    *,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    initial_column_types: dict[str, str] | None = None,
    step_bindings: list[str] | None = None,
    script_fallback: ScriptFallbackMode = "legacy",
    applied_steps: list[dict[str, Any]] | None = None,
    script_fallback_error: list[PowerQueryMScriptError] | None = None,
    typed_row_literals: bool = True,
    source_preamble: list[tuple[str, str]] | None = None,
) -> tuple[list[str] | None, list[dict[str, Any]]]:
    """Parse a local query (errors carry ``line``/``column`` when locatable).

    ``typed_row_literals`` (default on, for every round trip and formula bar) lets an equals / not-equals row filter read
    a negative number or a typed #date / #datetime / #time. The Advanced Editor turns it off for a query with no applied
    steps, so such text runs as a script step as it did before.

    ``step_bindings`` (an out-list) receives the let-binding name each returned step came
    from, so callers can follow a step by identity.  See ``_parse_m_query_script`` for the
    supported form.

    ``script_fallback`` says when a script the translator refuses may run as one ``m_script`` step (see
    ``ScriptFallbackMode``). The default ``"legacy"`` is the behaviour every caller without an editor had before.
    ``applied_steps`` are the query's steps the edit would replace: under ``"gated"`` and ``"widened"`` a fallback
    runs only when they are none or exactly one script step. ``script_fallback_error`` (an out-list) receives the
    translator's error when a fallback is returned, so the caller can show it if the engine then refuses the script.
    """
    if script_fallback not in _SCRIPT_FALLBACK_MODES:
        raise ValueError(f"Unknown script fallback mode: {script_fallback!r}")
    if script_fallback in ("gated", "widened") and applied_steps is None:
        raise ValueError("A gated script fallback needs the query's applied steps.")
    trace: list[tuple[Any, ...]] = [("start",)]
    try:
        return _parse_m_query_script(
            script, query_name,
            parameter_names=parameter_names,
            query_functions=query_functions,
            initial_column_types=initial_column_types,
            trace=trace,
            step_bindings=step_bindings,
            typed_row_literals=typed_row_literals,
            source_preamble=source_preamble,
        )
    except PowerQueryMScriptError as exc:
        where = trace[0] if trace else None
        if exc.line is None and where is not None and isinstance(script, str):
            exc.line, exc.column = _locate_m_error(script, where)
        fallback = None
        if script_fallback != "never":
            fallback = _m_script_fallback(
                script, query_name, where, parameter_names, query_functions,
                widen=script_fallback == "widened",
            )
        if fallback is not None:
            if not _script_fallback_allowed(script_fallback, applied_steps):
                raise _refused_script_fallback(exc) from exc
            if step_bindings is not None:
                step_bindings[:] = []
            if script_fallback_error is not None:
                script_fallback_error[:] = [exc]
            return None, fallback
        raise


ScriptFallbackMode = Literal["legacy", "gated", "widened", "never"]
_SCRIPT_FALLBACK_MODES = frozenset({"legacy", "gated", "widened", "never"})
# Appended to the translator's error when a script the translator refuses would have run, but the query has steps.
APPLIED_STEPS_REFUSAL = "Delete the applied steps to run this text as one script."
# FB3: a script step is applied only when a second run gives the same table (a volatile call differs between runs).
VOLATILE_SCRIPT_REFUSAL = "This script gives a different result each time it runs. It cannot be used as an applied step."


def _script_fallback_allowed(mode: str, applied_steps: list[dict[str, Any]] | None) -> bool:
    """The gate: a query with applied steps gets no script step, unless its only step is the script step."""
    if mode == "legacy":
        return True
    if mode == "never":
        return False
    return not applied_steps or script_only_query(applied_steps)


def _refused_script_fallback(exc: PowerQueryMScriptError) -> PowerQueryMScriptError:
    """The translator's error, with its line and column, and the note that applied steps block the script."""
    refused = PowerQueryMScriptError(f"{exc} {APPLIED_STEPS_REFUSAL}")
    refused.line, refused.column = exc.line, exc.column
    return refused


def _m_script_fallback(
    script: str,
    query_name: str,
    where: tuple[Any, ...] | None,
    parameter_names: set[str] | None,
    query_functions: list[dict[str, Any]] | None,
    *,
    widen: bool = False,
) -> list[dict[str, Any]] | None:
    """The one ``m_script`` step that runs a whole script the step editor cannot map (Task 111, m-script-101).

    Only a script whose Source is the current query, whose failure is at a later binding, and that the M engine
    can parse gets it. Scripts with Power Query functions or parameters are not run this way.
    """
    if where is None or where[0] not in ("binding", "validated") or where[1] < 1:
        return None
    if where[0] == "validated" and not widen:  # a type-check refusal runs as a script only in the widened editor
        return None
    if query_functions or parameter_names or not isinstance(script, str):
        return None
    try:
        parts = _m_script_parts(script)
        texts = _script_binding_texts(script)
    except PowerQueryMScriptError:
        return None
    source_name, _inner, _output = parts
    if source_name is None or where[1] >= len(texts):
        return None
    # Only a call to a library function the editor has no mapping for. A function it maps is refused as the editor
    # refuses it (a form it does not write back canonically), so the script stays an editor error.
    failing = texts[where[1]]
    equals_at = _find_top_level_character(failing, "=")
    call = _LIBRARY_CALL.match(failing[equals_at + 1:].strip()) if equals_at >= 0 else None
    if call is None or (call.group(1) in _EDITOR_MAPPED_FUNCTIONS and not widen):
        return None
    if where[0] == "validated" and call.group(1) not in _EDITOR_MAPPED_FUNCTIONS:
        return None
    if call.group(1) not in PBI_LIBRARY_NAMES:  # not a Power Query library function: an error in the script itself
        return None
    from analytics_studio.m_engine.lexer import MSyntaxError
    from analytics_studio.m_engine.parser import parse
    from analytics_studio.m_engine import ast as _A

    try:
        node = parse(script.strip())
    except (MSyntaxError, RecursionError):
        return None
    if not isinstance(node, _A.LetExpr) or not node.bindings or node.bindings[0].name != source_name:
        return None
    body_source = _parse_query_reference_or_none(script, source_name)
    if body_source is None or body_source.casefold() != query_name.strip().casefold():
        return None
    return [{"op": "m_script", "script": script.strip(), "source_binding": source_name}]


_LIBRARY_CALL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\s*\(")
# The library functions the step editor maps (its own dispatch table): a script that calls one of these in a form
# the editor refuses stays refused, and only a call the editor has no mapping for falls back to an m_script step.
_EDITOR_MAPPED_FUNCTIONS = frozenset({
    'Combiner.CombineTextByDelimiter', 'Date.Day', 'Date.From', 'Date.Month', 'Date.Year', 'List.Average',
    'List.Count', 'List.Distinct', 'List.Max', 'List.Median', 'List.Min', 'List.RemoveItems', 'List.Sum',
    'List.Transform', 'Number.Abs', 'Number.From', 'Number.Round', 'Record.Field', 'Replacer.ReplaceText',
    'Replacer.ReplaceValue', 'Splitter.SplitTextByDelimiter', 'Splitter.SplitTextByEachDelimiter', 'Splitter.SplitTextByPositions',
    'Table.AddColumn', 'Table.AddIndexColumn', 'Table.AlternateRows', 'Table.Column', 'Table.Combine',
    'Table.CombineColumns', 'Table.DemoteHeaders', 'Table.Distinct', 'Table.DuplicateColumn',
    'Table.ExpandListColumn', 'Table.FillDown', 'Table.FillUp', 'Table.FirstN', 'Table.FromValue', 'Table.Group',
    'Table.LastN', 'Table.Pivot', 'Table.PromoteHeaders', 'Table.Range', 'Table.RemoveColumns',
    'Table.RemoveLastN', 'Table.RemoveRowsWithErrors', 'Table.RenameColumns', 'Table.ReorderColumns',
    'Table.ReplaceErrorValues', 'Table.ReplaceValue', 'Table.SelectColumns', 'Table.SelectRows',
    'Table.SelectRowsWithErrors', 'Table.Skip', 'Table.Sort',
    'Table.SplitColumn', 'Table.TransformColumnTypes', 'Table.TransformColumns', 'Table.Transpose', 'Table.Unpivot',
    'Table.UnpivotOtherColumns', 'Text.AfterDelimiter', 'Text.BeforeDelimiter', 'Text.BetweenDelimiters',
    'Text.Clean', 'Text.Combine', 'Text.Contains', 'Text.EndsWith', 'Text.From', 'Text.Length', 'Text.Lower',
    'Text.Proper', 'Text.Replace', 'Text.Reverse', 'Text.Split', 'Text.StartsWith', 'Text.Trim', 'Text.Upper',
})


def _script_binding_texts(script: str) -> list[str]:
    """The let bindings of a script as written, the source binding first."""
    clean = _strip_line_comments(script).strip()
    body = clean[3:].strip()
    in_position = _find_last_keyword(body, "in")
    if in_position < 0:
        raise PowerQueryMScriptError("Add an in clause that returns the final step.")
    return [item.strip() for item in _split_let_bindings(body[:in_position].strip().rstrip(",").strip())]


def _parse_query_reference_or_none(script: str, source_name: str) -> str | None:
    """The query named by ``Source = <query>`` (a reference to a query in this query), or None."""
    clean = _strip_line_comments(script).strip()
    body = clean[3:].strip()
    in_position = _find_last_keyword(body, "in")
    if in_position < 0:
        return None
    first = _split_let_bindings(body[:in_position].strip().rstrip(",").strip())
    if not first:
        return None
    equals_at = _find_top_level_character(first[0], "=")
    if equals_at < 0:
        return None
    try:
        return _parse_query_reference(first[0][equals_at + 1:].strip())
    except PowerQueryMScriptError:
        return None


def _failing_step_binding(
    parsed_steps: list[dict[str, Any]],
    positions: list[int],
    parameter_names: set[str],
    query_functions: list[dict[str, Any]],
    initial_column_types: dict[str, str] | None,
) -> int | None:
    """The binding index of the first step whose type check fails: the shortest prefix that the check refuses.

    A step's check depends only on the steps before it, so the first refused prefix ends at the failing step."""
    for count in range(1, len(parsed_steps) + 1):
        try:
            prefix = validate_steps(parsed_steps[:count])
            _validate_m_text_inputs(
                prefix,
                m_script_custom_types=True,
                parameter_names=parameter_names,
                query_functions=query_functions,
                initial_column_types=initial_column_types,
            )
        except (PowerQueryMScriptError, TransformationError):
            return positions[count - 1] if count - 1 < len(positions) else None
    return None


def _m_script_parts(script: str) -> tuple[str | None, list[str], str]:
    """(the source binding name, the bindings after it as written, the output name as written) of a let script."""
    clean = _strip_line_comments(script).strip()
    if not clean[:3].casefold() == "let" or (len(clean) > 3 and clean[3].isalnum()):
        raise PowerQueryMScriptError("A local M query must start with let and finish with in.")
    body = clean[3:].strip()
    in_position = _find_last_keyword(body, "in")
    if in_position < 0:
        raise PowerQueryMScriptError("Add an in clause that returns the final step.")
    bindings = [item.strip() for item in _split_let_bindings(body[:in_position].strip().rstrip(",").strip())]
    if not bindings or any(not item for item in bindings):
        raise PowerQueryMScriptError("The let block contains an empty step.")
    first_equals = _find_top_level_character(bindings[0], "=")
    if first_equals < 0:
        raise PowerQueryMScriptError("Step 1 must use Name = expression.")
    source_name = bindings[0][:first_equals].strip()
    if not _is_regular_identifier(source_name):
        return None, bindings[1:], body[in_position + 2:].strip()
    return source_name, bindings[1:], body[in_position + 2:].strip()


def _locate_m_error(script: str, where: tuple[Any, ...]) -> tuple[int | None, int | None]:
    """Map a parser failure site to a 1-based (line, column) in the original text."""
    masked = _mask_line_comments(script)

    def position(offset: int) -> tuple[int, int]:
        offset = max(0, min(offset, len(script)))
        line = script.count("\n", 0, offset) + 1
        return line, offset - (script.rfind("\n", 0, offset) + 1) + 1

    def first_content(offset: int) -> int:
        while offset < len(masked) and masked[offset].isspace():
            offset += 1
        return offset

    start = first_content(0)
    if where[0] == "start":
        return position(start)
    body_start = start + 3
    in_at = _find_last_keyword(masked[body_start:], "in")
    if in_at < 0:
        return position(len(script.rstrip()))
    in_abs = body_start + in_at
    if where[0] == "in":
        return position(first_content(in_abs + 2))
    if where[0] == "binding":
        spans = _let_binding_spans(masked[body_start:in_abs])
        if 0 <= where[1] < len(spans):
            return position(first_content(body_start + spans[where[1]][0]))
    return None, None


def _parse_m_query_script(
    script: str,
    query_name: str,
    *,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    initial_column_types: dict[str, str] | None = None,
    trace: list[tuple[Any, ...]] | None = None,
    step_bindings: list[str] | None = None,
    typed_row_literals: bool = True,
    source_preamble: list[tuple[str, str]] | None = None,
) -> tuple[list[str] | None, list[dict[str, Any]]]:
    """Parse a local query and return optional Append source names plus its steps.

    ``source_preamble`` (UX2.3) are the generated bindings an Excel or CSV import starts with, (name, M text) each:
    the script must begin with exactly those, and the first step reads the last one.

    Ordinary table queries keep their project-managed source and return
    ``None`` for source names. An Append query may instead begin with the
    bounded ``Table.Combine({#"First", #"Second"})`` source form.
    """
    if not isinstance(script, str) or not script.strip():
        raise PowerQueryMScriptError("Enter a Power Query M script.")
    if len(script) > MAX_M_SCRIPT_LENGTH:
        raise PowerQueryMScriptError(
            f"A local M script may contain at most {MAX_M_SCRIPT_LENGTH:,} characters."
        )
    clean_script = _strip_line_comments(script).strip()
    if not clean_script[:3].casefold() == "let" or (
        len(clean_script) > 3 and clean_script[3].isalnum()
    ):
        raise PowerQueryMScriptError("A local M query must start with let and finish with in.")
    if trace is not None:
        trace[:] = [("in",)]
    body = clean_script[3:].strip()
    in_position = _find_last_keyword(body, "in")
    if in_position < 0:
        raise PowerQueryMScriptError("Add an in clause that returns the final step.")
    binding_text = body[:in_position].strip().rstrip(",").strip()
    output_name = _parse_name(body[in_position + 2:].strip())
    bindings = _split_let_bindings(binding_text)
    if not bindings or any(not item.strip() for item in bindings):
        raise PowerQueryMScriptError("The let block contains an empty step.")

    parsed_steps: list[dict[str, Any]] = []
    parsed_bindings: list[str] = []
    parsed_positions: list[int] = []  # the binding index (Source first) each parsed step came from
    known_parameters = set(parameter_names or set())
    from analytics_studio.query_functions import (
        QueryFunctionError,
        query_function_to_m,
        validate_query_functions,
    )
    try:
        known_functions = validate_query_functions(query_functions or [])
    except QueryFunctionError as exc:
        raise PowerQueryMScriptError(f"Power Query function registry: {exc}") from exc
    functions_by_name = {item["name"]: item for item in known_functions}
    function_names = set(functions_by_name)
    declared_functions: set[str] = set()
    sparse_boundary_helper: str | None = None
    table_step_seen = False
    seen_names: set[str] = set()
    previous_name = ""
    source_query_names: list[str] | None = None
    for index, binding in enumerate(bindings):
        if trace is not None:
            trace[:] = [("binding", index)]
        equals_at = _find_top_level_character(binding, "=")
        if equals_at < 0:
            raise PowerQueryMScriptError(f"Step {index + 1} must use Name = expression.")
        name = _parse_name(binding[:equals_at].strip())
        rhs = binding[equals_at + 1:].strip()
        key = name.casefold()
        if key in seen_names:
            raise PowerQueryMScriptError(f"Step name {name!r} is defined more than once.")
        seen_names.add(key)
        if source_preamble and index < len(source_preamble):
            expected_name, expected_rhs = source_preamble[index]
            if name.casefold() != expected_name.casefold() or _compact_m_whitespace(rhs) != _compact_m_whitespace(expected_rhs):
                raise PowerQueryMScriptError(
                    f"Step {index + 1} must stay {expected_name} = {expected_rhs} (the import source)."
                )
            previous_name = name
            continue
        if index == 0:
            if name.casefold() != "source":
                raise PowerQueryMScriptError("The first let binding must be named Source.")
            source_call = _CALL.fullmatch(rhs)
            if source_call is not None and source_call.group(1) == "Table.Combine":
                source_query_names = _parse_table_combine_source(rhs)
            else:
                source_name = _parse_query_reference(rhs)
                if source_name.casefold() != query_name.strip().casefold():
                    raise PowerQueryMScriptError(
                        f"Source must reference the current query {query_name!r}."
                    )
            previous_name = name
            continue
        if name in functions_by_name:
            if table_step_seen:
                raise PowerQueryMScriptError(
                    "Declare Power Query functions after Source and before table steps."
                )
            if rhs.strip() != query_function_to_m(functions_by_name[name]):
                raise PowerQueryMScriptError(
                    f"The M definition for function {name!r} does not match the staged project definition."
                )
            declared_functions.add(name)
            continue
        if not table_step_seen and _is_sparse_boundary_helper_definition(rhs):
            if sparse_boundary_helper is not None:
                raise PowerQueryMScriptError(
                    "Only one canonical sparse-boundary helper binding is supported."
                )
            if not _is_regular_identifier(name):
                raise PowerQueryMScriptError(
                    "The sparse-boundary helper must use a simple M identifier."
                )
            reserved_helper_names = {
                "source",
                *(parameter.casefold() for parameter in known_parameters),
                *(function_name.casefold() for function_name in functions_by_name),
            }
            if name.casefold() in reserved_helper_names:
                raise PowerQueryMScriptError(
                    f"Sparse-boundary helper name {name!r} conflicts with a query binding."
                )
            sparse_boundary_helper = name
            parsed_steps.append({"op": "m_sparse_boundary_helper", "name": name})
            parsed_bindings.append(name)
            parsed_positions.append(index)
            continue
        if "=>" in rhs:
            raise PowerQueryMScriptError(
                f"Function binding {name!r} is not present in the staged project registry."
            )
        table_step_seen = True
        input_types = _m_column_types_after_steps(
            [
                step for step in parsed_steps
                if step["op"] != "m_sparse_boundary_helper"
            ],
            initial_column_types,
        )
        produced = _parse_table_call(
            rhs,
            previous_name,
            input_types,
            parameter_names=known_parameters,
            query_functions=known_functions,
            sparse_boundary_helper=sparse_boundary_helper,
            typed_row_literals=typed_row_literals,
        )
        parsed_steps.extend(produced)
        parsed_bindings.extend([name] * len(produced))
        parsed_positions.extend([index] * len(produced))
        previous_name = name

    if trace is not None:
        trace[:] = [("in",)]
    if output_name.casefold() != previous_name.casefold():
        raise PowerQueryMScriptError("The in clause must return the last step in this linear query.")
    if trace is not None:
        trace[:] = []
    try:
        validated_steps = validate_steps(parsed_steps)
        try:
            _validate_m_text_inputs(
                validated_steps,
                m_script_custom_types=True,
                parameter_names=known_parameters,
                query_functions=known_functions,
                initial_column_types=initial_column_types,
            )
        except PowerQueryMScriptError:
            if trace is not None:  # the binding that failed, for the widened editor fallback only (FB1 B)
                failing = _failing_step_binding(parsed_steps, parsed_positions, known_parameters, known_functions,
                                                initial_column_types)
                if failing is not None:
                    trace[:] = [("validated", failing)]
            raise
        from analytics_studio.query_functions import function_references
        referenced = function_references(validated_steps, known_functions)
        missing_bindings = referenced - declared_functions
        if missing_bindings:
            raise PowerQueryMScriptError(
                "Declare each referenced Power Query function after Source: "
                + ", ".join(sorted(missing_bindings))
                + "."
            )
        unused_bindings = declared_functions - referenced
        if unused_bindings:
            raise PowerQueryMScriptError(
                "Remove unused Power Query function binding(s): "
                + ", ".join(sorted(unused_bindings))
                + "."
            )
        if sparse_boundary_helper is not None and not any(
            step["op"] in {"remove_sparse_top_rows", "remove_sparse_bottom_rows"}
            for step in validated_steps
        ):
            raise PowerQueryMScriptError(
                f"Remove unused sparse-boundary helper binding {sparse_boundary_helper!r}."
            )
        for step in validated_steps:
            if step["op"] == "add_custom_column":
                step["expression"] = _unwrap_text_from(step["expression"])
        if step_bindings is not None:
            step_bindings[:] = parsed_bindings if len(parsed_bindings) == len(validated_steps) else []
        return source_query_names, validated_steps
    except TransformationError as exc:
        raise PowerQueryMScriptError(str(exc)) from exc


def steps_to_m_script(
    steps: list[dict[str, Any]],
    query_name: str,
    *,
    script_source_name: str | None = None,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    source_query_names: list[str] | None = None,
    initial_column_types: dict[str, str] | None = None,
    step_names: list[str | None] | None = None,
    source_preamble: list[tuple[str, str]] | None = None,
    check_types: bool = True,
) -> str:
    """Render supported saved steps as editable linear M code.

    ``source_preamble`` (UX2.3) replaces the ``Source = <query>`` line by the (name, M text) bindings of an Excel or
    CSV import; the first step then reads the last of them.

    Each step is bound to a Power BI style name ("Removed Columns",
    "Removed Columns1", ...). ``step_names`` optionally supplies the names the
    user gave the steps in the Applied Steps pane (aligned with ``steps``).

    ``source_query_names`` emits a bounded two-query ``Table.Combine`` source
    for saved Append queries. Other query source connectors remain project
    managed and are represented by the current query name.
    """
    validated = validate_steps(steps)
    from analytics_studio.query_functions import (
        QueryFunctionError,
        function_references,
        query_function_to_m,
        validate_query_functions,
    )
    try:
        known_functions = validate_query_functions(query_functions or [])
    except QueryFunctionError as exc:
        raise PowerQueryMScriptError(f"Power Query function registry: {exc}") from exc
    if check_types:  # off only to show a step's formula read only (OI-160)
        _validate_m_text_inputs(
            validated,
            parameter_names=parameter_names,
            query_functions=known_functions,
            initial_column_types=initial_column_types,
        )
    used_functions = function_references(validated, known_functions)
    uses_sparse_boundary = any(
        step["op"] in {"remove_sparse_top_rows", "remove_sparse_bottom_rows"}
        for step in validated
    )
    functions_by_name = {item["name"]: item for item in known_functions}
    missing_functions = used_functions - functions_by_name.keys()
    if missing_functions:
        raise PowerQueryMScriptError(
            "The query calls missing Power Query function(s): "
            + ", ".join(sorted(missing_functions))
            + "."
        )
    script_steps = [step for step in validated if step["op"] == "m_script"]
    if script_steps:
        if any(step["op"] == "m_sparse_boundary_helper" for step in validated) or used_functions or source_query_names:
            raise PowerQueryMScriptError("A script step cannot be combined with sparse-boundary helpers or functions.")
        if len(script_steps) > 1:
            raise PowerQueryMScriptError("A query may hold one script step.")
        script_position = next(i for i, step in enumerate(validated) if step["op"] == "m_script")
        if any(step["op"] != "m_sparse_boundary_helper" for step in validated[:script_position]):
            # the rendered text would not run the steps before it (they are not in the script's bindings)
            raise PowerQueryMScriptError("A script step that follows other steps cannot be shown as M yet.")
        if len(validated) == 1:
            # measured round trip: the editor shows the script as it was typed, with the current query name
            only = script_steps[0]
            return script_with_source_name(only["script"], only["source_binding"], script_source_name or query_name)
    use_preamble = bool(source_preamble) and source_query_names is None and not script_steps
    if use_preamble:
        bindings = [f"    {name} = {rhs}" for name, rhs in source_preamble]
    else:
        if source_query_names is None:
            source = _m_quoted_name(query_name)
        else:
            source_names = _validate_append_source_names(source_query_names)
            source = "Table.Combine({" + ", ".join(
                _m_quoted_name(name) for name in source_names
            ) + "})"
        bindings = [f"    Source = {source}"]
    for function in known_functions:
        if function["name"] in used_functions:
            bindings.append(f"    {function['name']} = {query_function_to_m(function)}")
    helper_steps = [
        step for step in validated if step["op"] == "m_sparse_boundary_helper"
    ]
    reserved_names = {
        "source",
        *(name.casefold() for name in functions_by_name),
        *(name.casefold() for name in (parameter_names or set())),
        *(name.casefold() for name, _rhs in (source_preamble or ()) if use_preamble),
    }
    sparse_boundary_helper_name = (
        helper_steps[0]["name"] if helper_steps else "FilterNullAndWhitespace"
    )
    if sparse_boundary_helper_name.casefold() in reserved_names:
        base_name = sparse_boundary_helper_name
        suffix = 2
        while sparse_boundary_helper_name.casefold() in reserved_names:
            sparse_boundary_helper_name = f"{base_name}{suffix}"
            suffix += 1
    if uses_sparse_boundary:
        bindings.append(
            f"    {sparse_boundary_helper_name} = "
            + _sparse_boundary_helper_definition()
        )
    previous = _m_reference(source_preamble[-1][0]) if use_preamble else "Source"
    table_steps = [
        (index, step) for index, step in enumerate(validated)
        if step["op"] != "m_sparse_boundary_helper"
    ]
    custom_names = [
        step_names[index] if step_names is not None and index < len(step_names) else None
        for index, _step in table_steps
    ]
    script_names: list[str] = []
    for script_step in script_steps:
        _source, inner, _output = _m_script_parts(script_step["script"])
        for item in inner:
            script_names.append(item[:_find_top_level_character(item, "=")].strip())
    generated_names = assign_step_names(
        [step for _index, step in table_steps],
        custom_names=custom_names,
        reserved=[*reserved_names, sparse_boundary_helper_name, *script_names],
    )
    table_step_number = 0
    for index, step in enumerate(validated):
        if step["op"] == "m_sparse_boundary_helper":
            continue
        step_name = generated_names[table_step_number]
        table_step_number += 1
        if step["op"] == "m_script":
            _source, inner, output = _m_script_parts(step["script"])
            bindings.extend(f"    {item}" for item in inner)
            previous = output
            continue
        binding = _m_quoted_name(step_name)
        input_types = _m_column_types_after_steps(
            [
                previous_step for previous_step in validated[:index]
                if previous_step["op"] != "m_sparse_boundary_helper"
            ],
            initial_column_types,
        )
        call = _step_to_m_call(
            previous, step, input_types,
            sparse_boundary_helper_name=sparse_boundary_helper_name,
        )
        bindings.append(f"    {binding} = {call}")
        previous = binding
    return "let\n" + ",\n".join(bindings) + f"\nin\n    {previous}"


def _prefix_step_names(
    steps: list[dict[str, Any]],
    prefix: list[dict[str, Any]],
    step_names: list[str | None] | None,
) -> list[str | None] | None:
    """Align ``step_names`` (one per ``steps`` item) with a prefix that dropped helpers."""
    if step_names is None:
        return None
    kept = [
        step_names[index] if index < len(step_names) else None
        for index, step in enumerate(steps)
        if step["op"] != "m_sparse_boundary_helper" or step in prefix
    ]
    return kept[: len(prefix)]


def step_expression_to_m(
    steps: list[dict[str, Any]],
    query_name: str,
    index: int,
    *,
    script_source_name: str | None = None,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    initial_column_types: dict[str, str] | None = None,
    step_names: list[str | None] | None = None,
    source_preamble: list[tuple[str, str]] | None = None,
    check_types: bool = True,
) -> str:
    """Return one generated table expression without assuming it fits on one line."""
    validated = validate_steps(
        steps, allow_unused_sparse_boundary_helper=True
    )
    if not 0 <= index < len(validated):
        raise PowerQueryMScriptError("The selected step has no generated M binding.")
    selected = validated[index]
    if selected["op"] == "m_script":
        return script_with_source_name(selected["script"], selected["source_binding"], script_source_name or query_name)
    if selected["op"] == "m_sparse_boundary_helper":
        prefix = validated
    else:
        prefix = validated[: index + 1]
        if (
            any(step["op"] == "m_sparse_boundary_helper" for step in prefix)
            and not any(
                step["op"] in {"remove_sparse_top_rows", "remove_sparse_bottom_rows"}
                for step in prefix
            )
        ):
            prefix = [
                step for step in prefix
                if step["op"] != "m_sparse_boundary_helper"
            ]
    script = steps_to_m_script(
        prefix, query_name,
        parameter_names=parameter_names,
        query_functions=query_functions,
        initial_column_types=initial_column_types,
        step_names=_prefix_step_names(validated, prefix, step_names),
        source_preamble=source_preamble,
        check_types=check_types,
    )
    preamble_extra = len(source_preamble) - 1 if source_preamble else 0
    bindings, _output_name = _generated_bindings(script)
    from analytics_studio.query_functions import function_references
    used_function_count = len(
        function_references(prefix, query_functions or [])
    )
    if selected["op"] == "m_sparse_boundary_helper":
        binding_index = 1 + preamble_extra + used_function_count
    else:
        actual_steps_before = sum(
            step["op"] != "m_sparse_boundary_helper" for step in prefix[:-1]
        )
        helper_binding_count = int(any(
            step["op"] in {"remove_sparse_top_rows", "remove_sparse_bottom_rows"}
            for step in prefix
        ))
        binding_index = (
            1 + preamble_extra + used_function_count + helper_binding_count + actual_steps_before
        )
    if not 0 <= binding_index < len(bindings):
        raise PowerQueryMScriptError("The selected step has no generated M binding.")
    binding = bindings[binding_index]
    equals_at = _find_top_level_character(binding, "=")
    if equals_at < 0:
        raise PowerQueryMScriptError("The selected M binding has no expression.")
    return binding[equals_at + 1:].strip()


def replace_step_expression_in_m(
    steps: list[dict[str, Any]],
    query_name: str,
    index: int,
    expression: str,
    *,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    initial_column_types: dict[str, str] | None = None,
    step_names: list[str | None] | None = None,
    source_preamble: list[tuple[str, str]] | None = None,
) -> str:
    """Render a generated query with one selected step expression replaced."""
    validated = validate_steps(
        steps, allow_unused_sparse_boundary_helper=True
    )
    if not 0 <= index < len(validated):
        raise PowerQueryMScriptError("The selected step has no generated M binding.")
    selected = validated[index]
    if selected["op"] == "m_sparse_boundary_helper":
        if _compact_m_whitespace(expression) != _compact_m_whitespace(
            _sparse_boundary_helper_definition()
        ):
            raise PowerQueryMScriptError(
                "The captured sparse-boundary helper has a fixed supported definition."
            )
        return steps_to_m_script(
            validated, query_name,
            parameter_names=parameter_names,
            query_functions=query_functions,
            initial_column_types=initial_column_types,
            step_names=step_names,
            source_preamble=source_preamble,
        )
    prefix = validated[: index + 1]
    if (
        any(step["op"] == "m_sparse_boundary_helper" for step in prefix)
        and not any(
            step["op"] in {"remove_sparse_top_rows", "remove_sparse_bottom_rows"}
            for step in prefix
        )
    ):
        prefix = [
            step for step in prefix if step["op"] != "m_sparse_boundary_helper"
        ]
    script = steps_to_m_script(
        prefix, query_name,
        parameter_names=parameter_names,
        query_functions=query_functions,
        initial_column_types=initial_column_types,
        step_names=_prefix_step_names(validated, prefix, step_names),
        source_preamble=source_preamble,
    )
    bindings, output_name = _generated_bindings(script)
    from analytics_studio.query_functions import function_references
    used_function_count = len(
        function_references(prefix, query_functions or [])
    )
    actual_steps_before = sum(
        step["op"] != "m_sparse_boundary_helper" for step in prefix[:-1]
    )
    helper_binding_count = int(any(
        step["op"] in {"remove_sparse_top_rows", "remove_sparse_bottom_rows"}
        for step in prefix
    ))
    binding_index = (
        1 + (len(source_preamble) - 1 if source_preamble else 0)
        + used_function_count + helper_binding_count + actual_steps_before
    )
    if not 0 <= binding_index < len(bindings):
        raise PowerQueryMScriptError("The selected step has no generated M binding.")
    binding = bindings[binding_index]
    equals_at = _find_top_level_character(binding, "=")
    if equals_at < 0:
        raise PowerQueryMScriptError("The selected M binding has no expression.")
    name = binding[:equals_at].strip()
    bindings[binding_index] = f"{name} = {expression.strip()}"
    edited_script = (
        "let\n"
        + ",\n".join(f"    {item.strip()}" for item in bindings)
        + f"\nin\n    {output_name}"
    )
    helper_definition = _compact_m_whitespace(
        _sparse_boundary_helper_definition()
    )
    helper_binding_index: int | None = None
    for candidate_index, candidate in enumerate(bindings):
        candidate_equals = _find_top_level_character(candidate, "=")
        if (
            candidate_equals >= 0
            and _compact_m_whitespace(candidate[candidate_equals + 1:])
            == helper_definition
        ):
            helper_binding_index = candidate_index
            break
    if helper_binding_index is not None:
        without_helper = [
            candidate
            for candidate_index, candidate in enumerate(bindings)
            if candidate_index != helper_binding_index
        ]
        helper_free_script = (
            "let\n"
            + ",\n".join(f"    {item.strip()}" for item in without_helper)
            + f"\nin\n    {output_name}"
        )
        try:
            parsed_without_helper = parse_m_script(
                helper_free_script, query_name,
                parameter_names=parameter_names,
                query_functions=query_functions,
                initial_column_types=initial_column_types,
                source_preamble=source_preamble,
            )
        except PowerQueryMScriptError:
            pass
        else:
            if not any(
                step["op"] == "m_sparse_boundary_helper"
                for step in parsed_without_helper
            ):
                return helper_free_script
    return edited_script


def _generated_bindings(script: str) -> tuple[list[str], str]:
    clean_script = script.strip()
    body = clean_script[3:].strip()
    in_position = _find_last_keyword(body, "in")
    if in_position < 0:
        raise PowerQueryMScriptError("The generated M query has no in clause.")
    binding_text = body[:in_position].strip().rstrip(",").strip()
    output_reference = body[in_position + 2:].strip()
    return _split_let_bindings(binding_text), output_reference


_COMPATIBILITY_PROBE_NAME = "__PowerQueryMCompatibilityProbe__"
SCRIPT_WITH_OTHER_STEPS_MESSAGE = (
    "A script step with other steps cannot be edited as M yet. Edit the steps in Applied Steps."
)
SCRIPT_SOURCE_MESSAGE = (
    "The first binding of this script must read the current query (Source = the query name)."
)


def script_only_query(steps: list[dict[str, Any]]) -> bool:
    """True when the query is exactly one ``m_script`` step whose source binding is ``Source``."""
    return (
        isinstance(steps, list)
        and len(steps) == 1
        and isinstance(steps[0], dict)
        and steps[0].get("op") == "m_script"
        and steps[0].get("source_binding") == "Source"
    )


def _first_source_reference(script: str, source_binding: str) -> tuple[int, int, str] | None:
    """(start, end, name) of the first binding's expression when it is one plain query reference, else None.

    Offsets index ``script``. Comments are masked for the search only, so a comment beside the reference is kept.
    """
    if not isinstance(script, str):
        return None
    masked = _mask_line_comments(script)
    let_position = _find_keyword(masked, "let")
    if let_position < 0:
        return None
    bindings_start = let_position + len("let")
    in_position = _find_last_keyword(masked[bindings_start:], "in")
    if in_position < 0:
        return None
    bindings = masked[bindings_start:bindings_start + in_position].rstrip().rstrip(",")
    first_comma = _find_top_level_character(bindings, ",")
    first_binding = bindings[:first_comma] if first_comma >= 0 else bindings
    equals = _find_top_level_character(first_binding, "=")
    if equals < 0 or first_binding[:equals].strip() != source_binding:
        return None
    start = bindings_start + equals + 1
    end = bindings_start + len(first_binding)
    while start < end and masked[start].isspace():
        start += 1
    while end > start and masked[end - 1].isspace():
        end -= 1
    reference = masked[start:end]
    if not reference:
        return None
    if _is_regular_identifier(reference):
        return start, end, reference
    try:
        return start, end, _parse_quoted(script[start:end], prefix="#")
    except PowerQueryMScriptError:
        return None


def script_with_source_name(script: str, source_binding: str, query_name: str) -> str:
    """The script with its Source reference set to ``query_name``; only that reference changes.

    A script whose first binding is not a plain query reference is returned unchanged.
    """
    reference = _first_source_reference(script, source_binding)
    if reference is None:
        return script
    start, end, current = reference
    if current == query_name:
        return script
    return script[:start] + _m_quoted_name(query_name) + script[end:]


def _script_only_steps(script_text: str, query_name: str, script_source_name: str | None = None) -> list[dict[str, Any]]:
    """The one step a script-only query gets from the editor text. Checks only; the caller runs the step.

    ``script_source_name`` is the name the Source line must read when the query starts from another query (REF2: the
    parent's current name); None means this query's own name."""
    from analytics_studio.m_script_step import parse_script

    parse_script(script_text, "Source")
    reference = _first_source_reference(script_text, "Source")
    if reference is None:
        raise TransformationError(SCRIPT_SOURCE_MESSAGE)
    expected = query_name if script_source_name is None else script_source_name
    if reference[2] != expected:
        if script_source_name is None:
            raise TransformationError(
                f"The Source line must read this query ({query_name}), not another query."
            )
        raise TransformationError(
            f"The Source line must read the query this one starts from ({expected}), not another query."
        )
    return [{"op": "m_script", "script": script_text.strip(), "source_binding": "Source"}]


def m_compatibility_issues(
    steps: list[dict[str, Any]],
    *,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    initial_column_types: dict[str, str] | None = None,
    query_name: str | None = None,
) -> list[dict[str, Any]]:
    """Report every saved step that cannot round-trip through this local M subset.

    The emitter and parser are the compatibility contract. The per-step probes
    collect all blockers instead of stopping at the first unsupported operation;
    a final full-sequence round trip catches interactions between supported steps.
    ``query_name`` is the query's real name (callers pass it); the probe name is internal.
    """
    validated = validate_steps(steps)
    issues: list[dict[str, Any]] = []
    query_name = query_name or _COMPATIBILITY_PROBE_NAME
    script_index = next((i for i, step in enumerate(validated, 1) if step["op"] == "m_script"), None)
    table_steps = [step for step in validated if step["op"] != "m_sparse_boundary_helper"]
    if script_index is not None and len(table_steps) > 1:
        return [{"step": script_index, "operation": "m_script", "message": SCRIPT_WITH_OTHER_STEPS_MESSAGE}]
    if script_only_query(validated):
        if _first_source_reference(validated[0]["script"], "Source") is None:
            return [{"step": 1, "operation": "m_script", "message": SCRIPT_SOURCE_MESSAGE}]
        return []

    for index, step in enumerate(validated, 1):
        if step["op"] == "m_sparse_boundary_helper":
            continue
        try:
            # Conditional comparisons need the type conversions that precede
            # them in order to retain the M value type in the generated script.
            if step["op"] == "conditional_column" and not issues:
                probe_steps = validated[:index]
                expected_steps = probe_steps
            elif step["op"] == "conditional_column":
                continue
            else:
                probe_steps = [step]
                expected_steps = [step]
            probe_initial_types = (
                initial_column_types
                if len(probe_steps) > 1
                else _m_column_types_after_steps(
                    validated[:index - 1], initial_column_types
                )
            )
            script = steps_to_m_script(
                probe_steps, query_name,
                parameter_names=parameter_names,
                query_functions=query_functions,
                initial_column_types=probe_initial_types,
            )
            parsed = parse_m_script(
                script, query_name,
                parameter_names=parameter_names,
                query_functions=query_functions,
                initial_column_types=probe_initial_types,
            )
            if _probe_canonical_m_steps(parsed) != _probe_canonical_m_steps(expected_steps):
                raise PowerQueryMScriptError(
                    "The editor would change this step while translating it to M."
                )
        except (PowerQueryMScriptError, TransformationError) as exc:
            issues.append({
                "step": index,
                "operation": step["op"],
                "message": str(exc).replace(_COMPATIBILITY_PROBE_NAME, "this query"),
            })

    if not issues and validated:
        try:
            script = steps_to_m_script(
                validated, query_name,
                parameter_names=parameter_names,
                query_functions=query_functions,
                initial_column_types=initial_column_types,
            )
            parsed = parse_m_script(
                script, query_name,
                parameter_names=parameter_names,
                query_functions=query_functions,
                initial_column_types=initial_column_types,
            )
            if _probe_canonical_m_steps(parsed) != _probe_canonical_m_steps(validated):
                raise PowerQueryMScriptError(
                    "The complete sequence would change while translating it to M."
                )
        except (PowerQueryMScriptError, TransformationError) as exc:
            issues.append({
                "step": len(validated),
                "operation": validated[-1]["op"],
                "message": str(exc).replace(_COMPATIBILITY_PROBE_NAME, "this query"),
            })
    return issues


def _canonical_m_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize known local aliases that have equivalent M representations."""
    canonical: list[dict[str, Any]] = []
    for source in validate_steps(steps):
        if source["op"] == "m_sparse_boundary_helper":
            continue
        if source["op"] == "transform_column_types":
            # UX2.3: M text reads back as one convert_type per column, so the one step compares as those.
            canonical.extend(
                {"op": "convert_type", "column": column, "type": canonical_column_type(type_name)}
                for column, type_name in source["columns"]
            )
            continue
        step = dict(source)
        step.pop("cells", None)  # UX24.B4: M text cannot carry the editor's read-the-text-cells mark
        if step["op"] == "sort_rows":
            direction = {"asc": "asc", "desc": "desc"}[step["direction"]]
            step = {
                "op": "sort_rows_by_columns",
                "sorts": [{"column": step["column"], "direction": direction}],
            }
        elif step["op"] == "convert_type":
            step["type"] = canonical_column_type(step["type"])
        elif step["op"] == "replace_value":
            step.setdefault("replacer", "value")
        elif step["op"] == "promote_headers":
            step.setdefault("promote_all_scalars", True)
            step.pop("keep_spaces", None)  # OI-331: M has no word for it (carry_keep_spaces)
        elif step["op"] == "add_custom_column":
            step["expression"] = _unwrap_text_from(step["expression"])
            step.pop("command", None)  # OI-377: M has no word for it (carry_keep_spaces)
        elif step["op"] == "filter_rows_advanced" and len(step["clauses"]) == 1:
            clause = step["clauses"][0]
            simple_filter = {
                "op": "filter_rows",
                "column": clause["column"],
                "operator": clause["operator"],
            }
            if "parameter" in clause:
                simple_filter["parameter"] = clause["parameter"]
            else:
                simple_filter["value"] = clause["value"]
            step = simple_filter
        canonical.append(step)
    return canonical


def carry_keep_spaces(old_steps: list[dict[str, Any]], new_steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Steps read back from M, with the marks M has no word for taken from the steps the text was written from.

    keep_spaces (OI-331): both texts are ``Table.PromoteHeaders``, so the k-th promote step read keeps what the k-th one
    before it had. command (OI-377, the ribbon command of an added column): only a step with the same name, formula and
    type keeps it; a changed step is read as a typed formula."""
    kept = iter([step.get("keep_spaces") for step in old_steps if step.get("op") == "promote_headers"])

    def key(step: dict[str, Any]) -> tuple[Any, ...]:
        return step.get("name"), _unwrap_text_from(step.get("expression", "")), step.get("output_type", "text")

    commands = {key(step): step["command"] for step in old_steps
                if step.get("op") == "add_custom_column" and step.get("command")}
    result = []
    for step in new_steps:
        if step.get("op") == "promote_headers" and next(kept, None):
            step = {**step, "keep_spaces": True}
        elif step.get("op") == "add_custom_column" and key(step) in commands:
            step = {**step, "command": commands[key(step)]}
        result.append(step)
    return result


def _probe_canonical_m_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """_canonical_m_steps for the round-trip probe: a Group By ``m_type`` is not compared.

    UX6.1 CL-006 / CL-020: the writer derives the third element (``type number``) from the input column type when no
    ``m_type`` is stored (Group By after a Changed Type), so the parsed step carries an ``m_type`` the saved step lacks. A
    stored ``m_type`` is always written exactly, so ignoring it here hides no real change; the step itself is untouched.
    """
    result = _canonical_m_steps(steps)
    for step in result:
        if step.get("op") == "group_by":
            step["aggregations"] = [
                {key: value for key, value in aggregate.items() if key != "m_type"}
                for aggregate in step["aggregations"]
            ]
    return result


def canonical_step_op(step: dict[str, Any]) -> str:
    """The op a step is compared by after an edit: equivalent spellings (sort_rows, sort_rows_by_columns) are one op."""
    try:
        canonical = _canonical_m_steps([step])
    except (PowerQueryMScriptError, TransformationError, ValueError, KeyError):
        canonical = []
    return str(canonical[0]["op"]) if canonical else str(step.get("op"))


def canonical_step_content(step: dict[str, Any]) -> dict[str, Any]:
    """The whole canonical step, so a step counts as unchanged only when its content is the same (not just its op)."""
    try:
        canonical = _canonical_m_steps([step])
    except (PowerQueryMScriptError, TransformationError, ValueError, KeyError):
        canonical = []
    return dict(canonical[0]) if canonical else dict(step)


def carry_metadata_after_edit(
    old_steps: list[dict[str, Any]],
    old_metadata: list[dict[str, str]],
    old_bindings: list[str],
    new_steps: list[dict[str, Any]],
    new_bindings: list[str],
) -> list[dict[str, str]]:
    """Names and descriptions after an accepted editor text. The one rule both Advanced Editor entry points use.

    Metadata is padded to the old step count first. Steps follow by binding identity (carry_step_metadata), compared
    by canonical op, so a re-parse that spells a step differently keeps its name. Without binding identity, names
    stay by position only when the steps are the same.
    """
    from analytics_studio.power_query_step_names import carry_step_metadata
    from analytics_studio.transformations import validate_applied_step_metadata

    padded = [dict(item) for item in old_metadata[: len(old_steps)]]
    padded += [{} for _ in range(len(old_steps) - len(padded))]
    old_ops = [canonical_step_op(step) for step in old_steps]
    new_ops = [canonical_step_op(step) for step in new_steps]
    old_contents = [canonical_step_content(step) for step in old_steps]
    new_contents = [canonical_step_content(step) for step in new_steps]
    if len(old_bindings) != len(old_steps) or len(new_bindings) != len(new_steps):
        carried = padded[: len(new_steps)] if old_contents == new_contents else [{} for _ in new_steps]
    else:
        carried = carry_step_metadata(
            old_bindings, old_ops, padded, new_bindings, new_ops,
            old_contents=old_contents, new_contents=new_contents,
        )
    return validate_applied_step_metadata(carried, len(new_steps))


def m_script_matches_steps(
    script: str,
    query_name: str,
    steps: list[dict[str, Any]],
    *,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    source_query_names: list[str] | None = None,
    initial_column_types: dict[str, str] | None = None,
    source_preamble: list[tuple[str, str]] | None = None,
) -> bool:
    """Return whether saved M text safely represents the current local steps."""
    try:
        parsed_sources, parsed = parse_m_query_script(
            script, query_name,
            parameter_names=parameter_names,
            query_functions=query_functions,
            initial_column_types=initial_column_types,
            source_preamble=source_preamble,
        )
        if source_query_names is None:
            sources_match = parsed_sources is None
        else:
            try:
                expected_sources = _validate_append_source_names(source_query_names)
            except PowerQueryMScriptError:
                return False
            sources_match = (
                parsed_sources is not None
                and [name.casefold() for name in parsed_sources]
                == [name.casefold() for name in expected_sources]
            )
        return sources_match and _canonical_m_steps(parsed) == _canonical_m_steps(steps)
    except (PowerQueryMScriptError, TransformationError, TypeError, ValueError):
        return False


def rewrite_m_append_source_names(
    script: str,
    query_name: str,
    steps: list[dict[str, Any]],
    old_source_names: list[str],
    new_source_names: list[str],
    *,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    initial_column_types: dict[str, str] | None = None,
) -> str | None:
    """Rebind a valid authored Append query while preserving its other M text."""
    try:
        old_names = _validate_append_source_names(old_source_names)
        new_names = _validate_append_source_names(new_source_names)
        parsed_names, parsed_steps = parse_m_query_script(
            script,
            query_name,
            parameter_names=parameter_names,
            query_functions=query_functions,
            initial_column_types=initial_column_types,
        )
        if (
            parsed_names is None
            or [name.casefold() for name in parsed_names]
            != [name.casefold() for name in old_names]
            or _canonical_m_steps(parsed_steps) != _canonical_m_steps(steps)
        ):
            return None
        if [name.casefold() for name in old_names] == [
            name.casefold() for name in new_names
        ]:
            return script

        masked = _mask_line_comments(script)
        let_position = _find_keyword(masked, "let")
        if let_position < 0:
            return None
        bindings_start = let_position + len("let")
        in_position = _find_last_keyword(masked[bindings_start:], "in")
        if in_position < 0:
            return None
        bindings_end = bindings_start + in_position
        bindings = masked[bindings_start:bindings_end].rstrip().rstrip(",")
        first_comma = _find_top_level_character(bindings, ",")
        first_binding = bindings[:first_comma] if first_comma >= 0 else bindings
        equals_position = _find_top_level_character(first_binding, "=")
        if equals_position < 0:
            return None
        rhs_position = bindings_start + equals_position + 1
        first_binding_end = bindings_start + len(first_binding)
        while rhs_position < first_binding_end and masked[rhs_position].isspace():
            rhs_position += 1
        while first_binding_end > rhs_position and masked[first_binding_end - 1].isspace():
            first_binding_end -= 1
        source_expression = script[rhs_position:first_binding_end]
        rewritten_source = _rewrite_table_combine_source_names(
            source_expression, old_names, new_names
        )
        if rewritten_source is None:
            return None
        return script[:rhs_position] + rewritten_source + script[first_binding_end:]
    except (PowerQueryMScriptError, TransformationError, TypeError, ValueError):
        return None


def _rewrite_table_combine_source_names(
    expression: str, old_names: list[str], new_names: list[str]
) -> str | None:
    """Replace only Append query tokens, keeping authored comments and spacing."""
    masked = _mask_line_comments(expression)
    try:
        parsed_names = _parse_table_combine_source(masked)
    except PowerQueryMScriptError:
        return None
    if [name.casefold() for name in parsed_names] != [
        name.casefold() for name in old_names
    ]:
        return None
    references = list(re.finditer(r'#"(?:[^"]|"")*"', masked))
    if len(references) != 2:
        return None
    try:
        reference_names = [
            _parse_query_reference(match.group(0)) for match in references
        ]
    except PowerQueryMScriptError:
        return None
    if [name.casefold() for name in reference_names] != [
        name.casefold() for name in old_names
    ]:
        return None

    rewritten = expression
    for match, new_name in reversed(list(zip(references, new_names))):
        rewritten = (
            rewritten[:match.start()]
            + _m_quoted_name(new_name)
            + rewritten[match.end():]
        )
    return rewritten


def _unwrap_text_from(expression: str) -> str:
    match = _CALL.fullmatch(expression.strip())
    if match is not None and match.group(1) == "Text.From":
        arguments = _split_top_level(match.group(2), ",")
        if len(arguments) == 1:
            return arguments[0].strip()
    return expression


def _keep_duplicates_m_expression(previous: str, columns: list[str]) -> str:
    """Build a canonical, order-preserving M expression for Keep Duplicates."""
    row_key_values = ", ".join(
        f"Record.Field(_, {_m_string(column)})" for column in columns
    )
    reference = previous
    return "\n".join([
        "let",
        f"    ExistingColumns = Table.ColumnNames({reference}),",
        "    OrderColumn = List.First(List.Select(",
        '        List.Transform({0..List.Count(ExistingColumns)}, each "__LocalKeepDuplicatesOrder" & Text.From(_)),',
        "        each not List.Contains(ExistingColumns, _))),",
        "    GroupKeyColumn = List.First(List.Select(",
        '        List.Transform({0..List.Count(ExistingColumns)}, each "__LocalKeepDuplicatesKey" & Text.From(_)),',
        "        each not List.Contains(ExistingColumns, _))),",
        "    GroupRowsColumn = List.First(List.Select(",
        '        List.Transform({0..List.Count(ExistingColumns)}, each "__LocalKeepDuplicatesRows" & Text.From(_)),',
        "        each not List.Contains(ExistingColumns, _))),",
        f"    Indexed = Table.AddIndexColumn({reference}, OrderColumn, 0, 1, Int64.Type),",
        "    Keyed = Table.AddColumn(Indexed, GroupKeyColumn, each Text.Combine(",
        f"        List.Transform({{{row_key_values}}}, each if _ = null then \"N:\" else \"T\" & Text.From(Text.Length(_), \"en-US\") & \":\" & _), \"\"), type text),",
        f"    Grouped = Table.Group(Keyed, {{GroupKeyColumn}}, {{{{GroupRowsColumn, each _, type table}}}}, GroupKind.Global, Comparer.Ordinal),",
        "    DuplicateGroups = Table.SelectRows(Grouped, each Table.RowCount(Record.Field(_, GroupRowsColumn)) > 1),",
        "    DuplicateRows = Table.Combine({Table.FirstN(Keyed, 0)} & Table.Column(DuplicateGroups, GroupRowsColumn)),",
        "    Ordered = Table.Sort(DuplicateRows, {{OrderColumn, Order.Ascending}}),",
        "    Result = Table.RemoveColumns(Ordered, {OrderColumn, GroupKeyColumn})",
        "in",
        "    Result",
    ])


def _parse_keep_duplicates_m_expression(
    expression: str, previous_name: str
) -> dict[str, Any]:
    """Accept only the exact generated M shape used by Keep Duplicates."""
    text = expression.strip()
    if not text[:3].casefold() == "let" or (
        len(text) > 3 and text[3].isalnum()
    ):
        raise PowerQueryMScriptError(
            "Only the canonical local Keep Duplicates M expression is supported."
        )
    body = text[3:].strip()
    in_position = _find_keyword(body, "in")
    if in_position < 0:
        raise PowerQueryMScriptError(
            "The Keep Duplicates M expression needs a final in clause."
        )
    binding_text = body[:in_position].strip().rstrip(",").strip()
    output_name = _parse_name(body[in_position + 2:].strip())
    bindings: dict[str, str] = {}
    for binding in _split_let_bindings(binding_text):
        equals_at = _find_top_level_character(binding, "=")
        if equals_at < 0:
            raise PowerQueryMScriptError(
                "Only the canonical local Keep Duplicates M expression is supported."
            )
        name = _parse_name(binding[:equals_at].strip())
        if name in bindings:
            raise PowerQueryMScriptError("The Keep Duplicates M expression repeats a step name.")
        bindings[name] = binding[equals_at + 1:].strip()
    expected_names = [
        "ExistingColumns", "OrderColumn", "GroupKeyColumn", "GroupRowsColumn",
        "Indexed", "Keyed", "Grouped", "DuplicateGroups", "DuplicateRows",
        "Ordered", "Result",
    ]
    if list(bindings) != expected_names or output_name != "Result":
        raise PowerQueryMScriptError(
            "Only the canonical local Keep Duplicates M expression is supported."
        )

    keyed_match = _CALL.fullmatch(bindings["Keyed"])
    if keyed_match is None or keyed_match.group(1) != "Table.AddColumn":
        raise PowerQueryMScriptError(
            "The Keep Duplicates M expression must use the generated composite key."
        )
    keyed_args = _split_top_level(keyed_match.group(2), ",")
    if len(keyed_args) != 4 or keyed_args[0].strip() != "Indexed":
        raise PowerQueryMScriptError(
            "The Keep Duplicates M expression must use the generated composite key."
        )
    try:
        if _parse_name(keyed_args[1]) != "GroupKeyColumn" or keyed_args[3].strip() != "type text":
            raise PowerQueryMScriptError(
                "The Keep Duplicates M expression must use a text composite key."
            )
        key_expression = _parse_each_expression(keyed_args[2])
        combine_match = _CALL.fullmatch(key_expression)
        if combine_match is None or combine_match.group(1) != "Text.Combine":
            raise PowerQueryMScriptError(
                "The Keep Duplicates M expression must encode its composite key."
            )
        combine_args = _split_top_level(combine_match.group(2), ",")
        if len(combine_args) != 2 or _parse_string(combine_args[1]) != "":
            raise PowerQueryMScriptError(
                "The Keep Duplicates M expression must encode its composite key."
            )
        transform_match = _CALL.fullmatch(combine_args[0].strip())
        if transform_match is None or transform_match.group(1) != "List.Transform":
            raise PowerQueryMScriptError(
                "The Keep Duplicates M expression must encode its composite key."
            )
        transform_args = _split_top_level(transform_match.group(2), ",")
        if len(transform_args) != 2:
            raise PowerQueryMScriptError(
                "The Keep Duplicates M expression must encode its composite key."
            )
        columns = []
        for value in _parse_braced_items(transform_args[0]):
            field_match = _CALL.fullmatch(value)
            if field_match is None or field_match.group(1) != "Record.Field":
                raise PowerQueryMScriptError(
                    "The Keep Duplicates M expression must reference literal key columns."
                )
            field_args = _split_top_level(field_match.group(2), ",")
            if len(field_args) != 2 or field_args[0].strip() != "_":
                raise PowerQueryMScriptError(
                    "The Keep Duplicates M expression must reference literal key columns."
                )
            columns.append(_parse_string(field_args[1]))
        if not columns:
            raise PowerQueryMScriptError("Keep Duplicates needs at least one key column.")
        key_value_expression = (
            'each if _ = null then "N:" else '
            '"T" & Text.From(Text.Length(_), "en-US") & ":" & _'
        )
        if _compact_m_whitespace(transform_args[1]) != _compact_m_whitespace(
            key_value_expression
        ):
            raise PowerQueryMScriptError(
                "The Keep Duplicates M expression must distinguish null from empty text keys."
            )
    except PowerQueryMScriptError:
        raise
    except (IndexError, TypeError, ValueError) as exc:
        raise PowerQueryMScriptError(
            "The Keep Duplicates M expression must use literal text key columns."
        ) from exc

    expected = _keep_duplicates_m_expression(_m_reference(previous_name), columns)
    if _compact_m_whitespace(text) != _compact_m_whitespace(expected):
        raise PowerQueryMScriptError(
            "The Keep Duplicates M expression differs from the supported canonical form."
        )
    return {"op": "keep_duplicates", "columns": columns}


def _parse_pivot_aggregation(value: str) -> str | None:
    """Parse the named Pivot aggregates and the one supported nonblank lambda."""
    named = {
        "List.Sum": "sum",
        "List.Average": "average",
        "List.Median": "median",
        "List.Min": "min",
        "List.Max": "max",
        "List.Count": "count_all",
    }
    text = value.strip()
    if text in named:
        return named[text]
    # M identifiers are case-sensitive. The shared row-expression helper is
    # intentionally more permissive for other established local constructs.
    if re.match(r"each\s+", text, re.DOTALL) is None:
        return None

    try:
        expression = _parse_each_expression(text)
        count_call = _CALL.fullmatch(expression)
        if count_call is None or count_call.group(1) != "List.Count":
            return None
        count_args = _split_top_level(count_call.group(2), ",")
        if len(count_args) != 1:
            return None
        remove_call = _CALL.fullmatch(count_args[0].strip())
        if remove_call is None or remove_call.group(1) != "List.RemoveItems":
            return None
        remove_args = _split_top_level(remove_call.group(2), ",")
        if len(remove_args) != 2 or remove_args[0].strip() != "_":
            return None
        removed_values = _parse_braced_items(remove_args[1])
        if (
            len(removed_values) != 2
            or removed_values[0].strip() != "null"
            or _parse_string(removed_values[1]) != ""
        ):
            return None
        return "count_non_blank"
    except PowerQueryMScriptError:
        return None


def _parse_is_earliest_latest_m(rhs: str, previous_name: str) -> dict[str, Any] | None:
    text = rhs.strip()
    if not text.casefold().startswith("let"):
        return None
    pattern = (
        r"^\s*let\s+([a-zA-Z0-9_]+)\s*=\s*List\.(Min|Max)\s*\(\s*"
        r"(#\"(?:[^\"]|\"\")+\"|[a-zA-Z0-9_]+)\s*"
        r"(\[#\"(?:[^\"]|\"\")+\"\]|\[[A-Za-z0-9_]+\])\s*\)\s+in\s+Table\.SelectRows\s*\(\s*"
        r"(#\"(?:[^\"]|\"\")+\"|[a-zA-Z0-9_]+)\s*,\s*each\s+"
        r"(\[#\"(?:[^\"]|\"\")+\"\]|\[[A-Za-z0-9_]+\])\s*=\s*\1\s*\)\s*$"
    )
    m = re.match(pattern, text, re.IGNORECASE | re.DOTALL)
    if not m:
        return None
    var_name, func, list_table, list_col, sel_table, sel_col = m.groups()
    op = "is_earliest" if func.casefold() == "min" else "is_latest"

    def norm_tbl(t: str) -> str:
        if t.startswith('#"') and t.endswith('"'):
            return t[2:-1].replace('""', '"')
        return t

    def norm_col(c: str) -> str:
        if c.startswith('[#"') and c.endswith('"]'):
            return c[3:-2].replace('""', '"')
        return c[1:-1]

    t1 = norm_tbl(list_table)
    t2 = norm_tbl(sel_table)
    c1 = norm_col(list_col)
    c2 = norm_col(sel_col)

    if t1.casefold() != previous_name.casefold() or t2.casefold() != previous_name.casefold():
        return None
    if c1 != c2:
        return None
    return {"op": "filter_rows", "column": c1, "operator": op, "value": ""}


def _parse_table_call(
    rhs: str,
    previous_name: str,
    input_column_types: dict[str, str] | None = None,
    *,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    sparse_boundary_helper: str | None = None,
    typed_row_literals: bool = True,
) -> list[dict[str, Any]]:
    if rhs.strip().casefold().startswith("let"):
        earliest_latest = _parse_is_earliest_latest_m(rhs, previous_name)
        if earliest_latest is not None:
            return [earliest_latest]
        return [_parse_keep_duplicates_m_expression(rhs, previous_name)]
    clean_rhs = rhs.strip()
    if _is_regular_identifier(clean_rhs) or (clean_rhs.startswith('#"') and clean_rhs.endswith('"')):
        try:
            ref_name = _parse_name(clean_rhs)
        except PowerQueryMScriptError:
            pass
        else:
            if ref_name.casefold() == previous_name.casefold():
                return [{"op": "table_pass_through"}]
    match = _CALL.fullmatch(rhs.strip())
    if match is None:
        raise PowerQueryMScriptError("Each applied step must call a supported Table.* function.")
    function = match.group(1)
    arguments = _split_top_level(match.group(2), ",")
    if function == "Table.FromValue":
        from analytics_studio import pq_column_commands as pcc

        column_match = re.search(r'Table\.Column\(\s*[^,]+,\s*("(?:[^"]|"")*")\s*\)', rhs)
        if column_match is not None:  # UX7.3: Transform > Statistics
            column = _parse_string(column_match.group(1))
            for key, statistic in pcc.STATISTICS.items():
                statistic_text = (
                    f"Table.FromValue({pcc.statistic_transform_expression(key, _m_name_reference(previous_name), column)}, "
                    f"[DefaultColumnName = {_m_string(statistic.column_name)}])"
                )
                if _compact_m_whitespace(rhs) == _compact_m_whitespace(statistic_text):
                    return [{"op": "column_statistic", "column": column, "function": key}]
        expected = (
            f"Table.FromValue(Table.RowCount({previous_name}), "
            f"[DefaultColumnName = {_m_string('Count')}])"
        )
        if _compact_m_whitespace(rhs) != _compact_m_whitespace(expected):
            raise PowerQueryMScriptError(
                "Table.FromValue is supported here only for the local Count Rows result table."
            )
        return [{"op": "count_rows"}]
    if function == "Table.ExpandListColumn":
        _expect_count(function, arguments, 2)
        column = _parse_string(arguments[1])
        if not _CALL.fullmatch(arguments[0].strip()) and _parse_name(arguments[0].strip()).casefold() == previous_name.casefold():
            return [{"op": "expand_list_to_rows", "column": column}]  # UX6.3: a List column of a nested source
        return [_parse_split_to_rows(arguments[0], previous_name, column)]
    if not function.startswith("Table."):
        raise PowerQueryMScriptError(f"{function} is not in the supported local M subset.")
    if not arguments or _parse_name(arguments[0].strip()).casefold() != previous_name.casefold():
        raise PowerQueryMScriptError("Each Table.* step must use the preceding step as its input.")
    args = [item.strip() for item in arguments[1:]]

    if function == "Table.Transpose":
        _expect_count(function, args, 0)
        return [{"op": "transpose_table"}]
    if function == "Table.ReverseRows":
        _expect_count(function, args, 0)
        return [{"op": "reverse_rows"}]
    if function == "Table.RemoveColumns":
        _expect_count(function, args, 1)
        return [{"op": "remove_column", "column": column} for column in _parse_string_list(args[0])]
    if function == "Table.RemoveRowsWithErrors":
        if len(args) not in {0, 1}:
            raise PowerQueryMScriptError(
                "Table.RemoveRowsWithErrors accepts a table and an optional column list."
            )
        step: dict[str, Any] = {"op": "remove_rows_with_errors"}
        if len(args) == 1 and args[0].strip() != "null":
            # An empty list {} means no columns (Power BI); omitting the argument means all columns.
            step["columns"] = [_parse_string(item) for item in _parse_braced_items(args[0])]
        return [step]
    if function == "Table.SelectRowsWithErrors":
        if len(args) not in {0, 1}:
            raise PowerQueryMScriptError(
                "Table.SelectRowsWithErrors accepts a table and an optional column list."
            )
        step = {"op": "keep_rows_with_errors"}
        if len(args) == 1 and args[0].strip() != "null":
            # An empty list {} means no columns (Power BI); omitting the argument means all columns.
            step["columns"] = [_parse_string(item) for item in _parse_braced_items(args[0])]
        return [step]
    if function == "Table.ReplaceErrorValues":
        _expect_count(function, args, 1)
        replacements = _parse_replace_error_pairs(args[0])
        return [{"op": "replace_error_values", "replacements": replacements}]
    if function == "Table.SelectColumns":
        _expect_count(function, args, 1)
        return [{"op": "keep_columns", "columns": _parse_string_list(args[0])}]
    if function == "Table.RenameColumns":
        _expect_count(function, args, 1)
        pairs = _parse_rename_pairs(args[0])
        return [{"op": "rename_column", "column": old, "new_name": new} for old, new in pairs]
    if function == "Table.SplitColumn":
        return [_parse_split_column(args, previous_name)]
    if function == "Table.CombineColumns":
        _expect_count(function, args, 3)
        combiner_match = _CALL.fullmatch(args[1])
        if combiner_match is None or combiner_match.group(1) != "Combiner.CombineTextByDelimiter":
            raise PowerQueryMScriptError(
                "Table.CombineColumns supports Combiner.CombineTextByDelimiter only."
            )
        combiner_args = _split_top_level(combiner_match.group(2), ",")
        if len(combiner_args) != 2 or combiner_args[1].strip() != "QuoteStyle.None":
            raise PowerQueryMScriptError(
                "Merged text must use QuoteStyle.None to match the local text engine."
            )
        return [{
            "op": "merge_columns",
            "columns": _parse_string_list(args[0]),
            "separator": _parse_string(combiner_args[0]),
            "new_name": _parse_string(args[2]),
        }]
    if function == "Table.SelectRows":
        _expect_count(function, args, 1)
        predicate = _parse_each_expression(args[0])
        if _compact_m_whitespace(predicate) == (
            'notList.IsEmpty(List.RemoveMatchingItems(Record.FieldValues(_),{null,""}))'
        ):
            return [{"op": "remove_blank_rows"}]
        from analytics_studio import pq_date_filters as pdf

        clock_filter = pdf.parse(predicate)
        if clock_filter is not None:  # UX7.3 D
            return [{"op": "date_clock_filter", "column": clock_filter[1], "filter": clock_filter[0], "count": clock_filter[2]}]
        return _parse_row_filter(
            predicate, parameter_names=parameter_names, column_types=input_column_types,
            typed_row_literals=typed_row_literals,
        )
    if function == "Table.AddColumn":
        if len(args) not in {2, 3}:
            raise PowerQueryMScriptError("Table.AddColumn accepts a name, each expression, and optional type.")
        name = _parse_string(args[0])
        function_names = {item["name"] for item in (query_functions or [])}
        expression = _parse_each(
            args[1],
            parameter_names=parameter_names,
            function_names=function_names,
        )
        try:
            tree = compile_expression(
                expression,
                allowed_symbols=parameter_names,
                function_names=function_names,
            )
        except ExpressionError:
            tree = None  # only the M engine runs this formula (_parse_each checked it)
        output_type = "text"
        if len(args) == 3:
            declared_type = _parse_type(args[2])
            if declared_type == "time":
                raise PowerQueryMScriptError(
                    "Custom columns do not support Time output annotations in the local type model."
                )
            output_type = declared_type
        elif tree is not None and _mixed_branch_type(tree, dict(input_column_types or {}), None) == "any":
            output_type = "any"  # OI-009: no type written and branches of different kinds
        conditional = (
            None if tree is None or output_type != "text"  # a Conditional Column is text; a typed formula stays a custom column
            else _parse_m_conditional_column(name, tree, input_column_types or {})
        )
        if conditional is not None:
            return [conditional]
        if tree is not None and _m_has_text_predicate(tree):
            raise PowerQueryMScriptError(
                "Text predicates in custom columns require a supported null guard "
                "and a literal search value."
            )
        step = {"op": "add_custom_column", "name": name, "expression": expression}
        if output_type != "text":
            step["output_type"] = output_type
        return [step]
    if function == "Table.TransformColumnTypes":
        if len(args) not in {1, 2}:
            raise PowerQueryMScriptError("Table.TransformColumnTypes accepts a type list and optional locale.")
        steps = []
        culture = _parse_string(args[1]) if len(args) == 2 else None
        typed_columns = _parse_typed_columns(args[0])
        if culture is None and len(typed_columns) >= 2:
            # UX2.3: one Changed Type with several columns stays one step (it is how the app writes it).
            return [{
                "op": "transform_column_types",
                "columns": [[column, _parse_type(type_expr)] for column, type_expr in typed_columns],
            }]
        for column, type_expr in typed_columns:
            target_type = _parse_type(type_expr)
            if culture is None:
                steps.append({"op": "convert_type", "column": column, "type": target_type})
                continue
            if target_type not in _M_LOCALE_TYPES:
                # OI-048: the words the menus use, not the M type name
                label = {"fixed_decimal": "Fixed decimal number", "percentage": "Percentage"}.get(target_type)
                named = f"Change Type Using Locale to {label} is not available yet. " if label else ""
                raise PowerQueryMScriptError(
                    named + "Using Locale works only for Whole number, Decimal number, Date, Date/Time and Time."
                )
            steps.append({
                "op": "convert_type_using_locale",
                "column": column,
                "type": target_type,
                "culture": culture,
            })
        return steps
    if function == "Table.Group":
        if len(args) not in {2, 3}:
            raise PowerQueryMScriptError(
                "Table.Group accepts key columns, aggregate columns, and optional group kind."
            )
        if len(args) == 3:
            if args[2] != "GroupKind.Global":
                raise PowerQueryMScriptError(
                    "The local grouping engine supports only the default global group kind."
                )
        columns = _parse_string_list(args[0])
        aggregations = _parse_group_aggregations(args[1])
        return [{"op": "group_by", "columns": columns, "aggregations": aggregations}]
    if function == "Table.Unpivot":
        _expect_count(function, args, 3)
        return [{
            "op": "unpivot_columns",
            "columns": _parse_string_list(args[0]),
            "attribute_name": _parse_string(args[1]),
            "value_name": _parse_string(args[2]),
        }]
    if function == "Table.UnpivotOtherColumns":
        _expect_count(function, args, 3)
        return [{
            "op": "unpivot_other_columns",
            "columns": _parse_string_list(args[0]),
            "attribute_name": _parse_string(args[1]),
            "value_name": _parse_string(args[2]),
        }]
    if function == "Table.Pivot":
        if len(args) not in {3, 4}:
            raise PowerQueryMScriptError(
                "Table.Pivot accepts pivot values, attribute and value columns, and an optional aggregation."
            )
        attribute_column = _parse_string(args[1])
        _validate_dynamic_pivot_values(args[0], previous_name, attribute_column)
        aggregation = "none"
        if len(args) == 4:
            aggregation = _parse_pivot_aggregation(args[3]) or ""
            if not aggregation:
                raise PowerQueryMScriptError(
                    "The local pivot supports List.Sum, List.Average, List.Median, "
                    "List.Min, List.Max, List.Count, or the canonical nonblank-count lambda aggregation."
                )
        return [{
            "op": "pivot_column",
            "attribute_column": attribute_column,
            "value_column": _parse_string(args[2]),
            "aggregation": aggregation,
        }]
    if function == "Table.Sort":
        _expect_count(function, args, 1)
        return [{"op": "sort_rows_by_columns", "sorts": _parse_sort_criteria(args[0])}]
    if function == "Table.Distinct":
        if len(args) > 1:
            raise PowerQueryMScriptError("Table.Distinct accepts an optional key-column list.")
        return [{"op": "remove_duplicates", **({"columns": _parse_string_list(args[0])} if args else {})}]
    if function == "Table.FirstN":
        _expect_count(function, args, 1)
        return [{"op": "keep_top_rows", "count": _parse_nonnegative_integer(args[0])}]
    if function == "Table.Skip":
        _expect_count(function, args, 1)
        if sparse_boundary_helper and _is_sparse_boundary_predicate(
            args[0], sparse_boundary_helper
        ):
            return [{"op": "remove_sparse_top_rows"}]
        if _looks_like_sparse_boundary_predicate(args[0]):
            raise PowerQueryMScriptError(
                "This Table.Skip predicate is outside the captured local M subset."
            )
        return [{"op": "remove_top_rows", "count": _parse_nonnegative_integer(args[0])}]
    if function == "Table.RemoveLastN":
        if len(args) > 1:
            raise PowerQueryMScriptError(
                "Table.RemoveLastN supports a numeric count or the captured sparse-boundary predicate."
            )
        if args and sparse_boundary_helper and _is_sparse_boundary_predicate(
            args[0], sparse_boundary_helper
        ):
            return [{"op": "remove_sparse_bottom_rows"}]
        if args and _looks_like_sparse_boundary_predicate(args[0]):
            raise PowerQueryMScriptError(
                "This Table.RemoveLastN predicate is outside the captured local M subset."
            )
        return [{
            "op": "remove_bottom_rows",
            "count": _parse_nonnegative_integer(args[0]) if args else 1,
        }]
    if function == "Table.LastN":
        _expect_count(function, args, 1)
        return [{"op": "keep_bottom_rows", "count": _parse_nonnegative_integer(args[0])}]
    if function == "Table.Range":
        if len(args) not in {1, 2}:
            raise PowerQueryMScriptError(
                "Table.Range accepts an offset and an optional row count."
            )
        offset = _parse_nonnegative_integer(args[0])
        if offset >= max_row_count():
            raise PowerQueryMScriptError(
                f"Table.Range offset must be less than {max_row_count():,} in the local row engine."
            )
        if len(args) == 1 or args[1].casefold() == "null":
            # OI-690: all the rest, however long a query result is: no count to run into the import limit.
            return [{"op": "remove_top_rows", "count": offset}]
        return [{"op": "keep_range_rows", "first_row": offset + 1, "count": _parse_nonnegative_integer(args[1])}]
    if function == "Table.AlternateRows":
        _expect_count(function, args, 3)
        offset = _parse_nonnegative_integer(args[0])
        remove_count = _parse_nonnegative_integer(args[1])
        keep_count = _parse_nonnegative_integer(args[2])
        if offset >= max_row_count():
            raise PowerQueryMScriptError(
                f"Table.AlternateRows offset must be less than {max_row_count():,} in the local row engine."
            )
        return [{
            "op": "remove_alternate_rows",
            "first_row_to_remove": offset + 1,
            "remove_count": remove_count,
            "keep_count": keep_count,
        }]
    if function == "Table.ReplaceValue":
        _expect_count(function, args, 4)
        old_value = _parse_m_literal(args[0])
        replacement = _parse_m_literal(args[1])
        replacer_arg = args[2].strip()
        if replacer_arg not in {"Replacer.ReplaceValue", "Replacer.ReplaceText"}:
            raise PowerQueryMScriptError("Only Replacer.ReplaceValue and Replacer.ReplaceText are supported by Table.ReplaceValue.")
        replacer = "text" if replacer_arg == "Replacer.ReplaceText" else "value"
        return [{
            "op": "replace_value", "column": column,
            "value": old_value, "replacement": replacement,
            "replacer": replacer,
        } for column in _parse_string_list(args[3])]
    if function == "Table.TransformColumns":
        _expect_count(function, args, 1)
        operation_map = {
            "Text.Trim": "trim_text", "Text.Clean": "clean_text",
            "Text.Lower": "lowercase_text", "Text.Upper": "uppercase_text",
            "Text.Proper": "proper_case_text", "Text.Reverse": "reverse_text",
        }
        steps = []
        for transform in _parse_transform_list(args[0]):
            column, operation_expression = transform[:2]
            extract = _EXTRACT_LIST_VALUES.fullmatch(operation_expression.strip())
            if extract is not None and len(transform) in {2, 3}:  # UX6.3: List column, Extract Values
                steps.append({"op": "extract_list_values", "column": column, "delimiter": _parse_string(extract.group(1))})
                continue
            if operation_expression in operation_map:
                if len(transform) == 3 and _parse_type(transform[2]) != "text":
                    raise PowerQueryMScriptError(
                        "The local text transforms return text; a non-text output type declaration "
                        "cannot be preserved."
                    )
                steps.append({"op": operation_map[operation_expression], "column": column})
                continue
            column_function = _parse_column_function_transform(column, operation_expression, transform[2:])
            if column_function is not None:
                steps.append(column_function)
                continue
            steps.append(_parse_delimiter_transform(column, operation_expression, transform[2:]))
        return steps
    if function == "Table.ReorderColumns":
        _expect_count(function, args, 1)
        return [{"op": "reorder_columns", "columns": _parse_string_list(args[0])}]
    if function == "Table.PromoteHeaders":
        if args and not (
            len(args) == 1
            and _compact_m_whitespace(args[0]) == "[PromoteAllScalars=true]"
        ):
            raise PowerQueryMScriptError(
                "Table.PromoteHeaders supports no options or only [PromoteAllScalars=true]."
            )
        return [{"op": "promote_headers", "promote_all_scalars": bool(args)}]
    if function == "Table.DemoteHeaders":
        _expect_count(function, args, 0)
        return [{"op": "demote_headers"}]
    if function == "Table.AddIndexColumn":
        if len(args) not in {1, 2, 3, 4}:
            raise PowerQueryMScriptError("Table.AddIndexColumn accepts a name, optional start, increment, and type.")
        name = _parse_string(args[0])
        start = _parse_nonnegative_or_signed_integer(args[1]) if len(args) > 1 else 0
        increment = _parse_nonnegative_or_signed_integer(args[2]) if len(args) > 2 else 1
        if len(args) == 4 and _parse_type(args[3]) != "whole_number":
            raise PowerQueryMScriptError("The local index column must use Int64.Type.")
        return [{"op": "add_index_column", "new_name": name, "start": start, "increment": increment}]
    if function in {"Table.ExpandRecordColumn", "Table.ExpandTableColumn"}:  # UX6.3
        if len(args) not in {2, 3}:
            raise PowerQueryMScriptError(f"{function} accepts a column, its field names and optional new names.")
        fields = _parse_string_list(args[1])
        new_names = _parse_string_list(args[2]) if len(args) == 3 else list(fields)
        return [{
            "op": "expand_record_column" if function == "Table.ExpandRecordColumn" else "expand_table_column",
            "column": _parse_string(args[0]), "fields": fields, "new_names": new_names,
        }]
    if function == "Table.DuplicateColumn":
        _expect_count(function, args, 2)
        return [{"op": "duplicate_column", "column": _parse_string(args[0]), "new_name": _parse_string(args[1])}]
    if function == "Table.FillDown":
        _expect_count(function, args, 1)
        return [{"op": "fill_down", "columns": _parse_string_list(args[0])}]
    if function == "Table.FillUp":
        _expect_count(function, args, 1)
        return [{"op": "fill_up", "columns": _parse_string_list(args[0])}]

    raise PowerQueryMScriptError(f"{function} is not in the supported local M subset.")


_M_NUMERIC_TYPES = {"whole_number", "decimal_number", "number", "currency"}
_M_TEXT_PREDICATES = {
    "Text.Contains": "contains",
    "Text.StartsWith": "begins_with",
    "Text.EndsWith": "ends_with",
}


def _parse_m_conditional_column(
    name: str,
    tree: tuple[Any, ...],
    input_column_types: dict[str, str],
) -> dict[str, Any] | None:
    """Translate a simple M if-chain to the local ordered-rule step shape."""
    if tree[0] != "if":
        return None
    clauses: list[dict[str, str]] = []
    current = tree
    while current[0] == "if":
        predicate = _parse_m_conditional_predicate(
            current[1], input_column_types
        )
        output = _parse_m_conditional_output(current[2])
        if predicate is None and _m_has_text_predicate(current[1]):
            raise PowerQueryMScriptError(
                "Text conditional predicates require a supported null guard and a literal search value."
            )
        if predicate is None or output is None:
            return None
        clauses.append({**predicate, **output})
        current = current[3]
    else_output = _parse_m_conditional_output(current)
    if not clauses or else_output is None:
        return None
    return {
        "op": "conditional_column",
        "name": name,
        "clauses": clauses,
        "else_value": else_output["output"],
        "else_kind": else_output["output_kind"],
    }


def _m_has_text_predicate(node: tuple[Any, ...]) -> bool:
    """Return whether an expression contains one of the nullable text predicates."""
    if node[0] == "call" and node[1] in _M_TEXT_PREDICATES:
        return True
    return any(
        _m_has_text_predicate(child)
        for child in node[1:]
        if isinstance(child, tuple) and child and isinstance(child[0], str)
    )


def _parse_m_conditional_predicate(
    node: tuple[Any, ...], input_column_types: dict[str, str]
) -> dict[str, str] | None:
    if node[0] == "if":
        guard_column = _m_conditional_null_guard(node[1])
        when_null, when_nonnull = node[2], node[3]
        if guard_column is None or when_null[0] != "literal" or not isinstance(when_null[1], bool):
            return None
        negative = (
            when_nonnull[0] == "unary"
            and when_nonnull[1] == "not"
            and when_nonnull[2][0] == "call"
        )
        call = when_nonnull[2] if negative else when_nonnull
        if call[0] != "call" or call[1] not in _M_TEXT_PREDICATES:
            return None
        arguments = call[2]
        if len(arguments) != 2 or arguments[0][0] != "field":
            return None
        column = arguments[0][1]
        if column.casefold() != guard_column.casefold():
            raise PowerQueryMScriptError(
                "A conditional text predicate's null guard must check the same column it reads."
            )
        value = arguments[1]
        if value[0] == "field":
            raise PowerQueryMScriptError(
                "Text conditional predicates in the supported M subset require a literal text search value."
            )
        elif value[0] == "literal" and isinstance(value[1], str):
            test_value, test_kind = value[1], "value"
        else:
            return None
        if _m_conditional_column_type(input_column_types, column) != "text":
            raise PowerQueryMScriptError(
                "Text conditional rules require a text-typed input column."
            )
        empty_input_matches = test_value == ""
        expected_null_result = empty_input_matches != negative
        if when_null[1] != expected_null_result:
            raise PowerQueryMScriptError(
                "A conditional text predicate's null guard must preserve blank-row behavior."
            )
        operator = _M_TEXT_PREDICATES[call[1]]
        if negative:
            operator = {
                "contains": "does_not_contain",
                "begins_with": "does_not_begin_with",
                "ends_with": "does_not_end_with",
            }[operator]
        return {
            "column": column,
            "operator": operator,
            "test_value": test_value,
            "test_value_kind": test_kind,
        }

    if node[0] == "call" and node[1] in _M_TEXT_PREDICATES:
        # A bare M if cannot use the nullable logical result for a Null input,
        # so accept only the explicit guard handled above.
        return None
    if (
        node[0] == "unary"
        and node[1] == "not"
        and node[2][0] == "call"
        and node[2][1] in _M_TEXT_PREDICATES
    ):
        return None
    if node[0] != "binary" or node[1] not in {"=", "<>", ">", ">=", "<", "<="}:
        return None

    operator = {
        "=": "equals", "<>": "not_equals", ">": "greater_than",
        ">=": "greater_than_or_equal", "<": "less_than",
        "<=": "less_than_or_equal",
    }[node[1]]
    left, right = node[2], node[3]
    if left[0] == "literal" and right[0] == "field":
        left, right = right, left
        operator = {
            "greater_than": "less_than",
            "greater_than_or_equal": "less_than_or_equal",
            "less_than": "greater_than",
            "less_than_or_equal": "greater_than_or_equal",
        }.get(operator, operator)
    if left[0] != "field" or right[0] not in {"field", "literal"}:
        return None
    column = left[1]
    left_type = _m_conditional_column_type(input_column_types, column)
    if right[0] == "field":
        test_value, test_kind = right[1], "column"
        right_type = _m_conditional_column_type(input_column_types, test_value)
    else:
        literal = right[1]
        if literal is None:
            test_value, test_kind, right_type = "", "null", "null"
        else:
            try:
                test_value = expression_value_to_text(literal)
            except ExpressionError as exc:
                raise PowerQueryMScriptError(str(exc)) from exc
            test_kind = "value"
            right_type = _m_conditional_literal_type(literal)

    if operator in {"greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal"}:
        if left_type not in _M_NUMERIC_TYPES or right_type not in _M_NUMERIC_TYPES:
            raise PowerQueryMScriptError(
                "Ordered conditional M comparisons are supported only for numeric columns "
                "after an explicit numeric type conversion."
            )
    elif left_type != right_type and right_type != "null" and not (
        left_type in _M_NUMERIC_TYPES and right_type in _M_NUMERIC_TYPES
    ):
        raise PowerQueryMScriptError(
            "A conditional comparison must use matching M input and comparison types."
        )
    return {
        "column": column,
        "operator": operator,
        "test_value": test_value,
        "test_value_kind": test_kind,
    }


def _m_conditional_null_guard(node: tuple[Any, ...]) -> str | None:
    if (
        node[0] == "binary"
        and node[1] == "="
        and node[2][0] == "field"
        and node[3] == ("literal", None)
    ):
        return node[2][1]
    if (
        node[0] == "binary"
        and node[1] == "="
        and node[2] == ("literal", None)
        and node[3][0] == "field"
    ):
        return node[3][1]
    return None


def _parse_m_conditional_output(node: tuple[Any, ...]) -> dict[str, str] | None:
    if node[0] == "call" and node[1] == "Text.From" and len(node[2]) == 1:
        node = node[2][0]
    if node[0] == "field":
        return {"output": node[1], "output_kind": "column"}
    if node[0] == "literal":
        try:
            value = expression_value_to_text(node[1])
        except ExpressionError as exc:
            raise PowerQueryMScriptError(str(exc)) from exc
        return {"output": value, "output_kind": "value"}
    return None


def _m_conditional_column_type(
    column_types: dict[str, str], column: str
) -> str:
    actual = next(
        (name for name in column_types if name.casefold() == column.casefold()),
        None,
    )
    return canonical_column_type(column_types.get(actual, "text"))


def _m_conditional_literal_type(value: Any) -> str:
    if isinstance(value, str):
        return "text"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, Decimal):
        return "decimal_number"
    return "unknown"


def _m_conditional_column_call(
    previous: str,
    step: dict[str, Any],
    input_column_types: dict[str, str],
) -> str:
    comparisons = {
        "equals": "=", "not_equals": "<>",
        "greater_than": ">", "greater_than_or_equal": ">=",
        "less_than": "<", "less_than_or_equal": "<=",
    }

    def comparison_value(value: str, kind: str, column_type: str) -> str:
        if kind == "null":
            return "null"
        if kind == "column":
            return _m_field(value)
        if column_type in _M_NUMERIC_TYPES:
            try:
                number = Decimal(value)
            except Exception as exc:
                raise PowerQueryMScriptError(
                    "A numeric conditional rule needs a valid numeric comparison value."
                ) from exc
            if not number.is_finite():
                raise PowerQueryMScriptError(
                    "A numeric conditional rule needs a finite comparison value."
                )
            return str(number)
        if column_type == "boolean":
            normalized = value.casefold()
            if normalized not in {"true", "false"}:
                raise PowerQueryMScriptError(
                    "A Boolean conditional rule needs true or false as its comparison value."
                )
            return normalized
        if column_type == "text":
            return _m_string(value)
        raise PowerQueryMScriptError(
            "Conditional M rules support text, Boolean, and numeric comparison columns only."
        )

    def predicate(clause: dict[str, str]) -> str:
        column = clause["column"]
        column_type = _m_conditional_column_type(input_column_types, column)
        operator = clause["operator"]
        if operator in comparisons:
            right_type = (
                _m_conditional_column_type(input_column_types, clause["test_value"])
                if clause["test_value_kind"] == "column"
                else "null"
                if clause["test_value_kind"] == "null"
                else column_type
            )
            if operator in {
                "greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal",
            } and (column_type not in _M_NUMERIC_TYPES or right_type not in _M_NUMERIC_TYPES):
                raise PowerQueryMScriptError(
                    "Ordered conditional rules require numeric type conversions before the rule."
                )
            if operator in {"equals", "not_equals"} and (
                column_type != right_type
                and right_type != "null"
                and not (column_type in _M_NUMERIC_TYPES and right_type in _M_NUMERIC_TYPES)
            ):
                raise PowerQueryMScriptError(
                    "A conditional comparison must use matching M input and comparison types."
                )
            right = comparison_value(
                clause["test_value"], clause["test_value_kind"], column_type
            )
            return f"{_m_field(column)} {comparisons[operator]} {right}"
        if operator not in {
            "contains", "does_not_contain", "begins_with", "does_not_begin_with",
            "ends_with", "does_not_end_with",
        }:
            raise PowerQueryMScriptError(
                f"Conditional operator {operator!r} cannot be represented as M."
            )
        if column_type != "text":
            raise PowerQueryMScriptError(
                "Text conditional rules require a text-typed column."
            )
        function = {
            "contains": "Text.Contains", "does_not_contain": "Text.Contains",
            "begins_with": "Text.StartsWith", "does_not_begin_with": "Text.StartsWith",
            "ends_with": "Text.EndsWith", "does_not_end_with": "Text.EndsWith",
        }[operator]
        if clause["test_value_kind"] == "column":
            raise PowerQueryMScriptError(
                "Text conditional predicates in the supported M subset require a literal text search value."
            )
        value = _m_string(clause["test_value"])
        negative = operator.startswith("does_not_")
        empty_input_matches = clause["test_value"] == ""
        null_result = str(empty_input_matches != negative).lower()
        call = f"{function}({_m_field(column)}, {value})"
        result = f"not {call}" if negative else call
        return f"(if {_m_field(column)} = null then {null_result} else {result})"

    def output(value: str, kind: str) -> str:
        # Power BI writes a text literal bare ("five"); a column is bare only
        # when it is already text, otherwise it needs Text.From for the text result.
        if kind != "column":
            return _m_string(value)
        if _m_conditional_column_type(input_column_types, value) == "text":
            return _m_field(value)
        return f"Text.From({_m_field(value)})"

    expression = output(step["else_value"], step["else_kind"])
    for clause in reversed(step["clauses"]):
        expression = (
            f"if {predicate(clause)} then "
            f"{output(clause['output'], clause['output_kind'])} else {expression}"
        )
    return (
        f"Table.AddColumn({previous}, {_m_string(step['name'])}, "
        f"each {expression}, type text)"
    )


def _parse_row_predicate(
    expression: str, *, parameter_names: set[str] | None = None
) -> tuple[str, str, Any]:
    try:
        tree = compile_expression(
            _decode_m_expression_literals(expression),
            allowed_symbols=parameter_names,
        )
    except ExpressionError as exc:
        raise PowerQueryMScriptError(f"Unsupported row filter: {exc}") from exc
    return _parse_row_predicate_tree(tree)


def _parse_date_m_predicate(pred_str: str) -> tuple[str, str, str] | None:
    pattern = (
        r"^\s*(\[#\"(?:[^\"]|\"\")+\"\]|\[[A-Za-z0-9_]+\])\s*"
        r"(<|<=|>|>=|=)\s*"
        r"(#(?:date|datetime)\s*\(\s*\d+\s*,\s*\d+\s*,\s*\d+"
        r"(?:\s*,\s*\d+\s*,\s*\d+\s*,\s*\d+)?\s*\))\s*$"
    )
    m = re.match(pattern, pred_str.strip())
    if not m:
        return None
    raw_col, op_sym, raw_val = m.groups()
    if raw_col.startswith('[#"') and raw_col.endswith('"]'):
        col = raw_col[3:-2].replace('""', '"')
    else:
        col = raw_col[1:-1]

    val_m = re.fullmatch(
        r"#(date|datetime)\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)"
        r"(?:\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+))?\s*\)",
        raw_val.strip(),
    )
    if not val_m:
        return None
    kind, y, mo, d, h, mi, s = val_m.groups()
    if kind == "date":
        val = f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
    else:
        val = f"{int(y):04d}-{int(mo):02d}-{int(d):02d} {int(h or 0):02d}:{int(mi or 0):02d}:{int(s or 0):02d}"

    op_map = {
        "<": "date_before",
        ">": "date_after",
        "<=": "date_on_or_before",
        ">=": "date_on_or_after",
    }
    if op_sym not in op_map:
        return None
    return col, op_map[op_sym], val


def _parse_m_date_row_filter(expression: str) -> list[dict[str, Any]] | None:
    cleaned = expression.strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = cleaned[1:-1].strip()
    parts = [p.strip() for p in cleaned.split(" and ")]
    parsed_parts = [_parse_date_m_predicate(p) for p in parts]
    if any(p is None for p in parsed_parts):
        return None
    if len(parsed_parts) == 1:
        col, op, val = parsed_parts[0]  # type: ignore[misc]
        if op in {"date_on_or_after", "date_on_or_before"}:
            return None
        return [{"op": "filter_rows", "column": col, "operator": op, "value": val}]
    if len(parsed_parts) == 2:
        (c1, op1, v1), (c2, op2, v2) = parsed_parts  # type: ignore[misc]
        if c1 == c2 and op1 == "date_on_or_after" and op2 == "date_on_or_before":
            return [{
                "op": "filter_rows_advanced",
                "clauses": [
                    {"column": c1, "operator": "date_on_or_after", "value": v1, "join": "and"},
                    {"column": c2, "operator": "date_on_or_before", "value": v2, "join": "and"},
                ],
            }]
    return None


def _parse_row_filter(
    expression: str,
    *,
    parameter_names: set[str] | None = None,
    column_types: dict[str, str] | None = None,
    typed_row_literals: bool = True,
) -> list[dict[str, Any]]:
    date_filter = _parse_m_date_row_filter(expression)
    if date_filter is not None:
        return date_filter
    try:
        tree = compile_expression(
            _decode_m_expression_literals(expression),
            allowed_symbols=parameter_names,
            allow_m_literals=typed_row_literals,
        )
    except ExpressionError as exc:
        raise PowerQueryMScriptError(f"Unsupported row filter: {exc}") from exc
    blank_filter = _parse_null_or_empty_filter(tree)
    if blank_filter is not None:
        column, operator = blank_filter
        return [{
            "op": "filter_rows", "column": column,
            "operator": operator, "value": "",
        }]
    if tree[0] != "binary" or tree[1] not in {"and", "or"}:
        column, operator, value = _parse_row_predicate_tree(tree, column_types, typed_row_literals)
        reference = (
            {"parameter": value[1]}
            if isinstance(value, tuple) and value[:1] == ("parameter",)
            else {"value": value}
        )
        return [{"op": "filter_rows", "column": column, "operator": operator, **reference}]

    groups = _flatten_boolean_tree(tree, "or")
    clauses: list[dict[str, str]] = []
    for group_index, group in enumerate(groups):
        if _contains_boolean_tree(group, "or"):
            raise PowerQueryMScriptError(
                "A row filter must use AND clauses grouped before OR clauses, as supported by the local advanced filter."
            )
        group_clauses = _flatten_boolean_tree(group, "and")
        for clause_index, predicate in enumerate(group_clauses):
            column, operator, value = _parse_row_predicate_tree(predicate, column_types, typed_row_literals)
            clause_value = (
                {"parameter": value[1]}
                if isinstance(value, tuple) and value[:1] == ("parameter",)
                else {"value": value}
            )
            clauses.append({
                "column": column,
                "operator": operator,
                **clause_value,
                "join": "or" if group_index and clause_index == 0 else "and",
            })
    if len(clauses) == 1:
        clause = clauses[0]
        return [{
            "op": "filter_rows", "column": clause["column"],
            "operator": clause["operator"],
            **({"parameter": clause["parameter"]} if "parameter" in clause else {"value": clause["value"]}),
        }]
    return [{"op": "filter_rows_advanced", "clauses": clauses}]


def _flatten_boolean_tree(tree: tuple[Any, ...], operator: str) -> list[tuple[Any, ...]]:
    if tree[0] == "binary" and tree[1] == operator:
        return _flatten_boolean_tree(tree[2], operator) + _flatten_boolean_tree(tree[3], operator)
    return [tree]


def _contains_boolean_tree(tree: tuple[Any, ...], operator: str) -> bool:
    if tree[0] == "binary" and tree[1] == operator:
        return True
    if tree[0] == "binary":
        return _contains_boolean_tree(tree[2], operator) or _contains_boolean_tree(tree[3], operator)
    if tree[0] == "unary":
        return _contains_boolean_tree(tree[2], operator)
    return False


def _parse_row_predicate_tree(
    tree: tuple[Any, ...],
    column_types: dict[str, str] | None = None,
    typed_row_literals: bool = True,
) -> tuple[str, str, Any]:
    operators = {
        "=": "equals", "<>": "not_equals", ">": "greater_than",
        ">=": "greater_than_or_equal", "<": "less_than",
        "<=": "less_than_or_equal",
    }
    blank_guard_field: str | None = None
    blank_guard_value: bool | None = None
    predicate_tree = tree
    if tree[0] == "if":
        condition, when_true, when_false = tree[1:]
        blank_guard_field = _parse_blank_row_guard(condition)
        if (
            blank_guard_field is not None
            and when_true[0] == "literal"
            and isinstance(when_true[1], bool)
        ):
            blank_guard_value = when_true[1]
            predicate_tree = when_false

    if predicate_tree[0] == "binary" and predicate_tree[1] in operators:
        left, right = predicate_tree[2], predicate_tree[3]
        operator = operators[predicate_tree[1]]
        left_field = left[1] if left[0] == "field" else _number_from_field(left)
        right_field = right[1] if right[0] == "field" else _number_from_field(right)
        if left[0] == "literal" and right_field is not None:
            left_field, right = right_field, left
            right_field = None
            operator = {
                "greater_than": "less_than",
                "greater_than_or_equal": "less_than_or_equal",
                "less_than": "greater_than",
                "less_than_or_equal": "greater_than_or_equal",
            }.get(operator, operator)
        elif left_field is not None:
            right_field = None
        if left_field is not None and right_field is None:
            right = _gate_typed_row_literal(
                right, left_field, column_types,
                operator=operator,
                numeric_guard=_number_from_field(left) is not None,
                typed_row_literals=typed_row_literals,
            )
        if left_field is not None and right_field is None and right[0] in {"literal", "symbol"}:
            if right[0] == "symbol":
                if operator not in {"equals", "not_equals", "greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal"}:
                    raise PowerQueryMScriptError(
                        "Power Query parameters are supported only as direct row-filter comparison values."
                    )
                if _number_from_field(left) is not None and (
                    blank_guard_field != left_field or blank_guard_value is not False
                ):
                    raise PowerQueryMScriptError(
                        "Number.From row filters must exclude null and empty values before numeric conversion."
                    )
                return left_field, operator, ("parameter", right[1])
            value = right[1]
            if value is None:
                if operator not in {"equals", "not_equals"}:
                    raise PowerQueryMScriptError("Null can only be used with equality in a row filter.")
                return left_field, "is_null" if operator == "equals" else "is_not_null", ""
            if isinstance(value, bool):
                value = "true" if value else "false"
            else:
                value = expression_value_to_text(value)
            if blank_guard_field is not None and blank_guard_field != left_field:
                raise PowerQueryMScriptError("A numeric filter's blank guard must reference its filtered column.")
            if _number_from_field(left) is not None and (
                blank_guard_field != left_field or blank_guard_value is not False
            ):
                raise PowerQueryMScriptError(
                    "Number.From row filters must exclude null and empty values before numeric conversion."
                )
            return left_field, operator, value

    # Text.Contains/StartsWith/EndsWith return nullable logical values for null
    # input in M. The local table model stores blanks as empty text, so the
    # generated negative filters explicitly map null to true and the positive
    # filters map null to false. Accept only that guard when parsing a negative
    # predicate so the local replay has the same row set.
    null_guard_value = blank_guard_value
    text_predicate = predicate_tree

    negative = False
    if (
        text_predicate[0] == "unary"
        and text_predicate[1] == "not"
        and text_predicate[2][0] == "call"
    ):
        negative = True
        text_predicate = text_predicate[2]

    if text_predicate[0] == "call" and text_predicate[1] in {
        "Text.Contains", "Text.StartsWith", "Text.EndsWith",
    }:
        arguments = text_predicate[2]
        if len(arguments) == 2:
            left, right = arguments
            if (
                left[0] == "field"
                and right[0] == "literal"
                and isinstance(right[1], str)
                and (blank_guard_field is None or blank_guard_field == left[1])
            ):
                prefix = {
                    "Text.Contains": "contain",
                    "Text.StartsWith": "begin",
                    "Text.EndsWith": "end",
                }[text_predicate[1]]
                operator = f"does_not_{prefix}_with" if negative and prefix != "contain" else (
                    "does_not_contain" if negative else {
                        "contain": "contains",
                        "begin": "begins_with",
                        "end": "ends_with",
                    }[prefix]
                )
                if null_guard_value is not None and null_guard_value != negative:
                    raise PowerQueryMScriptError(
                        "A text filter's null guard does not match its positive/negative operator."
                    )
                if negative and null_guard_value is None:
                    raise PowerQueryMScriptError(
                        "A negative text filter must explicitly include null rows through an if-blank guard."
                    )
                return left[1], operator, right[1]
    raise PowerQueryMScriptError(
        "A row filter supports comparisons or Text.Contains/StartsWith/EndsWith predicates."
    )


def _gate_typed_row_literal(
    tree: tuple[Any, ...],
    column: str,
    column_types: dict[str, str] | None,
    *,
    operator: str,
    numeric_guard: bool,
    typed_row_literals: bool = True,
) -> tuple[Any, ...]:
    """Accept a negative number or a typed #date / #datetime / #time only in an equals / not-equals row filter on a
    plain column of the matching type, and only while ``typed_row_literals`` is on. Every other use is refused, so
    ordered operators, Number.From guards and text columns behave as they did before the literals were accepted.
    """
    if tree[0] == "unary" and tree[1] == "-" and tree[2][0] == "literal" and isinstance(tree[2][1], Decimal):
        kind = "number"
    elif tree[0] == "literal" and isinstance(tree[1], (date, time)):
        kind = "datetime" if isinstance(tree[1], datetime) else "date" if isinstance(tree[1], date) else "time"
    else:
        return tree
    if not typed_row_literals or operator not in {"equals", "not_equals"} or numeric_guard:
        raise PowerQueryMScriptError(
            "A negative number or a typed date literal is read only in an equals or not-equals row filter."
        )
    column_type = (column_types or {}).get(column)
    if kind == "number":
        if column_type in _TYPED_FILTER_NUMERIC_TYPES:
            return ("literal", tree[2][1].copy_negate())
        raise PowerQueryMScriptError("A negative number in a row filter needs a numeric column.")
    if column_type == kind:
        return tree
    raise PowerQueryMScriptError(f"A #{kind} literal in a row filter needs a {kind} column.")


def _number_from_field(tree: tuple[Any, ...]) -> str | None:
    if (
        tree[0] == "call"
        and tree[1] == "Number.From"
        and len(tree[2]) == 1
        and tree[2][0][0] == "field"
    ):
        return tree[2][0][1]
    return None


def _parse_blank_row_guard(tree: tuple[Any, ...]) -> str | None:
    checks = _flatten_boolean_tree(tree, "or")
    if not checks:
        return None
    field_name: str | None = None
    blank_values: set[Any] = set()
    for check in checks:
        if check[0] != "binary" or check[1] != "=":
            return None
        left, right = check[2], check[3]
        if left[0] == "literal" and right[0] == "field":
            left, right = right, left
        if left[0] != "field" or right[0] != "literal" or right[1] not in {None, ""}:
            return None
        if field_name is not None and field_name != left[1]:
            return None
        field_name = left[1]
        blank_values.add(right[1])
    return field_name if None in blank_values else None


def _parse_null_or_empty_filter(
    tree: tuple[Any, ...],
) -> tuple[str, str] | None:
    """Recognize the canonical M forms for local blank and nonblank filters."""
    if tree[0] != "binary" or tree[1] not in {"or", "and"}:
        return None
    checks = _flatten_boolean_tree(tree, tree[1])
    if len(checks) != 2:
        return None
    expected_operator = "=" if tree[1] == "or" else "<>"
    values: set[Any] = set()
    column: str | None = None
    for check in checks:
        if check[0] != "binary" or check[1] != expected_operator:
            return None
        left, right = check[2], check[3]
        if left[0] == "literal" and right[0] == "field":
            left, right = right, left
        if left[0] != "field" or right[0] != "literal" or right[1] not in {None, ""}:
            return None
        if column is not None and column.casefold() != left[1].casefold():
            return None
        column = left[1]
        values.add(right[1])
    if column is None or values != {None, ""}:
        return None
    return column, "is_blank" if tree[1] == "or" else "is_not_blank"


def _m_date_literal(value: str, column_type: str | None = None) -> str:
    s = str(value).strip()
    dt = None
    is_dt = False
    if column_type == "datetime" or " " in s or "T" in s:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            is_dt = True
        except ValueError:
            pass
    if dt is None:
        try:
            dt = date.fromisoformat(s)
            is_dt = False
        except ValueError:
            pass
    if dt is None:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            is_dt = True
        except ValueError as exc:
            raise PowerQueryMScriptError(
                f"Date filter value {value!r} is not a valid date or datetime."
            ) from exc
    if column_type == "datetime":
        is_dt = True
    if is_dt:
        return (
            f"#datetime({dt.year}, {dt.month}, {dt.day}, "
            f"{getattr(dt, 'hour', 0)}, {getattr(dt, 'minute', 0)}, {getattr(dt, 'second', 0)})"
        )
    return f"#date({dt.year}, {dt.month}, {dt.day})"


def _filter_clause_to_m_predicate(
    clause: dict[str, str], input_column_types: dict[str, str] | None = None
) -> str:
    column = _m_field(clause["column"])
    operator = clause["operator"]
    col_type = (input_column_types or {}).get(clause["column"])
    if operator == "date_before":
        date_lit = _m_date_literal(clause["value"], col_type)
        return f"{column} < {date_lit}"
    if operator == "date_after":
        date_lit = _m_date_literal(clause["value"], col_type)
        return f"{column} > {date_lit}"
    if operator == "date_on_or_after":
        date_lit = _m_date_literal(clause["value"], col_type)
        return f"{column} >= {date_lit}"
    if operator == "date_on_or_before":
        date_lit = _m_date_literal(clause["value"], col_type)
        return f"{column} <= {date_lit}"
    if operator == "is_null":
        return f"{column} = null"
    if operator == "is_not_null":
        return f"{column} <> null"
    if operator == "is_blank":
        return f'({column} = null or {column} = "")'
    if operator == "is_not_blank":
        return f'({column} <> null and {column} <> "")'
    comparison_value = (
        clause["parameter"]
        if "parameter" in clause
        else _equality_literal(clause["value"], col_type, operator)
    )
    comparators = {
        "equals": "=", "not_equals": "<>",
    }
    if operator in comparators:
        return f"{column} {comparators[operator]} {comparison_value}"
    numeric_comparators = {
        "greater_than": ">", "greater_than_or_equal": ">=",
        "less_than": "<", "less_than_or_equal": "<=",
    }
    if operator in numeric_comparators:
        numeric_value = (
            clause["parameter"]
            if "parameter" in clause
            else _m_numeric_literal(clause["value"])
        )
        return (
            f'(if {column} = null or {column} = "" then false else '
            f"Number.From({column}) {numeric_comparators[operator]} "
            f"{numeric_value})"
        )
    function = {
        "contains": "Text.Contains",
        "does_not_contain": "Text.Contains",
        "begins_with": "Text.StartsWith",
        "does_not_begin_with": "Text.StartsWith",
        "ends_with": "Text.EndsWith",
        "does_not_end_with": "Text.EndsWith",
    }.get(operator)
    if function is None:
        raise PowerQueryMScriptError(f"Filter operator {operator!r} cannot be exported as M.")
    if "parameter" in clause:
        raise PowerQueryMScriptError(
            "Text-search filters do not support parameter references in this local M subset."
        )
    negative = operator.startswith("does_not_")
    null_result = "true" if negative else "false"
    text_call = f"{function}({column}, {_m_string(clause['value'])})"
    branch = f"not {text_call}" if negative else text_call
    return f'(if {column} = null or {column} = "" then {null_result} else {branch})'


_TYPED_FILTER_NUMERIC_TYPES = {"whole_number", "decimal_number", "number"}
_MAX_TYPED_FILTER_DIGITS = 15


def _equality_literal(value: str, column_type: str | None, operator: str) -> str:
    """The M literal for an equals / not-equals value: typed when the column is typed and the literal reads back exactly."""
    if operator in {"equals", "not_equals"}:
        typed = _typed_filter_literal(value, column_type)
        if typed is not None:
            return typed
    return _m_string(value)


def _typed_filter_literal(value: str, column_type: str | None) -> str | None:
    """A typed M literal (2.5, true, #date(2026, 1, 31)) for a stored value, or None to keep the text literal.

    A literal is written only when reading it back gives the stored value text exactly, so the M row means what the
    step compares. Text and unknown columns, values that do not parse and numbers over 15 digits keep the text.
    """
    try:
        candidate = _typed_filter_candidate(value, column_type)
        if candidate is None:
            return None
        read_back = _typed_literal_text(compile_expression(candidate, allow_m_literals=True))
    except (ExpressionError, PowerQueryMScriptError, DecimalException, ValueError, TypeError):
        return None
    return candidate if read_back == value else None


def _typed_filter_candidate(value: str, column_type: str | None) -> str | None:
    if column_type in _TYPED_FILTER_NUMERIC_TYPES:
        number = Decimal(value)
        if not number.is_finite():
            return None
        significant = "".join(str(digit) for digit in number.as_tuple().digits).lstrip("0")
        if len(significant) > _MAX_TYPED_FILTER_DIGITS:
            return None
        return format(number, "f")
    if column_type == "boolean":
        return value if value in {"true", "false"} else None
    if column_type == "date":
        day = date.fromisoformat(value)
        return f"#date({day.year}, {day.month}, {day.day})"
    if column_type == "datetime":
        moment = datetime.fromisoformat(value)
        return (
            f"#datetime({moment.year}, {moment.month}, {moment.day}, "
            f"{moment.hour}, {moment.minute}, {moment.second})"
        )
    if column_type == "time":
        clock = time.fromisoformat(value)
        return f"#time({clock.hour}, {clock.minute}, {clock.second})"
    return None


def _typed_literal_text(tree: tuple[Any, ...]) -> str:
    """The stored value text that a typed literal tree reads back to, as the row-filter reader gives it."""
    node = tree
    if node[0] == "unary" and node[1] == "-" and node[2][0] == "literal" and isinstance(node[2][1], Decimal):
        node = ("literal", node[2][1].copy_negate())
    if node[0] != "literal" or node[1] is None:
        raise PowerQueryMScriptError("A typed literal must be a single value.")
    if isinstance(node[1], bool):
        return "true" if node[1] else "false"
    return expression_value_to_text(node[1])


def _m_numeric_literal(value: str) -> str:
    try:
        number = Decimal(value.strip())
    except DecimalException as exc:
        raise PowerQueryMScriptError(
            f"Numeric filter value {value!r} is not a finite number."
        ) from exc
    if not number.is_finite():
        raise PowerQueryMScriptError(
            f"Numeric filter value {value!r} is not a finite number."
        )
    return str(number)


def _m_literal(value: Any, column_type: str | None = None) -> str:
    """Format a typed literal for Power Query M (string, number, bool, null, date/datetime)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return _m_date_literal(value.isoformat(), column_type=column_type)
    if isinstance(value, str):
        # Check if this string was intended as a date/datetime literal
        if column_type in {"date", "datetime"}:
            try:
                return _m_date_literal(value, column_type=column_type)
            except PowerQueryMScriptError:
                pass
        return _m_string(value)
    return _m_string(str(value))


def _parse_m_literal(arg: str) -> Any:
    """Parse a literal token from Table.ReplaceValue arguments."""
    s = arg.strip()
    if s == "null":
        return None
    if s == "true":
        return True
    if s == "false":
        return False
    if s.startswith('"'):
        return _parse_string(s)
    # Check date or datetime
    date_m = re.fullmatch(
        r"#(date|datetime)\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)"
        r"(?:\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+))?\s*\)",
        s,
    )
    if date_m:
        kind, y, mo, d, h, mi, sec = date_m.groups()
        if kind == "date":
            return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
        return f"{int(y):04d}-{int(mo):02d}-{int(d):02d} {int(h or 0):02d}:{int(mi or 0):02d}:{int(sec or 0):02d}"
    # Check numeric
    try:
        if "." in s or "e" in s.lower():
            return float(s)
        return int(s)
    except ValueError:
        pass
    try:
        return Decimal(s)
    except Exception:
        pass
    raise PowerQueryMScriptError(f"Unsupported literal value {arg!r} in Table.ReplaceValue.")


def _step_to_m_call(
    previous: str,
    step: dict[str, Any],
    input_column_types: dict[str, str] | None = None,
    *,
    sparse_boundary_helper_name: str = "FilterNullAndWhitespace",
) -> str:
    op = step["op"]
    if op == "table_pass_through":
        return previous
    if op == "count_rows":
        return (
            f"Table.FromValue(Table.RowCount({previous}), "
            f"[DefaultColumnName = {_m_string('Count')}])"
        )
    if op == "reverse_rows":
        return f"Table.ReverseRows({previous})"
    if op == "date_clock_filter":
        from analytics_studio import pq_date_filters as pdf

        return f"Table.SelectRows({previous}, each {pdf.predicate(step['filter'], step['column'], step['count'])})"
    if op == "column_statistic":
        from analytics_studio import pq_column_commands as pcc

        statistic = pcc.STATISTICS[step["function"]]
        value = pcc.statistic_transform_expression(step["function"], previous, step["column"])
        return f"Table.FromValue({value}, [DefaultColumnName = {_m_string(statistic.column_name)}])"
    if op == "remove_blank_rows":
        return (
            f'Table.SelectRows({previous}, each not List.IsEmpty('
            'List.RemoveMatchingItems(Record.FieldValues(_), {null, ""})))'
        )
    if op == "remove_rows_with_errors":
        columns = (
            f", {_m_string_list(step['columns'])}"
            if "columns" in step else ""
        )
        return f"Table.RemoveRowsWithErrors({previous}{columns})"
    if op == "keep_rows_with_errors":
        columns = (
            f", {_m_string_list(step['columns'])}"
            if "columns" in step else ""
        )
        return f"Table.SelectRowsWithErrors({previous}{columns})"
    if op == "replace_error_values":
        pairs = []
        for col, val in step["replacements"]:
            col_type = (input_column_types or {}).get(col)
            val_lit = _m_literal(val, column_type=col_type)
            pairs.append(f"{{{_m_string(col)}, {val_lit}}}")
        return f"Table.ReplaceErrorValues({previous}, {{{', '.join(pairs)}}})"
    if op == "remove_column":
        return f"Table.RemoveColumns({previous}, {{{_m_string(step['column'])}}})"
    if op == "keep_columns":
        return f"Table.SelectColumns({previous}, {_m_string_list(step['columns'])})"
    if op == "rename_column":
        pair = "{" + _m_string(step["column"]) + ", " + _m_string(step["new_name"]) + "}"
        return f"Table.RenameColumns({previous}, {{{pair}}})"
    if op == "filter_rows" and step["operator"] in {"is_earliest", "is_latest"}:
        fn = "List.Min" if step["operator"] == "is_earliest" else "List.Max"
        var = "earliest" if step["operator"] == "is_earliest" else "latest"
        col = _m_field(step["column"])
        return f"let {var} = {fn}({previous}{col}) in Table.SelectRows({previous}, each {col} = {var})"
    if op in {"filter_rows", "filter_rows_advanced"}:
        clauses = ([{
            "column": step["column"], "operator": step["operator"],
            **({"parameter": step["parameter"]} if "parameter" in step else {"value": step["value"]}),
            "join": "and",
        }] if op == "filter_rows" else step["clauses"])
        groups: list[list[str]] = []
        for clause in clauses:
            expression = _filter_clause_to_m_predicate(clause, input_column_types)
            if clause["join"] == "or":
                groups.append([expression])
            elif groups:
                groups[-1].append(expression)
            else:
                groups.append([expression])
        date_between = (
            len(groups) == 1
            and bool(clauses)
            and all(
                clause["operator"] in {"date_on_or_after", "date_on_or_before"}
                for clause in clauses
            )
        )
        if date_between:
            # Power BI writes the date Between as a bare "and" pair, with no outer parentheses.
            return f"Table.SelectRows({previous}, each {' and '.join(groups[0])})"
        predicate = " or ".join(
            " and ".join(group) if len(group) == 1 else "(" + " and ".join(group) + ")"
            for group in groups
        )
        return f"Table.SelectRows({previous}, each {predicate})"
    if op == "add_custom_column":
        expression = step["expression"]
        output_type = step.get("output_type", "text")
        if output_type == "text" and _unwrap_text_from(expression) == expression:
            from analytics_studio import pq_column_commands as pcc

            # Power BI writes the bare call for the Extract / Date commands (from docs, not measured).
            if pcc.formula_output_type(expression, None) != "text":
                expression = f"Text.From({expression})"
        if output_type == "any" and _is_mixed_formula(expression, input_column_types):
            return f"Table.AddColumn({previous}, {_m_string(step['name'])}, each {expression})"
        return (
            f"Table.AddColumn({previous}, {_m_string(step['name'])}, "
            f"each {expression}, {_m_type(output_type)})"
        )
    if op == "conditional_column":
        return _m_conditional_column_call(
            previous, step, input_column_types or {}
        )
    if op == "transform_column_types":
        type_pairs = ", ".join(
            f"{{{_m_string(column)}, {_m_type(type_name)}}}"
            for column, type_name in step["columns"]
        )
        return f"Table.TransformColumnTypes({previous}, {{{type_pairs}}})"
    if op in {"convert_type", "convert_type_using_locale"}:
        type_list = f"{{{{{_m_string(step['column'])}, {_m_type(step['type'])}}}}}"
        culture = (
            f", {_m_string(step['culture'])}"
            if op == "convert_type_using_locale"
            else ""
        )
        return f"Table.TransformColumnTypes({previous}, {type_list}{culture})"
    if op == "sort_rows":
        direction = "Descending" if step["direction"] in {"desc", "descending"} else "Ascending"
        pair = "{" + _m_string(step["column"]) + f", Order.{direction}" + "}"
        return f"Table.Sort({previous}, {{{pair}}})"
    if op == "sort_rows_by_columns":
        pairs = []
        for sort in step["sorts"]:
            direction = "Descending" if sort["direction"] in {"desc", "descending"} else "Ascending"
            pairs.append("{" + _m_string(sort["column"]) + f", Order.{direction}" + "}")
        return f"Table.Sort({previous}, {{{', '.join(pairs)}}})"
    if op == "remove_duplicates":
        extra = f", {_m_string_list(step['columns'])}" if "columns" in step else ""
        return f"Table.Distinct({previous}{extra})"
    if op == "keep_duplicates":
        return _keep_duplicates_m_expression(previous, step["columns"])
    if op == "keep_top_rows":
        return f"Table.FirstN({previous}, {step['count']})"
    if op == "remove_top_rows":
        return f"Table.Skip({previous}, {step['count']})"
    if op == "remove_bottom_rows":
        return f"Table.RemoveLastN({previous}, {step['count']})"
    if op == "remove_sparse_top_rows":
        predicate = _sparse_boundary_predicate(sparse_boundary_helper_name)
        return f"Table.Skip({previous}, {predicate})"
    if op == "remove_sparse_bottom_rows":
        predicate = _sparse_boundary_predicate(sparse_boundary_helper_name)
        return f"Table.RemoveLastN({previous}, {predicate})"
    if op == "keep_bottom_rows":
        return f"Table.LastN({previous}, {step['count']})"
    if op == "keep_range_rows":
        return f"Table.Range({previous}, {step['first_row'] - 1}, {step['count']})"
    if op == "remove_alternate_rows":
        return (
            f"Table.AlternateRows({previous}, {step['first_row_to_remove'] - 1}, "
            f"{step['remove_count']}, {step['keep_count']})"
        )
    if op == "group_by":
        aggregations = ", ".join(
            "{" + _m_string(aggregate["new_name"]) + ", "
            + _m_group_aggregation(aggregate, input_column_types) + "}"
            for aggregate in step["aggregations"]
        )
        return (
            f"Table.Group({previous}, {_m_string_list(step['columns'])}, "
            f"{{{aggregations}}})"
        )
    if op in {"unpivot_columns", "unpivot_other_columns"}:
        function = (
            "Table.Unpivot" if op == "unpivot_columns"
            else "Table.UnpivotOtherColumns"
        )
        return (
            f"{function}({previous}, {_m_string_list(step['columns'])}, "
            f"{_m_string(step['attribute_name'])}, {_m_string(step['value_name'])})"
        )
    if op == "pivot_column":
        aggregation = {
            "sum": "List.Sum",
            "average": "List.Average",
            "median": "List.Median",
            "min": "List.Min",
            "max": "List.Max",
            "count_all": "List.Count",
            "count_non_blank": 'each List.Count(List.RemoveItems(_, {null, ""}))',
        }.get(step["aggregation"])
        if step["aggregation"] != "none" and aggregation is None:
            raise PowerQueryMScriptError(
                f"Pivot aggregation {step['aggregation']!r} cannot be represented as M."
            )
        arguments = (
            f"{previous}, List.Distinct(Table.Column({previous}, "
            f"{_m_string(step['attribute_column'])})), "
            f"{_m_string(step['attribute_column'])}, {_m_string(step['value_column'])}"
        )
        if aggregation is not None:
            arguments += f", {aggregation}"
        return f"Table.Pivot({arguments})"
    if op == "replace_value":
        replacer = step.get("replacer", "value")
        replacer_func = "Replacer.ReplaceText" if replacer == "text" else "Replacer.ReplaceValue"
        col_type = (input_column_types or {}).get(step["column"])
        val_lit = _m_literal(step["value"], column_type=col_type)
        rep_lit = _m_literal(step["replacement"], column_type=col_type)
        return (
            f"Table.ReplaceValue({previous}, {val_lit}, "
            f"{rep_lit}, {replacer_func}, "
            f"{{{_m_string(step['column'])}}})"
        )
    if op in {"extract_text_by_delimiter", "extract_text_between_delimiters"}:
        column = step["column"]
        if op == "extract_text_by_delimiter":
            function = "Text.BeforeDelimiter" if step["side"] == "before" else "Text.AfterDelimiter"
            arguments = f"_, {_m_string(step['delimiter'])}, {step['occurrence']}"
        else:
            function = "Text.BetweenDelimiters"
            arguments = (
                f"_, {_m_string(step['start_delimiter'])}, {_m_string(step['end_delimiter'])}, "
                f"{step['start_occurrence']}, {step['end_occurrence']}"
            )
        transform = (
            "{" + _m_string(column)
            + f', each if _ = null then null else if _ = "" then "" else {function}({arguments}), type text' + "}"
        )
        return f"Table.TransformColumns({previous}, {{{transform}}})"
    if op == "split_column":
        names = _m_string_list([f"{step['column']}.1", f"{step['column']}.2"])
        from_end_arg = ", true" if step.get("from_end") else ""
        splitter = (
            "Splitter.SplitTextByEachDelimiter("
            f"{{{_m_string(step['delimiter'])}}}, QuoteStyle.None{from_end_arg})"
        )
        # Task 209: Power BI's answer is a null for a missing part, so no default argument is emitted,
        # unless the step keeps the old explicit "" default (missing_part == "", v84 migration).
        default_arg = f", {_m_string('')}" if step.get("missing_part") == "" else ""
        return (
            f"Table.SplitColumn({previous}, {_m_string(step['column'])}, "
            f"{splitter}, {names}{default_arg})"
        )
    if op == "split_column_by_positions":
        positions = "{" + ", ".join(map(str, step["positions"])) + "}"
        names = _m_string_list([
            f"{step['column']}.{index}"
            for index in range(1, len(step["positions"]) + 1)
        ])
        splitter = f"Splitter.SplitTextByPositions({positions})"
        # Task 209: no default argument, so a missing part is null.
        return (
            f"Table.SplitColumn({previous}, {_m_string(step['column'])}, "
            f"{splitter}, {names})"
        )
    if op == "split_column_by_characters":
        column = step["column"]
        mode, count = step["mode"], step["count"]
        if mode == "right":
            # one split, the last `count` characters on the right; a text shorter than that goes whole to the right part
            function = (
                f"each if _ = null then {{null, null}} else {{Text.Start(_, List.Max({{0, Text.Length(_) - {count}}})), "
                f"Text.End(_, {count})}}"
            )
            return (
                f"Table.SplitColumn({previous}, {_m_string(column)}, {function}, "
                f"{_m_string_list([f'{column}.1', f'{column}.2'])})"
            )
        splitter = _m_character_splitter(mode, count)
        return (
            f"Table.SplitColumn({previous}, {_m_string(column)}, {splitter}, "
            f"{_m_dynamic_split_count_for(previous, column, splitter)})"
        )
    if op == "split_column_by_each_delimiter":
        splitter = (
            f"Splitter.SplitTextByDelimiter({_m_string(step['delimiter'])}, QuoteStyle.None)"
        )
        split_count = _m_dynamic_split_count(previous, step["column"], step["delimiter"])
        # Task 209: no default argument, so a missing part is null, unless missing_part == "" keeps the old default.
        default_arg = f", {_m_string('')}" if step.get("missing_part") == "" else ""
        return (
            f"Table.SplitColumn({previous}, {_m_string(step['column'])}, "
            f"{splitter}, {split_count}{default_arg})"
        )
    if op == "split_column_to_rows":
        column = step["column"]
        splitter = (
            'each if _ = null then {null} else if _ = "" then {""} else '
            "Text.Split(_, "
            f"{_m_string(step['delimiter'])})"
        )
        transformed = (
            f"Table.TransformColumns({previous}, "
            f"{{{{{_m_string(column)}, {splitter}}}}})"
        )
        return f"Table.ExpandListColumn({transformed}, {_m_string(column)})"
    if op == "merge_columns":
        combiner = (
            "Combiner.CombineTextByDelimiter("
            f"{_m_string(step['separator'])}, QuoteStyle.None)"
        )
        return (
            f"Table.CombineColumns({previous}, {_m_string_list(step['columns'])}, "
            f"{combiner}, {_m_string(step['new_name'])})"
        )
    if op == "transform_column_function":
        from analytics_studio import pq_column_commands as pcc

        command = pcc.COMMANDS[step["function"]]
        body = pcc.expression(step["function"], "_", step["args"])
        bare = re.fullmatch(r"([A-Za-z]+\.[A-Za-z]+)\(_\)", body)
        function_text = bare.group(1) if bare else f"each {body}"
        out_type = pcc.resolved_output_type(
            step["function"], step["args"], (input_column_types or {}).get(step["column"])
        )
        return (
            f"Table.TransformColumns({previous}, {{{{{_m_string(step['column'])}, {function_text}, "
            f"{_m_type(out_type)}}}}})"
        )
    text_function = {
        "trim_text": "Text.Trim", "clean_text": "Text.Clean",
        "lowercase_text": "Text.Lower", "uppercase_text": "Text.Upper",
        "proper_case_text": "Text.Proper", "reverse_text": "Text.Reverse",
    }.get(op)
    if text_function:
        transform = "{" + _m_string(step["column"]) + f", {text_function}, type text" + "}"
        return f"Table.TransformColumns({previous}, {{{transform}}})"
    if op == "reorder_columns":
        return f"Table.ReorderColumns({previous}, {_m_string_list(step['columns'])})"
    if op == "promote_headers":
        if step.get("promote_all_scalars", True):
            return f"Table.PromoteHeaders({previous}, [PromoteAllScalars=true])"
        return f"Table.PromoteHeaders({previous})"
    if op == "demote_headers":
        return f"Table.DemoteHeaders({previous})"
    if op == "transpose_table":
        return f"Table.Transpose({previous})"
    if op == "add_index_column":
        return f"Table.AddIndexColumn({previous}, {_m_string(step['new_name'])}, {step['start']}, {step['increment']}, Int64.Type)"
    if op == "duplicate_column":
        return f"Table.DuplicateColumn({previous}, {_m_string(step['column'])}, {_m_string(step['new_name'])})"
    if op in {"expand_record_column", "expand_table_column"}:  # UX6.3
        function = "Table.ExpandRecordColumn" if op == "expand_record_column" else "Table.ExpandTableColumn"
        return (
            f"{function}({previous}, {_m_string(step['column'])}, "
            f"{_m_string_list(step['fields'])}, {_m_string_list(step['new_names'])})"
        )
    if op == "expand_list_to_rows":
        return f"Table.ExpandListColumn({previous}, {_m_string(step['column'])})"
    if op == "extract_list_values":
        return (
            f"Table.TransformColumns({previous}, {{{{{_m_string(step['column'])}, "
            f"each Text.Combine(List.Transform(_, Text.From), {_m_string(step['delimiter'])}), type text}}}})"
        )
    if op in {"fill_down", "fill_up"}:
        function = "Table.FillDown" if op == "fill_down" else "Table.FillUp"
        return f"{function}({previous}, {_m_string_list(step['columns'])})"
    raise PowerQueryMScriptError(
        f"Applied step {op!r} cannot be represented in the current M subset."
    )


def _parse_group_aggregation_expression(
    new_name: str,
    expression: str,
    function_operations: dict[str, str],
) -> dict[str, str]:
    """Parse one ``each ...`` aggregation expression into a local aggregation step."""
    if expression == "each Table.RowCount(_)":
        return {"operation": "count_rows", "new_name": new_name}
    if expression == "each Table.RowCount(Table.Distinct(_))":
        return {"operation": "count_distinct_rows", "new_name": new_name}
    expression = re.sub(r"^each\s+", "", expression, count=1)
    call = _CALL.fullmatch(expression)
    if call is None:
        raise PowerQueryMScriptError(
            f"Table.Group aggregation {new_name!r} is outside the supported local subset."
        )
    function = call.group(1)
    arguments = _split_top_level(call.group(2), ",")
    if function == "List.Count" and len(arguments) == 1:
        distinct = _CALL.fullmatch(arguments[0].strip())
        if distinct is not None and distinct.group(1) == "List.Distinct":
            distinct_arguments = _split_top_level(distinct.group(2), ",")
            if len(distinct_arguments) == 1:
                column = _parse_m_field_reference(distinct_arguments[0])
                return {
                    "operation": "count_distinct_values",
                    "column": column,
                    "new_name": new_name,
                }
    operation = function_operations.get(function)
    if operation is None or len(arguments) != 1:
        raise PowerQueryMScriptError(
            f"Table.Group aggregation {new_name!r} is outside the supported local subset."
        )
    return {
        "operation": operation,
        "column": _parse_m_field_reference(arguments[0]),
        "new_name": new_name,
    }


def _parse_group_aggregations(value: str) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    function_operations = {
        "List.Sum": "sum",
        "List.Average": "average",
        "List.Median": "median",
        "List.Min": "min",
        "List.Max": "max",
    }
    for item in _parse_braced_items(value):
        parts = _parse_braced_items(item)
        if len(parts) not in {2, 3}:
            raise PowerQueryMScriptError(
                "Each local Table.Group aggregation needs an output name and an each expression."
            )
        new_name = _parse_string(parts[0])
        aggregate = _parse_group_aggregation_expression(
            new_name, parts[1].strip(), function_operations
        )
        if len(parts) == 3:
            # Power BI's optional third element (Task 216), stored exactly as written.
            m_type = parts[2].strip()
            if m_type.casefold() not in GROUP_AGGREGATION_M_TYPES_FOLDED:
                raise PowerQueryMScriptError(
                    f"Table.Group aggregation {new_name!r} is outside the supported local subset."
                )
            # Count Rows always emits Int64.Type, so that one is not stored; the text is re-emitted anyway.
            if not (aggregate["operation"] == "count_rows" and m_type.casefold() == "int64.type"):
                aggregate["m_type"] = m_type
        result.append(aggregate)
    if not result:
        raise PowerQueryMScriptError("Table.Group needs at least one aggregation.")
    return result


def _parse_m_field_reference(value: str) -> str:
    text = value.strip()
    quoted = re.fullmatch(r'\[\s*#"((?:[^"]|"")*)"\s*\]', text)
    if quoted is not None:
        return _parse_quoted('#"' + quoted.group(1) + '"', prefix="#")
    plain = re.fullmatch(r"\[\s*([A-Za-z_][A-Za-z0-9_]*)\s*\]", text)
    if plain is not None:
        return plain.group(1)
    raise PowerQueryMScriptError(
        "A grouped column aggregation must reference one field, such as [Revenue]."
    )


def _validate_dynamic_pivot_values(
    value: str,
    previous_name: str,
    attribute_column: str,
) -> None:
    distinct_call = _CALL.fullmatch(value.strip())
    if distinct_call is None or distinct_call.group(1) != "List.Distinct":
        raise PowerQueryMScriptError(
            "Table.Pivot must derive its category list from the current table with "
            "List.Distinct(Table.Column(step, attribute))."
        )
    distinct_args = _split_top_level(distinct_call.group(2), ",")
    if len(distinct_args) != 1:
        raise PowerQueryMScriptError("The Table.Pivot category expression is not supported.")
    column_call = _CALL.fullmatch(distinct_args[0].strip())
    if column_call is None or column_call.group(1) != "Table.Column":
        raise PowerQueryMScriptError("The Table.Pivot category expression is not supported.")
    column_args = _split_top_level(column_call.group(2), ",")
    if len(column_args) != 2:
        raise PowerQueryMScriptError("Table.Column needs a step and one column name here.")
    table_name = _parse_name(column_args[0])
    column_name = _parse_string(column_args[1])
    if table_name.casefold() != previous_name.casefold() or column_name != attribute_column:
        raise PowerQueryMScriptError(
            "Table.Pivot category values must come from the current step's attribute column."
        )


def _m_group_aggregation(
    aggregate: dict[str, str],
    input_column_types: dict[str, str] | None = None,
) -> str:
    """Return the ``each ...`` expression, plus Power BI's optional third element (Task 216).

    A stored ``m_type`` is written exactly. Otherwise the type follows Power BI's
    Group By dialog: count_rows -> Int64.Type; sum/average/median -> ``type number``
    on a whole/decimal number column and ``type text`` on a text column, when the
    input column type is known. Everything else is written without a type.
    Task 218 adds min: Power BI's Group By dialog answers are ``type text`` for
    Min of a text column and ``type number`` for Min of a Currency (decimal) column.
    """
    expression = _m_group_expression(aggregate)
    stored = aggregate.get("m_type")
    if stored is not None:
        return f"{expression}, {stored.strip()}"
    operation = aggregate["operation"]
    if operation == "count_rows":
        return f"{expression}, Int64.Type"
    if operation in {"sum", "average", "median"} and "column" in aggregate:
        source_type = (input_column_types or {}).get(aggregate["column"])
        if source_type in {"whole_number", "decimal_number"}:
            return f"{expression}, type number"
        if source_type == "text":
            return f"{expression}, type text"
    if operation == "min" and "column" in aggregate:
        source_type = (input_column_types or {}).get(aggregate["column"])
        if source_type == "decimal_number":
            return f"{expression}, type number"
        if source_type == "text":
            return f"{expression}, type text"
    return expression


def _m_group_expression(aggregate: dict[str, str]) -> str:
    operation = aggregate["operation"]
    if operation == "count_rows":
        return "each Table.RowCount(_)"
    if operation == "count_distinct_rows":
        return "each Table.RowCount(Table.Distinct(_))"
    column = _m_field(aggregate["column"])
    if operation == "count_distinct_values":
        return f"each List.Count(List.Distinct({column}))"
    functions = {
        "sum": "List.Sum",
        "average": "List.Average",
        "median": "List.Median",
        "min": "List.Min",
        "max": "List.Max",
    }
    function = functions.get(operation)
    if function is None:
        raise PowerQueryMScriptError(
            f"Group aggregation {operation!r} cannot be represented as M."
        )
    return f"each {function}({column})"


def _parse_string_list(value: str) -> list[str]:
    items = _parse_braced_items(value)
    if not items:
        raise PowerQueryMScriptError("A column list must contain at least one column name.")
    return [_parse_string(item) for item in items]


def _parse_rename_pairs(value: str) -> list[tuple[str, str]]:
    pairs = []
    for item in _parse_braced_items(value):
        parts = _parse_braced_items(item)
        if len(parts) != 2:
            raise PowerQueryMScriptError("Each rename entry must contain two text values.")
        pairs.append((_parse_string(parts[0]), _parse_string(parts[1])))
    if not pairs:
        raise PowerQueryMScriptError("This operation needs at least one rename pair.")
    return pairs


def _parse_replace_error_pairs(value: str) -> list[list[Any]]:
    pairs = []
    for item in _parse_braced_items(value):
        parts = _parse_braced_items(item)
        if len(parts) != 2:
            raise PowerQueryMScriptError("Each error replacement entry must contain a column and literal value.")
        column = _parse_string(parts[0])
        val = _parse_m_literal(parts[1])
        pairs.append([column, val])
    if not pairs:
        raise PowerQueryMScriptError("Table.ReplaceErrorValues needs at least one replacement pair.")
    return pairs


def _parse_sort_criteria(value: str) -> list[dict[str, str]]:
    sorts = []
    for item in _parse_braced_items(value):
        if item.strip().startswith("{"):
            parts = _parse_braced_items(item)
            if len(parts) not in {1, 2}:
                raise PowerQueryMScriptError(
                    "A sort criterion must contain a column and optional Order.Ascending or Order.Descending."
                )
            column = _parse_string(parts[0])
            if len(parts) == 1:
                direction = "asc"
            elif parts[1].strip() == "Order.Ascending":
                direction = "asc"
            elif parts[1].strip() == "Order.Descending":
                direction = "desc"
            else:
                raise PowerQueryMScriptError(
                    "Sort order must be Order.Ascending or Order.Descending."
                )
        else:
            column = _parse_string(item)
            direction = "asc"
        sorts.append({"column": column, "direction": direction})
    if not sorts:
        raise PowerQueryMScriptError("A sort needs at least one column criterion.")
    return sorts


def _parse_typed_columns(value: str) -> list[tuple[str, str]]:
    result = []
    for item in _parse_braced_items(value):
        parts = _parse_braced_items(item)
        if len(parts) != 2:
            raise PowerQueryMScriptError("Each type entry must contain a column name and type.")
        result.append((_parse_string(parts[0]), parts[1].strip()))
    if not result:
        raise PowerQueryMScriptError("Choose at least one column to change type.")
    return result


def _parse_transform_list(value: str) -> list[tuple[str, ...]]:
    result = []
    for item in _parse_braced_items(value):
        parts = _parse_braced_items(item)
        if len(parts) not in {2, 3}:
            raise PowerQueryMScriptError("Each transform entry needs a column and function.")
        expression = parts[1].strip()
        if not expression:
            raise PowerQueryMScriptError("A column transform needs a function expression.")
        result.append((_parse_string(parts[0]), expression, *(parts[2:])))
    if not result:
        raise PowerQueryMScriptError("Choose at least one column transform.")
    return result


def _parse_text_splitter(value: str) -> tuple[str, str, bool]:
    """Parse only literal, quote-insensitive delimiter splitters."""
    match = _CALL.fullmatch(value.strip())
    if match is None:
        raise PowerQueryMScriptError("The split function is outside the supported local subset.")
    arguments = _split_top_level(match.group(2), ",")
    if match.group(1) == "Splitter.SplitTextByEachDelimiter":
        if len(arguments) == 2:
            if arguments[1].strip() != "QuoteStyle.None":
                raise PowerQueryMScriptError(
                    "A first-delimiter split must use QuoteStyle.None and one literal delimiter."
                )
            from_end = False
        elif len(arguments) == 3:
            if arguments[1].strip() != "QuoteStyle.None":
                raise PowerQueryMScriptError(
                    "A first-delimiter split must use QuoteStyle.None and one literal delimiter."
                )
            from_end_text = arguments[2].strip().lower()
            if from_end_text == "true":
                from_end = True
            elif from_end_text == "false":
                from_end = False
            else:
                raise PowerQueryMScriptError(
                    "A delimiter split direction argument must be true or false."
                )
        else:
            raise PowerQueryMScriptError(
                "A first-delimiter split must use QuoteStyle.None and one literal delimiter."
            )
        delimiters = _parse_string_list(arguments[0])
        if len(delimiters) != 1:
            raise PowerQueryMScriptError(
                "A first-delimiter split must list exactly one delimiter."
            )
        return "first", delimiters[0], from_end
    if match.group(1) == "Splitter.SplitTextByDelimiter":
        if len(arguments) != 2 or arguments[1].strip() != "QuoteStyle.None":
            raise PowerQueryMScriptError(
                "A delimiter split must use QuoteStyle.None to match the local text engine."
            )
        return "all", _parse_string(arguments[0]), False
    raise PowerQueryMScriptError(f"Unsupported split function {match.group(1)!r}.")


def _parse_split_column(arguments: list[str], previous_name: str) -> dict[str, Any]:
    # Task 209: Power BI leaves a missing part null, so the default argument is optional now. A script that still
    # passes the old explicit "" default keeps its blank-text behaviour (flagged with missing_part below).
    if len(arguments) not in (3, 4):
        raise PowerQueryMScriptError(
            "Table.SplitColumn supports only literal split shapes with an optional empty-text default."
        )
    legacy_blank_default = len(arguments) == 4
    if legacy_blank_default and _parse_string(arguments[3]) != "":
        raise PowerQueryMScriptError(
            "Table.SplitColumn default must be an empty-text value when one is given."
        )
    column = _parse_string(arguments[0])
    splitter_match = _CALL.fullmatch(arguments[1].strip())
    if splitter_match is not None and splitter_match.group(1) == "Splitter.SplitTextByPositions":
        splitter_arguments = _split_top_level(splitter_match.group(2), ",")
        if len(splitter_arguments) != 1:
            raise PowerQueryMScriptError(
                "Positional splitting supports only the default start-from-beginning form."
            )
        positions = [
            _parse_nonnegative_integer(item)
            for item in _parse_braced_items(splitter_arguments[0])
        ]
        names = _parse_string_list(arguments[2])
        expected_names = [
            f"{column}.{index}" for index in range(1, len(positions) + 1)
        ]
        if names != expected_names:
            raise PowerQueryMScriptError(
                "A positional split must use the local numbered output column names."
            )
        step = {"op": "split_column_by_positions", "column": column, "positions": positions}
        try:
            return validate_steps([step])[0]
        except TransformationError as exc:
            raise PowerQueryMScriptError(str(exc)) from exc
    if not legacy_blank_default:
        character_step = _parse_character_split(column, arguments[1], arguments[2], previous_name)
        if character_step is not None:
            return character_step
    split_kind, delimiter, from_end = _parse_text_splitter(arguments[1])
    if split_kind == "first":
        names = _parse_string_list(arguments[2])
        expected = [f"{column}.1", f"{column}.2"]
        if names != expected:
            raise PowerQueryMScriptError(
                "A first-delimiter split must name exactly the local .1 and .2 output columns."
            )
        step = {"op": "split_column", "column": column, "delimiter": delimiter}
        if from_end:
            step["from_end"] = True
        if legacy_blank_default:
            step["missing_part"] = ""
        return step
    expected_count = _m_dynamic_split_count(_m_name_reference(previous_name), column, delimiter)
    if _compact_m_whitespace(expected_count) != _compact_m_whitespace(arguments[2]):
        raise PowerQueryMScriptError(
            "Splitting every delimiter must derive its output width from the current table."
        )
    step = {
        "op": "split_column_by_each_delimiter",
        "column": column,
        "delimiter": delimiter,
    }
    if legacy_blank_default:
        step["missing_part"] = ""
    return step


_M_DIGITS = '{"0".."9"}'
_M_TRANSITION_SPLITTERS = {
    "lower_upper": 'Splitter.SplitTextByCharacterTransition({"a".."z"}, {"A".."Z"})',
    "upper_lower": 'Splitter.SplitTextByCharacterTransition({"A".."Z"}, {"a".."z"})',
    "digit_nondigit": f"Splitter.SplitTextByCharacterTransition({_M_DIGITS}, each not List.Contains({_M_DIGITS}, _))",
    "nondigit_digit": f"Splitter.SplitTextByCharacterTransition(each not List.Contains({_M_DIGITS}, _), {_M_DIGITS})",
}


def _m_character_splitter(mode: str, count: int) -> str:
    if mode == "repeat":
        return f"Splitter.SplitTextByRepeatedLengths({count})"
    return _M_TRANSITION_SPLITTERS[mode]


def _m_dynamic_split_count_for(previous_name: str, column: str, splitter: str) -> str:
    return (
        "List.Max({2} & List.Transform("
        f"Table.Column({previous_name}, {_m_string(column)}), "
        f"each List.Count({splitter}(if _ = null then \"\" else _))))"
    )


def _parse_character_split(column: str, splitter_text: str, names_text: str, previous_name: str) -> dict[str, Any] | None:
    """The step of a ``Table.SplitColumn`` made by Split Column by Number of Characters / Character Transition, else None."""
    text = _compact_m_whitespace(splitter_text)
    right_match = re.fullmatch(
        r"each if _ = null then \{null, null\} else \{Text\.Start\(_, List\.Max\(\{0, Text\.Length\(_\) - (\d+)\}\)\), "
        r"Text\.End\(_, (\d+)\)\}",
        splitter_text.strip(),
    )
    if right_match is not None:
        if right_match.group(1) != right_match.group(2):
            return None
        if _parse_string_list(names_text) != [f"{column}.1", f"{column}.2"]:
            raise PowerQueryMScriptError("A split from the right must name exactly the local .1 and .2 output columns.")
        return {"op": "split_column_by_characters", "column": column, "mode": "right", "count": int(right_match.group(1))}
    repeated = re.fullmatch(r"Splitter\.SplitTextByRepeatedLengths\((\d+)\)", splitter_text.strip())
    candidates = [("repeat", int(repeated.group(1)))] if repeated else []
    candidates += [
        (mode, 0) for mode, m_text in _M_TRANSITION_SPLITTERS.items()
        if _compact_m_whitespace(m_text) == text
    ]
    for mode, count in candidates:
        expected = _m_dynamic_split_count_for(_m_name_reference(previous_name), column, _m_character_splitter(mode, count))
        if _compact_m_whitespace(expected) != _compact_m_whitespace(names_text):
            raise PowerQueryMScriptError("A character split must derive its output width from the current table.")
        return {"op": "split_column_by_characters", "column": column, "mode": mode, "count": count}
    return None


def _m_dynamic_split_count(previous_name: str, column: str, delimiter: str) -> str:
    return (
        "List.Max({2} & List.Transform("
        f"Table.Column({previous_name}, {_m_string(column)}), "
        "each List.Count(Text.Split(if _ = null then \"\" else _, "
        f"{_m_string(delimiter)}))))"
    )


def _m_name_reference(name: str) -> str:
    return name if _is_regular_identifier(name) else _m_quoted_name(name)


_EXTRACT_LIST_VALUES = re.compile(r"each\s+Text\.Combine\(\s*List\.Transform\(\s*_\s*,\s*Text\.From\s*\)\s*,\s*(\".*\")\s*\)", re.DOTALL)


def _parse_split_to_rows(
    table_expression: str, previous_name: str, column: str
) -> dict[str, Any]:
    transformed_call = _CALL.fullmatch(table_expression.strip())
    if transformed_call is None or transformed_call.group(1) != "Table.TransformColumns":
        raise PowerQueryMScriptError(
            "Table.ExpandListColumn is supported only over the local Text.Split pattern."
        )
    arguments = _split_top_level(transformed_call.group(2), ",")
    if len(arguments) != 2 or _parse_name(arguments[0]).casefold() != previous_name.casefold():
        raise PowerQueryMScriptError(
            "The list expansion must transform the preceding step before expanding it."
        )
    transforms = _parse_transform_list(arguments[1])
    if len(transforms) != 1 or len(transforms[0]) != 2:
        raise PowerQueryMScriptError(
            "The local row split accepts one column transformed by Text.Split."
        )
    transformed_column, expression = transforms[0]
    if transformed_column != column:
        raise PowerQueryMScriptError(
            "The expanded column must be the same column transformed by Text.Split."
        )
    expression_match = re.fullmatch(r"each\s+(.+)", expression, re.DOTALL)
    guarded_call = re.fullmatch(
        r'if\s+_\s*=\s*null\s+then\s+\{null\}\s+else\s+'
        r'if\s+_\s*=\s*""\s+then\s+\{""\}\s+else\s+(.+)',
        expression_match.group(1).strip(), re.DOTALL,
    ) if expression_match else None
    call = _CALL.fullmatch(guarded_call.group(1).strip()) if guarded_call else None
    if call is None or call.group(1) != "Text.Split":
        raise PowerQueryMScriptError(
            "Table.ExpandListColumn requires null-preserving guarded Text.Split(_, delimiter)."
        )
    split_arguments = _split_top_level(call.group(2), ",")
    if len(split_arguments) != 2 or split_arguments[0].strip() != "_":
        raise PowerQueryMScriptError(
            "Text.Split must operate on the current non-null cell."
        )
    return {
        "op": "split_column_to_rows",
        "column": column,
        "delimiter": _parse_string(split_arguments[1]),
    }


def _parse_column_function_transform(
    column: str, expression: str, type_arguments: tuple[str, ...]
) -> dict[str, Any] | None:
    """UX5.4: ``{"Code", Text.Length, Int64.Type}`` or ``{"Code", each Text.Start(_, 3), type text}`` back to its step."""
    from analytics_studio import pq_column_commands as pcc

    each_match = re.fullmatch(r"each\s+(.+)", expression, re.DOTALL)
    if each_match is not None:
        body = each_match.group(1)
    elif re.fullmatch(r"[A-Za-z]+\.[A-Za-z]+", expression):
        body = f"{expression}(_)"  # a bare function name is the call on the current cell
    else:
        return None
    parsed = pcc.parse_transform_body(body)
    if parsed is None:
        return None
    key, args = parsed
    try:
        args = pcc.check_arguments(key, args)
    except ValueError as exc:
        raise PowerQueryMScriptError(str(exc)) from exc
    if type_arguments:
        declared = _parse_type(type_arguments[0])
        command = pcc.COMMANDS[key]
        expected = pcc.resolved_output_type(key, args, None)
        if command.output_type == "same":
            ok = declared in {"date", "datetime"}
        elif command.output_type == "number_arg":
            ok = declared in {"whole_number", "decimal_number"}  # the input column's own number type
        else:
            ok = declared == expected
        if not ok:
            raise PowerQueryMScriptError(
                f"{command.label.rstrip('.')} returns {expected.replace('_', ' ')}; the output type declaration "
                "must match it."
            )
    return {"op": "transform_column_function", "column": column, "function": key, "args": args}


def _parse_delimiter_transform(
    column: str, expression: str, type_arguments: tuple[str, ...]
) -> dict[str, Any]:
    if type_arguments and _parse_type(type_arguments[0]) != "text":
        raise PowerQueryMScriptError(
            "Delimiter extraction returns text; a non-text output type declaration cannot be preserved."
        )
    each_match = re.fullmatch(r"each\s+(.+)", expression, re.DOTALL)
    if each_match is None:
        raise PowerQueryMScriptError(
            f"Unsupported Table.TransformColumns function {expression!r}."
        )
    conditional = each_match.group(1).strip()
    guarded_call = re.fullmatch(
        r'if\s+_\s*=\s*null\s+then\s+null\s+else\s+'
        r'if\s+_\s*=\s*""\s+then\s+""\s+else\s+(.+)',
        conditional, re.DOTALL,
    )
    if guarded_call is None:
        raise PowerQueryMScriptError(
            "Delimiter extraction must preserve null and guard empty text."
        )
    call = _CALL.fullmatch(guarded_call.group(1).strip())
    if call is None:
        raise PowerQueryMScriptError("The guarded delimiter extraction call is invalid.")
    arguments = _split_top_level(call.group(2), ",")
    if not arguments or arguments[0].strip() != "_":
        raise PowerQueryMScriptError("A delimiter extraction must operate on the current cell.")
    if call.group(1) in {"Text.BeforeDelimiter", "Text.AfterDelimiter"}:
        if len(arguments) not in {2, 3}:
            raise PowerQueryMScriptError("Text delimiter extraction accepts a delimiter and optional occurrence.")
        occurrence = _parse_nonnegative_integer(arguments[2]) if len(arguments) == 3 else 0
        return {
            "op": "extract_text_by_delimiter",
            "column": column,
            "side": "before" if call.group(1) == "Text.BeforeDelimiter" else "after",
            "delimiter": _parse_string(arguments[1]),
            "occurrence": occurrence,
        }
    if call.group(1) == "Text.BetweenDelimiters":
        if len(arguments) not in {3, 4, 5}:
            raise PowerQueryMScriptError(
                "Text.BetweenDelimiters accepts start/end delimiters and optional numeric occurrences."
            )
        return {
            "op": "extract_text_between_delimiters",
            "column": column,
            "start_delimiter": _parse_string(arguments[1]),
            "end_delimiter": _parse_string(arguments[2]),
            "start_occurrence": _parse_nonnegative_integer(arguments[3]) if len(arguments) >= 4 else 0,
            "end_occurrence": _parse_nonnegative_integer(arguments[4]) if len(arguments) == 5 else 0,
        }
    raise PowerQueryMScriptError(f"Unsupported delimiter extraction function {call.group(1)!r}.")


def _validate_m_text_inputs(
    steps: list[dict[str, Any]],
    *,
    m_script_custom_types: bool = False,
    parameter_names: set[str] | None = None,
    query_functions: list[dict[str, Any]] | None = None,
    initial_column_types: dict[str, str] | None = None,
) -> None:
    text_operations = {
        "extract_text_by_delimiter", "extract_text_between_delimiters",
        "split_column", "split_column_by_each_delimiter", "split_column_to_rows",
        "split_column_by_positions", "merge_columns", "trim_text", "clean_text",
        "lowercase_text", "uppercase_text", "proper_case_text", "reverse_text",
        "keep_duplicates",
    }
    nontext_unpivot_values: set[str] = set()
    pivot_seen = False
    transpose_seen = False
    schema_uncertain = False
    explicitly_text_columns: set[str] = set()
    function_map = {item["name"]: item for item in (query_functions or [])}
    function_names = set(function_map)
    safe_after_transpose = {
        "keep_columns", "remove_column", "rename_column", "reorder_columns",
        "keep_top_rows", "remove_top_rows", "keep_bottom_rows", "remove_bottom_rows",
        "remove_sparse_top_rows", "remove_sparse_bottom_rows",
        "keep_range_rows", "remove_alternate_rows", "add_index_column", "remove_blank_rows",
        "remove_rows_with_errors", "keep_rows_with_errors", "replace_error_values", "reverse_rows",
    }

    def types_before(index: int) -> dict[str, str]:
        return _m_column_types_after_steps(
            steps[:index], initial_column_types
        )

    for index, step in enumerate(steps):
        op = step["op"]
        if transpose_seen and op not in safe_after_transpose:
            raise PowerQueryMScriptError(
                f"M operation {op!r} after Table.Transpose is not supported because the "
                "bounded local M bridge cannot infer transformed types for generated columns."
            )
        text_filter_operators = {
            "contains", "does_not_contain", "begins_with",
            "does_not_begin_with", "ends_with", "does_not_end_with",
        }
        filter_text_columns = (
            [step["column"]]
            if op == "filter_rows" and step["operator"] in text_filter_operators
            else [
                clause["column"] for clause in step["clauses"]
                if clause["operator"] in text_filter_operators
            ]
            if op == "filter_rows_advanced"
            else []
        )
        filter_uses_text = bool(filter_text_columns)
        if op in text_operations or filter_uses_text:
            if pivot_seen:
                raise PowerQueryMScriptError(
                    "M text operations after Pivot are not supported: Pivot creates "
                    "data-derived columns whose names and types cannot be statically tracked."
                )
            types = types_before(index)
            columns = (
                step["columns"]
                if op in {"merge_columns", "keep_duplicates"}
                else filter_text_columns
                if filter_uses_text
                else [step["column"]]
            )
            for column in columns:
                explicitly_text = column in explicitly_text_columns or any(
                    prefix.endswith(".*") and column.startswith(prefix[:-1])
                    for prefix in explicitly_text_columns
                )
                # UX16.3 OI-306, OI-317: Power BI accepts Text.Trim / Clean / Lower / Upper / Proper / Reverse on a text or
                # an any column (UX16_pbi_answers.md rows 5-6, UX19_B2 oi317_*), so these keep their M after Demote and the like.
                if schema_uncertain and not explicitly_text and op not in {
                        "trim_text", "clean_text", "lowercase_text", "uppercase_text", "proper_case_text", "reverse_text"}:
                    raise PowerQueryMScriptError(
                        f"M text operation {op!r} after a schema reshaping step requires an "
                        f"explicit text conversion for {column!r}: change the type of {column!r} to Text first."
                    )
                # UX28.B2 OI-732: a mixed Custom Column takes these too, as on an appended query (OI-519: a number cell is
                # then an error cell). It is also in nontext_unpivot_values, because it is not declared text.
                mixed = op in {"trim_text", "clean_text", "lowercase_text", "uppercase_text", "proper_case_text",
                               "reverse_text"} and isinstance(types.get(column), MixedAnyType)
                if not mixed and (column in nontext_unpivot_values or types.get(column, "text") != "text"):
                    raise PowerQueryMScriptError(
                        f"M text operation {op!r} requires {column!r} to remain text-typed."
                    )

        if op in {"promote_headers", "demote_headers", "transpose_table"}:
            if op == "transpose_table":
                transpose_seen = True
            schema_uncertain = True
            explicitly_text_columns.clear()
            nontext_unpivot_values.clear()
        elif op == "pivot_column":
            pivot_seen = True
            schema_uncertain = True
            explicitly_text_columns.clear()
            nontext_unpivot_values.clear()
        elif op == "unpivot_columns":
            types = types_before(index)
            unpivoted_nontext = any(
                column in nontext_unpivot_values
                or types.get(column, "text") != "text"
                or (schema_uncertain and column not in explicitly_text_columns)
                for column in step["columns"]
            )
            nontext_unpivot_values.difference_update(step["columns"])
            nontext_unpivot_values.discard(step["value_name"])
            if schema_uncertain:
                explicitly_text_columns.add(step["attribute_name"])
                explicitly_text_columns.discard(step["value_name"])
            if unpivoted_nontext:
                nontext_unpivot_values.add(step["value_name"])
            elif schema_uncertain:
                explicitly_text_columns.add(step["value_name"])
        elif op == "unpivot_other_columns":
            types = types_before(index)
            retained = set(step["columns"])
            unpivoted_nontext = any(
                column not in retained and column_type != "text"
                for column, column_type in types.items()
            ) or any(column not in retained for column in nontext_unpivot_values)
            nontext_unpivot_values.intersection_update(retained)
            nontext_unpivot_values.discard(step["value_name"])
            if schema_uncertain:
                explicitly_text_columns.add(step["attribute_name"])
                explicitly_text_columns.discard(step["value_name"])
            if unpivoted_nontext:
                nontext_unpivot_values.add(step["value_name"])
        elif op == "group_by":
            previous_nontext = nontext_unpivot_values
            previous_explicit_text = explicitly_text_columns

            def is_explicit_text(column: str) -> bool:
                return column in previous_explicit_text or any(
                    prefix.endswith(".*") and column.startswith(prefix[:-1])
                    for prefix in previous_explicit_text
                )

            grouped_nontext = {
                column for column in step["columns"] if column in previous_nontext
            }
            grouped_explicit_text = {
                column for column in step["columns"] if is_explicit_text(column)
            }
            for aggregate in step["aggregations"]:
                if aggregate["operation"] not in {"min", "max"}:
                    continue
                source_column = aggregate["column"]
                output_column = aggregate["new_name"]
                if source_column in previous_nontext:
                    grouped_nontext.add(output_column)
                if is_explicit_text(source_column):
                    grouped_explicit_text.add(output_column)

            nontext_unpivot_values.clear()
            nontext_unpivot_values.update(grouped_nontext)
            explicitly_text_columns.clear()
            explicitly_text_columns.update(grouped_explicit_text)
        elif op == "rename_column" and step["column"] in nontext_unpivot_values:
            nontext_unpivot_values.discard(step["column"])
            nontext_unpivot_values.add(step["new_name"])
        elif op == "rename_column":
            if step["column"] in explicitly_text_columns:
                explicitly_text_columns.discard(step["column"])
                explicitly_text_columns.add(step["new_name"])
        elif op == "remove_column":
            nontext_unpivot_values.discard(step["column"])
            explicitly_text_columns.discard(step["column"])
        elif op == "keep_columns":
            nontext_unpivot_values.intersection_update(step["columns"])
            explicitly_text_columns.intersection_update(step["columns"])
        elif op == "duplicate_column" and step["column"] in nontext_unpivot_values:
            nontext_unpivot_values.add(step["new_name"])
        elif op == "duplicate_column" and step["column"] in explicitly_text_columns:
            explicitly_text_columns.add(step["new_name"])
        elif op in {"convert_type", "convert_type_using_locale", "transform_column_types"}:
            for typed_column, typed_name in (
                step["columns"] if op == "transform_column_types"
                else [(step["column"], step["type"])]
            ):
                if canonical_column_type(typed_name) == "text":
                    nontext_unpivot_values.discard(typed_column)
                    if schema_uncertain:
                        explicitly_text_columns.add(typed_column)
                else:
                    nontext_unpivot_values.add(typed_column)
                    explicitly_text_columns.discard(typed_column)
        elif op in {"split_column", "split_column_by_each_delimiter", "split_column_by_positions"}:
            nontext_unpivot_values.discard(step["column"])
            if schema_uncertain:
                explicitly_text_columns.discard(step["column"])
                if op == "split_column":
                    explicitly_text_columns.update({f"{step['column']}.1", f"{step['column']}.2"})
                elif op == "split_column_by_each_delimiter":
                    # Store the known-text prefix for generated, data-dependent names.
                    explicitly_text_columns.add(f"{step['column']}.*")
                else:
                    explicitly_text_columns.update(
                        f"{step['column']}.{part}"
                        for part in range(1, len(step["positions"]) + 1)
                    )
        elif op == "split_column_to_rows":
            nontext_unpivot_values.discard(step["column"])
        elif op in {"extract_text_by_delimiter", "extract_text_between_delimiters"}:
            nontext_unpivot_values.discard(step["column"])
        elif op == "merge_columns":
            nontext_unpivot_values.difference_update(step["columns"])
            explicitly_text_columns.difference_update(step["columns"])
            if schema_uncertain:
                explicitly_text_columns.add(step["new_name"])
        elif op in {"trim_text", "clean_text", "lowercase_text", "uppercase_text", "proper_case_text", "reverse_text"}:
            nontext_unpivot_values.discard(step["column"])
        elif op == "transform_column_function":
            nontext_unpivot_values.discard(step["column"])
        elif op in {"add_custom_column", "conditional_column"}:
            name = step["name"]
            formula_tree = None
            m_only_formula = False
            if op == "add_custom_column":
                try:
                    formula_tree = compile_expression(
                        step["expression"],
                        allowed_symbols=parameter_names,
                        function_names=function_names,
                    )
                except ExpressionError as exc:
                    if usable_m_formula(
                        step["expression"],
                        app_names={*(parameter_names or ()), *(function_names or ())},
                    ) is None:
                        raise PowerQueryMScriptError(
                            f"Unsupported custom-column expression: {exc}"
                        ) from exc
                    m_only_formula = True
            if formula_tree is not None and function_map:
                from analytics_studio.query_functions import wrong_argument_count
                mismatch = wrong_argument_count(formula_tree, function_map)
                if mismatch:
                    raise PowerQueryMScriptError(f"Custom column formula: {mismatch}")
            if op == "add_custom_column" and m_script_custom_types:
                types = types_before(index)
                if m_only_formula:
                    # No static type for an M-only formula: Text.From(...) gives text, and the Extract / Date / Rounding
                    # commands (UX5.4) know their own result type.
                    from analytics_studio import pq_column_commands as pcc

                    inferred_type = (
                        "text" if _unwrap_text_from(step["expression"]) != step["expression"]
                        else pcc.formula_output_type(step["expression"], types)
                    )
                    declared = step.get("output_type", "text")
                    if inferred_type is None and _sample_fits_type(step["expression"], types, declared):
                        inferred_type = declared
                else:
                    inferred_type = _m_expression_type(
                        formula_tree,
                        types,
                        nontext_unpivot_values,
                        schema_uncertain,
                        explicitly_text_columns,
                        function_map,
                    )
                output_type = step.get("output_type", "text")
                # OI-009: a whole-number result is a number; a step saved as decimal_number holds it. A formula with a function
                # call keeps its old reading (a pasted script with one stays a script step).
                if inferred_type is None and formula_tree is not None:
                    inferred_type = _mixed_branch_type(formula_tree, types, function_map)
                any_type = output_type == "any" and inferred_type != "invalid"  # OI-009: "any" holds every kind
                if inferred_type != output_type and not any_type and not (
                    (inferred_type, output_type) == ("whole_number", "decimal_number")
                    and not re.search(r"\b[A-Za-z]+\.[A-Za-z]+\s*\(", step["expression"])
                ):
                    if inferred_type is None:
                        inferred_label = "unknown"
                    elif inferred_type == "invalid":
                        inferred_label = "invalid or incompatible"
                    else:
                        inferred_label = inferred_type.replace("_", " ")
                    raise PowerQueryMScriptError(
                        "A custom-column expression must produce "
                        f"{output_type.replace('_', ' ')}; its inferred type is "
                        f"{inferred_label}."
                    )
            if step.get("output_type", "text") == "text":
                nontext_unpivot_values.discard(name)
            else:
                nontext_unpivot_values.add(name)
            if schema_uncertain:
                if step.get("output_type", "text") == "text":
                    explicitly_text_columns.add(name)

        if op in text_operations and schema_uncertain:
            if op == "merge_columns":
                explicitly_text_columns.add(step["new_name"])
            elif op in {"split_column_to_rows", "extract_text_by_delimiter", "extract_text_between_delimiters", "trim_text", "clean_text", "lowercase_text", "uppercase_text", "proper_case_text", "reverse_text"}:
                explicitly_text_columns.add(step["column"])


def _m_expression_type(
    expression: tuple[Any, ...],
    column_types: dict[str, str],
    nontext_columns: set[str],
    schema_uncertain: bool,
    explicitly_text_columns: set[str],
    function_map: dict[str, dict[str, Any]] | None = None,
) -> str | None:
    """Infer the expression types needed to keep M custom columns text-safe."""
    numeric_types = {"whole_number", "decimal_number", "number", "currency"}
    type_error = object()
    null_type = object()

    def has_known_type_mismatch(
        arguments: list[Any], accepted_types: set[str], nullable_positions: set[int] | None = None
    ) -> bool:
        """Reject a known incompatible argument even when a sibling is unknown."""
        nullable_positions = nullable_positions or set()
        for index, argument in enumerate(arguments):
            if argument is None:
                continue  # An unknown field type must not hide a known bad sibling.
            if argument is null_type:
                if index not in nullable_positions:
                    return True
            elif argument not in accepted_types:
                return True
        return False

    def whole_operand(node: tuple[Any, ...], inferred: Any) -> bool:
        """A whole-number column, or a literal written without a decimal part (2, not 2.0)."""
        if node[0] == "literal":
            value = node[1]
            return isinstance(value, Decimal) and value == value.to_integral_value() and value.as_tuple().exponent >= 0
        return inferred == "whole_number"

    def infer(node: tuple[Any, ...]) -> Any:
        kind = node[0]
        if kind == "literal":
            value = node[1]
            if isinstance(value, str):
                return "text"
            if isinstance(value, bool):
                return "boolean"
            if isinstance(value, Decimal):
                return "decimal_number"
            if value is None:
                return null_type
            return None
        if kind == "field":
            column = node[1]
            explicitly_text = column in explicitly_text_columns or any(
                prefix.endswith(".*") and column.startswith(prefix[:-1])
                for prefix in explicitly_text_columns
            )
            if schema_uncertain and not explicitly_text and column not in nontext_columns:
                # UX5.3 CL-002: a column a Changed Type (or a typed custom column) gave a number / date / True-False type after the
                # headers were promoted is known too; only a column nothing has typed stays unknown after a reshaping step.
                return None
            column_type = column_types.get(column, "text")
            if column in nontext_columns and column_type == "text":
                return None
            return column_type
        if kind == "user_call":
            from analytics_studio.query_functions import function_parameters
            definition = (function_map or {}).get(node[1])
            if definition is None or len(node[2]) != len(function_parameters(definition)):
                return None
            for argument, (_name, expected_type) in zip(node[2], function_parameters(definition)):
                if infer(argument) not in {expected_type, None, null_type}:
                    return type_error
            return definition["return_type"]
        if kind == "call":
            name, arguments = node[1], [infer(argument) for argument in node[2]]
            if type_error in arguments:
                return type_error
            if name == "Text.From":
                return null_type if arguments and arguments[0] is null_type else "text"
            if name in {
                "Text.Upper", "Text.Lower", "Text.Trim", "Text.Clean", "Text.Replace"
            }:
                nullable_positions = {0}
                if has_known_type_mismatch(arguments, {"text"}, nullable_positions):
                    return type_error
                return null_type if arguments and arguments[0] is null_type else "text"
            if name == "Text.Length":
                if has_known_type_mismatch(arguments, {"text"}, {0}):
                    return type_error
                return null_type if arguments and arguments[0] is null_type else "whole_number"
            if name in {"Text.Contains", "Text.StartsWith", "Text.EndsWith"}:
                if has_known_type_mismatch(arguments, {"text"}, {0}):
                    return type_error
                return null_type if arguments and arguments[0] is null_type else "boolean"
            if name == "Number.From":
                return null_type if arguments and arguments[0] is null_type else "decimal_number"
            if name == "Number.Abs":
                if has_known_type_mismatch(arguments, numeric_types, {0}):
                    return type_error
                return null_type if arguments and arguments[0] is null_type else "decimal_number"
            if name == "Number.Round":
                # The local evaluator has no verified meaning for an explicit null
                # precision, though M's signature permits it; keep that shape blocked.
                if has_known_type_mismatch(arguments, numeric_types, {0}):
                    return type_error
                if arguments and arguments[0] is null_type:
                    return null_type
                digits = node[2][1] if len(node[2]) == 2 else None
                if digits is not None and digits[0] == "unary" and digits[1] == "-" and digits[2][0] == "literal":
                    digits = ("literal", -digits[2][1]) if isinstance(digits[2][1], Decimal) else None
                if (
                    digits is not None and digits[0] == "literal"
                    and isinstance(digits[1], Decimal) and digits[1] <= 0
                ):
                    return "whole_number"  # the Round command gives whole numbers for digits <= 0 (UX5.4; from docs, not measured)
                return "decimal_number"
            if name in {"Number.RoundUp", "Number.RoundDown"}:
                if has_known_type_mismatch(arguments, numeric_types, {0}):
                    return type_error
                return null_type if arguments and arguments[0] is null_type else "whole_number"
            if name in {"Text.Start", "Text.End", "Text.Middle"}:
                if has_known_type_mismatch(arguments[:1], {"text"}, {0}):
                    return type_error
                return null_type if arguments and arguments[0] is null_type else "text"
            if name in {"Date.MonthName", "Date.DayOfWeekName"}:
                if has_known_type_mismatch(arguments[:1], {"date", "datetime"}, {0}):
                    return type_error
                return null_type if arguments and arguments[0] is null_type else "text"
            if name == "Date.QuarterOfYear":
                if has_known_type_mismatch(arguments, {"date", "datetime"}, {0}):
                    return type_error
                return null_type if arguments and arguments[0] is null_type else "whole_number"
            if name in {"Date.StartOfMonth", "Date.EndOfMonth"}:
                if has_known_type_mismatch(arguments, {"date", "datetime"}, {0}):
                    return type_error
                if arguments and arguments[0] is null_type:
                    return null_type
                return arguments[0] if arguments and arguments[0] in {"date", "datetime"} else None
            if name == "Date.From":
                return null_type if arguments and arguments[0] is null_type else "date"
            if name in {"Date.Year", "Date.Month", "Date.Day"}:
                if has_known_type_mismatch(arguments, {"date", "datetime"}, {0}):
                    return type_error
                return null_type if arguments and arguments[0] is null_type else "whole_number"
            return None
        if kind == "if":
            condition = infer(node[1])
            when_true, when_false = infer(node[2]), infer(node[3])
            if type_error in (condition, when_true, when_false):
                return type_error
            if condition is null_type or (condition is not None and condition != "boolean"):
                return type_error
            when_true = None if when_true is null_type else when_true
            when_false = None if when_false is null_type else when_false
            return when_true if when_true == when_false else None
        if kind == "coalesce":
            left, right = infer(node[1]), infer(node[2])
            if type_error in (left, right):
                return type_error
            left = None if left is null_type else left
            right = None if right is null_type else right
            return left if left == right else None
        if kind == "unary":
            operator, operand = node[1], infer(node[2])
            if operand is type_error:
                return type_error
            if operator == "not":
                if operand is None or operand is null_type:
                    return None
                return "boolean" if operand == "boolean" else type_error
            if operand is None or operand is null_type:
                return None
            return operand if operand in numeric_types else type_error
        if kind == "binary":
            operator, left, right = node[1], infer(node[2]), infer(node[3])
            if type_error in (left, right):
                return type_error
            left = None if left is null_type else left
            right = None if right is null_type else right
            if operator == "&":
                if left is None or right is None:
                    return None
                return "text" if left == right == "text" else type_error
            if operator in {"and", "or"}:
                if left is None or right is None:
                    return None
                return "boolean" if left == right == "boolean" else type_error
            if operator in {"=", "<>", "<", "<=", ">", ">="}:
                if left is None or right is None:
                    return None
                if left != right and not (left in numeric_types and right in numeric_types):
                    return type_error
                return "boolean"
            if operator == "-" and left is not None and left == right and left in {"date", "datetime"}:
                return "duration"  # UX8.3 B: date - date and datetime - datetime (measured: tests/pq_audit1_answers.json key 348, pq_datetime_answers.json d1_26, d1_157)
            if operator in {"+", "-", "*", "/"}:
                if left is None or right is None:
                    return None
                if left not in numeric_types or right not in numeric_types:
                    return type_error
                if operator != "/" and whole_operand(node[2], left) and whole_operand(node[3], right):
                    return "whole_number"  # whole +, -, * whole stays whole (Power BI; from docs, not measured)
                return "decimal_number"
        return None

    result = infer(expression)
    # A definite null is an empty cell in the local normalized-text model.
    if result is null_type:
        return "text"
    if result is type_error:
        return "invalid"
    return result


_TYPE_SAMPLES: dict[str, Any] = {
    "text": "1", "whole_number": 1, "decimal_number": Decimal("1.5"), "boolean": True, "date": date(2024, 1, 15),
    "datetime": datetime(2024, 1, 15, 12, 30), "time": time(12, 30), "duration": timedelta(days=1),
}


def _sample_fits_type(expression: str, column_types: dict[str, str], type_name: str) -> bool:
    """Whether an M-only formula gives a ``type_name`` value: it is run in the M engine on one sample row of the column types
    (OI-101). A ``#date`` literal or a function call has no static type here, and without one the step could not be shown as M.
    The result is checked like each stored cell; False when the formula cannot run or gives nothing."""
    from analytics_studio.query_functions import validate_typed_scalar

    # Only date formulas (the OI-101 case): any other call keeps its old reading (a pasted script stays a script step), and a
    # formula that reads the clock has no fixed result.
    bare = re.sub(r'"(?:[^"]|"")*"|\[[^\[\]]*\]', " ", expression)
    families = set(re.findall(r"\b([A-Za-z]+)\.[A-Za-z]+", bare))
    if not (families or re.search(r"#date(?:time)?\b", bare)) or families - {"Date", "DateTime", "Duration"}:
        return False
    if re.search(r"Now\b|\.IsIn", bare):
        return False
    compiled = usable_m_formula(expression)
    if compiled is None:
        return False
    row = {name: _TYPE_SAMPLES.get(kind, "1") for name, kind in column_types.items()}
    for name in re.findall(r"\[([^\[\]]+)\]", expression):
        row.setdefault(name, _TYPE_SAMPLES["text"])
    try:
        with C.begin_evaluation(), B.limit(input_rows=1, input_cells=len(row), input_chars=len(row)):
            value = evaluate_m_formula(compiled, row)
        if value is None or isinstance(value, PowerQueryCellError):
            return False
        validate_typed_scalar(type_name, value)
    except Exception:  # noqa: BLE001 - a formula the engine refuses, or a value of another type
        return False
    return True


def _branch_types(
    tree: tuple[Any, ...], column_types: dict[str, str], functions: dict[str, dict[str, Any]] | None,
) -> set[str] | None:
    """The types the branches of an if / ?? formula can give (a null branch gives none); None when one has no known type."""
    if tree[0] in {"if", "coalesce"}:
        found: set[str] = set()
        for branch in tree[2:] if tree[0] == "if" else tree[1:]:
            kinds = _branch_types(branch, column_types, functions)
            if kinds is None:
                return None
            found |= kinds
        return found
    if tree == ("literal", None):
        return set()
    kind = _m_expression_type(tree, column_types, set(), False, set(), functions)
    return None if kind in {None, "invalid"} else {kind}


def _mixed_branch_type(
    tree: tuple[Any, ...], column_types: dict[str, str], functions: dict[str, dict[str, Any]] | None,
) -> str | None:
    """OI-009: "any" for branches that give numbers and texts (Power BI, oi009_mixed: the number stays a number). None for
    every other mix: it was not measured, the single-type rules answer."""
    # A text predicate needs the Conditional Column shape in this app's M subset, so such a formula stays text, as before.
    if tree[0] not in {"if", "coalesce"} or _m_has_text_predicate(tree):
        return None
    kinds = _branch_types(tree, column_types, functions) or set()
    numbers = {"whole_number", "decimal_number", "number", "currency"}
    return "any" if "text" in kinds and kinds & numbers and kinds <= numbers | {"text"} else None


def _is_mixed_formula(expression: str, column_types: dict[str, str] | None) -> bool:
    try:
        tree = compile_expression(expression)
    except ExpressionError:
        return False
    return _mixed_branch_type(tree, dict(column_types or {}), None) == "any"


def infer_custom_column_output_type(
    expression: str,
    column_types: dict[str, str] | None,
    *,
    parameter_names: set[str] | None = None,
    functions: dict[str, dict[str, Any]] | None = None,
) -> str:
    """The output type a NEW custom column gets when the user did not pick one (UX5.3, CL-002).

    Power BI's Custom Column does not turn the result into text: ``each [Qty] * 2`` holds the numbers 2, 4, 6 (no type is written;
    Table.AddColumn page, from docs, not measured). The editor used to store such a step with no output type, which the engine reads as
    text, so a chart that sums the column needed a Change Type first. The type is the one the M check in ``parse_m_script`` already
    infers for the same formula, so the step stays valid there. A formula whose type cannot be known (an unknown branch,
    unknown functions, an error) keeps "text", the old result. Number and text branches give "any" (OI-009)."""
    try:
        tree = compile_expression(
            expression,
            allowed_symbols=set(parameter_names or ()),
            function_names=set(functions or ()),
        )
    except ExpressionError:
        return "text"
    inferred = _m_expression_type(
        tree, dict(column_types or {}), set(), False, set(), functions,
    )
    if inferred in {"whole_number", "decimal_number", "boolean", "date", "datetime", "duration"}:
        return inferred
    if inferred is None:
        return _mixed_branch_type(tree, dict(column_types or {}), functions) or "text"
    return "text"


def _parse_braced_items(value: str) -> list[str]:
    text = value.strip()
    if not text.startswith("{") or not text.endswith("}"):
        raise PowerQueryMScriptError("Expected an M list enclosed in braces.")
    inner = text[1:-1].strip()
    return [] if not inner else [part.strip() for part in _split_top_level(inner, ",")]


def _parse_each_expression(value: str) -> str:
    match = re.match(r"each\s+(.+)\Z", value.strip(), re.IGNORECASE | re.DOTALL)
    if match is None:
        raise PowerQueryMScriptError("A row expression must start with each.")
    return match.group(1).strip()


def _parse_each(
    value: str,
    *,
    parameter_names: set[str] | None = None,
    function_names: set[str] | None = None,
) -> str:
    expression = _decode_m_expression_literals(_parse_each_expression(value))
    try:
        compile_expression(
            expression,
            allowed_symbols=parameter_names,
            function_names=function_names,
        )
    except ExpressionError as exc:
        # A formula only the M engine runs (no app parameter or function inside) is a valid each expression.
        if usable_m_formula(
            expression, app_names={*(parameter_names or ()), *(function_names or ())}
        ) is None:
            raise PowerQueryMScriptError(f"Unsupported each expression: {exc}") from exc
    return expression


def _decode_m_expression_literals(expression: str) -> str:
    """Decode M string and quoted-field escapes before using the local expression parser."""
    result: list[str] = []
    index = 0
    while index < len(expression):
        if expression.startswith('[#"', index):
            cursor = index + 3
            while cursor < len(expression):
                if expression[cursor] == '"':
                    if expression.startswith('""', cursor):
                        cursor += 2
                        continue
                    if expression.startswith('"]', cursor):
                        raw_name = expression[index + 1:cursor + 1]
                        name = _parse_quoted(raw_name, prefix="#")
                        result.append('[#"' + name.replace('"', '""') + '"]')
                        index = cursor + 2
                        break
                    raise PowerQueryMScriptError("Invalid quoted M column reference in an expression.")
                cursor += 1
            else:
                raise PowerQueryMScriptError("Unclosed quoted M column reference in an expression.")
            continue
        if expression[index] != '"':
            result.append(expression[index])
            index += 1
            continue

        cursor = index + 1
        while cursor < len(expression):
            if expression[cursor] == '"':
                if expression.startswith('""', cursor):
                    cursor += 2
                    continue
                decoded = _parse_string(expression[index:cursor + 1])
                result.append('"' + decoded.replace('"', '""') + '"')
                index = cursor + 1
                break
            cursor += 1
        else:
            raise PowerQueryMScriptError("Unclosed M text literal in an expression.")
    return "".join(result)


def _compact_m_whitespace(value: str) -> str:
    """Ignore formatting whitespace without changing quoted M string values."""
    compact: list[str] = []
    in_string = False
    index = 0
    while index < len(value):
        character = value[index]
        if character == '"':
            compact.append(character)
            if in_string and index + 1 < len(value) and value[index + 1] == '"':
                compact.append('"')
                index += 2
                continue
            in_string = not in_string
        elif in_string or not character.isspace():
            compact.append(character)
        index += 1
    return "".join(compact)


def _sparse_boundary_helper_definition() -> str:
    return (
        'each List.Select(_, each _ <> null and '
        '(not (_ is text) or Text.Trim(_) <> ""))'
    )


def _sparse_boundary_predicate(helper_name: str) -> str:
    return (
        f"each try List.IsEmpty(List.Skip({helper_name}"
        "(Record.FieldValues(_)), 1)) otherwise false"
    )


def _is_sparse_boundary_helper_definition(expression: str) -> bool:
    return _compact_m_whitespace(expression) == _compact_m_whitespace(
        _sparse_boundary_helper_definition()
    )


def _is_sparse_boundary_predicate(expression: str, helper_name: str) -> bool:
    return _compact_m_whitespace(expression) == _compact_m_whitespace(
        _sparse_boundary_predicate(helper_name)
    )


def _looks_like_sparse_boundary_predicate(expression: str) -> bool:
    compact = _compact_m_whitespace(expression)
    return (
        compact.startswith("eachtryList.IsEmpty(List.Skip(")
        and "Record.FieldValues(_)" in compact
        and "otherwise" in compact
    )


def _parse_type(value: str) -> str:
    normalized = value.strip().casefold()
    types = {
        "currency.type": "fixed_decimal", "percentage.type": "percentage",  # UX7.3 C: the engine's measured conversions
        "type text": "text", "type any": "any", "type number": "decimal_number",
        "type logical": "boolean", "type date": "date",
        "type datetime": "datetime", "type time": "time", "type duration": "duration",
        "int64.type": "whole_number",
        "type decimal": "decimal_number",
    }
    if normalized not in types:
        raise PowerQueryMScriptError(f"Unsupported M column type {value!r}.")
    return types[normalized]


def _m_type(value: str) -> str:
    return {
        "text": "type text", "any": "type any", "whole_number": "Int64.Type",
        "decimal_number": "type number", "number": "type number",
        "fixed_decimal": "Currency.Type", "percentage": "Percentage.Type",
        "boolean": "type logical", "date": "type date",
        "datetime": "type datetime", "time": "type time", "duration": "type duration", "any": "type any",
    }[value]


def _parse_nonnegative_integer(value: str) -> int:
    parsed = _parse_nonnegative_or_signed_integer(value)
    if parsed < 0:
        raise PowerQueryMScriptError("A row count must be zero or greater.")
    return parsed


def _parse_nonnegative_or_signed_integer(value: str) -> int:
    try:
        parsed = int(value.strip())
    except ValueError as exc:
        raise PowerQueryMScriptError("Expected a whole-number argument.") from exc
    if abs(parsed) > 2**63 - 1:
        raise PowerQueryMScriptError("Whole-number arguments must fit in a signed 64-bit integer.")
    return parsed


def _expect_count(function: str, arguments: list[str], count: int) -> None:
    if len(arguments) != count:
        raise PowerQueryMScriptError(f"{function} needs {count} argument(s) after the input table.")


def _parse_name(value: str) -> str:
    text = value.strip()
    if _is_regular_identifier(text):
        return text
    return _parse_quoted(text, prefix="#")


def _parse_query_reference(value: str) -> str:
    return _parse_quoted(value.strip(), prefix="#")


def _validate_append_source_names(names: list[str]) -> list[str]:
    if not isinstance(names, list) or len(names) != 2:
        raise PowerQueryMScriptError(
            "The local Table.Combine source needs exactly two query references."
        )
    result: list[str] = []
    for name in names:
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name.strip()) > 120
            or any(ord(character) < 32 for character in name)
        ):
            raise PowerQueryMScriptError(
                "Append source references must be valid query names."
            )
        result.append(name.strip())
    if result[0].casefold() == result[1].casefold():
        raise PowerQueryMScriptError(
            "An Append query must reference two distinct queries."
        )
    return result


def _parse_table_combine_source(value: str) -> list[str]:
    match = _CALL.fullmatch(value.strip())
    if match is None or match.group(1) != "Table.Combine":
        raise PowerQueryMScriptError(
            "An Append query source must use Table.Combine with two query references."
        )
    arguments = _split_top_level(match.group(2), ",")
    _expect_count("Table.Combine", arguments, 1)
    sources = [
        _parse_query_reference(item)
        for item in _parse_braced_items(arguments[0])
    ]
    return _validate_append_source_names(sources)


def _parse_string(value: str) -> str:
    return _parse_quoted(value.strip(), prefix="")


def _parse_quoted(value: str, prefix: str) -> str:
    text = value.strip()
    start = len(prefix)
    if not text.startswith(prefix + '"') or not text.endswith('"'):
        raise PowerQueryMScriptError(f"Expected a quoted M name or text value, got {value!r}.")
    content = text[start + 1:-1]
    result: list[str] = []
    index = 0
    while index < len(content):
        if content.startswith("#(", index):
            close = content.find(")", index + 2)
            if close < 0:
                raise PowerQueryMScriptError("An M character escape is missing its closing parenthesis.")
            sequence = content[index + 2:close]
            for escaped in sequence.split(","):
                token = escaped.casefold()
                if token in {"cr", "lf", "tab"}:
                    result.append({"cr": "\r", "lf": "\n", "tab": "\t"}[token])
                elif token == "#":
                    result.append("#")
                elif re.fullmatch(r"(?:[0-9A-Fa-f]{4}|[0-9A-Fa-f]{8})", escaped):
                    codepoint = int(escaped, 16)
                    if 0xD800 <= codepoint <= 0xDFFF:
                        raise PowerQueryMScriptError("An M character escape cannot encode a surrogate.")
                    try:
                        result.append(chr(codepoint))
                    except ValueError as exc:
                        raise PowerQueryMScriptError("An M character escape is outside Unicode.") from exc
                else:
                    raise PowerQueryMScriptError(f"Unsupported M character escape {escaped!r}.")
            index = close + 1
            continue
        if content[index] == '"':
            if index + 1 < len(content) and content[index + 1] == '"':
                result.append('"')
                index += 2
                continue
            raise PowerQueryMScriptError("M text values escape quotes by doubling them.")
        if content[index] == "#" and index + 1 < len(content) and content[index + 1] == "(":
            raise PowerQueryMScriptError("M text escape could not be parsed.")
        if unicodedata.category(content[index]).startswith("C") or unicodedata.category(content[index]) in {"Zl", "Zp"}:
            raise PowerQueryMScriptError(
                "Non-graphic characters in M text must use character escape sequences."
            )
        result.append(content[index])
        index += 1
    return "".join(result)


def _comment_spans(value: str) -> list[tuple[int, int, bool, bool]]:
    """``(start, end, is_block, closed)`` of every M comment outside text and quoted names.

    ``//`` runs to the end of the line (the newline is not part of the span); ``/* ... */`` may
    span lines and an unclosed one runs to the end of the text.
    """
    spans: list[tuple[int, int, bool, bool]] = []
    quoted = False
    index = 0
    while index < len(value):
        char = value[index]
        if char == '"':
            if quoted and index + 1 < len(value) and value[index + 1] == '"':
                index += 2
                continue
            quoted = not quoted
            index += 1
            continue
        if not quoted and value.startswith("//", index):
            end = value.find("\n", index)
            end = len(value) if end < 0 else end
            spans.append((index, end, False, True))
            index = end
            continue
        if not quoted and value.startswith("/*", index):
            close = value.find("*/", index + 2)
            if close < 0:
                spans.append((index, len(value), True, False))
                break
            spans.append((index, close + 2, True, True))
            index = close + 2
            continue
        index += 1
    return spans


def _strip_line_comments(value: str) -> str:
    """Remove ``//`` and ``/* */`` comments (a block comment is whitespace in M)."""
    result: list[str] = []
    cursor = 0
    for start, end, is_block, closed in _comment_spans(value):
        if is_block and not closed:
            error = PowerQueryMScriptError(
                "A block comment starting with /* is not closed; add */ to end it."
            )
            error.line = value.count("\n", 0, start) + 1
            error.column = start - (value.rfind("\n", 0, start) + 1) + 1
            raise error
        result.append(value[cursor:start])
        if is_block:
            result.append(" ")
        cursor = end
    result.append(value[cursor:])
    return "".join(result)


def _mask_line_comments(value: str) -> str:
    """Replace comment characters with spaces without changing offsets (newlines are kept)."""
    result = list(value)
    for start, end, _is_block, _closed in _comment_spans(value):
        for index in range(start, end):
            if result[index] != "\n":
                result[index] = " "
    return "".join(result)


def _find_keyword(value: str, keyword: str) -> int:
    for index in _top_level_positions(value, keyword=keyword):
        before = value[index - 1] if index else " "
        after_index = index + len(keyword)
        after = value[after_index] if after_index < len(value) else " "
        if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
            return index
    return -1


def _find_last_keyword(value: str, keyword: str) -> int:
    for index in reversed(_top_level_positions(value, keyword=keyword)):
        before = value[index - 1] if index else " "
        after_index = index + len(keyword)
        after = value[after_index] if after_index < len(value) else " "
        if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
            return index
    return -1


def _find_top_level_character(value: str, target: str) -> int:
    for index in _top_level_positions(value, character=target):
        return index
    return -1


def _split_top_level(value: str, separator: str) -> list[str]:
    pieces: list[str] = []
    start = 0
    for index in _top_level_positions(value, character=separator):
        pieces.append(value[start:index])
        start = index + 1
    pieces.append(value[start:])
    return pieces


def _let_text_one_binding_per_line(text: str, head_inner: str) -> list[str] | None:
    """``text`` (``let ... in result``, in any layout) as lines: ``let``, one binding per line (comma after all but the
    last), ``in``, the result. The first bindings that read the same as ``head_inner``'s (compared without spacing
    differences) keep ``head_inner``'s lines. None when the text is not a let expression."""
    clean = _strip_line_comments(text).strip()
    if clean[:3].casefold() != "let" or (len(clean) > 3 and (clean[3].isalnum() or clean[3] == "_")):
        return None
    body = clean[3:].strip()
    in_position = _find_last_keyword(body, "in")
    if in_position < 0:
        return None
    result = body[in_position + 2:].strip()
    bindings = [item.strip() for item in _split_let_bindings(body[:in_position].strip().rstrip(",").strip())]
    if not bindings or any(not item for item in bindings) or not result:
        return None

    def collapse(value: str) -> str:
        return re.sub(r"\s+", " ", value).strip().rstrip(",").strip()

    head_bindings = [item.strip() for item in _split_let_bindings(head_inner.strip())]
    lines: list[str] = []
    used = 0
    if len(bindings) >= len(head_bindings) and all(
        collapse(bindings[index]) == collapse(item) for index, item in enumerate(head_bindings)
    ):
        lines = [line.rstrip() for line in head_inner.rstrip().split("\n")]
        used = len(head_bindings)
        if len(bindings) > used:
            lines[-1] = lines[-1].rstrip(",") + ","
    for index in range(used, len(bindings)):
        lines.append(f"    {bindings[index]}" + ("," if index < len(bindings) - 1 else ""))
    return ["let", *lines, "in", f"    {result}"]


def _split_let_bindings(value: str) -> list[str]:
    """Split let bindings while keeping commas inside nested let expressions."""
    return [value[start:end] for start, end in _let_binding_spans(value)]


def _let_binding_spans(value: str) -> list[tuple[int, int]]:
    """Return the (start, end) offsets of each top-level let binding."""
    pieces: list[tuple[int, int]] = []
    start = 0
    quoted = False
    paren = brace = bracket = nested_let = 0
    index = 0
    while index < len(value):
        character = value[index]
        if character == '"':
            if quoted and index + 1 < len(value) and value[index + 1] == '"':
                index += 2
                continue
            quoted = not quoted
            index += 1
            continue
        if quoted:
            index += 1
            continue

        matched_keyword = None
        for keyword in ("let", "in"):
            if value[index:index + len(keyword)].casefold() != keyword:
                continue
            before = value[index - 1] if index else " "
            after_index = index + len(keyword)
            after = value[after_index] if after_index < len(value) else " "
            if (before.isalnum() or before == "_") or (after.isalnum() or after == "_"):
                continue
            matched_keyword = keyword
            break
        if matched_keyword == "let":
            nested_let += 1
            index += 3
            continue
        if matched_keyword == "in" and nested_let:
            nested_let -= 1
            index += 2
            continue

        if character == "(" and not quoted:
            paren += 1
        elif character == ")" and not quoted:
            paren -= 1
        elif character == "{" and not quoted:
            brace += 1
        elif character == "}" and not quoted:
            brace -= 1
        elif character == "[" and not quoted:
            bracket += 1
        elif character == "]" and not quoted:
            bracket -= 1
        elif (
            character == "," and paren == brace == bracket == nested_let == 0
        ):
            pieces.append((start, index))
            start = index + 1
        index += 1
    pieces.append((start, len(value)))
    return pieces


def _top_level_positions(
    value: str,
    *,
    character: str | None = None,
    keyword: str | None = None,
) -> list[int]:
    positions: list[int] = []
    quoted = False
    paren = brace = bracket = 0
    index = 0
    while index < len(value):
        char = value[index]
        if char == '"':
            if quoted and index + 1 < len(value) and value[index + 1] == '"':
                index += 2
                continue
            quoted = not quoted
        elif not quoted:
            if paren == brace == bracket == 0:
                if character is not None and char == character:
                    positions.append(index)
                elif keyword is not None and value[index:index + len(keyword)].casefold() == keyword:
                    positions.append(index)
            if char == "(":
                paren += 1
            elif char == ")":
                paren -= 1
            elif char == "{":
                brace += 1
            elif char == "}":
                brace -= 1
            elif char == "[":
                bracket += 1
            elif char == "]":
                bracket -= 1
        index += 1
    return positions


def _m_string(value: str) -> str:
    escaped: list[str] = []
    text = str(value)
    for index, character in enumerate(text):
        if character == '"':
            escaped.append('""')
        elif character == "#" and index + 1 < len(text) and text[index + 1] == "(":
            escaped.append("#(#)")
        elif character == "\r":
            escaped.append("#(cr)")
        elif character == "\n":
            escaped.append("#(lf)")
        elif character == "\t":
            escaped.append("#(tab)")
        elif unicodedata.category(character).startswith("C") or unicodedata.category(character) in {"Zl", "Zp"}:
            codepoint = ord(character)
            digits = f"{codepoint:04X}" if codepoint <= 0xFFFF else f"{codepoint:08X}"
            escaped.append(f"#({digits})")
        else:
            escaped.append(character)
    return '"' + "".join(escaped) + '"'


def _m_quoted_name(value: str) -> str:
    return "#" + _m_string(value)


def _m_reference(value: str) -> str:
    return value if _is_regular_identifier(value) else _m_quoted_name(value)


def _m_string_list(values: list[str]) -> str:
    return "{" + ", ".join(_m_string(value) for value in values) + "}"


def _m_field(value: str) -> str:
    """Field reference; Power BI writes ``[Region]`` and quotes only unusual names."""
    if _IDENTIFIER.fullmatch(value):
        return "[" + value + "]"
    return "[" + _m_quoted_name(value) + "]"


SCRIPT_STEP_BINDING = "Source"  # the name a script-only query's step is followed by (see carry_step_metadata)
BLANK_QUERY_TEMPLATE = 'let\n    Source = ""\nin\n    Source'  # Get Data > Other > Blank Query starts here


ENGINE_REFUSAL_CAP = 300  # FB4: the engine's refusal shown after the translator's, in characters (ellipsis included)


def _engine_refusal_text(exc: Exception) -> str:
    """The engine's refusal as one plain line: whitespace and newlines collapsed, capped with an ellipsis (FB4)."""
    text = " ".join(str(exc).split()) or "The query engine gave no reason."
    text = re.sub(r"\b(decimal|whole)_number\b", r"\1 number", text)  # FB4: the type in words, shown here only
    if len(text) > ENGINE_REFUSAL_CAP:
        text = text[:ENGINE_REFUSAL_CAP - 1].rstrip() + "…"
    return text


def _fallback_refusal_text(translator: Exception, engine: Exception) -> str:
    """The translator's message (with line and column), then the engine's reason when it also refused the script (FB4)."""
    return f"{_error_text(translator)}\nThe query engine also refused it: {_engine_refusal_text(engine)}"


def _error_text(exc: Exception) -> str:
    """The message, with " (line L, column C)" when the error has a position."""
    message = str(exc)
    line = getattr(exc, "line", None)
    column = getattr(exc, "column", None)
    if line is not None and column is not None:
        message += f" (line {line}, column {column})"
    return message


class PowerQueryMEditorDialog(QDialog):
    """Edit and preview a safe linear subset of Power Query M."""

    def __init__(
        self,
        source_candidate: ImportCandidate,
        steps: list[dict[str, Any]],
        query_name: str,
        parent: QWidget | None = None,
        initial_script: str | None = None,
        parameters: dict[str, Any] | None = None,
        query_functions: list[dict[str, Any]] | None = None,
        source_query_names: list[str] | None = None,
        query_sources: list[dict[str, Any]] | None = None,
        source_column_types: dict[str, str] | None = None,
        step_names: list[str | None] | None = None,
        *,
        read_only_issues: list[dict[str, Any]] | None = None,
        script_only: bool = False,
        whole_query: bool = False,
        query_files: dict[str, tuple[str, bytes]] | None = None,
        done_check: Callable[[str, ImportCandidate, dict[str, str]], str | None] | None = None,
        note: str | None = None,
        script_parameters: list[dict[str, Any]] | None = None,
        script_query_names: tuple[str, ...] = (),
        script_query_tables: dict[str, Callable[[], tuple[Any, dict[str, str]]]] | None = None,
        script_source_name: str | None = None,
        reference_preview: Callable[[str], tuple[Any, str | None]] | None = None,
        reference_applies: Callable[[str], bool] | None = None,
        source_preamble: list[tuple[str, str]] | None = None,
        import_step_count: int = 0,
    ) -> None:
        super().__init__(parent)
        apply_light_dialog_theme(self)
        # UX2.4b: how many of the steps are the import steps a Load source is shown with (Promoted Headers, Changed Type)
        self._import_step_count = max(0, int(import_step_count)) if source_preamble else 0
        self._source_preamble = list(source_preamble) if source_preamble else None  # UX2.3: Excel/CSV import source
        # Whole-query mode (REF1a): the project's parameter records (staged values in a session) and the other query
        # names, which every preview and Done of a script binds and checks.
        self._script_parameters = list(script_parameters or [])
        self._script_query_names = tuple(script_query_names)
        self._script_query_tables = dict(script_query_tables) if script_query_tables is not None else None
        # REF2: the parent query's current name (a query that starts from another query), and the controller's check
        # of a script that starts from one (Blank Query preview; Done creates the same query)
        self._script_source_name = script_source_name
        self._reference_preview = reference_preview
        self._reference_applies = reference_applies  # REF2/F3: only a parent that is a model table takes the reference path
        self._read_only_issues = read_only_issues
        # One script step: Done checks the text as a script (no translator); see _script_only_steps.
        self._script_only = bool(script_only)
        # Whole-query mode (Blank Query): the text is the whole query, run by m_query_source.evaluate_m_query.
        self._whole_query = bool(whole_query)
        # Whole-query mode: the files the script reads, {script path: (Mac path, bytes)}, chosen with the button (CSV1)
        # Preloaded before the first preview (S2b-2): {script path: (Mac path, bytes)}, a refused file is simply absent
        self.query_files: dict[str, tuple[str, bytes]] = {
            str(script_path): (str(mac_path), data)
            for script_path, (mac_path, data) in (query_files or {}).items()
        }
        # Whole-query Done asks this for a refusal text (S2b-2); None accepts the previewed script
        self._done_check = done_check
        self._file_script_path: str | None = None
        self._file_script_kind: str = "csv"  # the read kind of _file_script_path: csv or excel
        # The Mac paths the current preview was built from: Done saves exactly these (CSV1)
        self._previewed_files: dict[str, str] = {}
        self._source_candidate = source_candidate
        self._query_name = query_name
        self._source_column_types = {
            str(name): canonical_column_type(str(column_type))
            for name, column_type in (source_column_types or {}).items()
        }
        self._source_query_names = (
            _validate_append_source_names(source_query_names)
            if source_query_names is not None
            else None
        )
        self._query_sources: dict[str, dict[str, Any]] = {}
        for item in query_sources or []:
            if not isinstance(item, dict):
                continue
            source_id = str(item.get("id", "")).strip()
            source_name = str(item.get("name", "")).strip()
            candidate = item.get("candidate")
            if (
                source_id
                and source_name
                and isinstance(candidate, ImportCandidate)
                and source_name.casefold() not in self._query_sources
            ):
                self._query_sources[source_name.casefold()] = {
                    "id": source_id,
                    "name": source_name,
                    "candidate": candidate,
                    "column_types": dict(item.get("column_types", {})),
                }
        from analytics_studio.query_functions import (
            QueryEvaluationContext,
            validate_query_functions,
        )
        self._query_functions = validate_query_functions(query_functions or [])
        self._parameters = QueryEvaluationContext(
            dict(parameters or {}), self._query_functions
        )
        self._parameter_names = set(self._parameters)
        self._steps: list[dict[str, Any]] | None = None
        self._step_bindings: list[str] = []
        self._parsed_bindings: list[str] = []
        # The query's applied steps: a script fallback runs only with none, or with the one script step (FB1)
        self._applied_steps: list[dict[str, Any]] = list(steps)
        # The translator's error when the text became a fallback script step; shown if the engine refuses it (FB1)
        self._fallback_errors: list[PowerQueryMScriptError] = []
        self._candidate: ImportCandidate | None = None
        self._preview_source_candidate: ImportCandidate | None = None
        self._previewed_script: str | None = None
        self.setWindowTitle("Advanced Editor")
        self.setMinimumSize(680, 500)
        self.resize(900, 650)
        self._rows_deferred = len(source_candidate.rows) > _LIVE_EVALUATION_ROWS

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.query_name_label = QLabel(query_name)
        self.query_name_label.setObjectName("powerQueryMQueryName")
        self.query_name_label.setStyleSheet("font-size: 16px; font-weight: 600; color: #273b49;")
        header.addWidget(self.query_name_label)
        header.addStretch(1)
        self.help_label = QLabel("Supported M subset")
        self.help_label.setObjectName("powerQueryMHelp")
        self.help_label.setStyleSheet("color: #526477;")
        help_text = (
            "Edit a let ... in query for the current table. The bounded local subset includes "
            "Table.SelectRows, column selection/rename/reorder, delimiter extract/split/merge, "
            "Table.Group, Pivot and Unpivot, Table.Range, RemoveLastN and AlternateRows, sorting, "
            "duplicate handling, type and text transforms, custom columns, row windows, headers, "
            "index columns, and fill operations. "
            "It is not the Microsoft Mashup runtime; source connections stay managed by the project."
        )
        if self._source_query_names is not None:
            help_text += (
                " This Append query starts with Table.Combine over its two saved source queries; "
                "use Home → Append Queries to change those inputs."
            )
        if self._whole_query:
            self.help_label.setText(
                "This query can read CSV files you choose. It cannot read other queries yet. "
                "Excel workbooks (.xlsx, .xlsm) you choose work too, as do Parquet (.parquet) and JSON (.json) files."
            )
            help_text = (
                "A query script: a let ... in expression that returns a table. "
                "It can read CSV, .txt or .tsv files, .xlsx or .xlsm workbooks, and .parquet or .json files you choose with Choose file...; "
                "it cannot read other queries yet."
            )
        self.help_label.setToolTip(help_text)
        header.addWidget(self.help_label)
        layout.addLayout(header)
        if note:
            # One line about button steps that run after the script (S2b-2)
            self.script_note_label = QLabel(note)
            self.script_note_label.setObjectName("powerQueryMScriptNote")
            self.script_note_label.setWordWrap(True)
            self.script_note_label.setStyleSheet("color: #526477;")
            layout.addWidget(self.script_note_label)

        self.editor = MCodeEditor()
        self.editor.setObjectName("powerQueryMEditor")
        if self._whole_query:
            initial_script = initial_script if isinstance(initial_script, str) else ""
        elif self._read_only_issues is not None:
            issue_steps = [
                int(issue["step"]) for issue in self._read_only_issues
                if isinstance(issue, dict) and "step" in issue
            ]
            first_issue_index = min(issue_steps) - 1 if issue_steps else len(steps)
            if any(
                isinstance(issue, dict) and issue.get("operation") == "m_script"
                for issue in self._read_only_issues
            ):
                first_issue_index = 0  # a script with other steps: only the Source line is shown
            first_issue_index = max(0, min(first_issue_index, len(steps)))
            prefix_steps = steps[:first_issue_index]
            prefix_step_names = step_names[:first_issue_index] if step_names is not None else None
            try:
                base_script = steps_to_m_script(
                    prefix_steps, query_name,
                    parameter_names=self._parameter_names,
                    query_functions=self._query_functions,
                    source_query_names=self._source_query_names,
                    initial_column_types=self._source_column_types,
                    step_names=prefix_step_names,
                    source_preamble=self._source_preamble,
                )
            except Exception:
                base_script = f"let\n    Source = {_m_reference(query_name)}\nin\n    Source"
            issue_lines = [
                f"// Step {issue.get('step', '?')} ({issue.get('operation', 'operation')}): {issue.get('message', '')}"
                for issue in self._read_only_issues
            ]
            comment_block = "/* Not shown in M yet: */\n" + "\n".join(issue_lines)
            generated_script = base_script.rstrip() + "\n\n" + comment_block
            initial_script = generated_script
        else:
            try:
                generated_script = steps_to_m_script(
                    steps, query_name,
                    script_source_name=self._script_source_name,
                    parameter_names=self._parameter_names,
                    query_functions=self._query_functions,
                    source_query_names=self._source_query_names,
                    initial_column_types=self._source_column_types,
                    step_names=step_names,
                    source_preamble=self._source_preamble,
                )
            except (PowerQueryMScriptError, TransformationError) as exc:
                raise PowerQueryMScriptError(
                    f"The current applied steps cannot be represented in this M subset yet: {exc}"
                ) from exc
            # A script-only query always shows the stored script with the current query name (not the stored text).
            if self._script_only or not isinstance(initial_script, str) or not m_script_matches_steps(
                initial_script, query_name, steps,
                parameter_names=self._parameter_names,
                query_functions=self._query_functions,
                source_query_names=self._source_query_names,
                initial_column_types=self._source_column_types,
                source_preamble=self._source_preamble,
            ):
                initial_script = generated_script
        self._initial_text = initial_script
        self.editor.setPlainText(initial_script)
        self.editor.document().clearUndoRedoStacks()
        layout.addWidget(self.editor, 2)
        self.line_number_area = self.editor.line_number_area

        self.status_label = QLabel()
        self.status_label.setObjectName("powerQueryMStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)  # FB4: engine and data text never render as HTML
        self.error_label = self.status_label  # historical name used by callers
        layout.addWidget(self.status_label)

        self.preview = QTableView()
        self.preview.setObjectName("powerQueryMPreview")
        self.preview.horizontalHeader().setObjectName("powerQueryMPreviewHorizontalHeader")
        self.preview.verticalHeader().setObjectName("powerQueryMPreviewVerticalHeader")
        self.preview.setMinimumHeight(120)
        self.preview.setAlternatingRowColors(True)
        self.preview.horizontalHeader().setStretchLastSection(True)
        self.preview.setModel(ImportPreviewTableModel(self.preview))
        layout.addWidget(self.preview, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        self.done_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.done_button.setText("Done")
        self.done_button.setObjectName("powerQueryMDoneButton")
        self.done_button.setDefault(True)
        self.apply_button = self.done_button  # historical name used by callers
        self.cancel_button = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button.setText("Cancel")
        self.cancel_button.setObjectName("powerQueryMCancelButton")
        self.choose_file_button = QPushButton("Choose file...", self)
        self.choose_file_button.setObjectName("chooseQueryFileButton")
        self.choose_file_button.setVisible(False)
        self.choose_file_button.clicked.connect(self._choose_query_file)
        footer.addWidget(self.choose_file_button)
        footer.addWidget(self.buttons)
        layout.addLayout(footer)
        self.done_button.clicked.connect(self._accept_query)
        self.cancel_button.clicked.connect(self.request_cancel)

        self._evaluation_timer = QTimer(self)
        self._evaluation_timer.setSingleShot(True)
        self._evaluation_timer.setInterval(600 if self._whole_query else 300)
        self._evaluation_timer.timeout.connect(self._preview_query)
        self.editor.textChanged.connect(self._on_text_changed)
        if self._read_only_issues is not None:
            self.editor.setReadOnly(True)
            self.done_button.setEnabled(False)
            self.status_label.setText(
                "Read-only: some steps cannot be shown as M yet. Edit them in Applied Steps."
            )
            self.status_label.setStyleSheet("color: #526477;")
            self.status_label.setVisible(True)
        else:
            self._preview_query()
        self._initial_step_bindings = list(self._step_bindings)

    @property
    def initial_step_bindings(self) -> list[str]:
        """Binding names of the steps as first shown (to follow steps through an edit)."""
        return list(self._initial_step_bindings)

    @property
    def steps(self) -> list[dict[str, Any]] | None:
        if self._read_only_issues is not None:
            return None
        return [dict(step) for step in self._steps] if self._steps is not None and self.result() == QDialog.DialogCode.Accepted else None

    @property
    def step_bindings(self) -> list[str] | None:
        """The let-binding name of each applied step (empty when it could not be matched)."""
        return (
            list(self._step_bindings)
            if self._steps is not None and self.result() == QDialog.DialogCode.Accepted
            else None
        )

    @property
    def candidate(self) -> ImportCandidate | None:
        return self._candidate if self.result() == QDialog.DialogCode.Accepted else None

    @property
    def source_candidate(self) -> ImportCandidate | None:
        return (
            self._preview_source_candidate
            if self.result() == QDialog.DialogCode.Accepted
            else None
        )

    @property
    def script(self) -> str | None:
        return (
            self._previewed_script
            if self._previewed_script is not None
            and self.result() == QDialog.DialogCode.Accepted
            else None
        )

    def _clear_result(self) -> None:
        self._steps = None
        self._candidate = None
        self._preview_source_candidate = None
        self._previewed_script = None
        self._previewed_files = {}
        model = self.preview.model()
        if isinstance(model, ImportPreviewTableModel):
            model.set_candidate(None)

    def _set_status(self, message: str, *, ok: bool) -> None:
        self.status_label.setText(message)
        self.status_label.setStyleSheet(
            "color: #1a7f37;" if ok else "color: #a4262c;"
        )
        self.status_label.setVisible(True)

    def is_edited(self) -> bool:
        return self.editor.toPlainText() != self._initial_text

    def _on_text_changed(self) -> None:
        """Validate the text on every edit; evaluate large inputs after a pause."""
        if self._read_only_issues is not None:
            return
        self._evaluation_timer.stop()
        self._clear_result()
        self.done_button.setEnabled(False)
        if self._whole_query:
            self._evaluation_timer.start()  # evaluated after a pause, never on each keystroke
            return
        if self._rows_deferred:
            if self._parse_current() is not None:
                self._evaluation_timer.start()
            return
        self._preview_query()

    def _parse_current(self) -> tuple[list[str] | None, list[dict[str, Any]]] | None:
        parsed = self._parse_text()
        return None if parsed is None else (parsed[0], carry_keep_spaces(self._applied_steps, parsed[1]))

    def _parse_text(self) -> tuple[list[str] | None, list[dict[str, Any]]] | None:
        """Syntax-check the text; show the error with its line and column."""
        if self._read_only_issues is not None:
            return None
        self._parsed_bindings = []
        self._fallback_errors = []
        if self._script_only:
            try:
                steps = _script_only_steps(self.editor.toPlainText(), self._query_name, self._script_source_name)
            except TransformationError as exc:
                self._set_status(_error_text(exc), ok=False)
                self.done_button.setEnabled(False)
                return None
            self._parsed_bindings = [SCRIPT_STEP_BINDING]
            return None, steps
        try:
            on_import = self._parse_on_import_steps()
            if on_import is not None:
                return on_import
            return parse_m_query_script(
                self.editor.toPlainText(), self._query_name,
                parameter_names=self._parameter_names,
                query_functions=self._query_functions,
                initial_column_types=self._source_column_types,
                step_bindings=self._parsed_bindings,
                # An Append query never gets a script step; any other query may, with mapped functions too (FB1 B)
                script_fallback="never" if self._source_query_names is not None else "widened",
                applied_steps=self._applied_steps,
                script_fallback_error=self._fallback_errors,
                # FB2a: a query with no applied steps runs a typed literal as a script step, as on main
                typed_row_literals=bool(self._applied_steps),
                source_preamble=self._source_preamble,
            )
        except (PowerQueryMScriptError, TransformationError) as exc:
            self._set_status(_error_text(exc), ok=False)
            self.done_button.setEnabled(False)
            return None

    def _parse_on_import_steps(self) -> tuple[list[str] | None, list[dict[str, Any]]] | None:
        """UX2.4b: a script that still starts with the import steps the editor listed (Source, Promoted Headers, Changed
        Type) is read as the same script on the query itself (``Source = #"query"``) with the types those steps give,
        so the user's own steps translate (or fall back to one script step) exactly as they do on a source with no
        import steps. None when the text does not start with those lines (the normal translation then runs)."""
        count = self._import_step_count
        if not count or self._source_query_names is not None or self._script_only:
            return None
        import_steps = self._applied_steps[:count]
        if not import_steps or import_steps[0].get("op") != "promote_headers" or any(
            step.get("op") not in {"promote_headers", "transform_column_types"} for step in import_steps
        ):
            return None
        names: list[str | None] = [None] * count
        try:
            head = steps_to_m_script(
                import_steps, self._query_name, parameter_names=self._parameter_names,
                query_functions=self._query_functions, initial_column_types=self._source_column_types,
                step_names=names, source_preamble=self._source_preamble,
            )
            head_body, separator, tail = head.partition("\nin\n")
        except (PowerQueryMScriptError, TransformationError):
            return None
        if not separator or not head_body.startswith("let\n"):
            return None
        last = tail.strip()
        head_lines = [line.rstrip() for line in head_body[len("let\n"):].split("\n")]
        text_lines = self.editor.toPlainText().replace("\r\n", "\n").split("\n")
        start = 0  # comments and blank lines may come before ``let``
        while start < len(text_lines) and (not text_lines[start].strip() or text_lines[start].lstrip().startswith("//")):
            start += 1
        if start >= len(text_lines):
            return None
        if text_lines[start].strip() != "let":
            # ``let Source = ..., X = ... in X`` on one line (or ``let`` followed by a step on the same line): the same
            # script, one binding per line, the import steps' own lines put back where the text has them.
            relaid = _let_text_one_binding_per_line("\n".join(text_lines[start:]), head_body[len("let\n"):])
            if relaid is None:
                return None
            text_lines = [*text_lines[:start], *relaid]
        shown = [line.rstrip() for line in text_lines[start + 1:start + 1 + len(head_lines)]]
        comments = "".join(f"{line}\n" for line in text_lines[:start])
        if len(shown) == len(head_lines) and [line.rstrip(",") for line in shown] == [line.rstrip(",") for line in head_lines]:
            rest = "\n".join(text_lines[start + 1 + len(head_lines):])
            rest = re.sub(re.escape(last) + r"(?![\w.])", "Source", rest) if last.startswith("#") else re.sub(
                r"(?<![\w.#])" + re.escape(last) + r"(?![\w.])", "Source", rest
            )
            comma = "" if re.match(r"\s*in\b", rest) else ","
            script = f"{comments}let\n    Source = {_m_quoted_name(self._query_name)}{comma}\n{rest}"
        else:
            # A script that starts from the query itself (``Source = #"query"``), as on a source with no import steps:
            # the same script shapes stay accepted on a Load source; the import steps are then put in front of its steps.
            body = [line for line in text_lines[start + 1:] if line.strip()]
            first = re.match(r"\s*Source\s*=\s*(.+?)\s*,?\s*$", body[0]) if body else None
            try:
                same_query = first is not None and _parse_query_reference(first.group(1)).casefold() == self._query_name.strip().casefold()
            except PowerQueryMScriptError:
                same_query = False
            if not same_query:
                return None
            script = self.editor.toPlainText().replace("\r\n", "\n")
        types = _m_column_types_after_steps(import_steps, self._source_column_types)
        head_bindings: list[str] = []
        try:
            parse_m_query_script(
                head_body + "\nin\n" + tail, self._query_name, parameter_names=self._parameter_names,
                query_functions=self._query_functions, initial_column_types=self._source_column_types,
                step_bindings=head_bindings, script_fallback="never", source_preamble=self._source_preamble,
            )
        except (PowerQueryMScriptError, TransformationError):
            return None
        user_bindings: list[str] = []
        headers, steps = parse_m_query_script(
            script, self._query_name,
            parameter_names=self._parameter_names,
            query_functions=self._query_functions,
            initial_column_types=types,
            step_bindings=user_bindings,
            script_fallback="widened",
            applied_steps=self._applied_steps[count:],
            script_fallback_error=self._fallback_errors,
            typed_row_literals=bool(self._applied_steps[count:]),
        )
        self._parsed_bindings = [*head_bindings, *user_bindings] if len(user_bindings) == len(steps) else []
        return headers, [*[dict(step) for step in import_steps], *steps]

    def _refusal_text(self, exc: Exception, text: str) -> str:
        """The refusal for the editor's text. A script step's offset counts the stored text, which is stripped."""
        offset = getattr(exc, "offset", None)
        if not self._script_only or offset is None:
            return _error_text(exc)
        position = offset + (len(text) - len(text.lstrip()))
        before = text[:position]
        line = before.count("\n") + 1
        column = position - (before.rfind("\n") + 1) + 1
        return f"{exc} (line {line}, column {column})"

    def _preview_reference(self, script: str) -> None:
        """REF2: a script that starts from another query is previewed by the controller's reference check, the same
        check Done's create runs. Its rows and its refusal are the ones create gives."""
        candidate, refusal = self._reference_preview(script) if self._reference_preview else (None, "Could not create query.")
        if refusal is not None or candidate is None:
            self._clear_result()
            self._file_script_path = None
            self.choose_file_button.setVisible(False)
            self.done_button.setEnabled(False)
            self._set_status(refusal or "Could not create query.", ok=False)
            return
        self._clear_result()
        self._file_script_path = None
        self.choose_file_button.setVisible(False)
        self._steps = []
        self._step_bindings = []
        self._candidate = candidate
        self._preview_source_candidate = self._source_candidate
        self._previewed_script = script
        self._previewed_files = {}
        model = self.preview.model()
        if isinstance(model, ImportPreviewTableModel):
            model.set_candidate(candidate)
        self._set_status("✓ The query returns a table.", ok=True)
        self.done_button.setEnabled(True)

    def _preview_whole_query(self, script: str) -> None:
        """Whole-query mode: the text is the query. It runs in the query engine, with no step translator."""
        from analytics_studio.m_query_source import FileChoiceNeeded, evaluate_m_query, script_file_paths
        from analytics_studio.reference_script import reference_script_shape

        if script == BLANK_QUERY_TEMPLATE:  # the untouched template: no status, and Done stays disabled
            self._clear_result()
            self.status_label.setText("")
            self.status_label.setVisible(False)
            self.done_button.setEnabled(False)
            self.choose_file_button.setVisible(False)
            return
        applies = (
            self._reference_applies(script) if self._reference_applies is not None
            else reference_script_shape(script) is not None
        )
        if self._reference_preview is not None and applies:
            self._preview_reference(script)
            return
        files = {script_path: data for script_path, (_, data) in self.query_files.items()}
        try:
            candidate = evaluate_m_query(
                script, self._source_candidate.source_id or "blank-query", self._query_name, files=files,
                parameters=self._script_parameters, query_names=self._script_query_names,
                query_tables=self._script_query_tables,
            )
        except FileChoiceNeeded as exc:  # Done stays disabled until the file is chosen; no chooser opens by itself
            self._clear_result()
            self._file_script_path = exc.script_paths[0]
            self._file_script_kind = self._script_read_kind(script, exc.script_paths[0])
            self.choose_file_button.setText("Choose folder..." if exc.folder else "Choose file...")
            self.choose_file_button.setVisible(True)
            self.done_button.setEnabled(False)
            self._set_status(_error_text(exc), ok=False)
            return
        except TransformationError as exc:
            self._clear_result()  # a refused file must not leave the old rows behind or Done enabled
            self.done_button.setEnabled(False)
            self._set_status(_error_text(exc), ok=False)
            return
        reads = script_file_paths(script)
        self._file_script_path = reads[0] if reads else None
        self._file_script_kind = self._script_read_kind(script, reads[0]) if reads else "csv"
        chosen = self.query_files.get(reads[0]) if reads else None
        self.choose_file_button.setText("Change file..." if chosen else "Choose file...")
        self.choose_file_button.setVisible(bool(reads))
        self._steps = []
        self._step_bindings = []
        self._candidate = candidate
        self._preview_source_candidate = self._source_candidate
        self._previewed_script = script
        self._previewed_files = {script_path: mac for script_path, (mac, _) in self.query_files.items()}
        model = self.preview.model()
        if isinstance(model, ImportPreviewTableModel):
            model.set_candidate(candidate)
        reads_text = f" It reads {reads[0]} from {chosen[0]}." if chosen else ""
        self._set_status(f"✓ The query returns a table.{reads_text}", ok=True)
        self.done_button.setEnabled(True)

    def _script_read_kind(self, script: str, script_path: str) -> str:
        """The read kind ("csv" or "excel") the script uses for one of its file paths."""
        from analytics_studio.m_query_source import script_file_reads

        return script_file_reads(script).get(script_path, "csv")

    def _choose_query_file(self) -> None:
        """The only place a file chooser opens: the Choose file button. The chosen file is read and the query previewed."""
        from analytics_studio.m_query_source import KIND_EXCEL, KIND_FOLDER, KIND_JSON, KIND_PARQUET, read_query_file

        if self._file_script_path is None:
            return
        if self._file_script_kind == KIND_FOLDER:  # FILE1 pass 3: Folder.Files / Folder.Contents read a chosen folder
            mac_path = QFileDialog.getExistingDirectory(
                self, "Choose folder", "", QFileDialog.Option.ShowDirsOnly,
            )
        elif self._file_script_kind == KIND_EXCEL:
            mac_path, _ = QFileDialog.getOpenFileName(self, "Choose file", "", "Excel workbooks (*.xlsx *.xlsm)")
        elif self._file_script_kind == KIND_PARQUET:  # APP2
            mac_path, _ = QFileDialog.getOpenFileName(self, "Choose file", "", "Parquet files (*.parquet)")
        elif self._file_script_kind == KIND_JSON:  # APP2
            mac_path, _ = QFileDialog.getOpenFileName(self, "Choose file", "", "JSON files (*.json)")
        else:
            mac_path, _ = QFileDialog.getOpenFileName(self, "Choose file", "", "CSV files (*.csv *.txt *.tsv)")
        if not mac_path:
            return
        try:
            data = read_query_file(mac_path, self._file_script_kind)
        except TransformationError as exc:
            self._clear_result()  # a refused file keeps Done disabled (S2b-2)
            self.done_button.setEnabled(False)
            self._set_status(_error_text(exc), ok=False)
            return
        self.query_files[self._file_script_path] = (mac_path, data)
        self._preview_query()  # clears the old result first, so a refused file never keeps the old rows

    @property
    def previewed_files(self) -> dict[str, str]:
        """The Mac path of each file the current preview was built from (empty when there is no preview)."""
        return dict(self._previewed_files)

    def _preview_query(self) -> None:
        """Parse and evaluate the current text, updating the status and preview."""
        if self._read_only_issues is not None:
            return
        self._evaluation_timer.stop()
        script = self.editor.toPlainText()
        self._clear_result()
        self.done_button.setEnabled(False)
        if self._whole_query:
            self._preview_whole_query(script)
            return
        parsed = self._parse_current()
        if parsed is None:
            return
        source_names, steps = parsed
        try:
            if self._source_query_names is not None:
                if source_names is None:
                    raise PowerQueryMScriptError(
                        "An Append query must keep its Table.Combine source. "
                        "Use Append Queries in the Home ribbon to change its inputs."
                    )
                if [name.casefold() for name in source_names] != [
                    name.casefold() for name in self._source_query_names
                ]:
                    raise PowerQueryMScriptError(
                        "Append source references are managed by the query session. "
                        "Use Append Queries in the Home ribbon to choose different inputs."
                    )
                try:
                    # OI-722: the same append the window previews and the commit builds (typed cells read)
                    from analytics_studio.local_table_dialogs import _combine_inputs

                    parents = [self._query_sources[name.casefold()] for name in source_names]
                    source_candidate = _combine_inputs(
                        "append", {}, parents, [parent["candidate"] for parent in parents])
                    source_candidate.source_id = self._source_candidate.source_id
                except KeyError as exc:
                    missing_name = source_names[
                        next(
                            index for index, name in enumerate(source_names)
                            if name.casefold() == str(exc.args[0])
                        )
                    ]
                    raise PowerQueryMScriptError(
                        f"Append source query {missing_name!r} is not available in this session."
                    ) from exc
                except QueryError as exc:
                    raise PowerQueryMScriptError(str(exc)) from exc
            else:
                if source_names is not None:
                    raise PowerQueryMScriptError(
                        "Table.Combine is available only for a saved Append query."
                    )
                source_candidate = self._source_candidate
            volatile_before = volatile_call_count()
            candidate = apply_transformations(
                source_candidate, steps, parameters=self._parameters,
                initial_types=self._source_column_types,
            )
            volatile_moved = volatile_call_count() != volatile_before  # FB3: the one evaluation drew a random value
        except (PowerQueryMScriptError, TransformationError) as exc:
            if self._fallback_errors:  # the engine refused the script step: the translator's error and the engine's (FB1, FB4)
                self._set_status(_fallback_refusal_text(self._fallback_errors[0], exc), ok=False)
                return
            self._set_status(self._refusal_text(exc, script), ok=False)
            return
        if volatile_moved:
            self._set_status(VOLATILE_SCRIPT_REFUSAL, ok=False)  # FB3: the commit could not reproduce this table
            return
        self._steps = steps
        self._step_bindings = list(self._parsed_bindings)
        self._candidate = candidate
        self._preview_source_candidate = source_candidate
        self._previewed_script = script
        model = self.preview.model()
        if isinstance(model, ImportPreviewTableModel):
            model.set_candidate(candidate)
        status = "✓ No syntax errors have been detected."
        if any(step.get("op") == "m_script" for step in steps):
            errors = sum(
                isinstance(value, PowerQueryCellError)
                for row in candidate.rows for value in row.values()
            )
            if errors:
                status += (
                    f" {errors} cell has an error." if errors == 1 else f" {errors} cells have errors."
                )
        self._set_status(status, ok=True)
        self.done_button.setEnabled(True)

    def _refused_by_done_check(self) -> bool:
        """Whole-query Done: the owner's check runs before the dialog closes; a refusal keeps the editor open."""
        if self._done_check is None or self._previewed_script is None or self._candidate is None:
            return False
        message = self._done_check(self._previewed_script, self._candidate, self.previewed_files)
        if not message:
            return False
        self._set_status(message, ok=False)
        return True

    def _accept_query(self) -> None:
        """Done: validate the current text and apply it, or explain why not."""
        if (
            self._whole_query
            and self._candidate is not None
            and self._previewed_script == self.editor.toPlainText()
        ):
            if not self._refused_by_done_check():
                super().accept()  # the text is unchanged since its successful preview: no second evaluation
            return
        self._preview_query()
        if (
            self._steps is None
            or self._candidate is None
            or self._previewed_script != self.editor.toPlainText()
        ):
            return
        if self._whole_query and self._refused_by_done_check():
            return
        super().accept()

    def _confirm_discard(self) -> bool:
        """Ask before throwing away edits; True when it is fine to close."""
        if not self.is_edited():
            return True
        answer = QMessageBox.question(
            self, "Discard changes?",
            "Discard changes?\nYour edits to this query will be lost.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def request_cancel(self) -> None:
        """Cancel as the user asks for it (button, Esc): confirm only if edited."""
        if self._confirm_discard():
            self.reject()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key.Key_Escape:
            self.request_cancel()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self.result() != QDialog.DialogCode.Accepted and not self._confirm_discard():
            event.ignore()
            return
        super().closeEvent(event)


__all__ = [
    "MAX_M_SCRIPT_LENGTH",
    "PowerQueryMEditorDialog",
    "PowerQueryMScriptError",
    "m_compatibility_issues",
    "m_script_matches_steps",
    "carry_metadata_after_edit",
    "script_only_query",
    "script_with_source_name",
    "rewrite_m_append_source_names",
    "parse_m_script",
    "parse_m_query_script",
    "steps_to_m_script",
]
