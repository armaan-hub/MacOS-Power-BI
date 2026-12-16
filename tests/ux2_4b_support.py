"""UX2.4b: Load shows the import steps (Source, Navigation, Promoted Headers, Changed Type) in the query.

Tests that drive a query dialog on a freshly loaded Excel or CSV source start their own steps after those import steps.
These helpers keep that in one place (no per-test step indexes).
"""

from __future__ import annotations

import re
from typing import Any


def import_steps_shown(controller: Any, source_id: str) -> list[dict[str, Any]]:
    """The import steps the open query dialog lists first for ``source_id`` (empty for a source shown plain)."""
    shown = controller._presented_imports.get(source_id)
    return list(shown["import_steps"]) if shown else []


def with_import_steps(controller: Any, source_id: str, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``steps`` (the user's steps) behind the import steps the open dialog lists first for ``source_id``."""
    return [*import_steps_shown(controller, source_id), *steps]


def script_on_import_steps(editor_text: str, script: str) -> str:
    """A ``let Source = #"name", Out = ... in Out`` script rewritten to build on the import steps the editor lists first
    (the editor text of a freshly loaded Excel or CSV source); unchanged when the editor lists none."""
    if "Table.PromoteHeaders" not in editor_text:
        return script
    head, _, tail = editor_text.partition("\nin\n")
    last = tail.strip()
    match = re.match(r'(?P<before>(?:\s*//[^\n]*\n|\s*\n)*)let\n\s*Source = #"[^"]*",\n(?P<rest>.*)', script, re.S)
    if match is None:
        return script
    return f"{match.group('before')}{head},\n{match.group('rest').replace('(Source', '(' + last)}"


def user_step_row(dialog: Any, controller: Any, source_id: str, index: int = 0) -> int:
    """The step-list row of the user's step number ``index``: the Source and Navigation rows and the import steps come first."""
    source_rows = dialog.step_list.count() - len(dialog._steps)
    return source_rows + len(import_steps_shown(controller, source_id)) + index


def user_step_index(controller: Any, source_id: str, index: int = 0) -> int:
    """The position in the dialog's step list of the user's step number ``index``."""
    return len(import_steps_shown(controller, source_id)) + index


def plain_source(controller: Any, candidate: Any, source_id: str) -> Any:
    """The table the import steps give from ``candidate`` (the rows a Load source shown with its import steps starts from):
    the plain parse the model table is built on. A source shown plain returns ``candidate``."""
    from analytics_studio.transformations import apply_transformations, source_column_types

    imports = import_steps_shown(controller, source_id)
    if not imports:
        return candidate
    return apply_transformations(candidate, imports, initial_types=source_column_types(candidate))
