"""REF2: a pasted Blank Query that starts from another query is stored as a reference query.

Accepted shape: ``let Source = <ExistingQuery>, <more bindings> in <name>``. The first binding is named ``Source`` and its
right side is a bare identifier (plain or quoted). A query whose whole script is ``let Source = X in Source`` has no
steps; any other script of this shape becomes one ``m_script`` step. This module only reads the text: the controller
checks the project (parent, names, types, values) before it creates anything.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from typing import Any, Iterator

from analytics_studio.m_custom_column import unbound_names
from analytics_studio.m_engine import ast as A
from analytics_studio.m_engine.lexer import MSyntaxError
from analytics_studio.m_engine.parser import parse

REFERENCE_BINDING = "Source"


@dataclass(frozen=True)
class ReferenceScript:
    """The parsed shape: the parent query's name and whether the script has steps after the reference."""

    parent_name: str
    has_steps: bool


def reference_script_shape(script: str) -> ReferenceScript | None:
    """The reference shape of ``script``, or None when the script does not start with ``Source = <bare identifier>``.

    A script that does not parse returns None too: the existing path reports its syntax error."""
    try:
        node = parse(script)
    except (MSyntaxError, RecursionError, ValueError):  # the existing path reports these (deep nesting, huge numbers)
        return None
    if not isinstance(node, A.LetExpr) or not node.bindings:
        return None
    first = node.bindings[0]
    if first.name != REFERENCE_BINDING or not isinstance(first.value, A.Identifier) or first.value.inclusive:
        return None
    only_reference = (
        len(node.bindings) == 1
        and isinstance(node.body, A.Identifier)
        and node.body.name == REFERENCE_BINDING
        and not node.body.inclusive
    )
    return ReferenceScript(parent_name=first.value.name, has_steps=not only_reference)


def script_after_reference(script: str) -> A.LetExpr:
    """The let expression that runs the script's bindings after ``Source`` (its first binding is not evaluated)."""
    node = parse(script)
    return A.LetExpr(bindings=tuple(node.bindings[1:]), body=node.body)


def unbound_after_reference(script: str) -> tuple[str, ...]:
    """The names the script reads that nothing in it binds (library names excluded), sorted."""
    return unbound_names(script_after_reference(script), {REFERENCE_BINDING})


def identifiers(node: Any) -> Iterator[A.Identifier]:
    """Every identifier node in the tree, in any order."""
    stack: list[Any] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, A.Identifier):
            yield item
        elif is_dataclass(item) and not isinstance(item, type):
            stack.extend(getattr(item, field.name) for field in fields(item))
        elif isinstance(item, (tuple, list)):
            stack.extend(item)


def library_heads(script: str) -> set[str]:
    """The casefolded first segment of every dotted name the script uses (``Table`` for ``Table.SelectRows``)."""
    return {
        identifier.name.split(".", 1)[0].casefold()
        for identifier in identifiers(parse(script))
        if "." in identifier.name
    }


def reads_shared(script: str) -> bool:
    """True when the script names ``#shared`` (the library of every query and function)."""
    return any(identifier.name == "#shared" for identifier in identifiers(parse(script)))
