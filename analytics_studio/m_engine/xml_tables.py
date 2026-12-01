"""Xml.Tables(contents, optional options, optional encoding): the table shape of an XML document (brief X2).

Input: decode_xml_input and parse_xml of xml_fns.py. The parsed Node tree is turned into _El objects (a port of
the executable reference model of Team-Thinker TASK 85, model2_h.py, onto the real tree), then built into
V.Table values. Rules T0-T12 of the brief; the Power BI answers are the authority (tests/pq_xml_tables_answers.json,
tests/pq_xml_tables_answers_2.json).

Shape rules in one place:
- A child whose namespace differs from its container's goes into a pseudo-element named by the namespace URI
  (one per URI; the name is the URI when it contains ':', else 'Namespace:' + URI). Namespaced attributes become
  Attribute:<local> columns of the pseudo-element for their URI. A pseudo-element made only from attributes sits at
  the position of its first attribute among the plain Attribute:<local> columns.
- A container cell is Element:Text (no element children, and attribute-free self-closing without a declaration, or
  non-blank text or an empty CDATA section), then one column per child-name group, then one Attribute:<local> per
  plain attribute. Under xml:space="preserve" (own or inherited; xml:space="default" cancels it) a whitespace-only text
  is non-blank text (answers x4x-d; whitespace between child elements stays ignored).
- A self-closing element with a namespace declaration is not a simple leaf: it has no cells (a zero-column table).
- A group of one simple leaf is a text cell; any other group is a nested table of instances.
- The root is a one-row table when it has a plain attribute, a single simple-leaf child, or is text-only (no element
  children; pseudo-elements do not count); otherwise a navigation table Name:text, Table:table with one row per
  child-name group.
- Options: a record or null (its content is ignored); anything else is a conversion error.
- A leading U+FEFF in text input is an error, as in Xml.Document (no stripping). Binary input is decoded first, so a
  BOM in binary input is removed and accepted.
Known limit: a zero-column table (no cells) has one row per instance; Power BI's row count there is not
stable, so it is not tested (brief T12).
"""
from __future__ import annotations

from typing import List

from . import values as V
from .xml_fns import XML_NS, CData, Node, Text, decode_xml_input, is_self_closing, parse_xml

ELEMENT_TEXT = "Element:Text"
_WS = " \t\r\n"
_NAMESPACE_PREFIX = "Namespace:"  # pseudo-element name for a URI without ':' (the empty URI gives 'Namespace:')


def _ns_name(uri: str) -> str:
    return uri if ":" in uri else _NAMESPACE_PREFIX + uri


class _El:
    """An element, or a pseudo-element (pseudo=True) named after a namespace URI."""

    __slots__ = ("name", "ns", "attrs", "decl", "selfclosing", "children", "text", "pseudo", "cdata", "inherit",
                 "preserve")

    def __init__(self, name: str, ns: str, attrs: list, decl: bool, selfclosing: bool, children: list,
                 text: str, pseudo: bool = False, cdata: bool = False, inherit: bool = False,
                 preserve: bool = False):
        self.name = name
        self.ns = ns
        self.attrs = attrs  # [(local, namespace, value)], xmlns declarations excluded
        self.decl = decl  # any xmlns or xmlns:prefix declaration on the start tag
        self.selfclosing = selfclosing
        self.children = children  # element children (or pseudo-element children)
        self.text = text  # direct text and CDATA, comments and processing instructions left out
        self.pseudo = pseudo
        self.cdata = cdata  # a CDATA section is a text node even when it is empty (answer B1_23)
        self.inherit = inherit  # a pseudo-element takes the attribute/declaration context of the element that holds it
        self.preserve = preserve  # xml:space="preserve" in effect (own attribute or inherited; "default" cancels)

    def has_text(self) -> bool:
        """Non-blank text, or any text under xml:space="preserve" (a whitespace-only text is then real text)."""
        if self.preserve:
            return self.text != "" or self.cdata
        return self.text.strip(_WS) != "" or self.cdata

    def decorated(self) -> bool:
        """Attributes or a namespace declaration on the element, or inherited by its pseudo-element: the context in
        which an attribute-free self-closing child is an empty pair (answers z09, z78)."""
        return bool(self.attrs or self.decl or self.inherit)

    def plain_attrs(self) -> list:
        return [a for a in self.attrs if a[1] == ""]


class _Tbl:
    """Internal table: rows hold str (text), None (null), or _Tbl (nested table)."""

    __slots__ = ("cols", "rows")

    def __init__(self, cols: list, rows: list):
        self.cols = cols
        self.rows = rows


def _space_mode(node: Node, inherited: bool) -> bool:
    """xml:space in effect for node: its own xml:space="preserve" or "default" (cancels), else the inherited value."""
    for a in node.attributes:
        if a.namespace == XML_NS and a.local == "space":
            if a.value == "preserve":
                return True
            if a.value == "default":
                return False
    return inherited


def _from_node(node: Node, text: str, inherited: bool = False) -> _El:
    preserve = _space_mode(node, inherited)
    children: list = []
    body: list = []
    cdata = False
    for child in node.children:
        if isinstance(child, Node):
            children.append(_from_node(child, text, preserve))
        elif isinstance(child, Text):
            body.append(child.value)
        elif isinstance(child, CData):
            body.append(child.value)
            cdata = True
    attrs = [(a.local, a.namespace, a.value) for a in node.attributes if not a.xmlns]
    decl = any(a.xmlns for a in node.attributes)
    if node.children:
        selfclosing = False
    elif node.selfclosing is not None:  # entity markup: the flag from the replacement text
        selfclosing = node.selfclosing
    else:
        selfclosing = is_self_closing(text, node.index)
    return _El(node.name, node.namespace, attrs, decl, selfclosing, children, "".join(body), cdata=cdata,
               preserve=preserve)


def _simple_leaf(e: _El) -> bool:
    return not e.attrs and (not e.selfclosing or not e.decl) and not e.children and (e.selfclosing or e.has_text())


def _is_empty_pair(e: _El) -> bool:
    return not e.attrs and not e.children and not e.selfclosing and not e.has_text()


def _is_blank_decl_leaf(e: _El) -> bool:
    """A self-closing element with a namespace declaration and nothing else: no cell of its own, but in a column group
    that has an Element:Text column it reads '' (answer h03: <r><i xmlns:b="u"/><i/></r>)."""
    return e.selfclosing and e.decl and not e.attrs and not e.children


def _split_ns(e: _El) -> List[_El]:
    """Children and namespaced attributes of e as table items: real children in document order, pseudo-elements
    in order of first appearance among the children, then the pseudo-elements made only from attributes."""
    items: List[_El] = []
    pseudo = {}
    for c in e.children:
        if c.ns == e.ns:
            items.append(c)
            continue
        p = pseudo.get(c.ns)
        if p is None:
            p = _El(_ns_name(c.ns), c.ns, [], False, False, [], "", pseudo=True, inherit=e.decorated())
            pseudo[c.ns] = p
            items.append(p)
        p.children.append(c)
    for local, ns, value in e.attrs:
        if ns == "":
            continue
        p = pseudo.get(ns)
        if p is None:
            p = _El(_ns_name(ns), ns, [], False, False, [], "", pseudo=True, inherit=e.decorated())
            pseudo[ns] = p
            items.append(p)
        p.attrs.append((local, "", value))
    return items


def _groups(items: List[_El]) -> dict:
    grouped: dict = {}
    for item in items:
        grouped.setdefault(item.name, []).append(item)
    return grouped


def _eff(child: _El, container: _El) -> _El:
    """A self-closing attribute-free child of a container with attributes or declarations behaves as an empty pair
    <c></c> (no Element:Text cell)."""
    if container.decorated() and child.selfclosing and not child.attrs and not child.decl and not child.children:
        return _El(child.name, child.ns, [], False, False, [], "")
    return child


def _cells(e: _El) -> list:
    out: list = []
    items = _split_ns(e)
    if not e.children and ((e.selfclosing and not e.attrs and not e.decl) or e.has_text()):
        out.append((ELEMENT_TEXT, e.text if e.has_text() else ""))
    # pseudo-elements made only from attributes are placed with the attributes below, not with the children
    child_items = [i for i in items if i.children or not i.pseudo]
    for name, group in _groups(child_items).items():
        out.append((name, _group_cell([_eff(c, e) for c in group])))
    by_ns = {i.ns: i for i in items if i.pseudo}
    placed = set()
    for local, ns, value in e.attrs:
        if ns == "":
            out.append(("Attribute:" + local, value))
            continue
        p = by_ns[ns]
        if not p.children and ns not in placed:  # at its first attribute, among the plain Attribute: columns
            placed.add(ns)
            out.append((p.name, _group_cell([p])))
    return out


def _group_cell(group: List[_El]):
    if len(group) == 1 and _simple_leaf(group[0]):
        return group[0].text if group[0].has_text() else ""
    return _instances(group)


def _instances(els: List[_El]) -> _Tbl:
    cols: list = []
    dicts: list = []
    for e in els:
        cells = _cells(e)
        dicts.append(dict(cells))
        for name, _ in cells:
            if name not in cols:
                cols.append(name)
    any_self = any(x.selfclosing and not x.attrs and not x.children and not x.decl for x in els)
    rows: list = []
    for e, d in zip(els, dicts):
        row = []
        for name in cols:
            if name in d:
                row.append(d[name])
            elif name == ELEMENT_TEXT and (_is_empty_pair(e) or _is_blank_decl_leaf(e)) and any_self:
                row.append("")
            else:
                row.append(None)
        rows.append(row)
    kinds = []
    for j, name in enumerate(cols):
        values = [r[j] for r in rows if r[j] is not None]
        is_table = [isinstance(v, _Tbl) for v in values]
        if not any(is_table):
            kind = "text"
        elif all(is_table):
            kind = "table"
        else:
            kind = "any"
            for r in rows:
                if isinstance(r[j], str):
                    r[j] = _Tbl([(ELEMENT_TEXT, "text")], [[r[j]]])
        kinds.append((name, kind))
    return _Tbl(kinds, rows)


def _root(e: _El) -> _Tbl:
    items = _split_ns(e)
    grouped = _groups(items)
    single_leaf = any(len(group) == 1 and _simple_leaf(_eff(group[0], e)) for group in grouped.values())
    if e.plain_attrs() or single_leaf or (not e.children and e.has_text()):
        return _instances([e])
    rows: list = []
    for name, group in grouped.items():
        group = [_eff(c, e) for c in group]
        rows.append([name, _root(group[0]) if len(group) == 1 else _instances(group)])
    return _Tbl([("Name", "text"), ("Table", "table")], rows)


def _value(item) -> V.MValue:
    if item is None:
        return V.Null()
    if isinstance(item, str):
        return V.Text(item)
    return V.Table(tuple(item.cols), tuple(tuple(_value(cell) for cell in row) for row in item.rows))


def xml_tables(contents: V.MValue, options: V.MValue = V.Null(), encoding: V.MValue = V.Null()) -> V.MValue:
    """Xml.Tables. The options content is ignored; only its type is checked (a record or null)."""
    if not isinstance(contents, (V.Text, V.Binary)):
        decode_xml_input(contents, encoding)  # raises the contents type error
    if not isinstance(options, (V.Null, V.Record)):
        raise V.convert_error(options, V.TypeValue("record"))
    text = decode_xml_input(contents, encoding)
    doc = parse_xml(text)
    roots = [c for c in doc.children if isinstance(c, Node)]
    return _value(_root(_from_node(roots[0], text)))


def _native(params: tuple, fn):
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)

    def invoke(bound: list) -> V.MValue:
        return fn(*[V.force(item) for item in bound])

    return V.Function(specs, invoke)


XML_TABLES_GLOBALS: dict = {
    "Xml.Tables": _native((("contents", False), ("options", True), ("encoding", True)), xml_tables),
}
